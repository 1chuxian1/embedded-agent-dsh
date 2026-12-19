"""引脚角色推断：电气拓扑传播优先，芯片定义其次，网络名语义兜底。

推断次序（电气事实优先于名字，名字只作弱线索）：
1. NC：网表无连接 → nc（verified）
2. 电源轨传播：所在网络含 power 电气引脚 → 电源域成员（derived，电源/地类别按网络名）
3. 芯片定义匹配：MCU 引脚名与芯片功能定义一致（derived，网络名双源一致时依据更强）
4. 网络名语义关键词（guessed，弱线索，可能误判）
5. 端口名规则：PA0 类端口名只表明是 GPIO 引脚（derived，不含功能语义）
6. 无线索 → unknown（guessed，进 open_questions 待人工/AI 补充）

status 三档（每条结论可证伪）：
- verified 机器可检验的电气事实（NC、拓扑确定的连接事实）
- derived  双源印证或规则推导（电气类型 + 命名、芯片定义匹配）
- guessed  纯名字语义，必须人工确认后才能升级

每条结论携带 derivation（依据链）与 refutable_by（推翻条件）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RULES_PATH = Path(__file__).resolve().parent.parent / "rules.json"

POWER_ELECTRICAL = {"POWER_IN", "POWER_OUT"}


def load_rules(path: str | Path | None = None) -> dict:
    """加载外置规则；文件缺失或损坏时报错，由调用方决定降级。"""
    rules_path = Path(path) if path else RULES_PATH
    return json.loads(rules_path.read_text(encoding="utf-8"))


def _normalize(name: str | None) -> str:
    return (name or "").upper().replace("-", "_").replace(" ", "_")


def classify_rails(all_pins: list[dict], rules: dict) -> dict[str, dict]:
    """电气拓扑：把含 power 类引脚的网络判为电源轨，类别按网络名细分。

    返回 {net: {"kind": "power"|"ground"|"rail", "evidence": [designator.pin, ...]}}。
    kind=rail 表示电气上确是电源域，但名字不足以区分电源还是地。
    """
    by_net: dict[str, list[dict]] = {}
    for pin in all_pins:
        net = pin.get("net")
        if net:
            by_net.setdefault(net, []).append(pin)

    power_re = re.compile(rules.get("power_nets", ""))
    ground_re = re.compile(rules.get("ground_nets", ""))

    rails: dict[str, dict] = {}
    for net, members in sorted(by_net.items()):
        powered = [m for m in members if (m.get("pin_type") or "").upper() in POWER_ELECTRICAL]
        if not powered:
            continue
        if ground_re.search(_normalize(net)):
            kind = "ground"
        elif power_re.search(_normalize(net)):
            kind = "power"
        else:
            kind = "rail"
        rails[net] = {
            "kind": kind,
            "evidence": [f"{m['designator']}.{m['pin']}" for m in powered],
        }
    return rails


def _match_rules(text: str, entries: list[dict]) -> tuple[str, str] | None:
    """按 rules 条目顺序匹配，返回 (role, 命中的 pattern)；不匹配返回 None。"""
    upper = _normalize(text)
    for entry in entries:
        pattern = entry.get("pattern", "")
        if pattern and re.search(pattern, upper):
            return entry.get("role", ""), pattern
    return None


def infer_pin(
    pin: dict,
    rails: dict[str, dict],
    chip_def_name: str | None,
    rules: dict,
) -> dict:
    """推断单个 MCU 引脚。

    pin: 网表侧引脚记录（designator/pin/pin_name/pin_type/net）。
    rails: classify_rails 的结果。
    chip_def_name: chip_pins.json 中该引脚的定义名（无定义时为 None）。
    返回 {role, status, derivation, refutable_by, note, question}；
    question 非空表示需要人工/AI 补充证据。
    """
    net = pin.get("net")
    if net is None:
        return {
            "role": "nc",
            "status": "verified",
            "derivation": ["网表该引脚无任何连接"],
            "refutable_by": "网表解析遗漏连接时本判定作废",
            "note": "未连接（NC）",
            "question": None,
        }

    rail = rails.get(net)

    # 1. 电源轨传播：电气类型决定的域成员资格，名字只细分电源/地
    if rail:
        if rail["kind"] == "ground":
            role = "ground"
        else:
            role = "power"
        question = None
        if rail["kind"] == "rail":
            question = f"网络 {net} 电气上是电源域，但命名无法区分电源还是地"
        return {
            "role": role,
            "status": "derived",
            "derivation": [
                f"电气类型 {pin.get('pin_type', '')} 且网络 {net} 上有 power 引脚（{', '.join(rail['evidence'])}）",
                f"网络名 {net} 归类为 {rail['kind']}",
            ],
            "refutable_by": f"若 {net} 上无 power 类引脚（电气类型提取有误）或网络名与实际域不符，本判定作废",
            "note": f"电源域成员（{rail['kind']}）",
            "question": question,
        }

    # 2. 芯片定义匹配：引脚名与芯片引脚定义一致；网络名与定义名双源一致时依据更强
    upper_net = _normalize(net)
    for text, source_label in (
        (chip_def_name, f"芯片定义引脚名 {chip_def_name}"),
        (pin.get("pin_name", ""), f"网表引脚名 {pin.get('pin_name', '')}"),
    ):
        matched = _match_rules(text or "", rules.get("chip_pin_rules", []))
        if matched:
            role, pattern = matched
            derivation = [source_label]
            if _normalize(chip_def_name or "") == upper_net and upper_net:
                derivation.append(f"网络名 {net} 与定义名一致（双源印证）")
            return {
                "role": role,
                "status": "derived",
                "derivation": derivation,
                "refutable_by": f"若芯片引脚定义 {pin['designator']}.{pin['pin']}（{chip_def_name or pin.get('pin_name', '')}）有误，本判定作废",
                "note": f"匹配芯片引脚规则 {pattern}",
                "question": None,
            }

    # 3. 网络名语义：无功能语义的端口名（PA9）不在此步抢占，见第 4 步
    matched = _match_rules(net, rules.get("net_keywords", []))
    if matched:
        role, pattern = matched
        return {
            "role": role,
            "status": "guessed",
            "derivation": [f"网络名 {net} 含关键词 {pattern}"],
            "refutable_by": f"若网络 {net} 的命名与实际功能不符，本判定作废",
            "note": "仅凭网络名语义猜测，需人工确认",
            "question": None,
        }

    # 4. 端口名规则：只表明是 GPIO 端口引脚，不承载功能语义
    for text, source_label in (
        (chip_def_name, f"芯片定义引脚名 {chip_def_name}"),
        (pin.get("pin_name", ""), f"网表引脚名 {pin.get('pin_name', '')}"),
    ):
        matched = _match_rules(text or "", rules.get("port_name_rules", []))
        if matched:
            role, pattern = matched
            return {
                "role": role,
                "status": "derived",
                "derivation": [source_label],
                "refutable_by": f"若芯片引脚定义 {pin['designator']}.{pin['pin']}（{text}）有误，本判定作废",
                "note": f"端口名规则 {pattern}",
                "question": None,
            }

    return {
        "role": "unknown",
        "status": "guessed",
        "derivation": ["无电气、芯片定义或命名线索"],
        "refutable_by": "补充芯片引脚定义或网络命名依据后重跑即可更新",
        "note": "无法推断，待人工确认",
        "question": f"引脚 {pin['designator']}.{pin['pin']}（{pin.get('pin_name', '')}）接 {net}，功能是什么？",
    }
