"""a1-schematic skill 私有运行时：配置分层、状态读写、结果封装。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any


SKILL_DIR = Path(__file__).resolve().parent.parent
SKILL_NAME = "a1-schematic"
STATE_DIR_NAME = ".embedded-agent"
STATE_FILE_NAME = "state.json"
PROJECT_CONFIG_FILE = "config.json"
LOCAL_CONFIG_FILE = "config.json"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def is_missing(value: Any) -> bool:
    return value is None or value == ""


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
    if not is_missing(workspace):
        return Path(str(workspace)).expanduser().resolve()
    return Path.cwd().resolve()


def load_project_config(workspace: str | None = None) -> dict:
    config = load_json_file(workspace_root(workspace) / STATE_DIR_NAME / PROJECT_CONFIG_FILE)
    return config.get(SKILL_NAME, {})


def load_workspace_state(workspace: str | None = None) -> dict:
    return load_json_file(workspace_root(workspace) / STATE_DIR_NAME / STATE_FILE_NAME)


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


def normalize_path(value: str | None, base: str | Path | None = None) -> str:
    if is_missing(value):
        return ""
    path = Path(str(value)).expanduser()
    if base and not path.is_absolute():
        path = Path(base) / path
    return str(path.resolve()) if path.is_absolute() else str(path)


def make_result(
    success: bool = True,
    action: str = "",
    summary: str = "",
    details: dict | None = None,
    error: dict | None = None,
) -> dict:
    result = {"status": "ok" if success else "error", "action": action, "summary": summary}
    if details:
        result["details"] = details
    if error:
        result["error"] = error
    return result
