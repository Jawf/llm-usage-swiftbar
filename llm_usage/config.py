"""User preferences stored outside the plugin folder (survives reinstalls)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

TITLE_MODES = ("used_percent", "used_percent_quota", "remaining_percent", "remaining", "icon")
DEFAULT_TITLE_MODE = "used_percent"
INTERVALS = ("30s", "1m", "5m", "15m")
DEFAULT_INTERVAL = "1m"


def default_config_dir() -> Path:
    override = os.environ.get("LLM_USAGE_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "llm-usage-swiftbar"


def config_path() -> Path:
    return default_config_dir() / "config.json"


def load_config() -> Dict[str, Any]:
    config: Dict[str, Any] = {"title_mode": DEFAULT_TITLE_MODE}
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return config
    if isinstance(raw, dict) and raw.get("title_mode") in TITLE_MODES:
        config["title_mode"] = raw["title_mode"]
    return config


def save_config(config: Dict[str, Any]) -> None:
    path = config_path()
    data: Dict[str, Any] = {"title_mode": config.get("title_mode", DEFAULT_TITLE_MODE)}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def set_title_mode(mode: str) -> bool:
    if mode not in TITLE_MODES:
        return False
    config = load_config()
    if config.get("title_mode") != mode:
        config["title_mode"] = mode
        save_config(config)
    return True


def saved_interval() -> Optional[str]:
    path = default_config_dir() / "interval"
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if value in INTERVALS else None
