"""Formatting helpers and the queue-wide summary every front end shows.

One definition of "overall progress" and "ETA" lives here so the GUI, CLI and web UI always agree."""

from __future__ import annotations

import statistics
import time
from dataclasses import asdict, dataclass

from .models import Kind, Status, Task


def fmt_bytes(n: float | int | None) -> str:
    if n is None:
        return "-"
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


def fmt_speed(bps: float | None) -> str:
    return f"{fmt_bytes(bps)}/s" if bps else "-"


def fmt_duration(seconds: float | int | None) -> str:
    if seconds is None or seconds < 0:
        return "-"
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


STATUS_LABEL = {
    Status.QUEUED: "Waiting",
    Status.RUNNING: "Downloading",
    Status.RETRYING: "Retrying",
    Status.DONE: "Done",
    Status.FAILED: "Failed",
    Status.CANCELLED: "Cancelled",
    Status.SKIPPED: "Skipped",
}

KIND_LABEL = {Kind.VIDEO: "Video", Kind.AUDIO: "Audio", Kind.RESOLVE: "Playlist"}


@dataclass
class Summary:
    total: int = 0  # work items (excluding cancelled/skipped)
    done: int = 0
    failed: int = 0
    running: int = 0
    retrying: int = 0
    waiting: int = 0
    cancelled: int = 0
    skipped: int = 0
    percent: float = 0.0  # overall, 0-100
    speed: float = 0.0  # summed bytes/s of running items
    eta_seconds: int | None = None
    finished: bool = False  # nothing left to do
    headline: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _task_fraction(t: Task) -> float:
    if t.status == Status.DONE:
        return 1.0
    if t.status in (Status.RUNNING, Status.RETRYING):
        return max(0.0, min(t.percent, 99.0)) / 100.0
    return 0.0


def summarize(tasks: list[Task], workers: int = 1) -> Summary:
    s = Summary()
    durations: list[float] = []
    frac_sum = 0.0
    remaining_fraction = 0.0
    for t in tasks:
        if t.status == Status.CANCELLED:
            s.cancelled += 1
            continue
        if t.status == Status.SKIPPED:
            s.skipped += 1
            continue
        s.total += 1
        frac = _task_fraction(t)
        frac_sum += frac
        if t.status == Status.DONE:
            s.done += 1
            if t.started_at and t.finished_at and t.kind != Kind.RESOLVE:
                durations.append(t.finished_at - t.started_at)
        elif t.status == Status.FAILED:
            s.failed += 1
            frac_sum += 1.0  # a failed item is "processed": it no longer holds the bar back
        elif t.status == Status.RUNNING:
            s.running += 1
            s.speed += t.speed or 0.0
            remaining_fraction += 1.0 - frac
        elif t.status == Status.RETRYING:
            s.retrying += 1
            remaining_fraction += 1.0 - frac
        else:
            s.waiting += 1
            remaining_fraction += 1.0

    s.percent = round(100.0 * frac_sum / s.total, 1) if s.total else 0.0
    pending = s.running + s.retrying + s.waiting
    s.finished = s.total > 0 and pending == 0
    if durations and pending:
        typical = statistics.median(durations[-15:])
        parallel = max(1, min(workers, pending))
        s.eta_seconds = int(remaining_fraction * typical / parallel)

    if s.total == 0:
        s.headline = "Nothing queued"
    else:
        parts = [f"{s.done} of {s.total} done"]
        if s.failed:
            parts.append(f"{s.failed} failed")
        if s.retrying:
            parts.append(f"{s.retrying} retrying")
        if s.waiting:
            parts.append(f"{s.waiting} waiting")
        if s.running:
            parts.append(f"{s.running} active")
        s.headline = " · ".join(parts)
    return s


def describe_task(t: Task) -> str:
    """One-line status, same wording everywhere."""
    if t.status == Status.RUNNING:
        bits = [t.phase or "Downloading"]
        if t.phase in ("", "Downloading"):
            bits.append(f"{t.percent:.0f}%")
            if t.speed:
                bits.append(fmt_speed(t.speed))
            if t.eta is not None:
                bits.append(f"ETA {fmt_duration(t.eta)}")
        return " · ".join(bits)
    if t.status == Status.RETRYING:
        return t.note or "Retrying"
    if t.status == Status.FAILED:
        return f"Failed: {t.error}" if t.error else "Failed"
    if t.status == Status.DONE:
        return f"Done ({fmt_bytes(t.filesize)})" if t.filesize else "Done"
    if t.status == Status.SKIPPED:
        return t.note or "Skipped"
    if t.status == Status.CANCELLED:
        return "Cancelled"
    return t.note or "Waiting"


def now() -> float:
    return time.time()
