"""w1-workflow 前置体检：在编译/烧录前集中检查配置完整性。

只读、不执行任何外部工具、不写任何文件。输出一份机器可读的「待问清单」，
由 AI 会话层逐项询问开发者后补齐配置；纯 CLI 下也能直接看懂缺什么、该写哪个文件。
init 命令与 build 前置拦截共用本模块，保证规则只有一份。
"""
from __future__ import annotations

import argparse
import shutil
import time
from pathlib import Path

from workflow_runtime import (
    discover_aw313_projects,
    get_state_entry,
    load_full_project_config,
    load_json_file,
    load_workspace_state,
    make_result,
    make_timing,
    now_iso,
    output_json,
    parameter_context,
    workspace_root,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
BUILD_BACKENDS = ("c1-keil", "c1-gcc", "c1-eide", "c1-aw313")
FLASH_BACKENDS = ("c2-openocd", "c2-jlink", "c2-probe-rs", "c2-jieli-isd")
PROBE_BACKENDS = ("c2-jlink", "c2-openocd", "c2-probe-rs")
PREFLIGHT_ACTIONS = ("build", "build-flash", "build-debug")

# tool spec: (配置键, PATH 命令候选, 硬编码候选路径, 给人的问题, 疑似误命中的路径特征)
TOOL_SPECS: dict[str, list[tuple]] = {
    "c1-keil": [
        ("uv4_exe", ("UV4.exe", "UV4"), (r"C:\Keil_v5\UV4\UV4.exe", r"C:\Keil_v5\ARM\UV4\UV4.exe"),
         "Keil MDK 的 UV4.exe 完整路径？", ()),
    ],
    "c1-gcc": [
        ("cmake_exe", ("cmake.exe", "cmake"), (), "cmake 可执行文件在哪里（或把它加入 PATH）？", ()),
    ],
    "c1-eide": [],  # builder_dir 是目录，由 eide 运行时自动扫描 VSCode 扩展，不在此重复检查
    "c1-aw313": [],  # make.exe 来自 SDK 自带 tools/utils，不需要本机预装
    "c2-jlink": [
        ("exe", ("JLink.exe",), (r"C:\Program Files\SEGGER\JLink\JLink.exe",),
         "SEGGER JLink.exe 的完整路径？", ("jdk", r"\java", "java/bin")),
    ],
    "c2-openocd": [
        ("exe", ("openocd.exe", "openocd"), (), "openocd 可执行文件在哪里（或把它加入 PATH）？", ()),
    ],
    "c2-probe-rs": [
        ("exe", ("probe-rs.exe", "probe-rs"), (), "probe-rs 可执行文件在哪里（或把它加入 PATH）？", ()),
    ],
    "c2-jieli-isd": [],  # isd_download.exe / ufw_maker.exe 在 post_build 目录，由 status 子命令校验
}

# (配置键, 给人的问题, 是否禁止自动猜测) —— 芯片型号等一律不猜
REQUIRED_PARAMS: dict[str, list[tuple[str, str, bool]]] = {
    "c1-keil": [],       # project 可扫描 .uvprojx，target 可解析 XML
    "c1-gcc": [("preset", "使用哪个 CMake preset（CMakePresets.json 中的名称）？", False)],
    "c1-eide": [("config", "EIDE 的构建配置名称（如 .release）是什么？", False)],
    "c1-aw313": [],      # project 可自动发现，target 有默认值
    "c2-jlink": [("device", "目标芯片型号是什么（如 STM32F103C8）？", True)],
    "c2-openocd": [("board", "OpenOCD 的 board 名称（或 interface + target 组合）是什么？", True)],
    "c2-probe-rs": [("chip", "目标芯片型号是什么（如 STM32F407ZG）？", True)],
    "c2-jieli-isd": [],  # post_build_dir 可由 SDK 结构推导
}

# 允许用 interface + target 代替 board
BOARD_ALTERNATIVES = ("interface", "target")


def _is_missing(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def skill_config_path(skill: str, skills_root: Path) -> Path:
    return skills_root / skill / "config.json"


def load_skill_config(skill: str, skills_root: Path) -> dict:
    return load_json_file(skill_config_path(skill, skills_root))


def _suspicious(path: str, patterns: tuple[str, ...]) -> bool:
    lowered = path.lower()
    return any(pattern.lower() in lowered for pattern in patterns)


def resolve_tool(spec: tuple, skill: str, skills_root: Path) -> dict:
    """按 CLI 之外的常规优先级解析工具路径：skill/config.json > PATH > 硬编码候选。

    返回 {path, source, question, suspicious, warning}；path 为空表示未解析到。
    """
    key, names, candidates, question, reject_patterns = spec
    configured = load_skill_config(skill, skills_root).get(key)
    if not _is_missing(configured):
        raw = str(configured)
        return {
            "key": key, "path": raw, "source": "skill/config.json", "question": question,
            "suspicious": False,
            "warning": "" if Path(raw).is_file() else f"{skill}/config.json 中的 {key} 指向的文件不存在: {raw}",
        }
    for name in names:
        found = shutil.which(name)
        if not found:
            continue
        suspicious = _suspicious(found, reject_patterns)
        return {
            "key": key, "path": found, "source": f"path:{name}", "question": question,
            "suspicious": suspicious,
            "warning": (f"PATH 命中的 {name} 位于 {found}，疑似不是目标工具（可能被同名程序占用），请显式指定路径" if suspicious else ""),
        }
    for candidate in candidates:
        if Path(candidate).is_file():
            return {"key": key, "path": candidate, "source": "auto:common-path", "question": question,
                    "suspicious": False, "warning": ""}
    return {"key": key, "path": "", "source": "", "question": question, "suspicious": False, "warning": ""}


def _missing_item(skill: str, key: str, kind: str, question: str, target_file: str, reason: str, **extra) -> dict:
    item = {
        "skill": skill, "key": key, "kind": kind, "question": question,
        "target_file": target_file, "reason": reason,
    }
    item.update(extra)
    return item


def _select_build(explicit: str | None, workflow_config: dict, discovery: dict) -> tuple[str, list[str]]:
    chosen = explicit or workflow_config.get("preferred_build") or "auto"
    if chosen != "auto":
        return chosen, []
    found = [name for name in BUILD_BACKENDS if discovery.get(name)]
    if len(found) == 1:
        return found[0], []
    return "", found


def _select_flash(explicit: str | None, workflow_config: dict, full_config: dict, state: dict, discovery: dict) -> tuple[str, list[str]]:
    chosen = explicit or workflow_config.get("preferred_flash") or "auto"
    if chosen != "auto":
        return chosen, []
    # 杰理 Makefile SDK 的烧录后端可由工程类型确定
    if discovery.get("c1-aw313") and not any(full_config.get(name) for name in PROBE_BACKENDS):
        return "c2-jieli-isd", []
    configured = [name for name in FLASH_BACKENDS if not _is_missing(full_config.get(name))]
    if len(configured) == 1:
        return configured[0], []
    if get_state_entry(state, "last_build").get("backend") == "c1-aw313":
        return "c2-jieli-isd", []
    return "", configured or list(PROBE_BACKENDS)


def check(
    *,
    workspace: Path,
    full_config: dict,
    state: dict,
    discovery: dict,
    action: str = "build",
    build_backend: str | None = None,
    flash_backend: str | None = None,
    debug_backend: str | None = None,
    skills_root: Path | None = None,
) -> dict:
    """执行前置体检，返回内部结构（非标准输出格式，供 init 与 workflow_run 复用）。"""
    skills_root = skills_root or ROOT_DIR
    workflow_config = full_config.get("w1-workflow", {})
    missing: list[dict] = []
    warnings: list[dict] = []
    auto: dict = {"project": {}, "tools": {}, "build_backend": "", "flash_backend": ""}
    backends: dict = {"build": "", "flash": "", "debug": ""}

    need_build = action in PREFLIGHT_ACTIONS
    need_flash = action == "build-flash"
    need_debug = action == "build-debug"

    if need_build:
        selected, candidates = _select_build(build_backend, workflow_config, discovery)
        backends["build"] = selected
        auto["build_backend"] = selected
        if not selected:
            missing.append(_missing_item(
                "w1-workflow", "preferred_build", "backend_choice",
                "同时发现多个构建后端，用哪个（c1-keil / c1-gcc / c1-eide / c1-aw313）？",
                ".embedded-agent/config.json",
                "未在 workspace 中发现可构建工程" if not candidates else "存在多个候选，规范禁止自动猜测",
                candidates=candidates,
            ))
        else:
            projects = discovery.get(selected, [])
            if len(projects) == 1:
                auto["project"][selected] = projects[0]

    if need_flash:
        selected, candidates = _select_flash(flash_backend, workflow_config, full_config, state, discovery)
        backends["flash"] = selected
        auto["flash_backend"] = selected
        if not selected:
            missing.append(_missing_item(
                "w1-workflow", "preferred_flash", "backend_choice",
                "用哪个烧录后端（c2-jlink / c2-openocd / c2-probe-rs / c2-jieli-isd）？",
                ".embedded-agent/config.json", "无法确定烧录后端，规范禁止自动猜测", candidates=candidates,
            ))
    if need_debug:
        chosen = debug_backend or workflow_config.get("preferred_debug") or "auto"
        backends["debug"] = "" if chosen == "auto" else chosen
        if chosen == "auto":
            candidates = [name for name in PROBE_BACKENDS if not _is_missing(full_config.get(name))]
            if len(candidates) == 1:
                backends["debug"] = candidates[0]
            else:
                missing.append(_missing_item(
                    "w1-workflow", "preferred_debug", "backend_choice",
                    "用哪个调试后端（c2-jlink / c2-openocd / c2-probe-rs）？",
                    ".embedded-agent/config.json", "无法确定调试后端，规范禁止自动猜测", candidates=candidates,
                ))

    # 按 action 收集需要检查的后端（去重、保序）
    targets: list[str] = []
    for name in (backends["build"], backends["flash"], backends["debug"]):
        if name and name not in targets:
            targets.append(name)

    for skill in targets:
        section = full_config.get(skill, {})
        for spec in TOOL_SPECS.get(skill, []):
            resolved = resolve_tool(spec, skill, skills_root)
            if resolved["warning"]:
                warnings.append({"skill": skill, "key": resolved["key"], "message": resolved["warning"],
                                 "source": resolved["source"], "path": resolved["path"]})
            if not resolved["path"] or not Path(resolved["path"]).is_file() or resolved["suspicious"]:
                missing.append(_missing_item(
                    skill, resolved["key"], "tool_exe", resolved["question"],
                    f"<skills>/{skill}/config.json",
                    "PATH 与常见安装路径均未命中" if not resolved["path"] else
                    ("解析到的路径疑似不是目标工具" if resolved["suspicious"] else "解析到的路径不存在"),
                    detected=resolved["path"], source=resolved["source"],
                ))
            else:
                auto["tools"].setdefault(skill, {})[resolved["key"]] = resolved["path"]

        for key, question, no_guess in REQUIRED_PARAMS.get(skill, []):
            if not _is_missing(section.get(key)):
                continue
            if key == "board" and all(not _is_missing(section.get(k)) for k in BOARD_ALTERNATIVES):
                continue
            missing.append(_missing_item(
                skill, key, "chip_param" if no_guess else "project_param", question,
                ".embedded-agent/config.json",
                "芯片/板级参数禁止自动猜测，必须由开发者提供" if no_guess else "该参数无法从工程文件可靠推导",
            ))

    status = "config_required" if missing else "ok"
    if status == "ok":
        summary = "前置体检通过，配置齐全"
        next_actions = ["继续执行所请求的动作"]
    else:
        summary = f"前置体检发现 {len(missing)} 项配置缺失，请补齐后重跑"
        next_actions = [
            "AI 会话中请按 missing[].question 逐项询问开发者，不要代填芯片型号或烧录地址",
            "把答案写入 missing[].target_file 指定的配置文件",
            f"或运行 workflow_init.py --workspace {workspace} --dry-run 生成配置骨架",
            "如确认是已配置的老工程，可追加 --no-preflight 跳过体检",
        ]
    return {
        "status": status,
        "summary": summary,
        "action": action,
        "backends": backends,
        "missing": missing,
        "warnings": warnings,
        "auto": auto,
        "next_actions": next_actions,
    }


def format_result(report: dict, workspace: Path, started_at: str, started_ts: float) -> dict:
    return make_result(
        status="ok" if report["status"] == "ok" else "error",
        action="preflight",
        summary=report["summary"],
        details={
            "checked_action": report["action"],
            "backends": report["backends"],
            "missing": report["missing"],
            "warnings": report["warnings"],
            "auto": report["auto"],
        },
        context=parameter_context(provider="w1-workflow", workspace=str(workspace)),
        error={"code": "config_required", "message": report["summary"]} if report["status"] != "ok" else None,
        next_actions=report["next_actions"],
        timing=make_timing(started_at, (time.time() - started_ts) * 1000),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="workflow 前置体检（只读）")
    parser.add_argument("--workspace", default=None, help="workspace 根目录，默认当前目录")
    parser.add_argument("--action", choices=PREFLIGHT_ACTIONS, default="build-flash")
    parser.add_argument("--build-backend", choices=["auto", *BUILD_BACKENDS], default=None)
    parser.add_argument("--flash-backend", choices=["auto", *FLASH_BACKENDS], default=None)
    parser.add_argument("--debug-backend", choices=["auto", *PROBE_BACKENDS], default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    started_at, started_ts = now_iso(), time.time()
    workspace = workspace_root(args.workspace)
    full_config = load_full_project_config(str(workspace))
    state = load_workspace_state(str(workspace))
    discovery = {
        "c1-keil": sorted(str(p.resolve()) for p in workspace.rglob("*.uvprojx")),
        "c1-gcc": sorted(str(p.parent.resolve()) for p in workspace.rglob("CMakePresets.json")),
        "c1-eide": sorted(str(p.parents[1].resolve()) for p in workspace.rglob(".eide/eide.yml")),
        "c1-aw313": discover_aw313_projects(workspace),
    }
    report = check(
        workspace=workspace, full_config=full_config, state=state, discovery=discovery,
        action=args.action, build_backend=args.build_backend,
        flash_backend=args.flash_backend, debug_backend=args.debug_backend,
    )
    result = format_result(report, workspace, started_at, started_ts)
    if args.as_json:
        output_json(result)
    else:
        print(result["summary"])
        for item in report["missing"]:
            print(f"  - [{item['skill']}.{item['key']}] {item['question']}  -> {item['target_file']}")
        for item in report["warnings"]:
            print(f"  ! [{item['skill']}.{item['key']}] {item['message']}")


if __name__ == "__main__":
    main()
