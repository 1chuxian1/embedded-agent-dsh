"""Altium 原理图读取器：通过 altium-monkey 解析 .SchDoc / .PrjPcb。

altium-monkey 为 AGPL-3.0 许可，属可选依赖，仅在本模块导入；缺失时抛出
ImportError，由主流程转换为"缺少依赖"错误，其余格式不受影响。
"""

from __future__ import annotations

import re
from pathlib import Path

PIN_TYPE_FALLBACK = "UNKNOWN"


def _natural_key(value: str):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(value))]


def parse(path: str) -> dict:
    from altium_monkey import AltiumDesign  # 可选依赖，缺失时由调用方捕获

    source = Path(path)
    if source.suffix.lower() == ".prjpcb":
        design = AltiumDesign.from_prjpcb(str(source))
    else:
        design = AltiumDesign.from_schdoc(str(source))
    netlist = design.to_netlist()

    warnings: list[str] = []
    components: dict[str, dict] = {}

    for comp in netlist.components:
        designator = getattr(comp, "designator", "") or ""
        if not designator:
            warnings.append("发现空位号元件，已跳过")
            continue
        components[designator] = {
            "designator": designator,
            "value": getattr(comp, "value", "") or "",
            "footprint": getattr(comp, "footprint", "") or "",
            "description": getattr(comp, "description", "") or "",
            "parameters": dict(getattr(comp, "parameters", None) or {}),
            "pins": [],
        }

    nets: list[dict] = []
    for net in netlist.nets:
        terminals = []
        for term in net.terminals:
            pin_type = getattr(getattr(term, "pin_type", None), "name", PIN_TYPE_FALLBACK)
            designator = getattr(term, "designator", "") or ""
            pin_no = str(getattr(term, "pin", ""))
            terminals.append(
                {
                    "designator": designator,
                    "pin": pin_no,
                    "pin_name": getattr(term, "pin_name", "") or "",
                    "pin_type": pin_type,
                }
            )
            comp = components.get(designator)
            if comp is not None and pin_no:
                comp["pins"].append(
                    {
                        "pin": pin_no,
                        "pin_name": getattr(term, "pin_name", "") or "",
                        "pin_type": pin_type,
                        "net": getattr(net, "name", "") or "",
                    }
                )
        terminals.sort(key=lambda item: (item["designator"], _natural_key(item["pin"])))
        nets.append(
            {
                "name": getattr(net, "name", "") or "",
                "auto_named": bool(getattr(net, "auto_named", False)),
                "terminals": terminals,
            }
        )

    _append_isolated_pins(design, components, warnings)

    for comp in components.values():
        comp["pins"].sort(key=lambda item: _natural_key(item["pin"]))
    nets.sort(key=lambda item: item["name"])

    return {
        "components": sorted(components.values(), key=lambda c: _natural_key(c["designator"])),
        "nets": nets,
        "warnings": warnings,
        "meta": {},
    }


def _append_isolated_pins(design, components: dict, warnings: list[str]) -> None:
    """补充未连接任何网络的引脚（net 置 null），保证引脚覆盖完整。"""
    connected = {name: {pin["pin"] for pin in comp["pins"]} for name, comp in components.items()}
    try:
        schdocs = design.schdocs
    except AttributeError:
        return
    for schdoc in schdocs:
        try:
            symbols = schdoc.get_components()
        except AttributeError:
            continue
        for info in symbols:
            designator = getattr(info, "designator", "") or ""
            comp = components.get(designator)
            if comp is None:
                continue
            for pin in getattr(info, "pins", []):
                pin_no = str(getattr(pin, "designator", ""))
                if not pin_no or pin_no in connected.get(designator, set()):
                    continue
                comp["pins"].append(
                    {
                        "pin": pin_no,
                        "pin_name": getattr(pin, "name", "") or "",
                        "pin_type": getattr(
                            getattr(pin, "electrical", None), "name", PIN_TYPE_FALLBACK
                        ),
                        "net": None,
                    }
                )
                connected.setdefault(designator, set()).add(pin_no)
    if not components:
        warnings.append("未解析到任何元件")
