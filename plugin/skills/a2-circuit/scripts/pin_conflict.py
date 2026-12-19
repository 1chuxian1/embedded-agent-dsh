"""冲突检测：电路不变量校验，辅以名字级弱检查。

不变量（基于电气类型，机器可检验）：
- 单驱动：同一网络 ≥2 个 output 类引脚同时驱动 → error
- 电源特征缺失：芯片定义的电源类引脚，所在网络却无 power 电气引脚 → warning
名字级弱检查（不作硬冲突）：
- 电源引脚接到地网络、复位悬空 → warning
- 互斥角色对共网 → info（仅提示复用意图，供人工确认）

只记录冲突，不修改网表；severity 取 error / warning / info。
"""

from __future__ import annotations

import json
from pathlib import Path

RULES_PATH = Path(__file__).resolve().parent.parent / "rules.json"

DRIVE_OUTPUT_TYPES = {"OUTPUT"}
POWER_ELECTRICAL = {"POWER_IN", "POWER_OUT"}
POWER_NAME_HINTS = ("VCC", "VDD", "VBAT", "VDDA", "VDDIO")
GROUND_NAME_HINTS = ("GND", "AGND", "DGND", "VSS")


def _load_mutex_pairs() -> list[frozenset]:
    try:
        rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [frozenset(pair) for pair in rules.get("mutex_role_pairs", [])]


def detect_single_driver(pins: list[dict]) -> list[dict]:
    """单驱动不变量：同一网络 ≥2 个 output 类引脚 → error；≥2 个三态 → info。"""
    by_net: dict[str, list[dict]] = {}
    for pin in pins:
        net = pin.get("net")
        if not net:
            continue
        by_net.setdefault(net, []).append(pin)

    conflicts: list[dict] = []
    for net, members in sorted(by_net.items()):
        outputs = [m for m in members if (m.get("pin_type") or "").upper() in DRIVE_OUTPUT_TYPES]
        tri = [m for m in members if (m.get("pin_type") or "").upper() == "TRI_STATE"]
        if len(outputs) >= 2:
            who = ", ".join(f"{m['designator']}.{m['pin']}" for m in outputs)
            conflicts.append(
                {
                    "severity": "error",
                    "kind": "single_driver_violation",
                    "detail": f"网络 {net} 上有 {len(outputs)} 个 output 引脚同时驱动（{who}）",
                }
            )
        elif len(tri) >= 2:
            who = ", ".join(f"{m['designator']}.{m['pin']}" for m in tri)
            conflicts.append(
                {
                    "severity": "info",
                    "kind": "tri_state_shared_bus",
                    "detail": f"网络 {net} 上有 {len(tri)} 个三态引脚（{who}），确认是总线复用而非冲突",
                }
            )
    return conflicts


def detect_missing_power_signature(
    pins: list[dict], rails: dict[str, dict], mcu: str
) -> list[dict]:
    """电源特征不变量：MCU 的 power 类引脚所在网络没有任何 power 电气引脚。"""
    conflicts: list[dict] = []
    for pin in pins:
        if pin.get("designator") != mcu:
            continue
        if (pin.get("pin_type") or "").upper() not in POWER_ELECTRICAL:
            continue
        net = pin.get("net")
        if net and net not in rails:
            conflicts.append(
                {
                    "severity": "warning",
                    "kind": "power_pin_missing_rail",
                    "detail": f"{mcu}.{pin['pin']}（{pin.get('pin_name', '')}）电源类引脚所在网络 {net} 无 power 电气特征，检查电气类型提取或供电设计",
                }
            )
    return conflicts


def detect_power_ground_conflict(pins: list[dict], mcu: str) -> list[dict]:
    """名字级：MCU 电源类引脚接到地命名网络。"""
    conflicts: list[dict] = []
    for pin in pins:
        if pin.get("designator") != mcu:
            continue
        net = pin.get("net")
        if net is None:
            continue
        pin_name = (pin.get("pin_name") or "").upper()
        is_power_pin = (pin.get("pin_type") or "").upper() in POWER_ELECTRICAL or any(
            k in pin_name for k in POWER_NAME_HINTS
        )
        if is_power_pin and any(k in net.upper() for k in GROUND_NAME_HINTS):
            conflicts.append(
                {
                    "severity": "warning",
                    "kind": "power_ground_conflict",
                    "detail": f"{mcu}.{pin['pin']} 电源引脚接到地网络 {net}",
                }
            )
    return conflicts


def detect_reset_floating(pins: list[dict], mcu: str) -> list[dict]:
    """复位引脚悬空（MCU 侧）。"""
    conflicts: list[dict] = []
    for pin in pins:
        if pin.get("designator") != mcu:
            continue
        pin_name = (pin.get("pin_name") or "").upper()
        if ("RST" in pin_name or "RESET" in pin_name) and pin.get("net") is None:
            conflicts.append(
                {
                    "severity": "warning",
                    "kind": "reset_floating",
                    "detail": f"{mcu}.{pin['pin']} 复位引脚悬空",
                }
            )
    return conflicts


def detect_net_role_conflicts(pins: list[dict]) -> list[dict]:
    """互斥角色对共网 → info 级提示（弱检查，非硬冲突）。"""
    mutex_pairs = _load_mutex_pairs()
    by_net: dict[str, set] = {}
    for pin in pins:
        net = pin.get("net")
        role = pin.get("role")
        if not net or not role or role in ("nc", "power", "ground", "reset", "clock", "unknown"):
            continue
        by_net.setdefault(net, set()).add(role)
    conflicts: list[dict] = []
    for net, roles in sorted(by_net.items()):
        for pair in mutex_pairs:
            if pair <= roles:
                conflicts.append(
                    {
                        "severity": "info",
                        "kind": "net_role_conflict",
                        "detail": f"网络 {net} 同时承载互斥角色 {sorted(roles)}，请确认复用意图",
                    }
                )
                break
    return conflicts


def detect_chip_pin_duplicates(chip_pins: dict) -> list[dict]:
    """芯片定义中同一引脚号出现多次 → 警告。"""
    seen: dict[str, int] = {}
    for entry in chip_pins.get("pins", []):
        number = str(entry.get("pin", ""))
        seen[number] = seen.get(number, 0) + 1
    return [
        {
            "severity": "warning",
            "kind": "chip_pin_duplicate",
            "detail": f"芯片定义中引脚 {number} 出现 {count} 次",
        }
        for number, count in sorted(seen.items())
        if count > 1
    ]


def detect(pins: list[dict], rails: dict[str, dict], mcu: str) -> list[dict]:
    """汇总全部冲突：不变量优先，名字级弱检查随后。"""
    conflicts: list[dict] = []
    conflicts.extend(detect_single_driver(pins))
    conflicts.extend(detect_missing_power_signature(pins, rails, mcu))
    conflicts.extend(detect_power_ground_conflict(pins, mcu))
    conflicts.extend(detect_reset_floating(pins, mcu))
    return conflicts
