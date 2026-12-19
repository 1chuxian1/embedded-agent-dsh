"""w1-workflow 初始化：按前置体检结果生成配置骨架。

只写入「已经可靠探明」的项：工程路径、首选后端、通过校验的工具路径。
芯片型号、烧录地址、构建 preset 等一律不代填，留在 missing[] 中由开发者确认。
已存在的值不会被覆盖；疑似误命中的工具路径（如 JDK 自带的 JLink.exe）不会写入。
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from workflow_preflight import (
    BUILD_BACKENDS,
    FLASH_BACKENDS,
    PREFLIGHT_ACTIONS,
    ROOT_DIR as DEFAULT_SKILLS_ROOT,
    check,
    skill_config_path,
)
from workflow_runtime import (
    discover_aw313_projects,
    load_full_project_config,
    load_json_file,
    load_workspace_state,
    make_timing,
    now_iso,
    output_json,
    parameter_context,
    save_json_file,
    workspace_root,
)

STATE_DIR_NAME = ".embedded-agent"
PROJECT_CONFIG_NAME = "config.json"


def _relative(path: str, workspace: Path) -> str:
    try:
        return Path(os.path.relpath(path, workspace)).as_posix()
    except ValueError:
        return str(path)


def discover(workspace: Path) -> dict:
    return {
        "c1-keil": sorted(str(p.resolve()) for p in workspace.rglob("*.uvprojx")),
        "c1-gcc": sorted(str(p.parent.resolve()) for p in workspace.rglob("CMakePresets.json")),
        "c1-eide": sorted(str(p.parents[1].resolve()) for p in workspace.rglob(".eide/eide.yml")),
        "c1-aw313": discover_aw313_projects(workspace),
    }


def plan_writes(report: dict, workspace: Path, skills_root: Path) -> tuple[dict, dict, list[str]]:
    """返回 (工程配置分段写入内容, {skill/config.json 路径: 键值}, 跳过的 skill 列表)。"""
    auto = report["auto"]
    project_writes: dict = {}
    skill_writes: dict = {}
    skipped: list[str] = []

    workflow_values: dict = {}
    if auto.get("build_backend"):
        workflow_values["preferred_build"] = auto["build_backend"]
    if auto.get("flash_backend"):
        workflow_values["preferred_flash"] = auto["flash_backend"]
    if workflow_values:
        project_writes["w1-workflow"] = workflow_values

    for skill, project in auto.get("project", {}).items():
        project_writes[skill] = {"project": _relative(project, workspace)}

    for skill, tools in auto.get("tools", {}).items():
        path = skill_config_path(skill, skills_root)
        if not path.parent.is_dir():
            skipped.append(skill)
            continue
        skill_writes[path] = dict(tools)
    return project_writes, skill_writes, skipped


def apply_writes(workspace: Path, project_writes: dict, skill_writes: dict) -> list[str]:
    """合并写入，不覆盖已有值；只在内容确实变化时落盘。"""
    written: list[str] = []
    if project_writes:
        path = workspace / STATE_DIR_NAME / PROJECT_CONFIG_NAME
        data = load_json_file(path)
        before = dict(data)
        for section, values in project_writes.items():
            merged = dict(data.get(section, {}))
            for key, value in values.items():
                merged.setdefault(key, value)
            data[section] = merged
        if data != before:
            save_json_file(path, data)
            written.append(str(path))
    for path, values in skill_writes.items():
        data = load_json_file(path)
        before = dict(data)
        for key, value in values.items():
            data.setdefault(key, value)
        if data != before:
            save_json_file(path, data)
            written.append(str(path))
    return written


def init_workspace(
    *,
    workspace: Path,
    action: str = "build-flash",
    build_backend: str | None = None,
    flash_backend: str | None = None,
    skills_root: Path | None = None,
    dry_run: bool = False,
) -> dict:
    skills_root = skills_root or DEFAULT_SKILLS_ROOT
    full_config = load_full_project_config(str(workspace))
    state = load_workspace_state(str(workspace))
    report = check(
        workspace=workspace,
        full_config=full_config,
        state=state,
        discovery=discover(workspace),
        action=action,
        build_backend=build_backend,
        flash_backend=flash_backend,
        skills_root=skills_root,
    )
    project_writes, skill_writes, skipped = plan_writes(report, workspace, skills_root)
    written = [] if dry_run else apply_writes(workspace, project_writes, skill_writes)

    warnings = list(report["warnings"])
    for skill in skipped:
        warnings.append({"skill": skill, "key": "config.json",
                         "message": f"未安装 {skill} skill 目录，跳过工具路径写入"})

    preview = {
        ".embedded-agent/config.json": project_writes,
        **{str(path): values for path, values in skill_writes.items()},
    }
    missing = report["missing"]
    if dry_run:
        summary = f"初始化预览：将写入 {len(preview)} 个配置文件，仍有 {len(missing)} 项需开发者确认"
    else:
        summary = f"初始化完成：写入 {len(written)} 个配置文件，仍有 {len(missing)} 项需开发者确认"

    if missing:
        next_actions = [
            "AI 会话中请按 missing[].question 逐项询问开发者，不要代填芯片型号或烧录地址",
            "把答案写入 missing[].target_file 指定的配置文件",
            "补齐后重跑 workflow_run.py build（前置体检会自动放行）",
        ]
    else:
        next_actions = ["配置齐全，可直接运行 workflow_run.py build"]

    return {
        "status": "ok",
        "action": "init",
        "summary": summary,
        "details": {
            "dry_run": dry_run,
            "written_files": written,
            "preview": preview,
            "config_complete": not missing,
            "missing": missing,
            "warnings": warnings,
            "auto": report["auto"],
        },
        "next_actions": next_actions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="workflow 初始化配置骨架")
    parser.add_argument("--workspace", default=None, help="workspace 根目录，默认当前目录")
    parser.add_argument("--action", choices=PREFLIGHT_ACTIONS, default="build-flash")
    parser.add_argument("--build-backend", choices=["auto", *BUILD_BACKENDS], default=None)
    parser.add_argument("--flash-backend", choices=["auto", *FLASH_BACKENDS], default=None)
    parser.add_argument("--dry-run", action="store_true", help="只预览将写入的内容，不落盘")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    started_at, started_ts = now_iso(), time.time()
    workspace = workspace_root(args.workspace)
    result = init_workspace(
        workspace=workspace,
        action=args.action,
        build_backend=args.build_backend,
        flash_backend=args.flash_backend,
        dry_run=args.dry_run,
    )
    result["context"] = parameter_context(provider="w1-workflow", workspace=str(workspace))
    result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
    if args.as_json:
        output_json(result)
    else:
        print(result["summary"])
        for path, values in result["details"]["preview"].items():
            print(f"  {path}: {values}")
        for item in result["details"]["missing"]:
            print(f"  ? [{item['skill']}.{item['key']}] {item['question']}")


if __name__ == "__main__":
    main()
