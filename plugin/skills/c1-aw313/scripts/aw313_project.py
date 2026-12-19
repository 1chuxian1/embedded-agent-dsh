"""扫描杰理 AW31N/AW313N Makefile SDK 工程并枚举根 Makefile 目标。"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

from aw313_runtime import (
    make_result,
    make_timing,
    now_iso,
    output_json,
    parameter_context,
    workspace_root,
)

SKIP_PARTS = {".git", ".venv", "__pycache__", "dist", "node_modules", "objs"}
TARGET_PATTERN = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\s*:")
PHONY_PATTERN = re.compile(r"^\.PHONY\s*:\s*(.+)$", re.MULTILINE)


def looks_like_sdk(root: Path) -> bool:
    """识别 SDK 根：根 Makefile + tools/utils + post_build 配置三者同时存在。"""
    if not (root / "Makefile").is_file():
        return False
    if not (root / "tools" / "utils" / "make.exe").is_file() and not (root / "tools" / "make_prompt.bat").is_file():
        return False
    post_build = root / "apps" / "app" / "post_build"
    if not post_build.is_dir():
        return False
    return any(post_build.glob("*/isd_config.ini")) or any(post_build.glob("*/download.bat"))


def scan_sdk_roots(root: Path) -> list[str]:
    candidates: set[Path] = set()
    for makefile in root.rglob("Makefile"):
        if any(part in SKIP_PARTS for part in makefile.relative_to(root).parts):
            continue
        parent = makefile.parent.resolve()
        if looks_like_sdk(parent):
            candidates.add(parent)
    return sorted(str(path) for path in candidates)


def list_targets(project: Path) -> list[str]:
    text = (project / "Makefile").read_text(encoding="utf-8", errors="replace")
    declared = set()
    for match in PHONY_PATTERN.finditer(text):
        declared.update(match.group(1).split())
    found = []
    for line in text.splitlines():
        match = TARGET_PATTERN.match(line)
        if not match:
            continue
        name = match.group(1)
        if name.startswith("clean_") or name in {"clean", "all", "PHONY", "SUFFIXES"}:
            continue
        if name not in found:
            found.append(name)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="AW313 工程发现与目标枚举")
    parser.add_argument("action", choices=["scan", "targets"], nargs="?", default="scan")
    parser.add_argument("--root", default=None, help="scan 的搜索根目录，默认 cwd")
    parser.add_argument("--project", default=None, help="targets 的 SDK 根目录")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    started_at = now_iso()
    started_ts = time.time()
    workspace = workspace_root(args.workspace)
    try:
        if args.action == "scan":
            root = Path(args.root).expanduser().resolve() if args.root else workspace
            projects = scan_sdk_roots(root)
            result = make_result(
                status="ok",
                action="scan",
                summary=f"发现 {len(projects)} 个 AW31N Makefile SDK 工程",
                details={"root": str(root), "projects": projects},
                metrics={"projects": len(projects)},
                next_actions=["存在多个工程时请显式传入 --project，不自动猜测"] if len(projects) > 1 else None,
            )
        else:
            if not args.project:
                raise ValueError("targets 需要 --project 指定 SDK 根目录")
            project = Path(args.project).expanduser().resolve()
            if not (project / "Makefile").is_file():
                raise ValueError(f"未找到根 Makefile: {project}")
            targets = list_targets(project)
            result = make_result(
                status="ok",
                action="targets",
                summary=f"枚举到 {len(targets)} 个构建目标",
                details={"project": str(project), "targets": targets, "default_target": "aw31n_transfer"},
                metrics={"targets": len(targets)},
            )
    except (ValueError, OSError) as exc:
        result = make_result(
            status="error",
            action=args.action,
            summary=str(exc),
            context=parameter_context(provider="c1-aw313", workspace=str(workspace)),
            error={"code": "invalid_project", "message": str(exc)},
        )

    result["context"] = parameter_context(provider="c1-aw313", workspace=str(workspace))
    result["timing"] = make_timing(started_at, (time.time() - started_ts) * 1000)
    if args.as_json:
        output_json(result)
    else:
        print(result["summary"])
        for line in result.get("details", {}).get("projects", []) or result.get("details", {}).get("targets", []):
            print(f"  - {line}")
        if result["status"] == "error":
            sys.exit(1)


if __name__ == "__main__":
    main()
