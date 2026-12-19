"""b3-validate 主入口：生成代码 -> 架构 lint + 可选编译联调。

用法:
    python validate_build.py [--workspace DIR] [--project-dir firmware] [--compile]

校验规则（从 b0-standard 派生）:
    layer_include   业务层 include 越界（app 不得引 HAL/bsp/scheduler 头）
    interface_purity 抽象层接口不纯（interface/*.h 不得引芯片/HAL 头）
    bsp_boundary    驱动层边界（bsp 不得引 app/scheduler 头）
    irq_blacklist   中断黑名单（IRQHandler 内禁 HAL_Delay/printf/app_*）
    magic_number    魔法数字（.c 中裸数字字面量，0/1 除外）
    include_cycle   头文件循环依赖
    hal/ 与 build/ 目录不参与 lint（用户自备源码与编译产物，扫了全是误报）
    --compile 触发 c1-gcc 编译联调；工具链/HAL 缺失时给出指引而不报错。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import b3_runtime as rt  # noqa: E402

SKILL_NAME = "b3-validate"
DEFAULT_PROJECT_DIR = "firmware"

INCLUDE_RE = re.compile(r'#include\s+[<"]([^>"]+)[>"]')
IRQ_RE = re.compile(r"void\s+(\w*IRQHandler)\s*\(\s*void\s*\)\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.MULTILINE)
IRQ_FORBIDDEN = ("HAL_Delay", "printf", "app_")
NUMBER_RE = re.compile(r"\b(\d+)[uUlL]*\b")
HEX_RE = re.compile(r"\b0[xX][0-9A-Fa-f]+[uUlL]*\b|\b0[bB][01]+\b")

LAYER_FORBID = {
    "app": (r"stm32", r"bsp_", r"scheduler"),
    "interface": (r"stm32", r"hal", r"bsp_"),
    "bsp": (r"app_", r"scheduler"),
}


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", text)


def _layer_of(rel_path: str) -> str | None:
    parts = Path(rel_path).parts
    return parts[0] if parts and parts[0] in LAYER_FORBID else None


def _check_layer_includes(project: Path, files: list[Path], errors: list, warnings: list) -> None:
    for path in files:
        layer = _layer_of(str(path.relative_to(project)))
        if not layer:
            continue
        text = _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        for match in INCLUDE_RE.finditer(text):
            target = match.group(1)
            for pattern in LAYER_FORBID[layer]:
                if re.search(pattern, target, re.IGNORECASE):
                    errors.append(
                        {
                            "rule": "layer_include" if layer == "app" else ("interface_purity" if layer == "interface" else "bsp_boundary"),
                            "detail": f"{path.relative_to(project)}: {layer} 层 include 越界 -> {target}",
                        }
                    )
                    break


def _check_irq_blacklist(project: Path, files: list[Path], errors: list) -> None:
    for path in files:
        if path.suffix != ".c":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in IRQ_RE.finditer(text):
            body = match.group(2)
            for token in IRQ_FORBIDDEN:
                if re.search(rf"\b{re.escape(token)}\w*\s*\(", body):
                    errors.append(
                        {
                            "rule": "irq_blacklist",
                            "detail": f"{path.relative_to(project)}: {match.group(1)} 内调用 {token}（中断只投递事件）",
                        }
                    )


def _check_magic_numbers(project: Path, files: list[Path], warnings: list, limit: int = 20) -> None:
    for path in files:
        if path.suffix != ".c":
            continue
        rel = str(path.relative_to(project))
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            code = _strip_comments(stripped)
            for match in HEX_RE.finditer(code):
                warnings.append({"rule": "magic_number", "detail": f"{rel}:{lineno}: 裸十六进制/二进制字面量 {match.group(0)}，建议走 board_config.h/宏"})
                if len(warnings) >= limit:
                    return
            for match in NUMBER_RE.finditer(code):
                if int(match.group(1)) > 1:
                    warnings.append({"rule": "magic_number", "detail": f"{rel}:{lineno}: 裸数字 {match.group(1)}，建议走 board_config.h/宏"})
                    if len(warnings) >= limit:
                        return


def _check_include_cycles(project: Path, files: list[Path], errors: list) -> None:
    headers = [p for p in files if p.suffix == ".h"]
    by_name = {p.name: p for p in headers}
    graph: dict[Path, set[Path]] = {}
    for header in headers:
        text = header.read_text(encoding="utf-8", errors="replace")
        edges = set()
        for match in INCLUDE_RE.finditer(text):
            target = by_name.get(Path(match.group(1)).name)
            if target and target != header:
                edges.add(target)
        graph[header] = edges

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {node: WHITE for node in graph}

    def dfs(node: Path, stack: list[Path]) -> None:
        color[node] = GRAY
        for nxt in graph.get(node, ()):
            if color.get(nxt) == GRAY:
                cycle = " -> ".join(p.name for p in stack[stack.index(nxt):] + [nxt])
                errors.append({"rule": "include_cycle", "detail": f"头文件循环依赖: {cycle}"})
            elif color.get(nxt) == WHITE:
                stack.append(nxt)
                dfs(nxt, stack)
                stack.pop()
        color[node] = BLACK

    for node in graph:
        if color[node] == WHITE:
            dfs(node, [node])


def _check_compile(ws: Path, project: Path) -> dict:
    """可选编译联调：工具链或 HAL 缺失时返回 skipped 与指引，不报错。"""
    gcc_build = rt.SKILL_DIR.parent / "c1-gcc" / "scripts" / "gcc_build.py"
    if not gcc_build.is_file():
        return {"status": "skipped", "detail": "未找到 c1-gcc，跳过编译联调"}
    if not _compiler_available(ws):
        return {
            "status": "skipped",
            "detail": "arm-none-eabi-gcc 不可用，跳过编译联调；请安装 GNU Arm Embedded Toolchain 并在 c1-gcc/config.json 配 toolchain_path",
        }
    preset = "default"
    for action in ("configure", "build"):
        result = subprocess.run(
            [sys.executable, str(gcc_build), "--workspace", str(ws), "--project", str(project),
             "--preset", preset, action, "--json"],
            capture_output=True, text=True, timeout=600,
        )
        try:
            payload = json.loads(result.stdout)
        except (json.JSONDecodeError, ValueError):
            return {"status": "error", "detail": (result.stderr or result.stdout)[-300:] or f"{action} 无输出"}
        if payload.get("status") != "ok":
            return {"status": "error", "detail": f"{action}: {payload.get('summary', '')}"}
    return {"status": "ok", "detail": f"configure + build 通过（preset {preset}）"}


def _compiler_available(ws: Path) -> bool:
    """工具链可用性：工程级 c1-gcc.toolchain_path → c1-gcc 环境级配置 → PATH。"""
    project_root = rt.load_json_file(ws / rt.STATE_DIR_NAME / rt.PROJECT_CONFIG_FILE)
    skill_config = rt.load_json_file(rt.SKILL_DIR.parent / "c1-gcc" / "config.json")
    configured = ((project_root.get("c1-gcc") or {}).get("toolchain_path")
                  or skill_config.get("toolchain_path") or "")
    if configured:
        for part in str(configured).split(os.pathsep):
            part = part.strip()
            if not part:
                continue
            base = Path(part).expanduser()
            if (base / "arm-none-eabi-gcc.exe").is_file() or (base / "arm-none-eabi-gcc").is_file():
                return True
        return False
    try:
        probe = subprocess.run(
            ["arm-none-eabi-gcc", "--version"], capture_output=True, text=True, timeout=30
        )
    except (FileNotFoundError, OSError):
        return False
    return probe.returncode == 0


# 不参与 lint 的目录：HAL 为用户自备源码，build 为编译产物（CMake 编译器探测文件
# 也会被 rglob 扫到，先 build 再 lint 会产生大量魔法数字误报）
LINT_EXCLUDED_DIRS = ("hal", "build")


def lint_project(project: Path) -> dict:
    if not project.is_dir():
        return {"found": False, "errors": [], "warnings": []}
    files = [
        p for p in project.rglob("*")
        if p.suffix in (".c", ".h")
        and not (set(p.relative_to(project).parts) & set(LINT_EXCLUDED_DIRS))
    ]
    errors: list[dict] = []
    warnings: list[dict] = []
    _check_layer_includes(project, files, errors, warnings)
    _check_irq_blacklist(project, files, errors)
    _check_magic_numbers(project, files, warnings)
    _check_include_cycles(project, files, errors)
    return {"found": True, "errors": errors, "warnings": warnings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="b3-validate：生成代码架构校验与编译联调")
    parser.add_argument("--workspace", default="", help="工作区根目录")
    parser.add_argument("--project-dir", default="", help="工程目录（默认 firmware）")
    parser.add_argument("--compile", action="store_true", help="触发 c1-gcc 编译联调（可选）")
    args = parser.parse_args(argv)

    ws = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(ws))
    local_cfg = rt.load_local_config()
    project_dir = Path(
        args.project_dir
        or project_cfg.get("project_dir")
        or local_cfg.get("project_dir")
        or DEFAULT_PROJECT_DIR
    )
    if not project_dir.is_absolute():
        project_dir = ws / project_dir

    result = lint_project(project_dir)
    if not result["found"]:
        record = {"project_dir": str(project_dir), "validate_status": "failed", "error": "工程目录不存在"}
        rt.update_state_entry(SKILL_NAME, record, str(ws))
        print(json.dumps(rt.make_result(False, "validate", f"工程目录不存在: {project_dir}，请先运行 b1-scaffold")))
        return 1

    compile_result = _check_compile(ws, project_dir) if args.compile else None
    errors, warnings = result["errors"], result["warnings"]

    record = {
        "project_dir": str(project_dir),
        "validate_status": "passed" if not errors else "failed",
        "error_count": len(errors),
        "warning_count": len(warnings),
        "compile": compile_result,
        "error": None,
    }
    rt.update_state_entry(SKILL_NAME, record, str(ws))

    if errors:
        print(
            json.dumps(
                rt.make_result(
                    False,
                    "validate",
                    f"校验失败: {len(errors)} 个错误 / {len(warnings)} 个警告",
                    {"errors": errors[:20], "warnings": warnings[:20], "compile": compile_result},
                ),
                ensure_ascii=False,
            )
        )
        return 1

    compile_note = f"；编译联调: {compile_result['status']}（{compile_result['detail']}）" if compile_result else "（编译联调未触发，加 --compile）"
    print(
        json.dumps(
            rt.make_result(
                True,
                "validate",
                f"校验通过: 0 错误 / {len(warnings)} 警告{compile_note}",
                {"warnings": warnings[:20], "compile": compile_result},
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
