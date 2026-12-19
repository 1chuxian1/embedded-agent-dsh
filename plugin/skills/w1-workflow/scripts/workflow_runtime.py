"""w1-workflow skill 私有运行时工具。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


STATE_DIR_NAME = ".embedded-agent"
STATE_FILE_NAME = "state.json"
PROJECT_CONFIG_FILE_NAME = "config.json"
SKILL_NAME = "w1-workflow"
LEGACY_WORKFLOW_KEYS = {"preferred_build", "preferred_flash", "preferred_debug", "preferred_observe"}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def default_config_path(script_file: str) -> Path:
    return Path(script_file).resolve().parents[1] / "config.json"


def load_local_config(script_file: str | None = None) -> dict:
    """加载 workflow/config.json（环境级配置）- workflow 基本为空或只有扩展位

    路径：当前脚本所在 skill 目录下的 config.json
    """
    if script_file is None:
        import inspect
        frame = inspect.currentframe()
        if frame and frame.f_back:
            script_file = frame.f_back.f_globals.get("__file__", "")
        if not script_file:
            return {}
    config_path = default_config_path(script_file)
    return load_json_file(config_path)


def save_local_config(data: dict, script_file: str | None = None) -> Path | None:
    """保存环境级配置到 workflow/config.json"""
    if script_file is None:
        import inspect
        frame = inspect.currentframe()
        if frame and frame.f_back:
            script_file = frame.f_back.f_globals.get("__file__", "")
        if not script_file:
            return None
    config_path = default_config_path(script_file)
    existing = load_json_file(config_path)
    existing.update(data)
    save_json_file(config_path, existing)
    return config_path


def load_project_config(workspace: str | None = None) -> dict:
    """从 workspace/.embedded-agent/config.json 读取 workflow 的工程级配置

    参数: workspace - 工作区路径，None 时使用 cwd
    返回: config["w1-workflow"] 部分
    """
    ws = workspace_root(workspace)
    config_file = ws / STATE_DIR_NAME / PROJECT_CONFIG_FILE_NAME
    data = load_json_file(config_file)
    return data.get(SKILL_NAME, {})


def save_project_config(workspace: str | None = None, values: dict | None = None) -> Path | None:
    """写回 workflow 工程级配置到 .embedded-agent/config.json

    - 只更新 workflow 部分，不覆盖其他 skill 的配置
    - 目录不存在时自动创建 .embedded-agent/
    """
    if values is None:
        values = {}
    ws = workspace_root(workspace)
    config_file = ws / STATE_DIR_NAME / PROJECT_CONFIG_FILE_NAME
    data = load_json_file(config_file)
    data[SKILL_NAME] = {**(data.get(SKILL_NAME, {})), **values}
    save_json_file(config_file, data)
    return config_file


def load_full_project_config(workspace: str | None = None) -> dict:
    """读取完整的 .embedded-agent/config.json（workflow 需要读取其他 skill 的配置）"""
    ws = workspace_root(workspace)
    config_file = ws / STATE_DIR_NAME / PROJECT_CONFIG_FILE_NAME
    return load_json_file(config_file)


def resolve_compat_config_path(config_path: str | None, workspace: str | None = None) -> Path | None:
    if is_missing(config_path):
        return None
    raw_path = Path(str(config_path)).expanduser()
    if raw_path.is_absolute():
        return raw_path.resolve()
    cwd_path = raw_path.resolve()
    if cwd_path.exists():
        return cwd_path
    return (workspace_root(workspace) / raw_path).resolve()


def load_json_file_strict(path: str | Path) -> dict:
    file_path = Path(path)
    data = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"配置文件必须是 JSON 对象: {file_path}")
    return data


def merge_project_config(base: dict | None, override: dict | None) -> dict:
    merged = dict(base or {})
    for key, value in (override or {}).items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def load_effective_project_config(workspace: str | None = None, config_path: str | None = None) -> tuple[dict, str | None]:
    full_config = load_full_project_config(workspace)
    resolved_path = resolve_compat_config_path(config_path, workspace)
    if resolved_path is None:
        return full_config, None
    if not resolved_path.exists():
        raise FileNotFoundError(f"配置文件不存在: {resolved_path}")

    compat_config = load_json_file_strict(resolved_path)
    if compat_config and SKILL_NAME not in compat_config and LEGACY_WORKFLOW_KEYS.intersection(compat_config):
        compat_config = {SKILL_NAME: compat_config}
    return merge_project_config(full_config, compat_config), str(resolved_path)


def output_json(data: dict, *, indent: int = 2) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=indent), flush=True)


def is_missing(value: Any) -> bool:
    return value is None or value == ""


def normalize_path(value: str | None) -> str:
    if is_missing(value):
        return ""
    return str(Path(str(value)).expanduser().resolve())


def _serialize_state_value(value: Any, workspace: Path) -> Any:
    if isinstance(value, dict):
        return {key: _serialize_state_value(item, workspace) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize_state_value(item, workspace) for item in value]
    if not isinstance(value, str) or "://" in value:
        return value

    path = Path(value).expanduser()
    if not path.is_absolute():
        return value
    try:
        return Path(os.path.relpath(path.resolve(), workspace)).as_posix()
    except ValueError:
        return value


def hidden_subprocess_kwargs() -> dict:
    if sys.platform != "win32":
        return {}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        "startupinfo": startupinfo,
    }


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
    file_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def workspace_root(workspace: str | None = None) -> Path:
    if not is_missing(workspace):
        return Path(str(workspace)).expanduser().resolve()
    return Path.cwd().resolve()


def load_workspace_state(workspace: str | None = None) -> dict:
    return load_json_file(workspace_root(workspace) / STATE_DIR_NAME / STATE_FILE_NAME)


def save_workspace_state(state: dict, workspace: str | None = None) -> Path:
    ws = workspace_root(workspace)
    file_path = ws / STATE_DIR_NAME / STATE_FILE_NAME
    save_json_file(file_path, _serialize_state_value(state, ws))
    return file_path


def update_state_entry(category: str, record: dict, workspace: str | None = None) -> dict:
    ws = workspace_root(workspace)
    state = load_workspace_state(workspace)
    state[category] = _serialize_state_value({**record, "timestamp": record.get("timestamp") or now_iso()}, ws)
    file_path = save_workspace_state(state, workspace)
    return {
        "workspace": str(ws),
        "file": str(file_path),
        "updated_keys": [category],
        category: state[category],
    }


def get_state_entry(state: dict | None, key: str) -> dict:
    if not isinstance(state, dict):
        return {}
    value = state.get(key, {})
    return value if isinstance(value, dict) else {}


def compact_dict(data: dict | None) -> dict:
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items() if value not in (None, "", [], {})}


def make_result(
    *,
    status: str,
    action: str,
    summary: str,
    details: dict | None = None,
    context: dict | None = None,
    artifacts: dict | None = None,
    metrics: dict | None = None,
    state: dict | None = None,
    next_actions: list[str] | None = None,
    timing: dict | None = None,
    error: dict | None = None,
) -> dict:
    result = {"status": status, "action": action, "summary": summary, "details": compact_dict(details)}
    optional = {
        "context": compact_dict(context),
        "artifacts": compact_dict(artifacts),
        "metrics": compact_dict(metrics),
        "state": compact_dict(state),
        "timing": compact_dict(timing),
    }
    for key, value in optional.items():
        if value:
            result[key] = value
    if next_actions:
        result["next_actions"] = [item for item in next_actions if item]
    if error:
        result["error"] = compact_dict(error)
    return result


def make_timing(started_at: str, elapsed_ms: int | float) -> dict:
    return {"started_at": started_at, "finished_at": now_iso(), "elapsed_ms": int(elapsed_ms)}


def parameter_context(*, provider: str, workspace: str | None = None, parameter_sources: dict | None = None, config_path: str | None = None) -> dict:
    context = {"provider": provider, "workspace": str(workspace_root(workspace))}
    if parameter_sources:
        context["parameter_sources"] = compact_dict(parameter_sources)
    if not is_missing(config_path):
        context["config_path"] = normalize_path(str(config_path))
    return context


SKIP_DISCOVERY_PARTS = {".git", ".venv", "__pycache__", "dist", "node_modules", "objs"}


def discover_aw313_projects(root: Path) -> list[str]:
    """发现杰理 AW31N Makefile SDK：根 Makefile + tools/utils/make.exe + apps/app/post_build。"""
    projects: set[Path] = set()
    for makefile in root.rglob("Makefile"):
        try:
            relative_parts = makefile.relative_to(root).parts
        except ValueError:
            continue
        if any(part in SKIP_DISCOVERY_PARTS for part in relative_parts):
            continue
        candidate = makefile.parent.resolve()
        if not (candidate / "tools" / "utils" / "make.exe").is_file():
            continue
        if not (candidate / "apps" / "app" / "post_build").is_dir():
            continue
        projects.add(candidate)
    return sorted(str(path) for path in projects)

SOURCE_SUFFIXES = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".s", ".ld", ".cmake", ".mk"}
SOURCE_FILENAMES = {"CMakeLists.txt", "Makefile", "CMakePresets.json"}
SKIP_DIR_NAMES = {"build", "out", "dist", ".git", ".embedded-agent", "__pycache__", "node_modules", ".vs", "obj", "Debug", "Release"}
MAX_SOURCE_FILES = 20000


def _iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def resolve_artifact_path(path: str, workspace: str | None = None) -> Path:
    artifact = Path(str(path))
    if not artifact.is_absolute():
        candidate = workspace_root(workspace) / artifact
        if candidate.exists() or not artifact.exists():
            artifact = candidate
    return artifact


def newest_source(project_dir: Path) -> tuple[float, str]:
    newest_mtime, newest_path, scanned = 0.0, "", 0
    for current, dir_names, file_names in os.walk(project_dir):
        dir_names[:] = [name for name in dir_names if name not in SKIP_DIR_NAMES and not name.startswith("build")]
        for name in file_names:
            path = Path(current) / name
            if path.suffix not in SOURCE_SUFFIXES and name not in SOURCE_FILENAMES:
                continue
            scanned += 1
            if scanned > MAX_SOURCE_FILES:
                return newest_mtime, newest_path
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if mtime > newest_mtime:
                newest_mtime, newest_path = mtime, str(path)
    return newest_mtime, newest_path


def check_artifact_fresh(file_path: str, workspace: str | None = None, state: dict | None = None, project_dir: str | None = None) -> dict | None:
    """产物必须不早于构建记录与最新源码，返回错误字典或 None。"""
    if is_missing(file_path):
        return None
    artifact = resolve_artifact_path(str(file_path), workspace)
    if not artifact.is_file():
        return None
    try:
        artifact_mtime = artifact.stat().st_mtime
    except OSError:
        return None
    if state is None:
        state = load_workspace_state(workspace)
    last_build = get_state_entry(state, "last_build")
    project = project_dir or last_build.get("project") or ""
    if project:
        project_path = Path(str(project))
        if not project_path.is_absolute():
            project_path = workspace_root(workspace) / project_path
        if project_path.is_dir():
            newest_mtime, newest_path = newest_source(project_path)
            if newest_mtime and newest_mtime > artifact_mtime + 1:
                return {
                    "code": "stale_artifact",
                    "message": f"源码晚于产物，请先重新构建: {newest_path}",
                    "details": {
                        "artifact": str(artifact),
                        "artifact_mtime": _iso_from_ts(artifact_mtime),
                        "newest_source": newest_path,
                        "newest_source_mtime": _iso_from_ts(newest_mtime),
                    },
                }
    return None
