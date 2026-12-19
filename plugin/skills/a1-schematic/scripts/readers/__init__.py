"""原理图读取器注册表。每个 reader 暴露 parse(path) -> dict。

统一返回结构：
{
  "components": [...],
  "nets": [...],
  "warnings": [...],
  "meta": {...}   # 可选，PDF 输入时的置信度等
}
"""

from __future__ import annotations

from . import altium, kicad, pdf

READERS = {
    "altium": altium.parse,
    "kicad": kicad.parse,
    "pdf": pdf.parse,
}

EXTENSION_TO_TOOL = {
    ".schdoc": "altium",
    ".prjpcb": "altium",
    ".kicad_sch": "kicad",
    ".sch": "kicad",
    ".pdf": "pdf",
}


def resolve_tool(path: str) -> str:
    """按扩展名推断读取器；无法识别时回退 altium。"""
    from pathlib import Path

    return EXTENSION_TO_TOOL.get(Path(path).suffix.lower(), "altium")
