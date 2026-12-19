"""workflow 薄编排执行层。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from workflow_preflight import PREFLIGHT_ACTIONS, check as preflight_check  # noqa: E402
from workflow_runtime import (  # noqa: E402
    check_artifact_fresh,
    discover_aw313_projects,
    get_state_entry,
    hidden_subprocess_kwargs,
    load_effective_project_config,
    load_workspace_state,
    make_result,
    make_timing,
    now_iso,
    output_json,
    parameter_context,
    save_project_config,
    update_state_entry,
    workspace_root,
)


PYTHON_EXE = sys.executable

# 目录名即技能标识：带阶段前缀（c 构建烧录 / d 调试与观测 / w 编排），
# 与 .embedded-agent/config.json 的配置段名、CLI 取值完全一致，只有一套名字。
BUILD_SKILLS = ("c1-keil", "c1-gcc", "c1-eide", "c1-aw313")
PROBE_SKILLS = ("c2-jlink", "c2-openocd", "c2-probe-rs")
FLASH_SKILLS = PROBE_SKILLS + ("c2-jieli-isd",)


def skill_script(skill: str, script: str) -> str:
    """返回某技能目录下脚本的绝对路径。"""
    return str(ROOT_DIR / skill / "scripts" / script)



def _with_backend(result: dict, backend: str) -> dict:
    details = dict(result.get("details") or {})
    details["backend"] = backend
    result["details"] = details
    return result


def _workflow_state_key(action: str) -> str:
    return f"last_workflow_{action.replace('-', '_')}"


def _workflow_state_details(action: str, result: dict) -> dict:
    details = result.get("details") or {}
    if action in ("build", "observe"):
        return {"backend": details.get("backend"), "summary": result.get("summary", "")}
    if action == "build-flash":
        build = details.get("build") or {}
        flash = details.get("flash") or {}
        return {
            "summary": result.get("summary", ""),
            "build_backend": (build.get("details") or {}).get("backend"),
            "flash_backend": (flash.get("details") or {}).get("backend"),
        }
    if action == "build-debug":
        build = details.get("build") or {}
        debug = details.get("debug") or {}
        return {
            "summary": result.get("summary", ""),
            "build_backend": (build.get("details") or {}).get("backend"),
            "debug_backend": (debug.get("details") or {}).get("backend"),
        }
    return {"summary": result.get("summary", "")}


def discover_projects(root: Path) -> dict:
    return {
        "c1-keil": sorted(str(path.resolve()) for path in root.rglob("*.uvprojx")),
        "c1-gcc": sorted(str(path.parent.resolve()) for path in root.rglob("CMakePresets.json")),
        "c1-eide": sorted(str(path.parents[1].resolve()) for path in root.rglob(".eide/eide.yml")),
        "c1-aw313": discover_aw313_projects(root),
    }


def _single_or_error(items: list[str], label: str) -> tuple[str | None, dict | None]:
    if len(items) == 1:
        return items[0], None
    if len(items) > 1:
        return None, {"code": "multiple_candidates", "message": f"发现多个{label}，请在配置或命令中显式指定", "candidates": items}
    return None, {"code": "not_found", "message": f"未发现可用的{label}", "candidates": []}


def _is_openocd_ready(full_config: dict) -> bool:
    openocd_cfg = full_config.get("c2-openocd", {})
    return bool(openocd_cfg.get("board") or (openocd_cfg.get("interface") and openocd_cfg.get("target")))


def _is_jlink_ready(full_config: dict) -> bool:
    return bool((full_config.get("c2-jlink") or {}).get("device"))


def _is_probe_rs_ready(full_config: dict) -> bool:
    return bool((full_config.get("c2-probe-rs") or {}).get("chip"))


def _is_jieli_isd_ready(full_config: dict, state: dict) -> bool:
    """显式配置过 post_build_dir，或最近一次构建来自 c1-aw313。"""
    if (full_config.get("c2-jieli-isd") or {}).get("post_build_dir"):
        return True
    return get_state_entry(state, "last_build").get("backend") == "c1-aw313"


def _select_backend(explicit: str | None, preferred: str | None, ready_backends: list[str], action: str) -> tuple[str | None, dict | None]:
    backend = explicit or preferred or "auto"
    if backend != "auto":
        return backend, None
    if len(ready_backends) == 1:
        return ready_backends[0], None
    if len(ready_backends) > 1:
        return None, {
            "code": "multiple_backend_candidates",
            "message": f"{action} 存在多个可用后端，请通过 CLI 或 workflow.preferred_* 显式指定",
            "candidates": ready_backends,
        }
    return None, {
        "code": "no_backend_available",
        "message": f"未找到可用的 {action} 后端，请补充 jlink/openocd/probe-rs 配置；AW313 工程请改用 c2-jieli-isd",
        "candidates": [],
    }


def run_json(cmd: list[str], workdir: Path) -> dict:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(workdir),
        encoding="utf-8",
        errors="replace",
        **hidden_subprocess_kwargs(),
    )
    payload = (proc.stdout or proc.stderr).strip()
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return {
            "status": "error",
            "action": "subprocess",
            "error": {"code": "invalid_json", "message": payload[-500:] or "子进程未返回 JSON"},
        }


def select_build_backend(workflow_config: dict, discovery: dict, explicit: str | None) -> tuple[str | None, dict | None]:
    backend = explicit or workflow_config.get("preferred_build") or "auto"
    if backend != "auto":
        return backend, None
    candidates = [name for name in BUILD_SKILLS if discovery.get(name)]
    if len(candidates) == 1:
        return candidates[0], None
    if len(candidates) > 1:
        return None, {"code": "multiple_build_backends", "message": "同时发现多个构建后端（Keil/GCC/EIDE/AW313），请显式指定 build backend", "candidates": candidates}
    return None, {"code": "no_build_backend", "message": "未发现可构建工程", "candidates": []}


def build_eide_project(workspace: Path, full_config: dict, discovery: dict) -> dict:
    eide_config = full_config.get("c1-eide", {})
    project = eide_config.get("project")
    if not project:
        project, error = _single_or_error(discovery["c1-eide"], "EIDE 工程")
        if error:
            return {"status": "error", "action": "build", "error": error}

    config_name = eide_config.get("config")
    if not config_name:
        return {"status": "error", "action": "build", "error": {"code": "missing_config", "message": "需要在 .embedded-agent/config.json 的 eide 段配置 config（构建配置名称）"}}

    cmd = [
        PYTHON_EXE,
        skill_script("c1-eide", "eide_build.py"),
        "build",
        "--workspace",
        str(workspace),
        "--project",
        project,
        "--config",
        config_name,
        "--json",
    ]
    log_dir = eide_config.get("log_dir")
    if log_dir:
        cmd.extend(["--log-dir", log_dir])
    return _with_backend(run_json(cmd, workspace), "c1-eide")


def build_project(workspace: Path, full_config: dict, discovery: dict, backend: str | None) -> dict:
    workflow_config = full_config.get("w1-workflow", {})
    selected, error = select_build_backend(workflow_config, discovery, backend)
    if error:
        return {"status": "error", "action": "build", "error": error}

    if selected == "c1-keil":
        keil_config = full_config.get("c1-keil", {})
        project = keil_config.get("project")
        if not project:
            project, error = _single_or_error(discovery["c1-keil"], "Keil 工程")
            if error:
                return {"status": "error", "action": "build", "error": error}
        cmd = [
            PYTHON_EXE,
            skill_script("c1-keil", "keil_build.py"),
            "build",
            "--workspace",
            str(workspace),
            "--project",
            project,
            "--json",
        ]
        target = keil_config.get("target")
        uv4_exe = keil_config.get("uv4_exe")
        if target:
            cmd.extend(["--target", target])
        if uv4_exe:
            cmd.extend(["--uv4", uv4_exe])
        return _with_backend(run_json(cmd, workspace), selected)

    if selected == "c1-eide":
        return build_eide_project(workspace, full_config, discovery)

    if selected == "c1-aw313":
        aw313_config = full_config.get("c1-aw313", {})
        project = aw313_config.get("project")
        if not project:
            project, error = _single_or_error(discovery["c1-aw313"], "AW31N SDK 工程")
            if error:
                return {"status": "error", "action": "build", "error": error}
        cmd = [
            PYTHON_EXE,
            skill_script("c1-aw313", "aw313_build.py"),
            "build",
            "--workspace",
            str(workspace),
            "--project",
            project,
            "--json",
        ]
        if aw313_config.get("target"):
            cmd.extend(["--target", aw313_config["target"]])
        if aw313_config.get("jobs"):
            cmd.extend(["--jobs", str(aw313_config["jobs"])])
        return _with_backend(run_json(cmd, workspace), selected)

    gcc_config = full_config.get("c1-gcc", {})
    project = gcc_config.get("project")
    if not project:
        project, error = _single_or_error(discovery["c1-gcc"], "GCC 工程")
        if error:
            return {"status": "error", "action": "build", "error": error}
    preset = gcc_config.get("preset")
    if not preset:
        return {"status": "error", "action": "build", "error": {"code": "missing_preset", "message": "需要在 .embedded-agent/config.json 的 gcc 段配置 preset"}}
    cmd = [
        PYTHON_EXE,
        skill_script("c1-gcc", "gcc_build.py"),
        "build",
        "--workspace",
        str(workspace),
        "--project",
        project,
        "--preset",
        preset,
        "--json",
    ]
    cmake_exe = gcc_config.get("cmake_exe")
    if cmake_exe:
        cmd.extend(["--cmake", cmake_exe])
    return _with_backend(run_json(cmd, workspace), selected)


def collect_build_size(workspace: Path, build_result: dict) -> dict:
    """对构建产物做 ELF 尺寸分析，供烧录前确认闸门展示。"""
    backend = (build_result.get("details") or {}).get("backend") or ""
    if backend != "c1-gcc":
        return {"status": "skipped", "reason": f"后端 {backend or '未知'} 不做 ELF 尺寸分析"}
    details = build_result.get("details") or {}
    artifacts = build_result.get("artifacts") or details.get("artifacts") or {}
    elf_file = artifacts.get("elf_file") or details.get("elf_file") or ""
    if not elf_file:
        return {"status": "skipped", "reason": "构建结果未返回 elf_file"}
    cmd = [
        PYTHON_EXE,
        skill_script("c1-gcc", "gcc_size.py"),
        "analyze",
        "--elf",
        elf_file,
        "--workspace",
        str(workspace),
        "--json",
    ]
    size_result = run_json(cmd, workspace)
    if size_result.get("status") != "ok":
        return {"status": "error", "error": size_result.get("error") or {"code": "size_failed", "message": "ELF 尺寸分析失败"}}
    summary = size_result.get("summary") or {}
    return {
        "status": "ok",
        "flash_used": summary.get("flash_used"),
        "flash_total": summary.get("flash_total"),
        "flash_percent": summary.get("flash_percent"),
        "ram_used": summary.get("ram_used"),
        "ram_total": summary.get("ram_total"),
        "ram_percent": summary.get("ram_percent"),
        "exceeded": summary.get("exceeded") or [],
        "limits": summary.get("limits") or {},
    }


def _gate_summary(size_info: dict) -> str:
    parts = ["构建完成，烧录前请确认固件尺寸与接线"]
    if size_info.get("status") == "ok" and size_info.get("flash_percent") is not None:
        parts.append(f"Flash {size_info['flash_percent']}% / RAM {size_info.get('ram_percent')}%")
    exceeded = size_info.get("exceeded") or []
    if exceeded:
        detail = ", ".join(f"{item.get('metric')} {item.get('percent')}% > {item.get('limit')}%" for item in exceeded)
        parts.append("超出阈值: " + detail)
    return "，".join(parts)


def flash_project(workspace: Path, full_config: dict, state: dict, explicit: str | None, confirm: bool = False) -> dict:
    workflow_config = full_config.get("w1-workflow", {})
    selected, error = _select_backend(
        explicit,
        workflow_config.get("preferred_flash"),
        [name for name, ready in (("c2-openocd", _is_openocd_ready(full_config)), ("c2-jlink", _is_jlink_ready(full_config)), ("c2-probe-rs", _is_probe_rs_ready(full_config)), ("c2-jieli-isd", _is_jieli_isd_ready(full_config, state))) if ready],
        "flash",
    )
    if error:
        return {"status": "error", "action": "flash", "error": error}

    last_build = get_state_entry(state, "last_build")
    artifacts = last_build.get("artifacts", {})
    flash_file = last_build.get("flash_file") or artifacts.get("flash_file")
    if not flash_file:
        return {"status": "error", "action": "flash", "error": {"code": "missing_last_build", "message": "未找到 last_build.flash_file，请先执行 workflow build"}}

    stale = check_artifact_fresh(str(flash_file), str(workspace), state)
    if stale:
        return {
            "status": "error",
            "action": "flash",
            "summary": stale["message"],
            "details": stale.get("details", {}),
            "error": {"code": stale["code"], "message": stale["message"]},
            "next_actions": ["先执行 workflow build 重新构建后再烧录"],
        }

    if selected == "c2-jieli-isd":
        isd_cfg = full_config.get("c2-jieli-isd", {})
        cmd = [
            PYTHON_EXE,
            skill_script("c2-jieli-isd", "isd_flash.py"),
            "flash",
            "--workspace",
            str(workspace),
            "--file",
            flash_file,
            "--json",
        ]
        if isd_cfg.get("post_build_dir"):
            cmd.extend(["--post-build-dir", isd_cfg["post_build_dir"]])
        if confirm:
            cmd.append("--force")
        return _with_backend(run_json(cmd, workspace), "c2-jieli-isd")

    if selected == "c2-openocd":
        openocd_cfg = full_config.get("c2-openocd", {})
        cmd = [
            PYTHON_EXE,
            skill_script("c2-openocd", "openocd_run.py"),
            "flash",
            "--workspace",
            str(workspace),
            "--file",
            flash_file,
            "--json",
        ]
        if openocd_cfg.get("board"):
            cmd.extend(["--board", openocd_cfg["board"]])
        if openocd_cfg.get("interface"):
            cmd.extend(["--interface", openocd_cfg["interface"]])
        if openocd_cfg.get("target"):
            cmd.extend(["--target", openocd_cfg["target"]])
        if confirm:
            cmd.append("--force")
        return _with_backend(run_json(cmd, workspace), "c2-openocd")

    if selected == "c2-jlink":
        jlink_cfg = full_config.get("c2-jlink", {})
        if not jlink_cfg.get("device"):
            return {"status": "error", "action": "flash", "error": {"code": "missing_device", "message": "使用 jlink flash 时需要在 .embedded-agent/config.json 的 jlink 段提供 device"}}
        cmd = [
            PYTHON_EXE,
            skill_script("c2-jlink", "jlink_exec.py"),
            "flash",
            "--file",
            flash_file,
            "--device",
            jlink_cfg["device"],
            "--json",
        ]
        if jlink_cfg.get("interface"):
            cmd.extend(["--interface", jlink_cfg["interface"]])
        if jlink_cfg.get("speed"):
            cmd.extend(["--speed", str(jlink_cfg["speed"])])
        if confirm:
            cmd.append("--force")
        return _with_backend(run_json(cmd, workspace), "c2-jlink")

    probe_rs_cfg = full_config.get("c2-probe-rs", {})
    if not probe_rs_cfg.get("chip"):
        return {"status": "error", "action": "flash", "error": {"code": "missing_chip", "message": "使用 probe-rs flash 时需要在 .embedded-agent/config.json 的 probe-rs 段提供 chip"}}
    cmd = [
        PYTHON_EXE,
        skill_script("c2-probe-rs", "probe_rs_exec.py"),
        "flash",
        "--workspace",
        str(workspace),
        "--file",
        flash_file,
        "--chip",
        probe_rs_cfg["chip"],
        "--json",
    ]
    if probe_rs_cfg.get("protocol"):
        cmd.extend(["--protocol", probe_rs_cfg["protocol"]])
    if probe_rs_cfg.get("probe"):
        cmd.extend(["--probe", probe_rs_cfg["probe"]])
    if probe_rs_cfg.get("speed"):
        cmd.extend(["--speed", str(probe_rs_cfg["speed"])])
    if probe_rs_cfg.get("connect_under_reset"):
        cmd.append("--connect-under-reset")
    if confirm:
        cmd.append("--force")
    return _with_backend(run_json(cmd, workspace), "c2-probe-rs")


def debug_project(workspace: Path, full_config: dict, state: dict, explicit: str | None) -> dict:
    workflow_config = full_config.get("w1-workflow", {})
    selected, error = _select_backend(
        explicit,
        workflow_config.get("preferred_debug"),
        [name for name, ready in (("c2-openocd", _is_openocd_ready(full_config)), ("c2-jlink", _is_jlink_ready(full_config)), ("c2-probe-rs", _is_probe_rs_ready(full_config))) if ready],
        "debug",
    )
    if error:
        return {"status": "error", "action": "build-debug", "error": error}
    if selected == "c2-jieli-isd":
        return {"status": "error", "action": "build-debug", "error": {"code": "unsupported_backend", "message": "c2-jieli-isd 不提供 CPU 调试能力，请改用 c2-jlink/c2-openocd/c2-probe-rs"}}

    last_build = get_state_entry(state, "last_build")
    artifacts = last_build.get("artifacts", {})
    debug_file = last_build.get("debug_file") or artifacts.get("debug_file")
    if not debug_file:
        return {"status": "error", "action": "build-debug", "error": {"code": "missing_last_build", "message": "未找到 last_build.debug_file，请先执行 workflow build"}}

    if selected == "c2-openocd":
        openocd_cfg = full_config.get("c2-openocd", {})
        cmd = [
            PYTHON_EXE,
            skill_script("c2-openocd", "openocd_gdb.py"),
            "crash-report",
            "--workspace",
            str(workspace),
            "--elf",
            debug_file,
            "--json",
        ]
        if openocd_cfg.get("board"):
            cmd.extend(["--board", openocd_cfg["board"]])
        if openocd_cfg.get("interface"):
            cmd.extend(["--interface", openocd_cfg["interface"]])
        if openocd_cfg.get("target"):
            cmd.extend(["--target", openocd_cfg["target"]])
        if openocd_cfg.get("gdb_exe"):
            cmd.extend(["--gdb-exe", openocd_cfg["gdb_exe"]])
        return _with_backend(run_json(cmd, workspace), "c2-openocd")

    if selected == "c2-jlink":
        jlink_cfg = full_config.get("c2-jlink", {})
        if not jlink_cfg.get("device"):
            return {"status": "error", "action": "build-debug", "error": {"code": "missing_device", "message": "使用 jlink gdb 时需要在 .embedded-agent/config.json 的 jlink 段提供 device"}}
        cmd = [
            PYTHON_EXE,
            skill_script("c2-jlink", "jlink_gdb.py"),
            "crash-report",
            "--workspace",
            str(workspace),
            "--elf",
            debug_file,
            "--device",
            jlink_cfg["device"],
            "--json",
        ]
        if jlink_cfg.get("interface"):
            cmd.extend(["--interface", jlink_cfg["interface"]])
        if jlink_cfg.get("speed"):
            cmd.extend(["--speed", str(jlink_cfg["speed"])])
        return _with_backend(run_json(cmd, workspace), "c2-jlink")

    probe_rs_cfg = full_config.get("c2-probe-rs", {})
    if not probe_rs_cfg.get("chip"):
        return {"status": "error", "action": "build-debug", "error": {"code": "missing_chip", "message": "使用 probe-rs gdb 时需要在 .embedded-agent/config.json 的 probe-rs 段提供 chip"}}
    cmd = [
        PYTHON_EXE,
        skill_script("c2-probe-rs", "probe_rs_gdb.py"),
        "crash-report",
        "--workspace",
        str(workspace),
        "--elf",
        debug_file,
        "--chip",
        probe_rs_cfg["chip"],
        "--json",
    ]
    if probe_rs_cfg.get("protocol"):
        cmd.extend(["--protocol", probe_rs_cfg["protocol"]])
    if probe_rs_cfg.get("probe"):
        cmd.extend(["--probe", probe_rs_cfg["probe"]])
    if probe_rs_cfg.get("speed"):
        cmd.extend(["--speed", str(probe_rs_cfg["speed"])])
    if probe_rs_cfg.get("connect_under_reset"):
        cmd.append("--connect-under-reset")
    return _with_backend(run_json(cmd, workspace), "c2-probe-rs")


def observe_project(workspace: Path, full_config: dict, explicit: str | None) -> dict:
    workflow_config = full_config.get("w1-workflow", {})
    selected, error = _select_backend(
        explicit,
        workflow_config.get("preferred_observe"),
        [name for name, ready in (("c2-openocd", _is_openocd_ready(full_config)), ("c2-jlink", _is_jlink_ready(full_config)), ("c2-probe-rs", _is_probe_rs_ready(full_config))) if ready],
        "observe",
    )
    if error:
        return {"status": "error", "action": "observe", "error": error}
    if selected == "c2-jieli-isd":
        return {"status": "error", "action": "observe", "error": {"code": "unsupported_backend", "message": "c2-jieli-isd 不提供观测通道，请改用 d1-serial 或 c2-jlink/c2-openocd/c2-probe-rs"}}

    if selected == "c2-openocd":
        openocd_cfg = full_config.get("c2-openocd", {})
        cmd = [
            PYTHON_EXE,
            skill_script("c2-openocd", "openocd_semihosting.py"),
            "--workspace",
            str(workspace),
            "--json",
        ]
        if openocd_cfg.get("board"):
            cmd.extend(["--board", openocd_cfg["board"]])
        if openocd_cfg.get("interface"):
            cmd.extend(["--interface", openocd_cfg["interface"]])
        if openocd_cfg.get("target"):
            cmd.extend(["--target", openocd_cfg["target"]])
        return {"status": "ok", "action": "observe", "summary": "已生成 openocd semihosting 观察命令", "details": {"command": cmd, "backend": "c2-openocd"}}

    if selected == "c2-jlink":
        jlink_cfg = full_config.get("c2-jlink", {})
        if not jlink_cfg.get("device"):
            return {"status": "error", "action": "observe", "error": {"code": "missing_device", "message": "使用 jlink 观测时需要在 .embedded-agent/config.json 的 jlink 段提供 device"}}
        cmd = [
            PYTHON_EXE,
            skill_script("c2-jlink", "jlink_rtt.py"),
            "--workspace",
            str(workspace),
            "--device",
            jlink_cfg["device"],
            "--json",
        ]
        return {"status": "ok", "action": "observe", "summary": "已生成 jlink RTT 观察命令", "details": {"command": cmd, "backend": "c2-jlink"}}

    probe_rs_cfg = full_config.get("c2-probe-rs", {})
    if not probe_rs_cfg.get("chip"):
        return {"status": "error", "action": "observe", "error": {"code": "missing_chip", "message": "使用 probe-rs 观测时需要在 .embedded-agent/config.json 的 probe-rs 段提供 chip"}}
    cmd = [
        PYTHON_EXE,
        skill_script("c2-probe-rs", "probe_rs_rtt.py"),
        "--workspace",
        str(workspace),
        "--chip",
        probe_rs_cfg["chip"],
        "--json",
    ]
    if probe_rs_cfg.get("protocol"):
        cmd.extend(["--protocol", probe_rs_cfg["protocol"]])
    if probe_rs_cfg.get("probe"):
        cmd.extend(["--probe", probe_rs_cfg["probe"]])
    if probe_rs_cfg.get("speed"):
        cmd.extend(["--speed", str(probe_rs_cfg["speed"])])
    if probe_rs_cfg.get("connect_under_reset"):
        cmd.append("--connect-under-reset")
    return {"status": "ok", "action": "observe", "summary": "已生成 probe-rs RTT 观察命令", "details": {"command": cmd, "backend": "c2-probe-rs"}}


HARDWARE_CHAIN = (
    ("a1-schematic", "schematic_build.py"),
    ("a2-circuit", "circuit_build.py"),
    ("a3-pinmap", "pinmap_build.py"),
    ("a4-power", "power_build.py"),
    ("a5-clock", "clock_build.py"),
)

FIRMWARE_CHAIN = (
    ("b1-scaffold", "scaffold_build.py"),
    ("b2-driver", "driver_build.py"),
    ("b3-validate", "validate_build.py"),
)


def _run_skill_chain(workspace: Path, chain, action: str, ok_summary: str, precheck: dict | None = None, extra_args: dict | None = None) -> dict:
    """通用 skill 串联：可选前置检查 → 依次执行，任一步失败即停。

    extra_args: {skill 名: [额外 CLI 参数]}，按 skill 追加参数。
    """
    steps: list[dict] = []
    if precheck and not precheck["path"].is_file():
        return {
            "status": "error",
            "action": action,
            "error": precheck["error"],
            "details": {"steps": steps},
        }
    for skill, script in chain:
        cmd = [PYTHON_EXE, skill_script(skill, script), "--workspace", str(workspace)]
        cmd.extend(extra_args.get(skill, []) if extra_args else [])
        step_result = run_json(cmd, workspace)
        steps.append(
            {
                "skill": skill,
                "status": step_result.get("status", "error"),
                "summary": step_result.get("summary", ""),
            }
        )
        if step_result.get("status") != "ok":
            return {
                "status": "error",
                "action": action,
                "summary": f"{skill} 执行失败：{step_result.get('summary', '')}",
                "error": {
                    "code": f"{skill}_failed",
                    "message": (step_result.get("error") or {}).get("message") or step_result.get("summary", f"{skill} 失败"),
                },
                "details": {"steps": steps},
            }
    return {
        "status": "ok",
        "action": action,
        "summary": ok_summary,
        "details": {"steps": steps},
    }


def verify_hardware(workspace: Path) -> dict:
    """A 阶段全链路：a1 解析 → a2 核验 → a3/a4/a5 派生 board.yaml。任一步失败即停。"""
    result = _run_skill_chain(
        workspace,
        HARDWARE_CHAIN,
        "verify-hardware",
        "A 阶段全链路完成（a1→a5），board.yaml 已生成",
        precheck={
            "path": workspace / ".embedded-agent" / "schematic" / "chip_pins.json",
            "error": {
                "code": "missing_chip_pins",
                "message": "缺少 .embedded-agent/schematic/chip_pins.json：可先运行 a1 解析后用 a2 的 chip_pins_generate.py 从网表生成骨架，再人工核对",
            },
        },
    )
    if result.get("status") == "ok":
        result["details"]["board_yaml"] = str(workspace / ".embedded-agent" / "board.yaml")
    return result


def generate_firmware(workspace: Path, compile_flag: bool = False) -> dict:
    """B 阶段全链路：b1 骨架 → b2 驱动桩 → b3 校验（--compile 时含真实编译）。任一步失败即停。"""
    extra_args = {"b3-validate": ["--compile"]} if compile_flag else None
    ok_summary = (
        "B 阶段全链路完成（b1→b3，含编译联调），工程骨架已生成、通过架构校验并完成真实构建"
        if compile_flag
        else "B 阶段全链路完成（b1→b3），工程骨架已生成并通过架构校验"
    )
    result = _run_skill_chain(
        workspace,
        FIRMWARE_CHAIN,
        "generate-firmware",
        ok_summary,
        precheck={
            "path": workspace / ".embedded-agent" / "schematic" / "circuit_facts.json",
            "error": {
                "code": "missing_circuit_facts",
                "message": "缺少 .embedded-agent/schematic/circuit_facts.json：请先运行 verify-hardware（a1→a5）产出硬件事实",
            },
        },
        extra_args=extra_args,
    )
    if result.get("status") == "ok":
        result["details"]["project_dir"] = str(workspace / "firmware")
        if compile_flag:
            b3_step = next((s for s in result["details"]["steps"] if s["skill"] == "b3-validate"), None)
            if b3_step:
                result["details"]["compile_summary"] = b3_step["summary"]
    return result


def diagnose(workspace: Path, full_config: dict, discovery: dict, state: dict) -> dict:
    workflow_config = full_config.get("w1-workflow", {})
    hints = []
    if not any(discovery.get(name) for name in BUILD_SKILLS):
        hints.append("当前 workspace 未发现 Keil/GCC/EIDE/AW313 工程")
    if not get_state_entry(state, "last_build"):
        hints.append("尚未生成 last_build，后续 flash/debug 无法自动串联")
    if workflow_config.get("preferred_build") == "auto" and sum(1 for name in BUILD_SKILLS if discovery.get(name)) > 1:
        hints.append("同时存在多个构建后端（Keil/GCC/EIDE/AW313），建议在 .embedded-agent/config.json 的 workflow 段固定 preferred_build")
    return {
        "status": "ok",
        "action": "diagnose",
        "summary": "workflow 诊断完成",
        "details": {
            "workspace": str(workspace),
            "discovery": discovery,
            "state": {
                "last_build": get_state_entry(state, "last_build"),
                "last_flash": get_state_entry(state, "last_flash"),
                "last_debug": get_state_entry(state, "last_debug"),
                "last_observe": get_state_entry(state, "last_observe"),
            },
            "hints": hints,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="workflow run")
    parser.add_argument("action", choices=["plan", "build", "build-flash", "build-debug", "observe", "verify-hardware", "generate-firmware", "diagnose"])
    parser.add_argument("--compile", dest="fw_compile", action="store_true",
                        help="generate-firmware 时让 b3 追加真实编译联调（需工具链与 HAL 就绪）")
    parser.add_argument("--workspace", default=None, help="workspace 根目录，默认当前目录")
    parser.add_argument("--config", default=None, help="workflow config.json 路径（已废弃，仅保留兼容性）")
    parser.add_argument("--build-backend", choices=["auto", *BUILD_SKILLS], default=None)
    parser.add_argument("--flash-backend", choices=["auto", *FLASH_SKILLS], default=None)
    parser.add_argument("--debug-backend", choices=["auto", "c2-jlink", "c2-openocd", "c2-probe-rs"], default=None)
    parser.add_argument("--observe-backend", choices=["auto", "c2-jlink", "c2-openocd", "c2-probe-rs"], default=None)
    parser.add_argument("--no-preflight", action="store_true", help="跳过 build 前的配置体检（老工程 / CI 逃生口）")
    parser.add_argument("--confirm", action="store_true", help="build-flash 确认烧录：通过烧录前确认闸门并传 --force 给烧录后端")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    started_at = now_iso()
    started_ts = time.time()
    workspace = workspace_root(args.workspace)
    try:
        full_config, config_path = load_effective_project_config(str(workspace), args.config)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        wrapped = make_result(
            status="error",
            action=args.action,
            summary=str(exc),
            context=parameter_context(provider="w1-workflow", workspace=str(workspace)),
            error={"code": "invalid_config", "message": str(exc)},
            timing=make_timing(started_at, (time.time() - started_ts) * 1000),
        )
        if args.as_json:
            output_json(wrapped)
        else:
            print(f"[workflow {args.action}] {wrapped['summary']}")
        sys.exit(1)

    workflow_config = full_config.get("w1-workflow", {})
    state = load_workspace_state(str(workspace))
    discovery = discover_projects(workspace)

    # 用于追踪实际使用的后端，成功后将写回配置
    used_backends = {}

    # build 前强制体检：缺配置时不启动编译，直接回一份「待问清单」给 AI 会话层
    preflight_block = None
    if args.action in PREFLIGHT_ACTIONS and not args.no_preflight:
        report = preflight_check(
            workspace=workspace,
            full_config=full_config,
            state=state,
            discovery=discovery,
            action=args.action,
            build_backend=args.build_backend,
            flash_backend=args.flash_backend,
            debug_backend=args.debug_backend,
        )
        if report["status"] == "config_required":
            preflight_block = {
                "status": "error",
                "action": args.action,
                "summary": report["summary"],
                "details": {
                    "preflight": True,
                    "backends": report["backends"],
                    "missing": report["missing"],
                    "warnings": report["warnings"],
                    "auto": report["auto"],
                },
                "error": {
                    "code": "config_required",
                    "message": report["summary"],
                    "missing_count": len(report["missing"]),
                },
                "next_actions": report["next_actions"],
            }

    if preflight_block:
        result = preflight_block
    elif args.action == "plan":
        cmd = [PYTHON_EXE, skill_script("w1-workflow", "workflow_plan.py"), "--workspace", str(workspace), "--json"]
        if config_path:
            cmd.extend(["--config", config_path])
        result = run_json(cmd, workspace)
    elif args.action == "build":
        result = build_project(workspace, full_config, discovery, args.build_backend)
        if result.get("status") == "ok" and result.get("details", {}).get("backend"):
            used_backends["preferred_build"] = result["details"]["backend"]
    elif args.action == "build-flash":
        build_result = build_project(workspace, full_config, discovery, args.build_backend)
        if build_result.get("status") == "error":
            result = build_result
        else:
            if build_result.get("details", {}).get("backend"):
                used_backends["preferred_build"] = build_result["details"]["backend"]
            state = load_workspace_state(str(workspace))
            size_info = collect_build_size(workspace, build_result)
            if not args.confirm:
                result = {
                    "status": "needs_confirm",
                    "action": "build-flash",
                    "summary": _gate_summary(size_info),
                    "details": {"build": build_result, "size": size_info, "requires_confirm": True},
                    "error": {"code": "confirmation_required", "message": "烧录属于不可逆操作，需确认后执行"},
                    "next_actions": ["确认固件尺寸与接线后追加 --confirm 重跑", "只构建不烧录可忽略此提示"],
                }
            else:
                flash_result = flash_project(workspace, full_config, state, args.flash_backend, confirm=True)
                if flash_result.get("status") == "ok" and flash_result.get("details", {}).get("backend"):
                    used_backends["preferred_flash"] = flash_result["details"]["backend"]
                if flash_result.get("status") == "ok":
                    bf_summary = "build-flash 完成"
                elif flash_result.get("status") == "needs_confirm":
                    bf_summary = flash_result.get("summary") or "烧录需要确认"
                else:
                    bf_summary = (flash_result.get("error") or {}).get("message", "build-flash 失败")
                result = {
                    "status": flash_result.get("status", "error"),
                    "action": "build-flash",
                    "summary": bf_summary,
                    "details": {"build": build_result, "size": size_info, "flash": flash_result},
                    "error": flash_result.get("error"),
                    "next_actions": flash_result.get("next_actions"),
                }
    elif args.action == "build-debug":
        build_result = build_project(workspace, full_config, discovery, args.build_backend)
        if build_result.get("status") == "error":
            result = build_result
        else:
            if build_result.get("details", {}).get("backend"):
                used_backends["preferred_build"] = build_result["details"]["backend"]
            state = load_workspace_state(str(workspace))
            debug_result = debug_project(workspace, full_config, state, args.debug_backend)
            if debug_result.get("status") == "ok" and debug_result.get("details", {}).get("backend"):
                used_backends["preferred_debug"] = debug_result["details"]["backend"]
            result = {
                "status": debug_result.get("status", "error"),
                "action": "build-debug",
                "summary": "build-debug 完成" if debug_result.get("status") == "ok" else debug_result.get("error", {}).get("message", "build-debug 失败"),
                "details": {"build": build_result, "debug": debug_result},
            }
    elif args.action == "observe":
        result = observe_project(workspace, full_config, args.observe_backend)
        if result.get("status") == "ok" and result.get("details", {}).get("backend"):
            used_backends["preferred_observe"] = result["details"]["backend"]
    elif args.action == "verify-hardware":
        result = verify_hardware(workspace)
    elif args.action == "generate-firmware":
        result = generate_firmware(workspace, args.fw_compile)
    else:
        result = diagnose(workspace, full_config, discovery, state)

    # 将确认过的 preferred 值写回 .embedded-agent/config.json
    if used_backends:
        save_project_config(str(workspace), used_backends)

    # 更新 workflow 自己的运行状态到 state.json，避免覆盖底层 skill 的 last_build/last_flash/last_debug/last_observe
    if result.get("status") == "ok" and args.action in ("build", "build-flash", "build-debug", "observe", "verify-hardware"):
        state_record = {
            "action": args.action,
            "timestamp": now_iso(),
        }
        state_details = _workflow_state_details(args.action, result)
        if state_details:
            state_record["details"] = state_details
        update_state_entry(_workflow_state_key(args.action), state_record, str(workspace))

    wrapped = make_result(
        status=result.get("status", "error"),
        action=args.action,
        summary=result.get("summary") or (result.get("error") or {}).get("message") or "workflow 执行完成",
        details=result.get("details", {}),
        context=parameter_context(provider="w1-workflow", workspace=str(workspace), config_path=config_path),
        error=result.get("error"),
        timing=make_timing(started_at, (time.time() - started_ts) * 1000),
    )
    if result.get("next_actions"):
        wrapped["next_actions"] = result["next_actions"]

    if args.as_json:
        output_json(wrapped)
    else:
        print(f"[workflow {args.action}] {wrapped['summary']}")
        if wrapped.get("error") and wrapped.get("status") == "error":
            sys.exit(1)


if __name__ == "__main__":
    main()
