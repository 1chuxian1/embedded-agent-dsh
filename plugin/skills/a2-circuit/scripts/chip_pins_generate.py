"""a2-circuit 芯片引脚定义生成器：从网表或 CSV 生成 chip_pins.json 骨架。

用法:
    python chip_pins_generate.py --workspace <DIR> [--mcu-designator U1]
    python chip_pins_generate.py --workspace <DIR> --csv pins.csv [--designator U1]

来源说明：
- --from-netlist（默认）：取网表中引脚数最多的 U* 元件符号作为骨架——符号上的
  引脚号/引脚名即芯片定义。生成后必须人工核对补充类型与功能。
- --csv：读 CSV（列：pin,name[,type]），表头可有可无。
- SVD / SDK 头文件不含物理引脚号与引脚名（它们只描述外设与寄存器），
  因此不作为 chip_pins 来源。

生成不会覆盖已有文件；--force 才允许覆盖。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a2_runtime as rt  # noqa: E402

SKILL_NAME = "a2-circuit"
CHIP_SCHEMA_ID = "embedded-agent.chip-pins.v1"
DEFAULT_DIR = ".embedded-agent/schematic"


def _natural_key(value: str):
    import re

    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(value))]


def from_netlist(netlist: dict, mcu_designator: str = "") -> tuple[dict, list[str]]:
    components = netlist.get("components", [])
    if mcu_designator:
        comp = next((c for c in components if c.get("designator") == mcu_designator), None)
        if comp is None:
            raise ValueError(f"网表中没有位号为 {mcu_designator} 的元件")
    else:
        candidates = [c for c in components if (c.get("designator") or "X").startswith("U")]
        if not candidates:
            raise ValueError("网表中没有 U* 元件，无法识别主控；请用 --mcu-designator 指定")
        comp = max(candidates, key=lambda c: len(c.get("pins", [])))

    warnings = []
    if not comp.get("pins"):
        warnings.append(f"{comp.get('designator')} 没有任何引脚，生成的骨架为空")

    pins = [
        {
            "pin": str(p.get("pin", "")),
            "name": p.get("pin_name", "") or "",
            "type": (p.get("pin_type") or "UNKNOWN").upper(),
        }
        for p in sorted(comp.get("pins", []), key=lambda x: _natural_key(x.get("pin", "")))
    ]
    return {"designator": comp.get("designator", ""), "pins": pins}, warnings


def from_csv(csv_path: Path) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    pins: list[dict] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError(f"CSV 为空: {csv_path}")
    header = [cell.strip().lower() for cell in rows[0][:3]]
    has_header = header[:2] == ["pin", "name"]
    data_rows = rows[1:] if has_header else rows
    for idx, row in enumerate(data_rows, start=1 if has_header else 0):
        cells = [c.strip() for c in row if c.strip()]
        if not cells:
            continue
        if len(cells) < 2:
            warnings.append(f"第 {idx} 行列数不足，已跳过: {row}")
            continue
        pins.append(
            {
                "pin": cells[0],
                "name": cells[1],
                "type": (cells[2].upper() if len(cells) > 2 else "UNKNOWN"),
            }
        )
    return {"designator": "", "pins": pins}, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="chip_pins.json 生成器")
    parser.add_argument("--workspace", default="", help="工作区根目录")
    parser.add_argument("--from", dest="source", choices=["netlist", "csv"], default="netlist")
    parser.add_argument("--csv", default="", help="CSV 路径（--from csv 时必填）")
    parser.add_argument("--mcu-designator", default="", help="主控位号（缺省取引脚最多的 U*）")
    parser.add_argument("--designator", default="", help="生成的 designator（CSV 来源时用）")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 chip_pins.json")
    args = parser.parse_args(argv)

    ws = rt.workspace_root(args.workspace)
    project_cfg = rt.load_project_config(str(ws))
    local_cfg = rt.load_local_config()
    out_dir = Path(project_cfg.get("dir") or local_cfg.get("dir") or DEFAULT_DIR)
    if not out_dir.is_absolute():
        out_dir = ws / out_dir
    chip_path = out_dir / "chip_pins.json"

    try:
        if args.source == "csv":
            if not args.csv:
                print(json.dumps(rt.make_result(False, "generate", "--from csv 需要提供 --csv 路径")))
                return 1
            chip, warnings = from_csv(Path(args.csv).expanduser())
        else:
            netlist_path = out_dir / "netlist.json"
            if not netlist_path.is_file():
                print(json.dumps(rt.make_result(False, "generate", f"缺少网表: {netlist_path}，请先运行 a1-schematic")))
                return 1
            chip, warnings = from_netlist(rt.load_json_file(netlist_path), args.mcu_designator)
    except (ValueError, OSError) as exc:
        print(json.dumps(rt.make_result(False, "generate", str(exc))))
        return 1

    if args.designator:
        chip["designator"] = args.designator
    if args.mcu_designator and not args.designator:
        chip["designator"] = args.mcu_designator

    if chip_path.is_file() and not args.force:
        print(json.dumps(rt.make_result(False, "generate", f"{chip_path} 已存在（--force 覆盖），先人工核对现有定义")))
        return 1

    doc = {"schema": CHIP_SCHEMA_ID, "generated_from": args.source, **chip}
    rt.save_json_file(chip_path, doc)
    print(
        json.dumps(
            rt.make_result(
                True,
                "generate",
                f"已生成 {len(chip['pins'])} 个引脚定义（来源 {args.source}），生成后请人工核对 type 与功能",
                {"chip_pins_path": str(chip_path), "designator": chip["designator"], "pin_count": len(chip["pins"]), "warnings": warnings},
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
