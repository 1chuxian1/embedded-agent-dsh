"""a1-schematic 主入口：解析原理图并输出 EDA 无关网表。

用法:
    python schematic_build.py [--schematic PATH] [--eda-tool altium|kicad|pdf]
                              [--workspace DIR]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a1_runtime as rt  # noqa: E402
from readers import READERS, resolve_tool  # noqa: E402

SKILL_NAME = "a1-schematic"
NETLIST_SCHEMA_ID = "embedded-agent.netlist.v1"
DEFAULT_OUTPUT_DIR = ".embedded-agent/schematic"


_REQUIRED_TOP = [
    "schema", "generator", "eda_tool", "source_file", "parse_status",
    "generated_at", "statistics", "warnings", "components", "nets",
]
_VALID_STATUS = {"success", "partial", "failed"}
_VALID_TOOL = {"altium", "kicad", "pdf"}


def _builtin_validate(doc: dict) -> list[str]:
    """不依赖 jsonschema 的结构校验，保证校验永远生效。"""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["<root>: 不是对象"]
    for key in _REQUIRED_TOP:
        if key not in doc:
            errors.append(f"<root>: 缺少字段 {key}")
    if doc.get("schema") != NETLIST_SCHEMA_ID:
        errors.append(f"schema: 期望 {NETLIST_SCHEMA_ID}")
    if doc.get("eda_tool") not in _VALID_TOOL:
        errors.append(f"eda_tool: 非法值 {doc.get('eda_tool')!r}")
    if doc.get("parse_status") not in _VALID_STATUS:
        errors.append(f"parse_status: 非法值 {doc.get('parse_status')!r}")
    stats = doc.get("statistics")
    if not isinstance(stats, dict) or not all(
        isinstance(stats.get(k), int) for k in ("component_count", "net_count", "pin_count")
    ):
        errors.append("statistics: 需含三个整数计数")
    for idx, comp in enumerate(doc.get("components") or []):
        if not isinstance(comp, dict) or not comp.get("designator"):
            errors.append(f"components/{idx}: 缺少 designator")
            continue
        for pidx, pin in enumerate(comp.get("pins") or []):
            if not isinstance(pin, dict) or "pin" not in pin or "net" not in pin:
                errors.append(f"components/{idx}/pins/{pidx}: 需含 pin 和 net（悬空为 null）")
    for idx, net in enumerate(doc.get("nets") or []):
        if not isinstance(net, dict) or "name" not in net or "terminals" not in net:
            errors.append(f"nets/{idx}: 需含 name 和 terminals")
    return errors


def _validate(doc: dict) -> list[str]:
    """内置校验 + 可选 jsonschema 增强。"""
    errors = _builtin_validate(doc)
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return errors
    schema_path = rt.SKILL_DIR / "schemas" / "netlist.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors.extend(
        f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}"
        for e in sorted(Draft202012Validator(schema).iter_errors(doc), key=lambda x: list(x.path))
    )
    return errors


def _resolve_settings(args) -> tuple[str, str, Path]:
    workspace = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(workspace))
    local_cfg = rt.load_local_config()

    schematic = args.schematic or project_cfg.get("schematic_path") or local_cfg.get("schematic_path", "")
    if schematic and not Path(schematic).is_absolute():
        schematic = rt.normalize_path(schematic, workspace)

    tool = args.eda_tool or project_cfg.get("eda_tool") or local_cfg.get("eda_tool") or ""
    if not tool and schematic:
        tool = resolve_tool(schematic)
    tool = tool or "altium"

    output_dir = project_cfg.get("output_dir") or local_cfg.get("output_dir") or DEFAULT_OUTPUT_DIR
    output_path = Path(output_dir)
    if not output_path.is_absolute():
        output_path = workspace / output_path
    return schematic, tool, output_path


def _fail(record: dict, workspace, message: str) -> int:
    """失败统一出口：清掉上一轮残留产物，写 state，返回码 1。"""
    try:
        Path(record["netlist_path"]).unlink(missing_ok=True)
    except OSError:
        pass
    record["error"] = message
    record["parse_status"] = "failed"
    rt.update_state_entry(SKILL_NAME, record, str(workspace))
    print(json.dumps(rt.make_result(False, "build", message)))
    return 1


def _write_pdf_review(doc: dict, review_path: Path) -> None:
    """PDF 输入的人工核对清单：汇总警告、缺型号元件与网络标号情况。"""
    missing_value = [c["designator"] for c in doc.get("components", []) if not c.get("value")]
    lines = [
        "# PDF 原理图人工核对清单",
        "",
        f"- 源文件：`{doc.get('source_file', '')}`",
        f"- 生成时间：{doc.get('generated_at', '')}",
        f"- 元件数：{doc.get('statistics', {}).get('component_count', 0)}，"
        f"网络标号数：{doc.get('statistics', {}).get('net_count', 0)}",
        "",
        "> PDF 没有结构化网表，本清单只汇总可直接确认的提取结果；",
        "> 引脚级连接必须对照原理图人工核对。",
        "",
    ]
    warnings = doc.get("warnings", [])
    lines.append(f"## 提取警告（{len(warnings)} 条）")
    lines.append("")
    for w in warnings:
        lines.append(f"- {w}")
    if missing_value:
        lines.append("")
        lines.append(f"## 缺型号的元件（{len(missing_value)} 个，需人工确认）")
        lines.append("")
        lines.append(", ".join(missing_value))
    lines.append("")
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="a1-schematic：原理图 -> 通用网表")
    parser.add_argument("--schematic", default="", help="原理图路径（覆盖配置，仅本次生效）")
    parser.add_argument("--eda-tool", choices=["altium", "kicad", "pdf"], default="", help="读取器类型")
    parser.add_argument("--workspace", default="", help="工作区根目录（默认当前目录）")
    args = parser.parse_args(argv)

    workspace = rt.workspace_root(args.workspace)
    schematic, tool, output_dir = _resolve_settings(args)
    netlist_path = output_dir / "netlist.json"
    state_record = {
        "netlist_path": str(netlist_path),
        "parse_status": "failed",
        "eda_tool": tool,
        "source_file": schematic,
        "component_count": 0,
        "net_count": 0,
        "pin_count": 0,
        "error": None,
    }

    if not schematic:
        return _fail(state_record, workspace, "未配置 schematic_path")
    if not Path(schematic).is_file():
        return _fail(state_record, workspace, f"原理图不存在: {schematic}")
    if tool not in READERS:
        return _fail(state_record, workspace, f"不支持的格式: {tool}")

    try:
        parsed = READERS[tool](schematic)
    except ImportError as exc:
        return _fail(state_record, workspace, f"缺少依赖: {exc}")
    except Exception as exc:  # noqa: BLE001
        return _fail(state_record, workspace, f"{type(exc).__name__}: {exc}")

    components = parsed.get("components", [])
    nets = parsed.get("nets", [])
    warnings = parsed.get("warnings", [])
    stats = {
        "component_count": len(components),
        "net_count": len(nets),
        "pin_count": sum(len(c.get("pins", [])) for c in components),
    }
    status = "success"
    if warnings or not components:
        status = "partial"

    doc = {
        "schema": NETLIST_SCHEMA_ID,
        "generator": SKILL_NAME,
        "eda_tool": tool,
        "source_file": str(Path(schematic).resolve()),
        "parse_status": status,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "statistics": stats,
        "warnings": warnings,
        "components": components,
        "nets": nets,
    }

    errors = _validate(doc)
    if errors:
        return _fail(state_record, workspace, "网表校验失败: " + "; ".join(errors[:5]))

    output_dir.mkdir(parents=True, exist_ok=True)
    rt.save_json_file(netlist_path, doc)

    review_path: Path | None = None
    if tool == "pdf":
        review_path = output_dir / "pdf_review.md"
        try:
            _write_pdf_review(doc, review_path)
        except OSError as exc:
            print(f"[a1-schematic] 核对清单生成失败: {exc}", file=sys.stderr)
            review_path = None

    state_record.update(
        {
            "netlist_path": str(netlist_path),
            "parse_status": status,
            "component_count": stats["component_count"],
            "net_count": stats["net_count"],
            "pin_count": stats["pin_count"],
            "review_path": str(review_path) if review_path else None,
            "error": None,
        }
    )
    rt.update_state_entry(SKILL_NAME, state_record, str(workspace))

    print(
        json.dumps(
            rt.make_result(
                True,
                "build",
                f"解析完成：{stats['component_count']} 元件 / {stats['net_count']} 网络",
                {
                    "netlist_path": str(netlist_path),
                    "eda_tool": tool,
                    "parse_status": status,
                    "statistics": stats,
                    "warnings": warnings[:10],
                },
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
