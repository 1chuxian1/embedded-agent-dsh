"""c1-aw313 主入口：编译（默认跳过烧录）、清理、产物校验与体积分析。"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from aw313_artifacts import (
    artifact_snapshot,
    firmware_commands,
    mask_key_names,
    package_commands,
    parse_build_log,
    run_firmware,
    run_packaging,
    size_report,
)
from aw313_project import looks_like_sdk, scan_sdk_roots
from aw313_runtime import (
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

DEFAULT_TARGET = "aw31n_transfer"
# 杰理工具链默认安装位置：skill/config.json 未写 toolchain_dir 时用它找 llvm-objdump.exe
DEFAULT_TOOLCHAIN_DIR = "C:/JL/pi32/bin"
DEFAULT_JOBS = 8
DEFAULT_TIMEOUT = 900


def relative_to_workspace(path: Path, workspace: Path) -> str:
    try:
        return Path(os.path.relpath(path, workspace)).as_posix()
    except ValueError:
        return path.as_posix()


def resolve_sdk_root(cli_value, project_config: dict, state: dict, workspace: Path) -> tuple[str, str]:
    value, source = resolve_param(
        "project",
        cli_value,
        project_config=project_config,
        project_keys=["project", "sdk_root"],
        state_record=get_state_entry(state, "last_build"),
        state_keys=["project", "sdk_root"],
        normalize_as_path=True,
        workspace=str(workspace),
    )
    if not is_missing(value):
        return value, source
    if looks_like_sdk(workspace):
        return str(workspace), "auto:cwd"
    candidates = scan_sdk_roots(workspace)
    if len(candidates) == 1:
        return candidates[0], "auto:scan"
    if len(candidates) > 1:
        raise ValueError("发现多个 AW31N SDK 工程，请用 --project 显式指定: " + ", ".join(candidates))
    raise ValueError("未发现 AW31N Makefile SDK 工程，请用 --project 指定 SDK 根目录")


def build_env(project: Path) -> tuple[dict, str]:
    utils_dir = project / "tools" / "utils"
    # tool_env 剔除 NoDefaultCurrentDirectoryInExePath：make 递归调用的 fixbat.exe /
    # mkdir_win.exe 等工具依赖「先搜当前目录」的默认语义。
    env = tool_env()
    env["PATH"] = str(utils_dir) + os.pathsep + env.get("PATH", "")
    env.setdefault("OS", "Windows_NT" if os.name == "nt" else env.get("OS", ""))
    return env, str(utils_dir)


def resolve_make_exe(cli_value, local_config: dict, project: Path) -> tuple[str, str]:
    value, source = resolve_param(
        "make",
        cli_value,
        local_config=local_config,
        local_keys=["make_exe"],
    )
    if not is_missing(value) and Path(str(value)).is_file():
        return str(Path(str(value)).resolve()), source
    bundled = project / "tools" / "utils" / "make.exe"
    if bundled.is_file():
        return str(bundled), "auto:sdk"
    from shutil import which

    found = which("make") or which("make.exe") or ""
    if found:
        return found, "path:make"
    raise ValueError("未找到 make.exe，请用 --make 指定 tools/utils/make.exe")


def make_command(action: str, make_exe: str, target: str, jobs: int) -> list[str]:
    if action == "clean":
        return [make_exe, f"clean_{target}"]
    # 关键：覆盖 RUN_POST_SCRIPT，跳过 download.bat / isd_download.exe，做到「只编译」。
    # GNU make 会把命令行变量经 MAKEFLAGS 传给递归的子 make。
    return [make_exe, f"-j{jobs}", "RUN_POST_SCRIPT=true.exe", target]


def build_commands(action: str, make_exe: str, target: str, jobs: int) -> list[list[str]]:
    """返回按顺序执行的 make 命令序列。

    rebuild = 全量重编：先 `clean_<target>` 再 build，避免只做增量链接。
    """
    if action == "rebuild":
        return [
            make_command("clean", make_exe, target, jobs),
            make_command("build", make_exe, target, jobs),
        ]
    return [make_command(action, make_exe, target, jobs)]


def main() -> None:
    parser = argparse.ArgumentParser(description="AW313 构建（默认只编译，不烧录）")
    parser.add_argument("action", choices=["build", "rebuild", "clean", "size", "verify"], nargs="?", default="build",
                        help="build=增量编译，rebuild=全量重编（先 clean 再 build）")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--project", default=None, help="SDK 根目录（含根 Makefile 与 tools/utils）")
    parser.add_argument("--target", default=None, help=f"根 Makefile 目标，默认 {DEFAULT_TARGET}")
    parser.add_argument("--jobs", type=int, default=None)
    parser.add_argument("--make", default=None, dest="make_exe")
    parser.add_argument("--objdump", default=None, help="llvm-objdump.exe 路径（size 子命令）")
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true", help="只输出命令，不执行")
    parser.add_argument("--no-package", action="store_true", help="构建后不生成镜像（app.bin 等）")
    parser.add_argument("--no-pack-firmware", action="store_true", help="不生成 jl_isd.fw / update.ufw")
    parser.add_argument("--force", action="store_true", help="operation_mode=3 时确认执行")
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

    try:
        project_str, sources["project"] = resolve_sdk_root(args.project, project_config, state, workspace)
        project = Path(project_str)
        if not looks_like_sdk(project):
            raise ValueError(f"不符合 AW31N SDK 工程结构: {project}")

        target, sources["target"] = resolve_param(
            "target", args.target,
            project_config=project_config, project_keys=["target"],
            state_record=get_state_entry(state, "last_build"), state_keys=["target"],
            default=DEFAULT_TARGET,
        )
        jobs, sources["jobs"] = resolve_param(
            "jobs", args.jobs,
            project_config=project_config, project_keys=["jobs"],
            local_config=local_config, local_keys=["jobs"],
            default=DEFAULT_JOBS,
        )
        timeout_sec, sources["timeout"] = resolve_param(
            "timeout", args.timeout,
            local_config=local_config, local_keys=["timeout_sec"],
            default=DEFAULT_TIMEOUT,
        )
        log_dir_str, sources["log_dir"] = resolve_param(
            "log_dir", args.log_dir,
            project_config=project_config, project_keys=["log_dir"],
            default=".embedded-agent/build",
        )
        post_build = project / "apps" / "app" / "post_build" / "bd47"
        log_dir = Path(str(log_dir_str))
        if not log_dir.is_absolute():
            log_dir = workspace / log_dir

        if args.action in ("size", "verify"):
            if args.action == "size":
                objdump, sources["objdump"] = resolve_param(
                    "objdump", args.objdump,
                    local_config=local_config, local_keys=["objdump_exe"],
                    default=str(Path(local_config.get("toolchain_dir") or DEFAULT_TOOLCHAIN_DIR) / "llvm-objdump.exe"),
                )
                report = size_report(post_build, str(objdump))
                section_error = report["sections"].get("error")
                section_summary = (
                    f"体积分析完成，flash≈{report['sections'].get('flash_bytes', 0)} B，ram≈{report['sections'].get('ram_bytes', 0)} B"
                    if not section_error else
                    f"体积分析部分完成（app.bin={report['app_bin_bytes']} B），section 未能解析: {section_error}（用 --objdump 指定 llvm-objdump.exe）"
                )
                result = make_result(
                    status="ok", action="size",
                    summary=section_summary + ("（app.bin 为旧镜像）" if report["app_bin_stale"] else ""),
                    details={"project": str(project), "post_build": str(post_build), "files": report["files"], "sections": report["sections"], "app_bin_stale": report["app_bin_stale"], "app_bin_note": report["app_bin_note"]},
                    metrics={"app_bin_bytes": report["app_bin_bytes"], "flash_bytes": report["sections"].get("flash_bytes", 0), "ram_bytes": report["sections"].get("ram_bytes", 0)},
                    context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                    next_actions=["用 --objdump 指向 C:/JL/pi32/bin/llvm-objdump.exe，或在 c1-aw313/config.json 写 objdump_exe"] if section_error else None,
                )
            else:
                snapshot = artifact_snapshot(post_build)
                result = make_result(
                    status="ok" if snapshot["ok"] else "error", action="verify",
                    summary="产物校验通过" if snapshot["ok"] else "产物校验失败",
                    details={"project": str(project), "post_build": str(post_build), "entries": snapshot["entries"], "missing": snapshot["missing"], "stale": snapshot["stale"]},
                    context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                    error={"code": "artifact_check_failed", "message": "缺少或过期的产物: " + ", ".join(snapshot["missing"] + snapshot["stale"])} if not snapshot["ok"] else None,
                )
            result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
            if args.as_json:
                output_json(result)
            else:
                print(result["summary"])
                if result["status"] == "error":
                    sys.exit(1)
            return

        make_exe, sources["make"] = resolve_make_exe(args.make_exe, local_config, project)
        env, utils_dir = build_env(project)
        # rebuild = 全量重编：先 clean_<target> 再 build。用户说「全量编译 / 重新编译」时走这条，
        # 否则只跑增量 make 会漏编（源码没变的对象不重编，只重链接）。
        command_sequence = build_commands(args.action, make_exe, str(target), int(jobs))
        cmd = command_sequence[-1]
        clean_cmd = command_sequence[0] if len(command_sequence) > 1 else []
        operation_mode = int(local_config.get("operation_mode", 1) or 1)
        # 编译完成后是否回放 download.bat 的镜像生成段（objcopy 拼 app.bin）。
        package_enabled = bool(local_config.get("package_images", project_config.get("package_images", True))) and not args.no_package
        # 是否在编译阶段把 jl_isd.fw / update.ufw 也打包出来（isd_download -wait 0 离线打包）
        firmware_enabled = bool(local_config.get("pack_firmware", project_config.get("pack_firmware", True))) and not args.no_pack_firmware

        if args.dry_run or operation_mode == 3 and not args.force:
            needs_confirm = not args.dry_run
            result = make_result(
                status="needs_confirm" if needs_confirm else "ok", action=args.action,
                summary="已生成构建命令（未执行）" if args.dry_run else "需要确认后才能执行",
                error={"code": "confirmation_required", "message": "operation_mode=3 时写操作必须人工确认"} if needs_confirm else None,
                details={"command": cmd, "clean_command": clean_cmd, "cwd": str(project), "utils_dir": utils_dir, "operation_mode": operation_mode,
                         "package_images": package_enabled,
                         "package_commands": package_commands(post_build, "sdk") if package_enabled else [],
                         "pack_firmware": firmware_enabled,
                         "firmware_commands": [mask_key_names(line) for line in firmware_commands(post_build)] if firmware_enabled else []},
                context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                next_actions=["去掉 --dry-run 执行" if args.dry_run else "追加 --force 或把 operation_mode 调为 1/2"],
            )
            result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
            if args.as_json:
                output_json(result)
            else:
                print(result["summary"])
                for command in command_sequence:
                    print(" ".join(command))
            return

        started_build_ts = time.time()
        try:
            segments: list[str] = []
            returncode = 0
            for command in command_sequence:
                proc = subprocess.run(
                    command, cwd=str(project), env=env,
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=int(timeout_sec), **hidden_subprocess_kwargs(),
                )
                segments.append((proc.stdout or "") + "\n" + (proc.stderr or ""))
                returncode = proc.returncode
                if returncode != 0:
                    # clean 失败就没必要继续 build；无论是哪一步，都按 build_failed 报
                    break
            combined = "\n".join(segments)
        except subprocess.TimeoutExpired as exc:
            result = make_result(
                status="error", action=args.action, summary=f"构建超时（{timeout_sec}s）",
                context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                error={"code": "timeout", "message": str(exc)},
            )
            result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
            if args.as_json:
                output_json(result)
            else:
                print(result["summary"], file=sys.stderr)
            sys.exit(1)
        except OSError as exc:
            result = make_result(
                status="error", action=args.action, summary=str(exc),
                context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                error={"code": "exec_error", "message": str(exc)},
            )
            result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
            if args.as_json:
                output_json(result)
            else:
                print(result["summary"], file=sys.stderr)
            sys.exit(1)

        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"aw313-{args.action}-{time.strftime('%Y%m%d-%H%M%S')}.log"
        parsed = parse_build_log(combined)
        failed = returncode != 0 or parsed["errors"] > 0

        # 编译通过后立刻回放 download.bat 的镜像生成段：objdump/objcopy/copy 只读 sdk.elf，
        # 不需要目标板。这样 build 结束时 app.bin 等镜像已齐全，烧录阶段只剩 isd_download。
        packaging = None
        firmware = None
        if args.action in ("build", "rebuild") and not failed and package_enabled:
            packaging = run_packaging(post_build, "sdk", int(timeout_sec))
            combined = combined + "\n\n===== package: 镜像生成（不接触硬件）=====\n" + packaging["output"]
        if args.action in ("build", "rebuild") and not failed and packaging and packaging["ok"] and firmware_enabled:
            # jl_isd.fw 只能由 isd_download 产出：用 -wait 0 让它走「设备离线，仅打包」分支
            firmware = run_firmware(post_build, int(timeout_sec))
            combined = combined + "\n\n===== firmware: jl_isd.fw / update.ufw（离线打包）=====\n" + firmware["output"]
        log_file.write_text(combined, encoding="utf-8", errors="replace")

        snapshot = artifact_snapshot(post_build, started_build_ts) if args.action in ("build", "rebuild") else None
        if snapshot and parsed["no_work"]:
            # 增量构建无事可做：sdk.elf 不刷新是正常的，只要文件存在即通过。
            snapshot["stale"] = []
            snapshot["ok"] = not snapshot["missing"]
        artifact_failed = bool(snapshot and not snapshot["ok"])
        package_failed = bool(packaging and not packaging["ok"])
        firmware_failed = bool(firmware and not firmware["ok"])

        if failed or artifact_failed or package_failed or firmware_failed:
            if failed:
                code = "build_failed"
            elif artifact_failed:
                code = "artifact_check_failed"
            elif package_failed:
                code = "package_failed"
            else:
                code = "firmware_failed"
            message = parsed["first_error"] or (parsed["tail"][-1] if parsed["tail"] else f"make 返回 {returncode}")
            if artifact_failed and not failed:
                message = "产物缺失或未刷新: " + ", ".join((snapshot or {}).get("missing", []) + (snapshot or {}).get("stale", []))
            if package_failed and not (failed or artifact_failed):
                message = "镜像生成失败（app.bin 未产出）: " + (packaging or {}).get("output", "")[-300:]
            if firmware_failed and not (failed or artifact_failed or package_failed):
                message = "固件打包失败（jl_isd.fw / update.ufw 未产出）: " + (firmware or {}).get("output", "")[-300:]
            result = make_result(
                status="error", action=args.action, summary=message[:300],
                details={"target": str(target), "project": str(project), "log_file": str(log_file), "returncode": returncode, "stages": parsed["stages"],
                         "artifacts": (snapshot or {}).get("entries", {}),
                         "packaging": {"ok": (packaging or {}).get("ok"), "returncode": (packaging or {}).get("returncode")} if packaging else None,
                         "firmware": {"ok": (firmware or {}).get("ok"), "returncode": (firmware or {}).get("returncode")} if firmware else None},
                metrics={"errors": parsed["errors"], "warnings": parsed["warnings"]},
                context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                error={"code": code, "message": message[:500]},
                next_actions=["查看日志文件中的首个 error，修正源码后重试"] if code == "build_failed" else ["检查 download.bat 中 objcopy 段与 C:/JL/pi32/bin 工具是否可用"],
            )
        else:
            elf_file = str(post_build / "sdk.elf")
            if args.action == "clean":
                result = make_result(
                    status="ok", action="clean", summary="清理完成",
                    details={"target": str(target), "project": str(project), "log_file": str(log_file)},
                    context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                )
            else:
                save_project_config(str(workspace), {
                    "project": relative_to_workspace(project, workspace),
                    "target": str(target),
                    "post_build_dir": relative_to_workspace(post_build, workspace),
                    "log_dir": relative_to_workspace(log_dir, workspace),
                })
                state_info = update_state_entry("last_build", {
                    "backend": "c1-aw313",
                    "status": "ok",
                    "project": str(project),
                    "target": str(target),
                    "elf_file": elf_file,
                    "flash_file": elf_file,
                    "debug_file": elf_file,
                    "artifacts": {
                        "elf_file": elf_file,
                        "flash_file": elf_file,
                        "debug_file": elf_file,
                        "app_ld": str(post_build / "app.ld"),
                        "download_bat": str(post_build / "download.bat"),
                        "post_build_dir": str(post_build),
                    },
                    "errors": parsed["errors"],
                    "warnings": parsed["warnings"],
                }, str(workspace))
                result = make_result(
                    status="ok", action=args.action,
                    summary=("全量重编（clean + build）成功，" if args.action == "rebuild" else "build 成功，")
                            + f"errors={parsed['errors']} warnings={parsed['warnings']}"
                            + ("（无变更）" if parsed["no_work"] else "")
                            + ("，镜像已生成" if packaging and packaging["ok"] else "")
                            + ("，固件已打包" if firmware and firmware["ok"] else ""),
                    details={"project": str(project), "target": str(target), "log_file": str(log_file), "post_build": str(post_build), "command": cmd, "clean_command": clean_cmd, "stages": parsed["stages"],
                             "packaging": {"ok": (packaging or {}).get("ok"), "returncode": (packaging or {}).get("returncode"), "commands": (packaging or {}).get("commands", [])} if packaging else None,
                             "firmware": {"ok": (firmware or {}).get("ok"), "returncode": (firmware or {}).get("returncode"), "commands": [mask_key_names(line) for line in (firmware or {}).get("commands", [])]} if firmware else None},
                    artifacts={name: info["path"] for name, info in (snapshot or {}).get("entries", {}).items()},
                    metrics={"errors": parsed["errors"], "warnings": parsed["warnings"], "elf_bytes": (snapshot or {}).get("entries", {}).get("sdk.elf", {}).get("size", 0),
                             "app_bin_bytes": (snapshot or {}).get("entries", {}).get("app.bin", {}).get("size", 0),
                             "firmware_bytes": (snapshot or {}).get("entries", {}).get("update.ufw", {}).get("size", 0)},
                    state=state_info,
                    context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
                    next_actions=["镜像已就绪，烧录直接调用 c2-jieli-isd 的 flash（只执行烧录，不再重新编译）"],
                )
    except (ValueError, OSError) as exc:
        result = make_result(
            status="error", action=args.action, summary=str(exc),
            context=parameter_context(provider="c1-aw313", workspace=str(workspace), parameter_sources=sources, config_path=str(config_path)),
            error={"code": "invalid_param", "message": str(exc)},
        )
        if args.as_json:
            output_json(result)
        else:
            print(result["summary"], file=sys.stderr)
        sys.exit(1)

    result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
    if args.as_json:
        output_json(result)
    else:
        print(result["summary"])
        if result["status"] == "error":
            sys.exit(1)


if __name__ == "__main__":
    main()
