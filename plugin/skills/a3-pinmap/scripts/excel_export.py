"""a3-pinmap Excel 导出：把引脚段写为 pin_map.xlsx（openpyxl 可选依赖）。"""

from __future__ import annotations

from pathlib import Path


HEADERS = ["引脚号", "引脚名", "网络", "角色", "证据等级"]
STATUS_FILL = {
    "verified": "C6EFCE",
    "derived": "FFEB9C",
    "guessed": "FCD5B4",
    "unknown": "D9D9D9",
    "nc": "BFBFBF",
}


def export_pin_map(pins: list[dict], path: Path) -> tuple[bool, str | None]:
    """成功返回 (True, None)；openpyxl 缺失返回 (False, 原因)，不影响主流程。"""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import PatternFill
    except ImportError as exc:
        return False, f"openpyxl 未安装，Excel 导出跳过: {exc}"

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "pin_map"
    sheet.append(HEADERS)
    for pin in pins:
        sheet.append(
            [
                str(pin.get("pin", "")),
                pin.get("name", ""),
                pin.get("net") if pin.get("net") is not None else "NC",
                pin.get("role", ""),
                pin.get("status", ""),
            ]
        )
        fill = STATUS_FILL.get(pin.get("status", ""))
        if fill:
            for cell in sheet[sheet.max_row]:
                cell.fill = PatternFill(start_color=fill, end_color=fill, fill_type="solid")
    sheet.column_dimensions["A"].width = 10
    sheet.column_dimensions["B"].width = 18
    sheet.column_dimensions["C"].width = 22
    sheet.column_dimensions["D"].width = 12
    sheet.column_dimensions["E"].width = 12
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return True, None
