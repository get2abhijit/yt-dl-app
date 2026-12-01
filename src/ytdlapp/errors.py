"""Turn raw yt-dlp / network exceptions into a retry decision plus a human-readable explanation."""

from __future__ import annotations

import errno
import re
from dataclasses import dataclass

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass(frozen=True)
class ErrorInfo:
    kind: str  # rate_limited | blocked | network | permanent | ffmpeg | disk | unknown
    retryable: bool
    rate_limited: bool  # should every worker back off, not just this task?
    message: str
    hint: str = ""
    max_attempts: int | None = None  # override the engine default for this error class


def clean_message(exc: BaseException | str) -> str:
    text = _ANSI.sub("", str(exc)).strip()
    text = re.sub(r"^(ERROR:\s*)+", "", text)
    text = " ".join(text.split())
    return text if len(text) <= 400 else text[:397] + "..."


def _has(text: str, *needles: str) -> bool:
    return any(n in text for n in needles)


def classify(exc: BaseException | str) -> ErrorInfo:
    msg = clean_message(exc)
    low = msg.lower()

    if isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC or "no space left" in low:
        return ErrorInfo("disk", False, False, msg, "The disk is full. Free some space or choose another folder.")
    if isinstance(exc, PermissionError) or "permission denied" in low:
        return ErrorInfo("disk", False, False, msg, "Cannot write to the download folder. Choose another folder.")

    if "ffmpeg" in low and _has(low, "not found", "not installed", "no such file", "unable to find"):
        return ErrorInfo(
            "ffmpeg", False, False, msg, "ffmpeg is missing. Run 'ytdl doctor', or install ffmpeg and try again."
        )

    if _has(low, "not a bot", "confirm you", "sign in to confirm"):
        return ErrorInfo(
            "blocked",
            True,
            True,
            msg,
            "YouTube is asking this network to prove it is not a bot (common on cloud/VPN IPs). "
            "Wait and re-run, switch network, or pass cookies from a logged-in browser (--cookies).",
            max_attempts=2,
        )

    # Rate limiting / overload: retry slowly, and slow EVERY worker down.
    if _has(
        low,
        "http error 429",
        "http error 503",
        "too many requests",
        "service unavailable",
        "rate-limited",
        "rate limited",
        "ratelimit",
        "rate limit",
    ):
        return ErrorInfo(
            "rate_limited",
            True,
            True,
            msg,
            "The server asked us to slow down (HTTP 429/503). Downloads pause automatically and resume.",
        )

    if _has(low, "ffprobe", "postprocessing") and "not found" in low:
        return ErrorInfo("ffmpeg", False, False, msg, "ffmpeg/ffprobe is missing. Run 'ytdl doctor'.")

    permanent = (
        ("video unavailable", "This video is unavailable (removed, private or region-locked)."),
        ("private video", "This video is private."),
        ("this video is private", "This video is private."),
        ("has been removed", "The video was removed."),
        ("been terminated", "The uploader's account was terminated."),
        ("no longer available", "The video is no longer available."),
        ("not available in your country", "Blocked in your country."),
        ("blocked it in your country", "Blocked in your country."),
        ("who has blocked", "Blocked in your country."),
        ("members-only", "Members-only content cannot be downloaded."),
        ("join this channel", "Members-only content cannot be downloaded."),
        ("confirm your age", "Age-restricted: needs a logged-in session (--cookies)."),
        ("age-restricted", "Age-restricted: needs a logged-in session (--cookies)."),
        ("unsupported url", "This link is not supported."),
        ("is not a valid url", "This is not a valid link."),
        ("live event will begin", "This is a scheduled live stream that has not started yet."),
        ("premieres in", "This premiere has not started yet."),
        ("this live event", "This live event is not available."),
        ("http error 404", "The page or file was not found (HTTP 404)."),
        ("http error 410", "The content is gone (HTTP 410)."),
        ("requested format is not available", "That quality/format is not offered. Try 'best'."),
        ("no video formats found", "No downloadable formats found. Update the app (yt-dlp) and retry."),
        ("unable to extract", "YouTube changed something. Update the app (yt-dlp) and retry."),
        ("copyright", "Blocked on copyright grounds."),
    )
    for needle, hint in permanent:
        if needle in low:
            return ErrorInfo("permanent", False, False, msg, hint)

    if re.search(r"http error 5\d\d", low):
        return ErrorInfo("network", True, False, msg, "Temporary server error; retrying.")
    if _has(
        low,
        "timed out",
        "timeout",
        "connection reset",
        "connection aborted",
        "connection refused",
        "remote end closed",
        "incompleteread",
        "incomplete read",
        "temporary failure in name resolution",
        "name or service not known",
        "network is unreachable",
        "ssl",
        "eof occurred",
        "transporterror",
        "unable to download",
        "http error 403",
    ):
        return ErrorInfo("network", True, False, msg, "Network problem; retrying.")

    return ErrorInfo("unknown", True, False, msg, "Unexpected error; retrying.")
