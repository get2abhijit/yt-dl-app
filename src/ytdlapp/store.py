"""Thread-safe task queue with crash-safe JSON persistence.

Everything the user sees (and every retry/resume feature) is driven from this one object, so a
download that was interrupted, failed or is still waiting survives a restart of the app."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

from .models import Kind, Status, Task

log = logging.getLogger("ytdlapp.store")

SCHEMA = 1


class QueueLocked(RuntimeError):
    """Another process is already using this queue file."""


class _FileLock:
    """Advisory lock held for the process lifetime; the OS drops it if we crash (no stale locks)."""

    def __init__(self, path: Path):
        self.path = path
        self._fh = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+")  # noqa: SIM115 - kept open on purpose
        try:
            if sys.platform == "win32":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._fh.close()
            self._fh = None
            raise QueueLocked(
                f"Another YT-DL App process is already using this queue ({self.path.name}). "
                "Close it first, or use --queue to pick a different queue file."
            ) from exc

    def release(self) -> None:
        if self._fh:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                self._fh.close()
            except OSError:
                pass
            self._fh = None


class Store:
    def __init__(self, path: Path | str | None = None, use_lock: bool = True, save_interval: float = 1.0):
        self.path = Path(path) if path else None
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._tasks: dict[str, Task] = {}
        self._version = 0
        self._logs: deque[tuple[int, float, str, str]] = deque(maxlen=600)
        self._log_seq = 0
        self._meta: dict = {}
        self._dirty = False
        self._closed = False
        self._save_interval = save_interval
        self._flock: _FileLock | None = None
        self._saver: threading.Thread | None = None
        if self.path:
            if use_lock:
                self._flock = _FileLock(self.path.with_suffix(self.path.suffix + ".lock"))
                self._flock.acquire()
            self._load()
            self._saver = threading.Thread(target=self._save_loop, name="store-saver", daemon=True)
            self._saver.start()

    # ---- persistence -------------------------------------------------------------------------

    def _load(self) -> None:
        assert self.path
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            backup = self.path.with_suffix(f".corrupt-{int(time.time())}.json")
            try:
                os.replace(self.path, backup)
            except OSError:
                pass
            log.warning("Queue file unreadable (%s); moved to %s and starting fresh", exc, backup)
            return
        for raw in data.get("tasks", []):
            try:
                t = Task.from_dict(raw)
            except TypeError:
                continue
            # A task that was mid-flight when the app stopped simply goes back in line.
            if t.status in (Status.RUNNING, Status.RETRYING):
                t.status = Status.QUEUED
                t.note = "Resumed after restart"
                t.speed = None
                t.eta = None
            self._tasks[t.id] = t

    def _write(self) -> None:
        if not self.path:
            return
        with self._lock:
            payload = {"schema": SCHEMA, "saved_at": time.time(), "tasks": [t.to_dict() for t in self._tasks.values()]}
            self._dirty = False
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("Could not save queue: %s", exc)

    def _save_loop(self) -> None:
        while not self._closed:
            time.sleep(self._save_interval)
            if self._dirty:
                self._write()

    def flush(self) -> None:
        if self.path:
            self._write()

    def close(self) -> None:
        self._closed = True
        self.flush()
        if self._flock:
            self._flock.release()

    def _touch(self) -> None:
        self._version += 1
        self._dirty = True
        self._cv.notify_all()

    # ---- adding ------------------------------------------------------------------------------

    @staticmethod
    def _dedupe_key(t: Task) -> tuple:
        opts = t.opts()
        sub = t.playlist_title if (t.playlist_title and opts.playlist_subfolders) else ""
        return (t.kind, t.video_id or t.url, opts.out_dir, sub)

    def add_tasks(self, tasks: list[Task]) -> tuple[int, int]:
        """Add tasks, skipping ones already queued/running/downloaded. Returns (added, duplicates)."""
        added = dup = 0
        with self._lock:
            existing: dict[tuple, Task] = {}
            for t in self._tasks.values():
                if t.kind == Kind.RESOLVE or t.status in (Status.FAILED, Status.CANCELLED, Status.SKIPPED):
                    continue
                existing[self._dedupe_key(t)] = t
            for t in tasks:
                if t.kind != Kind.RESOLVE:
                    prior = existing.get(self._dedupe_key(t))
                    if prior is not None:
                        if prior.status == Status.DONE and prior.filepath and not Path(prior.filepath).exists():
                            # the file was deleted since: allow downloading it again
                            del self._tasks[prior.id]
                        else:
                            dup += 1
                            continue
                    existing[self._dedupe_key(t)] = t
                elif any(x.kind == Kind.RESOLVE and x.url == t.url and x.status in Status.ACTIVE for x in self._tasks.values()):
                    dup += 1
                    continue
                self._tasks[t.id] = t
                added += 1
            if added:
                self._touch()
        return added, dup

    def replace(self, task_id: str, children: list[Task], skipped: list[Task] | None = None) -> int:
        """Swap a resolved playlist task for its per-video tasks, keeping list position."""
        with self._lock:
            parent = self._tasks.get(task_id)
            if parent is None:
                return 0
            ordered: dict[str, Task] = {}
            new_items = [*children, *(skipped or [])]
            keys = {self._dedupe_key(t) for t in self._tasks.values()
                    if t.kind != Kind.RESOLVE and t.id != task_id and t.status in (*Status.ACTIVE, Status.DONE)}
            kept = 0
            for tid, t in self._tasks.items():
                if tid != task_id:
                    ordered[tid] = t
                    continue
                for c in new_items:
                    if c.status == Status.QUEUED:
                        k = self._dedupe_key(c)
                        if k in keys:
                            c.status = Status.SKIPPED
                            c.note = "Already queued or downloaded"
                        else:
                            keys.add(k)
                            kept += 1
                    ordered[c.id] = c
            self._tasks = ordered
            self._touch()
            return kept

    # ---- worker-facing -----------------------------------------------------------------------

    def _pick(self) -> Task | None:
        first = None
        for t in self._tasks.values():
            if t.status != Status.QUEUED:
                continue
            if t.kind == Kind.RESOLVE:
                return t  # expand playlists first so the real work shows up early
            if first is None:
                first = t
        return first

    def claim_next(self, timeout: float = 0.5) -> Task | None:
        with self._cv:
            t = self._pick()
            if t is None:
                self._cv.wait(timeout)
                t = self._pick()
            if t is None:
                return None
            t.status = Status.RUNNING
            t.started_at = time.time()
            t.finished_at = None
            t.error = t.error_kind = t.hint = ""
            t.note = ""
            t.rev += 1
            self._touch()
            return t.copy()

    def update(self, task_id: str, **fields) -> None:
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None:
                return
            changed = False
            for k, v in fields.items():
                if getattr(t, k) != v:
                    setattr(t, k, v)
                    changed = True
            if changed:
                t.rev += 1
                self._touch()

    def finish(self, task_id: str, status: str, **fields) -> None:
        self.update(task_id, status=status, finished_at=time.time(), speed=None, eta=None, **fields)

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.status in Status.ACTIVE)

    def queued_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.status == Status.QUEUED)

    def wake(self) -> None:
        with self._cv:
            self._cv.notify_all()

    # ---- user actions ------------------------------------------------------------------------

    def retry_failed(self, ids: list[str] | None = None, include_cancelled: bool = True) -> int:
        n = 0
        states = (Status.FAILED, Status.CANCELLED) if include_cancelled else (Status.FAILED,)
        with self._lock:
            for t in self._tasks.values():
                if t.status in states and (ids is None or t.id in ids):
                    t.status = Status.QUEUED
                    t.error = t.error_kind = t.hint = t.note = ""
                    t.percent = 0.0
                    t.speed = t.eta = None
                    t.finished_at = None
                    t.rev += 1
                    n += 1
            if n:
                self._touch()
        return n

    def requeue_running(self, note: str = "Interrupted: will resume") -> None:
        with self._lock:
            for t in self._tasks.values():
                if t.status in (Status.RUNNING, Status.RETRYING):
                    t.status = Status.QUEUED
                    t.note = note
                    t.speed = t.eta = None
                    t.rev += 1
            self._touch()

    def cancel_queued(self, ids: list[str] | None = None) -> int:
        n = 0
        with self._lock:
            for t in self._tasks.values():
                if t.status == Status.QUEUED and (ids is None or t.id in ids):
                    t.status = Status.CANCELLED
                    t.finished_at = time.time()
                    t.rev += 1
                    n += 1
            if n:
                self._touch()
        return n

    def remove(self, ids: list[str] | None = None, statuses: tuple[str, ...] = Status.FINISHED) -> list[Task]:
        """Drop finished tasks from the list (files stay on disk). Returns what was removed."""
        removed: list[Task] = []
        with self._lock:
            for tid in list(self._tasks):
                t = self._tasks[tid]
                if t.status in statuses and (ids is None or tid in ids):
                    removed.append(self._tasks.pop(tid))
            if removed:
                self._touch()
        return removed

    # ---- reading -----------------------------------------------------------------------------

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            t = self._tasks.get(task_id)
            return t.copy() if t else None

    def tasks(self) -> list[Task]:
        with self._lock:
            return [t.copy() for t in self._tasks.values()]

    def snapshot(self) -> tuple[int, list[Task], dict]:
        with self._lock:
            return self._version, [t.copy() for t in self._tasks.values()], dict(self._meta)

    @property
    def version(self) -> int:
        return self._version

    def set_meta(self, **kv) -> None:
        with self._lock:
            if any(self._meta.get(k) != v for k, v in kv.items()):
                self._meta.update(kv)
                self._touch()

    def meta(self) -> dict:
        with self._lock:
            return dict(self._meta)

    # ---- log ring buffer ---------------------------------------------------------------------

    def log(self, message: str, level: str = "info") -> None:
        with self._lock:
            self._log_seq += 1
            self._logs.append((self._log_seq, time.time(), level, message))
            self._version += 1

    def recent_logs(self, n: int = 40) -> list[dict]:
        with self._lock:
            return [{"seq": s, "time": ts, "level": lv, "message": m} for s, ts, lv, m in list(self._logs)[-n:]]

    def logs_since(self, seq: int = 0) -> list[dict]:
        with self._lock:
            return [{"seq": s, "time": ts, "level": lv, "message": m} for s, ts, lv, m in self._logs if s > seq]
