"""AW313 构建产物校验、日志解析与体积分析（L1 + L2）。"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from aw313_runtime import hidden_subprocess_kwargs, now_iso, tool_env

# make 链接阶段实际产出的文件（跳过 post-build 时仍会生成）。
CORE_ARTIFACTS = ("sdk.elf", "app.ld", "download.bat")
# 只有 ELF 需要校验「本次是否刷新」；app.ld / download.bat 由 pre_build 每次重写。
FRESH_REQUIRED = ("sdk.elf",)
# download.bat / isd_download.exe 才会生成的烧录产物，归属 c2-jieli-isd，不参与 c1 通过判定。
POST_BUILD_ARTIFACTS = ("app.bin", "sdk.bin", "sdk.lst", "data.bin", "lowpower_overlay.bin", "update_overlay.bin", "jl_isd.fw", "update.ufw")
EXTRA_ARTIFACTS = ("app.map", "sdk.elf.objs.txt", "isd_config.ini") + POST_BUILD_ARTIFACTS
FLASH_SECTIONS = (".app_code", ".data", ".lowpower_overlay", ".update_overlay")
# 杰理 SDK 的 RAM 段名不只有 .bss/.data，还包含协议栈/堆专用段；口径在结果中一并回显。
RAM_SECTIONS = (".bss", ".data", ".nk_bss", ".heap_buf", ".nv_ram_malloc", ".hwi.keep_ram", ".update_bss_overlay", ".stack", ".heap")

ERROR_PATTERN = re.compile(r"(?im)^\s*(?:.*?:)?\s*(?:fatal\s+)?error\s*:\s*(.+)$")
WARNING_PATTERN = re.compile(r"(?im)^\s*(?:.*?:)?\s*warning\s*:\s*(.+)$")
# 只认以点号开头的段名，跳过 objdump 输出里的无名段（其 name 列为空，会被误当成 size 列）。
SECTION_PATTERN = re.compile(r"^\s*\d+\s+(\.[A-Za-z0-9_.\-]+)\s+([0-9a-fA-F]{6,16})\s", re.MULTILINE)

# download.bat 里「只生成镜像、不接触硬件」的命令前缀；烧录相关命令一律不在这里执行。
PACKAGE_PREFIXES = ("%objdump%", "%objcopy%", "copy /b")
# 固件打包段：isd_download 打包出 jl_isd.fw，ufw_maker 转成 update.ufw。
FIRMWARE_PREFIXES = ("isd_download.exe", "ufw_maker.exe", "copy jl_isd", "del jl_isd")
# 密钥文件名属厂商私有信息：回显与日志一律用占位符，真实值只用于执行。
KEY_PATTERN = re.compile(r"-key\s+([^\s]+\.key)", re.IGNORECASE)
KEY_PLACEHOLDER = "<key文件名>"


def mask_key_names(text: str) -> str:
    return KEY_PATTERN.sub(f"-key {KEY_PLACEHOLDER}.key", text)
BAT_ENCODINGS = ("utf-8", "gbk", "latin-1")


def read_bat_text(path: Path) -> str:
    """download.bat 由 fixbat.exe 转成 GBK，按常见编码依次尝试。"""
    data = path.read_bytes()
    for encoding in BAT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def package_commands(post_build: Path, elf_name: str = "sdk") -> list[str]:
    """从 download.bat 中挑出镜像生成命令（objdump / objcopy / copy /b）。

    杰理模板把「objcopy 拼 app.bin」和「isd_download 烧录」写在同一个脚本里：
    前者只读 sdk.elf、不需要硬件，后者必须有目标板。这里只回放前者，
    让编译阶段就能产出完整镜像，烧录阶段只需执行烧录那几行。
    """
    bat = post_build / "download.bat"
    if not bat.is_file():
        return []
    variables: dict[str, str] = {}
    commands: list[str] = []
    for raw in read_bat_text(bat).splitlines():
        line = raw.strip()
        if not line:
            continue
        lowered = line.lower()
        if lowered.startswith("set ") and "=" in line:
            key, _, value = line[4:].partition("=")
            variables[key.strip().lower()] = value.strip()
            continue
        if not lowered.startswith(PACKAGE_PREFIXES):
            continue
        expanded = line
        for name, value in variables.items():
            expanded = re.sub(rf"%{re.escape(name)}%", lambda _m, v=value: v, expanded, flags=re.IGNORECASE)
        expanded = re.sub(r"%ELF_NAME%", elf_name, expanded, flags=re.IGNORECASE)
        expanded = expanded.replace("%1%", elf_name)
        if "%" in expanded:
            # 仍有未展开的变量：宁可跳过，也不执行一条可能写错文件的命令
            continue
        commands.append(expanded)
    return commands


def _run_cmd(command: str, cwd: Path, timeout_sec: int):
    """在指定目录执行一条 cmd 命令。

    统一走 tool_env()：download.bat 里的 isd_download.exe / ufw_maker.exe 是裸文件名，
    依赖「先搜当前目录」的 Windows 默认语义；Git Bash 注入 NoDefaultCurrentDirectoryInExePath
    后这条规则失效，会误报「不是内部或外部命令」。
    """
    return subprocess.run(
        ["cmd.exe", "/d", "/c", command], cwd=str(cwd), env=tool_env(),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout_sec, **hidden_subprocess_kwargs(),
    )


def run_packaging(post_build: Path, elf_name: str = "sdk", timeout_sec: int = 600) -> dict:
    """回放 download.bat 的镜像生成段（不执行 isd_download / ufw_maker）。"""
    commands = package_commands(post_build, elf_name)
    if not commands:
        return {
            "ok": False, "commands": [], "returncode": -1,
            "output": "未在 download.bat 中解析到镜像生成命令（objdump / objcopy / copy）",
        }
    return _run_commands(post_build, commands, timeout_sec)


def firmware_commands(post_build: Path) -> list[str]:
    """从 download.bat 中取出固件打包命令。

    杰理没有「只打包」开关，但 `isd_download.exe ... -wait 0` 在设备离线时会自己走
    「Device offline, only package the file.」并写出 jl_isd.fw（已实测）。因此把
    模板里的等待时长改成 0，就能在编译阶段产出 jl_isd.fw / update.ufw 而不阻塞。
    """
    bat = post_build / "download.bat"
    if not bat.is_file():
        return []
    commands: list[str] = []
    for raw in read_bat_text(bat).splitlines():
        line = raw.strip()
        lowered = line.lower()
        if not line or lowered.startswith(("//", "::", "@", "set ", "cd ", "if ", "ping")):
            continue
        if not lowered.startswith(FIRMWARE_PREFIXES):
            continue
        if lowered.startswith("isd_download.exe"):
            line = re.sub(r"-wait\s+\d+", "-wait 0", line, flags=re.IGNORECASE)
        commands.append(line)
    return commands


def run_firmware(post_build: Path, timeout_sec: int = 300) -> dict:
    """生成 jl_isd.fw 与 update.ufw（离线打包，`-wait 0` 不阻塞）。

    实测行为：`-wait 0` 时 isd_download 会先写出 jl_isd.fw，随后在「设备离线」路径上
    以非零码退出（-11）。因此这一步的判据是 **jl_isd.fw 是否刷新**，而不是返回码；
    只要 fw 生成了就继续跑 ufw_maker。

    注意：`-wait 0` 表示不等待设备。若此刻目标板已连好并处于编程模式，
    isd_download 会直接写入同一份镜像——需要严格「只打包」时请断开烧录器。
    """
    commands = firmware_commands(post_build)
    if not commands:
        return {"ok": False, "commands": [], "returncode": -1, "output": "未在 download.bat 中解析到固件打包命令"}
    fw_path = post_build / "jl_isd.fw"
    chunks: list[str] = []
    returncode = 0
    for command in commands:
        lowered = command.lower()
        before = fw_path.stat().st_mtime if fw_path.is_file() else 0.0
        try:
            proc = _run_cmd(command, post_build, timeout_sec)
        except (OSError, subprocess.TimeoutExpired) as exc:
            chunks.append(f"> {command}\n{exc}")
            return {"ok": False, "commands": commands, "returncode": -2, "output": "\n".join(chunks)}
        refreshed = fw_path.is_file() and fw_path.stat().st_mtime > before
        chunks.append(mask_key_names(f"> {command}\n{(proc.stdout or '')}{(proc.stderr or '')}".rstrip()))
        if proc.returncode != 0:
            if lowered.startswith("isd_download.exe") and refreshed:
                chunks.append("说明：isd_download 在设备离线时以非零码退出，但 jl_isd.fw 已生成，继续打包")
            else:
                returncode = proc.returncode
                break
    result = {"ok": returncode == 0, "commands": commands, "returncode": returncode, "output": "\n".join(chunks)}
    if returncode == 0:
        missing = [name for name in ("jl_isd.fw", "update.ufw") if not (post_build / name).is_file()]
        if missing:
            result["ok"] = False
            result["output"] += f"\n固件未生成: {', '.join(missing)}"
    return result


def _run_commands(post_build: Path, commands: list[str], timeout_sec: int) -> dict:
    chunks: list[str] = []
    returncode = 0
    for command in commands:
        try:
            proc = _run_cmd(command, post_build, timeout_sec)
        except (OSError, subprocess.TimeoutExpired) as exc:
            chunks.append(f"> {command}\n{exc}")
            return {"ok": False, "commands": commands, "returncode": -2, "output": "\n".join(chunks)}
        chunks.append(f"> {command}\n{(proc.stdout or '')}{(proc.stderr or '')}".rstrip())
        if proc.returncode != 0:
            returncode = proc.returncode
            break
    return {"ok": returncode == 0, "commands": commands, "returncode": returncode, "output": "\n".join(chunks)}


def artifact_snapshot(post_build: Path, since_ts: float | None = None) -> dict:
    """列出 post_build 目录内已知产物；since_ts 用于判断本次构建是否真的刷新了产物。"""
    entries: dict[str, dict] = {}
    for name in CORE_ARTIFACTS + EXTRA_ARTIFACTS:
        path = post_build / name
        if not path.is_file():
            continue
        stat = path.stat()
        entries[name] = {
            "path": str(path),
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "fresh": (since_ts is None or stat.st_mtime >= since_ts - 1),
        }
    missing = [name for name in CORE_ARTIFACTS if name not in entries]
    stale = [name for name in FRESH_REQUIRED if name in entries and not entries[name]["fresh"]]
    return {
        "ok": not missing and not stale,
        "entries": entries,
        "missing": missing,
        "stale": stale,
        "post_build_artifacts": [name for name in POST_BUILD_ARTIFACTS if name in entries],
        "checked_at": now_iso(),
    }


def parse_build_log(text: str) -> dict:
    errors = [match.strip()[:300] for match in ERROR_PATTERN.findall(text)]
    warnings = [match.strip()[:300] for match in WARNING_PATTERN.findall(text)]
    lines = text.splitlines()
    stages = [line.strip()[:160] for line in lines if any(k in line for k in ("+PRE-BUILD", "+LINK", "+POST-BUILD"))]
    # 判断是否真的编译/链接过。增量构建时 pre_build/.PHONY 仍会执行，日志只有
    # +PRE-BUILD / +POST-BUILD，此时 sdk.elf 不刷新是正常的，不应判定为产物过期。
    compiled = sum(1 for line in lines if any(k in line for k in ("+CC ", "+AS ", "+CXX ", "+LINK")))
    return {
        "errors": len(errors),
        "warnings": len(warnings),
        "first_error": errors[0] if errors else "",
        "first_warning": warnings[0] if warnings else "",
        "stages": stages[:20],
        "lines": len(lines),
        "compiled": compiled,
        "no_work": any("Nothing to be done" in line for line in lines) or compiled == 0,
        "tail": [line[:200] for line in lines[-25:]],
    }


def section_sizes(elf: Path, objdump_exe: str = "") -> dict:
    """用 llvm-objdump -section-headers 汇总 text/data/bss 尺寸；工具不可用时降级。"""
    result: dict = {"tool": objdump_exe or "", "sections": {}, "flash_bytes": 0, "ram_bytes": 0}
    if not elf.is_file():
        result["error"] = "elf_not_found"
        return result
    if not objdump_exe or not Path(objdump_exe).is_file():
        result["error"] = "objdump_not_found"
        return result
    try:
        proc = subprocess.run(
            [objdump_exe, "-section-headers", str(elf)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **hidden_subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["error"] = f"objdump_failed: {exc}"
        return result
    if proc.returncode != 0:
        result["error"] = (proc.stderr or "objdump 返回非零").strip()[:300]
        return result
    sizes: dict[str, int] = {}
    for name, raw_size in SECTION_PATTERN.findall(proc.stdout or ""):
        sizes[name] = max(sizes.get(name, 0), int(raw_size, 16))
    result["sections"] = sizes
    result["flash_sections"] = {name: sizes.get(name, 0) for name in FLASH_SECTIONS}
    result["ram_sections"] = {name: sizes.get(name, 0) for name in RAM_SECTIONS if name in sizes}
    result["flash_bytes"] = sum(result["flash_sections"].values())
    result["ram_bytes"] = sum(result["ram_sections"].values())
    return result


def size_report(post_build: Path, objdump_exe: str = "") -> dict:
    """L2：产物体积 + ELF section 汇总。LTO 编译下 app.map 的 .o 统计不可靠，不做逐模块拆解。"""
    snapshot = artifact_snapshot(post_build)
    elf_mtime = snapshot["entries"].get("sdk.elf", {}).get("mtime", 0)
    app_mtime = snapshot["entries"].get("app.bin", {}).get("mtime", 0)
    # app.bin 等镜像由 download.bat 生成；只编译时它们会滞后于本次 sdk.elf。
    stale = bool(app_mtime and elf_mtime and app_mtime < elf_mtime)
    report = {
        "post_build": str(post_build),
        "files": {name: info["size"] for name, info in snapshot["entries"].items()},
        "app_bin_bytes": snapshot["entries"].get("app.bin", {}).get("size", 0),
        "app_bin_stale": stale,
        "app_bin_note": "app.bin 落后于本次 sdk.elf，需执行 c2-jieli-isd flash 重新生成镜像" if stale else "",
        "sections": section_sizes(post_build / "sdk.elf", objdump_exe),
    }
    return report
