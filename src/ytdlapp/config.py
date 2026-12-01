"""Paths and persisted user settings (terms acceptance, last-used options)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .disclaimer import TERMS_VERSION


def data_dir() -> Path:
    """Per-user directory for the queue, logs and settings. Override with YTDL_DATA_DIR."""
    override = os.environ.get("YTDL_DATA_DIR")
    if override:
        base = Path(override).expanduser()
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "ytdlapp"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "ytdlapp"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "ytdlapp"
    base.mkdir(parents=True, exist_ok=True)
    return base


def default_download_dir() -> Path:
    override = os.environ.get("YTDL_DOWNLOAD_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Downloads" / "YT-DL-App"


def queue_path(name: str = "cli") -> Path:
    """Each front end keeps its own queue file so they never clobber each other."""
    return data_dir() / f"queue-{name}.json"


def _settings_file() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(values: dict) -> None:
    current = load_settings()
    current.update(values)
    tmp = _settings_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(current, indent=2), encoding="utf-8")
    os.replace(tmp, _settings_file())


def terms_accepted() -> bool:
    if os.environ.get("YTDL_ACCEPT_TERMS", "").lower() in {"1", "true", "yes"}:
        return True
    return load_settings().get("terms_version") == TERMS_VERSION


def accept_terms() -> None:
    save_settings({"terms_version": TERMS_VERSION})
