"""c2-jieli-isd 主入口：对已有 sdk.elf 执行 download.bat，完成打包与 USB 烧录。"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from isd_runtime import (
    default_config_path,
    get_state_entry,
    hidden_subprocess_kwargs,
    is_missing,
    load_local_config,
    load_project_config,
    load_workspace_state,
    make_result,
    make_timing,
    now_iso,
    output_json,
    parameter_context,
    resolve_param,
    save_project_config,
    tool_env,
    update_state_entry,
    workspace_root,
)

REQUIRED_FILES = ("download.bat", "isd_download.exe", "ufw_maker.exe", "isd_config.ini")
OUTPUT_FILES = ("app.bin", "sdk.bin", "sdk.lst", "data.bin", "lowpower_overlay.bin", "update_overlay.bin", "jl_isd.ufw", "update.ufw", "jl_isd.fw")
PRIMARY_OUTPUT = "update.ufw"
KEY_PATTERN = re.compile(r"-key\s+([^\s]+\.key)", re.IGNORECASE)
KEY_PLACEHOLDER = "<key文件名>"
ISD_PATTERN = re.compile(r"^\s*isd_download\.exe\s+.+$", re.IGNORECASE | re.MULTILINE)
# download.bat 中与烧录直接相关的命令；objcopy/copy /b 那一段属于镜像生成，由 c1-aw313 负责。
BURN_PREFIXES = ("isd_download.exe", "ufw_maker.exe", "copy jl_isd", "del jl_isd")
BAT_ENCODINGS = ("utf-8", "gbk", "latin-1")
DEFAULT_TIMEOUT = 420
# 模板里的 -wait 300 意味着「等目标板 5 分钟」，日常开发太久了。
# 默认改成 30s：板子已进编程模式时立刻开烧，没进也只需等半分钟就报错。
DEFAULT_WAIT_SEC = 30
DEFAULT_ELF_NAME = "sdk"


def mask_key_names(text: str) -> str:
    """把 `-key <文件名>.key` 里的真实文件名替换成占位符。

    密钥文件名属厂商私有信息：download.bat 内容、isd_download.exe 回显、
    写入磁盘的日志一律走这里，避免真实名字进入 JSON 结果或日志文件。
    """
    return KEY_PATTERN.sub(f"-key {KEY_PLACEHOLDER}.key", text)


def read_bat_text(path: Path) -> str:
    """download.bat 由 fixbat.exe 转成 GBK，按常见编码依次尝试。"""
    data = path.read_bytes()
    for encoding in BAT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def detect_device_offline(text: str) -> bool:
    """isd_download 在等不到目标板时打印 `Device offline, only package the file.`。

    这一行意味着「只打包、没写板」，是日常最常见的一次失败，脚本直接识别出来，
    调用方（AI）只需要转述，不必再去日志里推断。
    """
    lowered = (text or "").lower()
    return any(marker in lowered for marker in ("device offline", "only package the file"))


def flash_succeeded(returncode: int, offline: bool, primary_refreshed: bool, reuse_image: bool, refreshed: list[str]) -> bool:
    """烧录是否真的写进了板子。

    设备离线时工具只打包就退出（可能返回 0），此时「jl_isd.fw 刷新」不能当成功，
    否则会把「没写进去」误报成成功。
    """
    if offline:
        return False
    return returncode == 0 and (primary_refreshed or (reuse_image and "jl_isd.fw" in refreshed))


def apply_wait(lines: list[str], wait_sec: int) -> list[str]:
    """把 isd_download 命令里的 `-wait N` 统一改成指定秒数。

    只改 isd_download 那一行；`ufw_maker` / `copy` / `del` 不含 `-wait`，原样返回。
    """
    patched: list[str] = []
    for line in lines:
        if line.lower().startswith("isd_download"):
            line = re.sub(r"-wait\s+\d+", f"-wait {int(wait_sec)}", line, flags=re.IGNORECASE)
        patched.append(line)
    return patched


def prepare_download_bat(post_build: Path, wait_sec: int) -> tuple[Path, bool]:
    """返回实际要执行的 download.bat，以及它是否是临时副本。

    `download.bat` 是构建产物：每次 build 都由 SDK 模板（flash/download_bat.c）重新生成，
    所以不在原地改。仅当模板里的 `-wait` 与期望值不同时，才在同目录写一份临时副本
    （同目录是为了让脚本里的 `cd /d %~dp0` 仍指向 post_build），执行完立即删除。
    """
    bat = post_build / "download.bat"
    text = read_bat_text(bat)
    if not re.search(r"-wait\s+\d+", text, re.IGNORECASE):
        return bat, False
    if re.search(rf"-wait\s+{int(wait_sec)}\b", text, re.IGNORECASE):
        return bat, False
    temp = post_build / f"download.wait{int(wait_sec)}.bat"
    patched = re.sub(r"-wait\s+\d+", f"-wait {int(wait_sec)}", text, flags=re.IGNORECASE)
    temp.write_bytes(patched.encode("gbk", errors="replace"))
    return temp, True


def burn_commands(post_build: Path) -> list[str]:
    """从 download.bat 中取出与烧录直接相关的命令行。

    download.bat 把「objcopy 拼 app.bin」和「isd_download 烧录」写在一起。
    app.bin 已由 c1-aw313 生成且新鲜时，只需要回放 isd_download / ufw_maker /
    copy / del 这几行，烧录阶段就不再重复生成镜像。
    """
    bat = post_build / "download.bat"
    if not bat.is_file():
        return []
    lines: list[str] = []
    for raw in read_bat_text(bat).splitlines():
        line = raw.strip()
        lowered = line.lower()
        if not line or lowered.startswith(("//", "::", "@", "set ", "cd ", "if ", "ping")):
            continue
        if lowered.startswith(BURN_PREFIXES):
            lines.append(line)
    return lines


def select_burn_commands(burn_lines: list[str], firmware_ready: bool) -> list[str]:
    """jl_isd.fw / update.ufw 已打包好时，烧录只需要 isd_download 那一行。

    打包（ufw_maker / copy / del）已由 c1-aw313 在编译阶段完成，烧录阶段不再重复。
    """
    if firmware_ready:
        only_burn = [line for line in burn_lines if line.lower().startswith("isd_download.exe")]
        if only_burn:
            return only_burn
    return burn_lines


def should_reuse_image(report: dict, burn_lines: list[str], full_prep: bool = False) -> bool:
    """app.bin 已存在且不比 sdk.elf 旧时，烧录只需回放 burn 命令，无需重跑 objcopy。"""
    if full_prep or not burn_lines:
        return False
    return bool(report["outputs"].get("app.bin")) and not report["app_bin_stale"]


def relative_to_workspace(path: Path, workspace: Path) -> str:
    try:
        return Path(os.path.relpath(path, workspace)).as_posix()
    except ValueError:
        return path.as_posix()


def file_info(path: Path) -> dict:
    if not path.is_file():
        return {"exists": False, "path": str(path)}
    stat = path.stat()
    return {"exists": True, "path": str(path), "size": stat.st_size, "mtime": stat.st_mtime}


def resolve_post_build(args, project_config: dict, state: dict, workspace: Path) -> tuple[Path, str]:
    last_build = get_state_entry(state, "last_build")
    artifacts = last_build.get("artifacts", {}) if isinstance(last_build.get("artifacts"), dict) else {}
    candidates = [
        (args.post_build_dir, "cli"),
        (project_config.get("post_build_dir"), "project_config"),
        (str(Path(args.file).parent) if args.file else None, "cli:file"),
        (artifacts.get("post_build_dir"), "state:artifacts"),
        (str(Path(last_build["flash_file"]).parent) if last_build.get("flash_file") else None, "state:flash_file"),
    ]
    for value, source in candidates:
        if is_missing(value):
            continue
        path = Path(str(value))
        if not path.is_absolute():
            path = workspace / path
        path = path.resolve()
        # --file 可能只是相对文件名，父目录为 workspace；用 download.bat 是否存在过滤掉误判。
        if (path / "download.bat").is_file():
            return path, source
    if args.project:
        path = Path(args.project).expanduser().resolve() / "apps" / "app" / "post_build" / "bd47"
        return path, "default:sdk"
    return (workspace / "apps" / "app" / "post_build" / "bd47").resolve(), "default:workspace"


def inspect(post_build: Path, elf_name: str) -> dict:
    checks = {name: file_info(post_build / name) for name in REQUIRED_FILES}
    elf_info = file_info(post_build / f"{elf_name}.elf")
    checks[f"{elf_name}.elf"] = elf_info

    # 密钥文件名属厂商私有信息：真实名字只在内部用于存在性校验，
    # 任何返回字段（checks / missing / key_file / isd_command）一律替换成占位符。
    key_name = ""
    key_file = ""
    isd_command = ""
    bat = post_build / "download.bat"
    if bat.is_file():
        text = bat.read_text(encoding="utf-8", errors="replace")
        key_match = KEY_PATTERN.search(text)
        if key_match:
            key_name = key_match.group(1)
            key_file = f"{KEY_PLACEHOLDER}.key"
        isd_match = ISD_PATTERN.search(text)
        if isd_match:
            isd_command = mask_key_names(isd_match.group(0).strip())[:400]
    if key_name:
        checks[f"key:{key_file}"] = {"exists": (post_build / key_name).is_file(), "path": key_file}

    missing = [name for name, info in checks.items() if not info["exists"]]
    outputs = {name: info for name in OUTPUT_FILES if (info := file_info(post_build / name))["exists"]}
    elf_mtime = elf_info.get("mtime", 0)
    app_mtime = outputs.get("app.bin", {}).get("mtime", 0)
    return {
        "ok": not missing,
        "post_build_dir": str(post_build),
        "elf_name": elf_name,
        "checks": checks,
        "missing": missing,
        "key_file": key_file,
        "isd_command": isd_command,
        "outputs": outputs,
        "app_bin_stale": bool(app_mtime and elf_mtime and app_mtime < elf_mtime),
        "elf_file": elf_info.get("path", ""),
    }


def sdk_root_from(post_build: Path) -> Path:
    # <SDK>/apps/app/post_build/bd47 → parents[3] == <SDK>
    try:
        return post_build.parents[3]
    except IndexError:
        return post_build


def main() -> None:
    parser = argparse.ArgumentParser(description="杰理 isd_download 烧录与固件打包")
    parser.add_argument("action", choices=["status", "plan", "flash"], nargs="?", default="status")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--project", default=None, help="SDK 根目录，用于注入 tools/utils 到 PATH")
    parser.add_argument("--post-build-dir", default=None, dest="post_build_dir")
    parser.add_argument("--file", default=None, help="前序构建的 sdk.elf 路径（w1-workflow 通过 flash_file 传入）")
    parser.add_argument("--elf-name", default=None, dest="elf_name")
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--wait", type=int, default=None, dest="wait_sec",
                        help=f"isd_download 的 -wait 秒数，默认 {DEFAULT_WAIT_SEC}（模板里是 300）")
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--full-prep", action="store_true", help="强制走完整 download.bat（重跑 objcopy 段）")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    started_at = now_iso()
    started_ts = time.time()
    workspace = workspace_root(args.workspace)
    config_path = default_config_path(__file__)
    local_config = load_local_config(__file__)
    project_config = load_project_config(str(workspace))
    state = load_workspace_state(str(workspace))
    sources: dict[str, str] = {}

    post_build, sources["post_build_dir"] = resolve_post_build(args, project_config, state, workspace)
    last_build = get_state_entry(state, "last_build")
    artifacts = last_build.get("artifacts", {}) if isinstance(last_build.get("artifacts"), dict) else {}

    file_value, sources["file"] = resolve_param(
        "file", args.file,
        state_record=last_build, state_keys=["flash_file", "elf_file"],
    )
    if is_missing(file_value):
        file_value = artifacts.get("flash_file") or str(post_build / "sdk.elf")
        sources["file"] = "default"
    elf_name, sources["elf_name"] = resolve_param(
        "elf_name", args.elf_name,
        project_config=project_config, project_keys=["elf_name"],
        default=Path(str(file_value)).stem or DEFAULT_ELF_NAME,
    )
    timeout_sec, sources["timeout"] = resolve_param(
        "timeout", args.timeout,
        local_config=local_config, local_keys=["timeout_sec"],
        default=DEFAULT_TIMEOUT,
    )
    wait_sec, sources["wait"] = resolve_param(
        "wait", args.wait_sec,
        project_config=project_config, project_keys=["wait_sec"],
        local_config=local_config, local_keys=["wait_sec"],
        default=DEFAULT_WAIT_SEC,
    )
    log_dir_str, sources["log_dir"] = resolve_param(
        "log_dir", args.log_dir,
        project_config=project_config, project_keys=["log_dir"],
        default=".embedded-agent/build",
    )

    report = inspect(post_build, str(elf_name))
    sdk_root = Path(args.project).expanduser().resolve() if args.project else sdk_root_from(post_build)
    utils_dir = sdk_root / "tools" / "utils"
    # tool_env 会剔除 NoDefaultCurrentDirectoryInExePath：download.bat 里的
    # isd_download.exe / ufw_maker.exe 是裸文件名，该变量会让 cmd 找不到它们。
    env = tool_env()
    if utils_dir.is_dir():
        env["PATH"] = str(utils_dir) + os.pathsep + env.get("PATH", "")
    cmd = ["cmd.exe", "/d", "/c", f"download.bat {elf_name}"]

    # app.bin 比 sdk.elf 新，说明 c1-aw313 的 build 已生成镜像：此时只回放烧录那几行，
    # 不再重跑 objcopy 段（「编译生成固件、烧录只管烧」）。镜像陈旧则退回完整 download.bat。
    burn_lines = burn_commands(post_build)
    # jl_isd.fw / update.ufw 已由 c1-aw313 打包好时，烧录只需要 isd_download 这一行，
    # 不再重复跑 ufw_maker / copy / del。
    firmware_ready = (post_build / "jl_isd.fw").is_file() and (post_build / "update.ufw").is_file()
    burn_selected = select_burn_commands(burn_lines, firmware_ready)
    # 模板里的 -wait 300 换成默认 30s：板子没进编程模式时不用干等 5 分钟
    burn_selected = apply_wait(burn_selected, int(wait_sec))
    # 原始命令行用于执行；对外回显一律遮蔽 key 文件名。
    burn_display = [mask_key_names(line) for line in burn_selected]
    reuse_image = should_reuse_image(report, burn_selected, args.full_prep)
    prep_mode = "burn_only" if reuse_image else "full"

    context = parameter_context(provider="c2-jieli-isd", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path))

    if args.action in ("status", "plan") or args.dry_run:
        if args.action == "status":
            summary = "烧录环境检查通过" if report["ok"] else "烧录环境检查未通过: " + ", ".join(report["missing"])
            result = make_result(
                status="ok" if report["ok"] else "error", action="status", summary=summary,
                details={**report, "sdk_root": str(sdk_root), "utils_dir": str(utils_dir), "command": cmd,
                         "prep_mode": prep_mode, "wait_sec": int(wait_sec), "burn_commands": burn_display},
                context=context,
                next_actions=(
                    ["前置齐全，直接执行 flash 开始烧录（需 USB 升级工具已连接、目标板已进入编程模式）"]
                    + (["app.bin 落后于 sdk.elf，flash 会退回完整 download.bat 重新生成镜像；建议先跑 c1-aw313 build"] if report["app_bin_stale"] else [])
                ) if report["ok"] else ["补齐 missing 中的项后重跑 status；若缺的是 sdk.elf / download.bat，先跑 c1-aw313 build（增量）或 rebuild（全量）"],
                error={"code": "prerequisites_missing", "message": summary} if not report["ok"] else None,
            )
        else:
            result = make_result(
                status="ok", action="plan", summary="已生成烧录命令（未执行）",
                details={"command": cmd, "cwd": str(post_build), "env_path_prefix": str(utils_dir), "timeout_sec": int(timeout_sec), "isd_command": report["isd_command"], "missing": report["missing"],
                         "prep_mode": prep_mode, "wait_sec": int(wait_sec), "burn_commands": burn_display},
                context=context,
                next_actions=["确认 USB 升级工具已连接且目标板进入编程模式，再去掉 --dry-run 执行 flash"],
            )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"])
            if result["status"] == "error":
                sys.exit(1)
        return

    if not report["ok"]:
        result = make_result(
            status="error", action="flash", summary="缺少烧录前置文件: " + ", ".join(report["missing"]),
            details=report, context=context,
            error={"code": "prerequisites_missing", "message": "请先执行 c1-aw313 build，或检查 post_build 目录"},
        )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"], file=sys.stderr)
        sys.exit(1)

    if last_build.get("status") and last_build["status"] != "ok":
        result = make_result(
            status="error", action="flash", summary="最近一次构建未成功，拒绝烧录",
            details={"last_build_status": last_build["status"]}, context=context,
            error={"code": "build_not_clean", "message": "请先重新执行 c1-aw313 build"},
        )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"], file=sys.stderr)
        sys.exit(1)

    operation_mode = int(local_config.get("operation_mode", 2) or 2)
    if operation_mode == 3 and not args.force:
        result = make_result(
            status="needs_confirm", action="flash", summary="烧录需要确认后执行",
            details={"command": cmd, "cwd": str(post_build), "operation_mode": operation_mode, "isd_command": report["isd_command"]},
            context=context,
            error={"code": "confirmation_required", "message": "operation_mode=3 时烧录必须人工确认"},
            next_actions=["追加 --force，或把 operation_mode 调为 1/2"],
        )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"])
        return

    log_dir = Path(str(log_dir_str))
    if not log_dir.is_absolute():
        log_dir = workspace / log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"isd-flash-{time.strftime('%Y%m%d-%H%M%S')}.log"

    before = {name: (post_build / name).stat().st_mtime if (post_build / name).is_file() else 0 for name in OUTPUT_FILES}
    started_flash_ts = time.time()
    try:
        if reuse_image:
            chunks: list[str] = []
            returncode = 0
            for line in burn_selected:
                proc = subprocess.run(
                    ["cmd.exe", "/d", "/c", line], cwd=str(post_build), env=env,
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=int(timeout_sec), **hidden_subprocess_kwargs(),
                )
                chunks.append(f"> {line}\n{(proc.stdout or '')}{(proc.stderr or '')}".rstrip())
                returncode = proc.returncode
                if returncode != 0:
                    break
            combined = mask_key_names("\n".join(chunks))
        else:
            # 完整模式也要把 -wait 换成 wait_sec：不动 SDK 文件，写同目录临时副本执行后删除
            bat_path, is_temp = prepare_download_bat(post_build, int(wait_sec))
            run_cmd = ["cmd.exe", "/d", "/c", f"{bat_path.name} {elf_name}"]
            try:
                proc = subprocess.run(
                    run_cmd, cwd=str(post_build), env=env,
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=int(timeout_sec), **hidden_subprocess_kwargs(),
                )
            finally:
                if is_temp:
                    bat_path.unlink(missing_ok=True)
            combined = mask_key_names((proc.stdout or "") + "\n" + (proc.stderr or ""))
            returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        result = make_result(
            status="error", action="flash", summary=f"烧录超时（{timeout_sec}s）",
            details={"isd_command": report["isd_command"]}, context=context,
            error={"code": "timeout", "message": f"isd_download.exe -wait {wait_sec} 在等目标板；检查 USB 升级工具连接与编程模式"},
            next_actions=["检查目标板是否进入编程模式，或增大 --timeout", "只想快速失败可把 --wait 调小"],
        )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"], file=sys.stderr)
        sys.exit(1)
    except OSError as exc:
        result = make_result(
            status="error", action="flash", summary=str(exc), context=context,
            error={"code": "exec_error", "message": str(exc)},
        )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"], file=sys.stderr)
        sys.exit(1)

    log_file.write_text(combined, encoding="utf-8", errors="replace")
    after = {name: (post_build / name).stat().st_mtime if (post_build / name).is_file() else 0 for name in OUTPUT_FILES}
    refreshed = [name for name in OUTPUT_FILES if after[name] > before[name] + 0.5]
    primary_refreshed = PRIMARY_OUTPUT in refreshed
    errors_in_log = [line.strip()[:200] for line in combined.splitlines() if re.search(r"(?i)\b(error|failed|fail|not found|timeout)\b", line)][:10]
    # burn_only 且固件已存在时只跑 isd_download：此时判据退化为 jl_isd.fw 刷新
    offline = detect_device_offline(combined)
    success = flash_succeeded(returncode, offline, primary_refreshed, reuse_image, refreshed)

    if not success:
        if offline:
            # 设备离线：工具只打了包就退出，板子里还是旧固件。结论直接给全，杜绝二次解读
            message = (
                f"没有写入板子：{int(wait_sec)} 秒内没找到处于编程模式的目标板（isd_download 报 Device offline）"
                + ("，本次只重新打包了 jl_isd.fw" if "jl_isd.fw" in refreshed else "")
            )
            result = make_result(
                status="error", action="flash", summary=message,
                details={"post_build_dir": str(post_build), "log_file": str(log_file), "returncode": returncode,
                         "refreshed": refreshed, "log_errors": errors_in_log, "isd_command": report["isd_command"],
                         "prep_mode": prep_mode, "wait_sec": int(wait_sec), "device_offline": True,
                         "flashed": False},
                context=context,
                error={"code": "device_offline", "message": "未检测到处于编程模式的目标板；固件已打包，但未写入设备"},
                next_actions=[
                    "确认 USB 升级工具（烧录器）已连接电脑且驱动正常",
                    "让目标板进入编程模式（按板子规定的方式重新上电 / 按住复位或按键再上电）",
                    "就绪后直接重跑 flash，无需重新编译",
                ],
            )
            result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
            if args.as_json:
                output_json(result)
            else:
                print(result["summary"], file=sys.stderr)
            sys.exit(1)

        message = (
            f"download.bat 返回 {returncode}，但 {PRIMARY_OUTPUT} 未刷新"
            if returncode == 0 else f"download.bat 返回 {returncode}: {errors_in_log[0] if errors_in_log else '请查看日志'}"
        )
        result = make_result(
            status="error", action="flash", summary=message[:300],
            details={"post_build_dir": str(post_build), "log_file": str(log_file), "returncode": returncode, "refreshed": refreshed, "log_errors": errors_in_log, "isd_command": report["isd_command"], "prep_mode": prep_mode, "wait_sec": int(wait_sec)},
            context=context,
            error={"code": "flash_failed" if returncode != 0 else "no_artifact_update", "message": message[:500]},
            next_actions=["确认 USB 升级工具已连接、目标板进入编程模式后重试"],
        )
        result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"], file=sys.stderr)
        sys.exit(1)

    output_info = {name: file_info(post_build / name) for name in refreshed if (post_build / name).is_file()}
    save_project_config(str(workspace), {
        "project": relative_to_workspace(sdk_root, workspace),
        "post_build_dir": relative_to_workspace(post_build, workspace),
        "elf_name": str(elf_name),
        "log_dir": relative_to_workspace(log_dir, workspace),
    })
    state_info = update_state_entry("last_flash", {
        "backend": "c2-jieli-isd",
        "status": "ok",
        "post_build_dir": str(post_build),
        "elf_file": str(post_build / f"{elf_name}.elf"),
        "outputs": {name: info["path"] for name, info in output_info.items()},
        "returncode": returncode,
        "verified_by": f"{PRIMARY_OUTPUT} mtime 刷新",
    }, str(workspace))

    risk = "物理写入结果无法在仓库内验证，请人工确认目标板行为" if operation_mode != 1 else ""
    result = make_result(
        status="ok", action="flash",
        summary=f"烧录流程完成，{PRIMARY_OUTPUT} 已刷新，共 {len(refreshed)} 个产物更新",
        details={"post_build_dir": str(post_build), "command": cmd, "log_file": str(log_file), "returncode": returncode, "refreshed": refreshed, "isd_command": report["isd_command"], "risk_summary": risk, "log_errors": errors_in_log, "prep_mode": prep_mode, "wait_sec": int(wait_sec), "device_offline": False, "flashed": True},
        artifacts={name: info["path"] for name, info in output_info.items()},
        metrics={"refreshed_files": len(refreshed), "elapsed_flash_sec": round(time.time() - started_flash_ts, 2)},
        state=state_info,
        context=context,
        next_actions=[risk] if risk else None,
    )
    result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
    if args.as_json:
        output_json(result)
    else:
        print(result["summary"])


if __name__ == "__main__":
    main()
