"""Finding, validating and classifying links."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

_URL_RE = re.compile(r"""https?://[^\s<>"'`]+""", re.IGNORECASE)
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_TRAILING = ".,;:!?)]}>'\""

VIDEO = "video"
PLAYLIST = "playlist"
OTHER = "other"  # channel, handle, search page... expanded by yt-dlp


def allow_any_host() -> bool:
    """Developer escape hatch (used by tests). Not advertised in the UIs."""
    return os.environ.get("YTDL_ALLOW_ANY_HOST", "").lower() in {"1", "true", "yes"}


def extract_urls(text: str) -> list[str]:
    """Pull every http(s) link out of free text, keep order, drop duplicates."""
    seen: dict[str, None] = {}
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(_TRAILING)
        if url:
            seen.setdefault(url, None)
    return list(seen)


def read_links_file(path: str | os.PathLike) -> list[str]:
    """One or more links per line; '#' starts a comment."""
    out: list[str] = []
    for raw in Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            out.extend(extract_urls(line))
    return list(dict.fromkeys(out))


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def is_supported(url: str) -> bool:
    if _host(url) in YOUTUBE_HOSTS:
        return True
    return allow_any_host() and url.lower().startswith(("http://", "https://"))


def video_id(url: str) -> str:
    """Return the 11-char video id if the link points at one video, else ''."""
    try:
        p = urlparse(url)
    except ValueError:
        return ""
    host = (p.hostname or "").lower()
    if host in {"youtu.be", "www.youtu.be"}:
        cand = p.path.strip("/").split("/")[0]
        return cand if _ID_RE.match(cand) else ""
    if host in YOUTUBE_HOSTS:
        v = parse_qs(p.query).get("v", [""])[0]
        if _ID_RE.match(v):
            return v
        parts = [x for x in p.path.split("/") if x]
        if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed", "v"} and _ID_RE.match(parts[1]):
            return parts[1]
    return ""


def playlist_id(url: str) -> str:
    try:
        return parse_qs(urlparse(url).query).get("list", [""])[0]
    except ValueError:
        return ""


def _is_auto_mix(list_id: str) -> bool:
    # RD* = auto-generated "Mix", effectively endless; treat as a single video.
    return list_id.startswith(("RD", "UL"))


def classify(url: str, noplaylist: bool = False) -> str:
    vid = video_id(url)
    lid = playlist_id(url)
    if lid and not noplaylist and not _is_auto_mix(lid):
        return PLAYLIST
    if vid:
        return VIDEO
    if lid and not _is_auto_mix(lid):
        return PLAYLIST
    return OTHER


def canonical_video_url(url: str) -> str:
    vid = video_id(url)
    if not vid:
        return url
    if _host(url) == "music.youtube.com":
        return f"https://music.youtube.com/watch?v={vid}"
    return f"https://www.youtube.com/watch?v={vid}"
