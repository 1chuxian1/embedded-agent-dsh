"""a2-circuit 主入口：网表 × 芯片引脚定义 -> 硬件事实报告。

用法:
    python circuit_build.py [--workspace DIR]

输入: .embedded-agent/schematic/netlist.json
      .embedded-agent/schematic/chip_pins.json（手动维护的芯片引脚定义）
      a2-circuit/rules.json（外置推断规则，用户可改）
输出: .embedded-agent/schematic/circuit_facts.json
      .embedded-agent/schematic/open_questions.json（待人工/AI 补充的判定）
      .embedded-agent/state.json 的 a2-circuit 字段
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a2_runtime as rt  # noqa: E402
import pin_conflict  # noqa: E402
import pin_infer  # noqa: E402

SKILL_NAME = "a2-circuit"
FACTS_SCHEMA_ID = "embedded-agent.circuit_facts.v1"
DEFAULT_DIR = ".embedded-agent/schematic"


_REQUIRED_TOP = [
    "schema", "generator", "source_netlist", "mcu", "generated_at",
    "verified_pin_count", "nc_pin_count", "pin_count", "pins", "conflicts",
    "warnings", "open_questions",
]
_VALID_STATUS = {"verified", "derived", "guessed"}


def _builtin_validate(doc: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["<root>: 不是对象"]
    for key in _REQUIRED_TOP:
        if key not in doc:
            errors.append(f"<root>: 缺少字段 {key}")
    if doc.get("schema") != FACTS_SCHEMA_ID:
        errors.append(f"schema: 期望 {FACTS_SCHEMA_ID}")
    for idx, pin in enumerate(doc.get("pins") or []):
        if not isinstance(pin, dict):
            errors.append(f"pins/{idx}: 不是对象")
            continue
        for key in ("designator", "pin", "net", "role", "status", "derivation", "refutable_by"):
            if key not in pin:
                errors.append(f"pins/{idx}: 缺少字段 {key}")
        if pin.get("status") not in _VALID_STATUS:
            errors.append(f"pins/{idx}: status 非法值 {pin.get('status')!r}")
        if not isinstance(pin.get("derivation"), list):
            errors.append(f"pins/{idx}: derivation 需为字符串数组")
    for idx, item in enumerate(doc.get("conflicts") or []):
        if not isinstance(item, dict) or "severity" not in item or "kind" not in item:
            errors.append(f"conflicts/{idx}: 需含 severity 和 kind")
    for idx, item in enumerate(doc.get("open_questions") or []):
        if not isinstance(item, dict) or "question" not in item:
            errors.append(f"open_questions/{idx}: 需含 question")
    return errors


def _validate(doc: dict) -> list[str]:
    errors = _builtin_validate(doc)
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return errors
    schema_path = rt.SKILL_DIR / "schemas" / "circuit_facts.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors.extend(
        f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}"
        for e in sorted(Draft202012Validator(schema).iter_errors(doc), key=lambda x: list(x.path))
    )
    return errors


def _build_pin_index(netlist: dict) -> dict:
    """按 (位号, 引脚号) 建索引，保留每引脚的网络与电气类型。"""
    index: dict[tuple[str, str], dict] = {}
    for comp in netlist.get("components", []):
        designator = comp.get("designator", "")
        for pin in comp.get("pins", []):
            index[(designator, str(pin.get("pin", "")))] = {
                "designator": designator,
                "pin": str(pin.get("pin", "")),
                "pin_name": pin.get("pin_name", ""),
                "pin_type": pin.get("pin_type", ""),
                "net": pin.get("net"),
            }
    return index


def _coverage_gate(
    netlist: dict, chip_pins: dict, rules: dict
) -> tuple[list[dict], list[dict], list[dict]]:
    """覆盖门禁：芯片定义的每个引脚都要有记录（连不到标 nc）。

    返回 (pins, warnings, open_questions)。
    """
    index = _build_pin_index(netlist)
    all_pins = list(index.values())
    rails = pin_infer.classify_rails(all_pins, rules)

    mcu = chip_pins.get("designator", "")
    chip_defs = {str(p.get("pin", "")): p.get("name", "") for p in chip_pins.get("pins", [])}

    pins: list[dict] = []
    warnings: list[dict] = []
    open_questions: list[dict] = []

    for number, chip_name in sorted(chip_defs.items(), key=lambda kv: (len(kv[0]), kv[0])):
        found = index.get((mcu, number))
        if found is None:
            pins.append(
                {
                    "designator": mcu,
                    "pin": number,
                    "pin_name": chip_name,
                    "pin_type": "",
                    "net": None,
                    "role": "nc",
                    "status": "verified",
                    "derivation": ["覆盖门禁：芯片定义存在但网表未出现"],
                    "refutable_by": "网表解析遗漏该引脚时本判定作废",
                    "note": "芯片定义存在但网表未出现，按 NC 处理",
                }
            )
            warnings.append(
                {"severity": "info", "kind": "chip_pin_absent", "detail": f"{mcu}.{number} 未在网表中出现"}
            )
            continue
        inference = pin_infer.infer_pin(found, rails, chip_name, rules)
        pins.append({**found, **inference})
        if inference.get("question"):
            open_questions.append(
                {
                    "designator": mcu,
                    "pin": number,
                    "net": found.get("net"),
                    "current_role": inference["role"],
                    "question": inference["question"],
                    "needed_evidence": "补充 chip_pins.json 中该引脚的定义名或确认网络命名",
                }
            )

    # 网表里出现、但芯片定义没覆盖的引脚
    for (designator, number), pin in index.items():
        if designator == mcu and number not in chip_defs:
            inference = pin_infer.infer_pin(pin, rails, None, rules)
            pins.append({**pin, **inference})
            warnings.append(
                {"severity": "warning", "kind": "chip_pin_undefined", "detail": f"{designator}.{number} 网表有但 chip_pins 未定义"}
            )
            if inference.get("question"):
                open_questions.append(
                    {
                        "designator": designator,
                        "pin": number,
                        "net": pin.get("net"),
                        "current_role": inference["role"],
                        "question": inference["question"],
                        "needed_evidence": "chip_pins.json 缺少该引脚定义，请补充",
                    }
                )
    return pins, warnings, open_questions


def _fail(record: dict, workspace, message: str) -> int:
    """失败统一出口：清掉上一轮残留产物，写 state，返回码 1。"""
    try:
        Path(record["facts_path"]).unlink(missing_ok=True)
    except OSError:
        pass
    record["error"] = message
    record["verify_status"] = "failed"
    rt.update_state_entry(SKILL_NAME, record, str(workspace))
    print(json.dumps(rt.make_result(False, "verify", message)))
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="a2-circuit：网表 -> 硬件事实")
    parser.add_argument("--config", default="", help="项目 config.json（只读）")
    parser.add_argument("--workspace", default="", help="工作区根目录")
    parser.add_argument("--dir", default="", help="产物目录（默认 .embedded-agent/schematic）")
    args = parser.parse_args(argv)

    workspace = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(workspace))
    local_cfg = rt.load_local_config()
    out_dir = Path(args.dir or project_cfg.get("dir") or local_cfg.get("dir") or DEFAULT_DIR)
    if not out_dir.is_absolute():
        out_dir = workspace / out_dir

    netlist_path = out_dir / "netlist.json"
    chip_path = Path(project_cfg.get("chip_pins") or local_cfg.get("chip_pins") or "").expanduser()
    if not str(chip_path) or not chip_path.is_absolute():
        chip_path = workspace / (project_cfg.get("chip_pins") or local_cfg.get("chip_pins") or (out_dir / "chip_pins.json"))

    record = {
        "facts_path": str(out_dir / "circuit_facts.json"),
        "verify_status": "failed",
        "verified_pin_count": 0,
        "nc_pin_count": 0,
        "conflict_count": 0,
        "warning_count": 0,
        "error": None,
    }

    if not netlist_path.is_file():
        return _fail(record, workspace, f"缺少网表: {netlist_path}，请先运行 a1-schematic")
    if not chip_path.is_file():
        return _fail(record, workspace, f"缺少芯片引脚定义: {chip_path}（手动维护）")

    try:
        rules = pin_infer.load_rules()
    except (OSError, ValueError) as exc:
        return _fail(record, workspace, f"推断规则加载失败（{rt.SKILL_DIR / 'rules.json'}）: {exc}")

    netlist = rt.load_json_file(netlist_path)
    chip_pins = rt.load_json_file(chip_path)

    pins, warnings, open_questions = _coverage_gate(netlist, chip_pins, rules)
    mcu = chip_pins.get("designator", "")
    rails = pin_infer.classify_rails(_build_pin_index(netlist).values(), rules)
    conflicts = pin_conflict.detect(pins, rails, mcu)
    conflicts += pin_conflict.detect_chip_pin_duplicates(chip_pins)
    conflicts += pin_conflict.detect_net_role_conflicts(pins)
    nc_count = sum(1 for p in pins if p.get("net") is None)
    verified_count = sum(1 for p in pins if p.get("status") == "verified")
    error_conflicts = [c for c in conflicts if c["severity"] == "error"]

    facts = {
        "schema": FACTS_SCHEMA_ID,
        "generator": SKILL_NAME,
        "source_netlist": str(netlist_path),
        "mcu": mcu,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "verified_pin_count": verified_count,
        "nc_pin_count": nc_count,
        "pin_count": len(pins),
        "pins": pins,
        "conflicts": conflicts,
        "warnings": warnings,
        "open_questions": open_questions,
    }

    errors = _validate(facts)
    if errors:
        return _fail(record, workspace, "事实报告校验失败: " + "; ".join(errors[:5]))

    out_dir.mkdir(parents=True, exist_ok=True)
    rt.save_json_file(out_dir / "circuit_facts.json", facts)
    rt.save_json_file(out_dir / "open_questions.json", {"questions": open_questions})

    status = "partial" if (error_conflicts or warnings) else "success"
    record.update(
        {
            "facts_path": str(out_dir / "circuit_facts.json"),
            "verify_status": status,
            "verified_pin_count": verified_count,
            "nc_pin_count": nc_count,
            "conflict_count": len(error_conflicts),
            "warning_count": len(conflicts) + len(warnings),
            "open_question_count": len(open_questions),
            "error": None,
        }
    )
    rt.update_state_entry(SKILL_NAME, record, str(workspace))
    print(
        json.dumps(
            rt.make_result(
                True,
                "verify",
                f"核验完成：{len(pins)} 引脚（{verified_count} verified）/ {nc_count} NC / {len(error_conflicts)} 冲突 / {len(open_questions)} 待确认",
                {
                    "facts_path": str(out_dir / "circuit_facts.json"),
                    "verify_status": status,
                    "conflicts": conflicts[:10],
                    "warnings": warnings[:10],
                    "open_questions": open_questions[:10],
                },
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
