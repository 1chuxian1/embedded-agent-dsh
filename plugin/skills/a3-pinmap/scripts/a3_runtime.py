"""a3-pinmap skill 私有运行时：配置、状态、最小 YAML 发射与 board 汇总。"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any


SKILL_DIR = Path(__file__).resolve().parent.parent
SKILL_NAME = "a3-pinmap"
STATE_DIR_NAME = ".embedded-agent"
STATE_FILE_NAME = "state.json"
PROJECT_CONFIG_FILE = "config.json"
LOCAL_CONFIG_FILE = "config.json"
BOARD_SCHEMA_ID = "embedded-agent.board.v1"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_json_file(path: str | Path) -> dict:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_json_file(path: str | Path, data: dict) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(file_path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file_path)


def load_local_config() -> dict:
    return load_json_file(SKILL_DIR / LOCAL_CONFIG_FILE)


def workspace_root(workspace: str | None = None) -> Path:
    if workspace:
        return Path(str(workspace)).expanduser().resolve()
    return Path.cwd().resolve()


def load_project_config(workspace: str | None = None) -> dict:
    config = load_json_file(workspace_root(workspace) / STATE_DIR_NAME / PROJECT_CONFIG_FILE)
    return config.get(SKILL_NAME, {})


def update_state_entry(category: str, record: dict, workspace: str | None = None) -> Path:
    ws = workspace_root(workspace)
    path = ws / STATE_DIR_NAME / STATE_FILE_NAME
    state = load_json_file(path)
    state[category] = {**record, "timestamp": record.get("timestamp") or now_iso()}
    save_json_file(path, _relativize(state, ws))
    return path


def _relativize(value: Any, workspace: Path) -> Any:
    if isinstance(value, dict):
        return {key: _relativize(item, workspace) for key, item in value.items()}
    if isinstance(value, list):
        return [_relativize(item, workspace) for item in value]
    if not isinstance(value, str) or "://" in value:
        return value
    path = Path(value).expanduser()
    if not path.is_absolute():
        return value
    try:
        return Path(os.path.relpath(path.resolve(), workspace)).as_posix()
    except ValueError:
        return value


def make_result(success=True, action="", summary="", details=None, error=None):
    result = {"status": "ok" if success else "error", "action": action, "summary": summary}
    if details:
        result["details"] = details
    if error:
        result["error"] = error
    return result


# ---- 最小 YAML 发射器（只写不读）----
_SPECIAL = re.compile(r"[:#\[\]{},&*!|>'\"%@`]")
_LOOKS_SCALAR = re.compile(r"^-?\d+(?:\.\d+)?$|^(?:true|false|null|yes|no|on|off)$", re.IGNORECASE)


def _scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if text == "":
        return '""'
    if _SPECIAL.search(text) or text.strip() != text or _LOOKS_SCALAR.match(text):
        return json.dumps(text, ensure_ascii=False)
    return text


def _emit(value: Any, indent: int, lines: list[str]) -> None:
    pad = " " * indent
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{key}:")
                _emit(item, indent + 2, lines)
            elif isinstance(item, (dict, list)):
                lines.append(f"{pad}{key}: {'{}' if isinstance(item, dict) else '[]'}")
            else:
                lines.append(f"{pad}{key}: {_scalar(item)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item:
                first = True
                for key, sub in item.items():
                    prefix = f"{pad}- " if first else f"{pad}  "
                    if isinstance(sub, (dict, list)) and sub:
                        lines.append(f"{prefix}{key}:")
                        _emit(sub, indent + 4, lines)
                    elif isinstance(sub, (dict, list)):
                        lines.append(f"{prefix}{key}: {'{}' if isinstance(sub, dict) else '[]'}")
                    else:
                        lines.append(f"{prefix}{key}: {_scalar(sub)}")
                    first = False
            else:
                lines.append(f"{pad}- {_scalar(item)}")


def dump_yaml(data: dict) -> str:
    lines: list[str] = []
    _emit(data, 0, lines)
    return "\n".join(lines) + "\n"


def assemble_board(sections_dir: Path, board_name: str, mcu: str) -> dict:
    """读取各段 JSON，汇总成 board 结构。缺段给空默认值。"""
    pins = load_json_file(sections_dir / "pins.section.json").get("pins", [])
    power = load_json_file(sections_dir / "power.section.json").get(
        "power", {"rails": [], "reset": None, "sequencing": []}
    )
    clock = load_json_file(sections_dir / "clock.section.json").get(
        "clock", {"hse": None, "lse": None, "pll": [], "buses": []}
    )
    return {
        "schema": BOARD_SCHEMA_ID,
        "board": {"name": board_name, "mcu": mcu},
        "pins": pins,
        "power": power,
        "clock": clock,
    }


def write_board(workspace: Path, sections_dir: Path, board_name: str, mcu: str) -> Path:
    board = assemble_board(sections_dir, board_name, mcu)
    path = workspace / STATE_DIR_NAME / "board.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_yaml(board), encoding="utf-8", newline="\n")
    return path
