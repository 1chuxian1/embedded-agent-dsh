"""a5-clock 主入口：circuit_facts -> board.yaml 的 clock 段。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a5_runtime as rt  # noqa: E402

SKILL_NAME = "a5-clock"
DEFAULT_DIR = ".embedded-agent/schematic"
CLOCK_KEYS = {"hse": "hse", "lse": "lse"}


def _build_clock_section(facts: dict) -> dict:
    hse = None
    lse = None
    pll_related = []
    for pin in facts.get("pins", []):
        role = (pin.get("role") or "").lower()
        net = pin.get("net") or ""
        if role != "clock" or not net:
            continue
        upper = net.upper()
        entry = {"net": net, "pin": f"{pin.get('designator')}.{pin.get('pin')}"}
        if "HSE" in upper or "XTAL" in upper or "OSC" in upper:
            hse = hse or entry
        elif "LSE" in upper or "RTC" in upper:
            lse = lse or entry
        else:
            pll_related.append(entry)
    return {"hse": hse, "lse": lse, "pll": pll_related, "buses": []}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="a5-clock：facts -> board.yaml clock 段")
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
    record = {"board_yaml_path": str(ws / rt.STATE_DIR_NAME / "board.yaml"), "has_hse": False, "has_lse": False, "status": "failed", "error": None}

    if not facts_path.is_file():
        record["error"] = f"缺少事实报告: {facts_path}，请先运行 a2-circuit"
        rt.update_state_entry(SKILL_NAME, record, str(ws))
        print(json.dumps(rt.make_result(False, "clock", record["error"])))
        return 1

    facts = rt.load_json_file(facts_path)
    clock = _build_clock_section(facts)
    rt.save_json_file(out_dir / "clock.section.json", {"clock": clock})

    board_name = project_cfg.get("board_name") or local_cfg.get("board_name") or ws.name
    board_path = rt.write_board(ws, out_dir, board_name, facts.get("mcu", ""))

    record.update({"board_yaml_path": str(board_path), "has_hse": clock["hse"] is not None, "has_lse": clock["lse"] is not None, "status": "ok"})
    rt.update_state_entry(SKILL_NAME, record, str(ws))
    print(
        json.dumps(
            rt.make_result(
                True,
                "clock",
                f"HSE={'有' if clock['hse'] else '无'} / LSE={'有' if clock['lse'] else '无'}",
                {"board_yaml_path": str(board_path), "clock": clock},
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
