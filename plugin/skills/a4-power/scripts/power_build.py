"""a4-power 主入口：circuit_facts -> board.yaml 的 power 段。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a4_runtime as rt  # noqa: E402

SKILL_NAME = "a4-power"
DEFAULT_DIR = ".embedded-agent/schematic"
RAIL_ROLES = {"power"}
RESET_KEY = "reset"


def _build_power_section(facts: dict) -> dict:
    rails: dict[str, dict] = {}
    reset = None
    for pin in facts.get("pins", []):
        role = (pin.get("role") or "").lower()
        net = pin.get("net")
        if not net:
            continue
        if role == "power" and net.upper() not in rails:
            rails[net.upper()] = {"net": net, "source": "inferred", "pins": []}
        if role == "power":
            rails[net.upper()]["pins"].append(f"{pin.get('designator')}.{pin.get('pin')}")
        if role == RESET_KEY and reset is None:
            reset = {"net": net, "pin": f"{pin.get('designator')}.{pin.get('pin')}"}
    return {
        "rails": sorted(rails.values(), key=lambda r: r["net"]),
        "reset": reset,
        "sequencing": [],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="a4-power：facts -> board.yaml power 段")
    parser.add_argument("--workspace", default="")
    parser.add_argument("--dir", default="")
    args = parser.parse_args(argv)

    ws = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(ws))
    local_cfg = rt.load_local_config()
    out_dir = Path(args.dir or project_cfg.get("dir") or local_cfg.get("dir") or DEFAULT_DIR)
    if not out_dir.is_absolute():
        out_dir = ws / out_dir

    facts_path = out_dir / "circuit_facts.json"
    record = {"board_yaml_path": str(ws / rt.STATE_DIR_NAME / "board.yaml"), "rails": 0, "status": "failed", "error": None}

    if not facts_path.is_file():
        record["error"] = f"缺少事实报告: {facts_path}，请先运行 a2-circuit"
        rt.update_state_entry(SKILL_NAME, record, str(ws))
        print(json.dumps(rt.make_result(False, "power", record["error"])))
        return 1

    facts = rt.load_json_file(facts_path)
    power = _build_power_section(facts)
    rt.save_json_file(out_dir / "power.section.json", {"power": power})

    board_name = project_cfg.get("board_name") or local_cfg.get("board_name") or ws.name
    board_path = rt.write_board(ws, out_dir, board_name, facts.get("mcu", ""))

    record.update({"board_yaml_path": str(board_path), "rails": len(power["rails"]), "status": "ok"})
    rt.update_state_entry(SKILL_NAME, record, str(ws))
    print(
        json.dumps(
            rt.make_result(
                True,
                "power",
                f"已写入 {len(power['rails'])} 条电源轨",
                {"board_yaml_path": str(board_path), "rails": len(power["rails"]), "reset": power["reset"]},
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
