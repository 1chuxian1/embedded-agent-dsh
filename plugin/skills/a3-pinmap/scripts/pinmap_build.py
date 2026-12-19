"""a3-pinmap 主入口：circuit_facts -> board.yaml 的 pins 段。

读取 .embedded-agent/schematic/circuit_facts.json，生成 pins 段并汇总 board.yaml。
a4/a5 可各自写 power/clock 段后再次汇总。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a3_runtime as rt  # noqa: E402

SKILL_NAME = "a3-pinmap"
DEFAULT_DIR = ".embedded-agent/schematic"


def _build_pins_section(facts: dict) -> list[dict]:
    pins = []
    for pin in facts.get("pins", []):
        pins.append(
            {
                "designator": pin.get("designator", ""),
                "pin": pin.get("pin", ""),
                "name": pin.get("pin_name", ""),
                "net": pin.get("net"),
                "role": pin.get("role", "unknown"),
                "status": pin.get("status", "unknown"),
            }
        )
    return pins


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="a3-pinmap：facts -> board.yaml pins 段")
    parser.add_argument("--workspace", default="", help="工作区根目录")
    parser.add_argument("--dir", default="", help="产物目录")
    args = parser.parse_args(argv)

    ws = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(ws))
    local_cfg = rt.load_local_config()
    out_dir = Path(args.dir or project_cfg.get("dir") or local_cfg.get("dir") or DEFAULT_DIR)
    if not out_dir.is_absolute():
        out_dir = ws / out_dir

    facts_path = out_dir / "circuit_facts.json"
    record = {"board_yaml_path": str(ws / rt.STATE_DIR_NAME / "board.yaml"), "pins_written": 0, "status": "failed", "error": None}

    if not facts_path.is_file():
        record["error"] = f"缺少事实报告: {facts_path}，请先运行 a2-circuit"
        rt.update_state_entry(SKILL_NAME, record, str(ws))
        print(json.dumps(rt.make_result(False, "pinmap", record["error"])))
        return 1

    facts = rt.load_json_file(facts_path)
    pins = _build_pins_section(facts)
    rt.save_json_file(out_dir / "pins.section.json", {"pins": pins})

    excel_path: Path | None = out_dir / "pin_map.xlsx"
    try:
        from excel_export import export_pin_map

        ok, reason = export_pin_map(pins, excel_path)
        if not ok:
            print(f"[a3-pinmap] {reason}", file=sys.stderr)
            excel_path = None
    except Exception as exc:  # noqa: BLE001
        print(f"[a3-pinmap] Excel 导出失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        excel_path = None

    board_name = project_cfg.get("board_name") or local_cfg.get("board_name") or ws.name
    mcu = facts.get("mcu", "")
    board_path = rt.write_board(ws, out_dir, board_name, mcu)

    record.update({"board_yaml_path": str(board_path), "pins_written": len(pins), "status": "ok"})
    rt.update_state_entry(SKILL_NAME, record, str(ws))
    print(
        json.dumps(
            rt.make_result(
                True,
                "pinmap",
                f"已写入 {len(pins)} 个引脚到 board.yaml",
                {
                    "board_yaml_path": str(board_path),
                    "pins_written": len(pins),
                    "excel_path": str(excel_path) if excel_path else None,
                },
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
