"""PDF 原理图读取器：基于文字层做推断式提取，输出带置信度的网表。

PDF 没有结构化网表，只能从文字层 + 坐标推断。本实现只做可靠的
低层提取：位号、网络标号、疑似引脚簇，不臆造连线；引脚级连接交由
人工核对（低置信度写入 warnings 并附带 confidence）。
依赖 pdfplumber（可选），缺失时抛 ImportError。
"""

from __future__ import annotations

import re
from pathlib import Path

DESIGNATOR_RE = re.compile(r"^(?:U|IC|R|C|L|Q|D|J|P|K|SW|Y|X|FB|LED|TP|CN|CON)\d{1,4}$", re.IGNORECASE)
RAIL_RE = re.compile(
    r"^(?:VCC|VDD|VSS|GND|AGND|DGND|VBAT|VDDA|VDDIO|\+?\d+V\d*|\+3V3|\+5V|3V3|5V0)$"
)
PORT_PIN_RE = re.compile(r"^P[A-HK][0-9]{1,2}$")
PURE_ALPHA_RE = re.compile(r"^[A-Z]{2,16}$")
UNDERSCORE_RE = re.compile(r"^[A-Z0-9]+(?:_[A-Z0-9]+)+$")


def _looks_like_net(token: str) -> bool:
    """收紧网络名候选：排除 STM32F103 这类元件型号（字母数字混合且非端口格式）。"""
    upper = token.upper()
    return bool(
        RAIL_RE.match(upper)
        or PORT_PIN_RE.match(upper)
        or PURE_ALPHA_RE.match(upper)
        or UNDERSCORE_RE.match(upper)
    )


def _require_pdfplumber():
    try:
        import pdfplumber  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 依赖缺失路径
        raise ImportError("PDF 解析需要 pdfplumber，请先 pip install pdfplumber") from exc


def extract_words(path: str) -> list[dict]:
    """抽取文字层词元（text + 坐标），供 parse_from_words 复用与单测。"""
    _require_pdfplumber()
    import pdfplumber

    words: list[dict] = []
    with pdfplumber.open(path) as pdf:
        for page_no, page in enumerate(pdf.pages, start=1):
            for word in page.extract_words(use_text_flow=False, keep_blank_chars=False):
                words.append(
                    {
                        "text": word.get("text", ""),
                        "x0": float(word.get("x0", 0.0)),
                        "x1": float(word.get("x1", 0.0)),
                        "top": float(word.get("top", 0.0)),
                        "page": page_no,
                    }
                )
    return words


def parse_from_words(words: list[dict]) -> dict:
    """从词元推断元件与网络标号；连线不臆造，置信度统一偏低。"""
    components: dict[str, dict] = {}
    nets: dict[str, dict] = {}
    warnings: list[str] = []

    for word in words:
        token = (word.get("text") or "").strip().strip(".,;:")
        if not token:
            continue
        if DESIGNATOR_RE.match(token):
            components.setdefault(
                token.upper(),
                {
                    "designator": token.upper(),
                    "value": "",
                    "footprint": "",
                    "description": "",
                    "parameters": {"source": "pdf-text"},
                    "pins": [],
                },
            )
            continue
        if _looks_like_net(token):
            nets.setdefault(token, {"name": token, "auto_named": False, "terminals": []})

    for comp in components.values():
        if not comp["value"]:
            warnings.append(f"{comp['designator']}：PDF 未提取到型号，需人工确认")

    if components and not nets:
        warnings.append("PDF 未识别到网络标号：引脚级连接需人工核对原理图")
    if not components:
        warnings.append("PDF 未识别到元件位号：可能为纯图形扫描件或文字层缺失")

    return {
        "components": sorted(components.values(), key=lambda c: c["designator"]),
        "nets": sorted(nets.values(), key=lambda n: n["name"]),
        "warnings": warnings,
        "meta": {
            "source_format": "pdf",
            "confidence": 0.5 if components else 0.0,
            "word_count": len(words),
        },
    }


def parse(path: str) -> dict:
    if Path(path).suffix.lower() != ".pdf":
        raise ValueError(f"不是 PDF 文件: {path}")
    return parse_from_words(extract_words(path))
