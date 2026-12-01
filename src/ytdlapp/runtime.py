"""Locate the helper binaries yt-dlp needs: ffmpeg (media conversion) and a JavaScript runtime
(YouTube extraction since yt-dlp 2025.11.12). Packaged builds ship both under bin/."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

_EXE = ".exe" if sys.platform == "win32" else ""


def _bundled_bin() -> Path | None:
    base = getattr(sys, "_MEIPASS", None)  # PyInstaller
    if base and (Path(base) / "bin").is_dir():
        return Path(base) / "bin"
    return None


def _explicit(env: str) -> str | None:
    value = os.environ.get(env)
    return value if value and Path(value).exists() else None


def find_ffmpeg() -> str | None:
    if p := _explicit("YTDL_FFMPEG"):
        return p
    if (b := _bundled_bin()) and (b / f"ffmpeg{_EXE}").exists():
        return str(b / f"ffmpeg{_EXE}")
    if p := shutil.which("ffmpeg"):
        return p
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:  # noqa: BLE001 - optional dependency, any failure means "not available"
        pass
    return None


def find_js_runtime() -> tuple[str, str] | None:
    """Return (runtime_name, path). Deno is preferred; node/bun also work with yt-dlp."""
    if p := _explicit("YTDL_DENO"):
        return "deno", p
    if (b := _bundled_bin()) and (b / f"deno{_EXE}").exists():
        return "deno", str(b / f"deno{_EXE}")
    try:
        import deno  # PyPI package that ships the official binary

        p = deno.find_deno_bin()
        if p and Path(p).exists():
            return "deno", str(p)
    except Exception:  # noqa: BLE001
        pass
    for name in ("deno", "node", "bun"):
        if p := shutil.which(name):
            return name, p
    return None


def js_runtimes_option() -> dict | None:
    found = find_js_runtime()
    return {found[0]: {"path": found[1]}} if found else None


def _version_of(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        return (out.stdout or out.stderr).strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        return "unknown"


def diagnostics() -> list[tuple[str, bool, str]]:
    """(check name, ok, detail) rows for 'ytdl doctor' and the UIs."""
    rows: list[tuple[str, bool, str]] = []
    try:
        import yt_dlp

        rows.append(("yt-dlp", True, yt_dlp.version.__version__))
    except ImportError:
        rows.append(("yt-dlp", False, "not installed"))
    try:
        import yt_dlp_ejs  # noqa: F401

        rows.append(("yt-dlp-ejs (YouTube JS solver)", True, "present"))
    except ImportError:
        rows.append(("yt-dlp-ejs (YouTube JS solver)", False, "missing: pip install 'yt-dlp[default]'"))
    ff = find_ffmpeg()
    rows.append(("ffmpeg", bool(ff), f"{ff} ({_version_of([ff, '-version'])})" if ff else "not found"))
    js = find_js_runtime()
    rows.append(
        (
            "JavaScript runtime",
            bool(js),
            f"{js[0]}: {js[1]}" if js else "not found: YouTube downloads may fail or miss formats",
        )
    )
    return rows
