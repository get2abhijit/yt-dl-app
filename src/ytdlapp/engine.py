"""The download engine: a small worker pool with per-item retries, exponential back-off and a
shared "cool-down" so that one HTTP 503/429 slows everyone down instead of killing the run."""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass

from . import urls
from .backend import Backend, Cancelled
from .errors import classify
from .models import Kind, Options, Status, Task
from .planner import plan_entries, plan_sources
from .store import Store

log = logging.getLogger("ytdlapp.engine")


@dataclass
class EngineConfig:
    workers: int = 2
    max_attempts: int = 5  # tries per item (first try included)
    backoff_base: float = 8.0  # seconds; doubled each retry, with jitter
    backoff_max: float = 300.0
    pace_min: float = 1.0  # polite pause between items, per worker
    pace_max: float = 4.0
    cooldown_base: float = 30.0  # global pause after a 429/503; doubles while it keeps happening
    cooldown_max: float = 600.0
    keep_alive: bool = False  # True for GUI/web: stay running when the queue is empty


@dataclass
class SubmitResult:
    added: int = 0
    duplicates: int = 0
    invalid: tuple[str, ...] = ()


class Engine:
    def __init__(self, store: Store, backend: Backend, config: EngineConfig | None = None):
        self.store = store
        self.backend = backend
        self.config = config or EngineConfig()
        self._threads: dict[int, threading.Thread] = {}
        self._threads_lock = threading.Lock()
        self._stop = threading.Event()  # app shutting down
        self._running = threading.Event()  # set = workers may start new items (cleared by pause)
        self._running.set()
        self._cancel_ids: set[str] = set()
        self._state_lock = threading.Lock()
        self._penalty = 0
        self._cooldown_until = 0.0

    # ---- public API --------------------------------------------------------------------------

    def submit(self, links: list[str], options: Options) -> SubmitResult:
        options = options.normalized()
        ok: list[str] = []
        bad: list[str] = []
        for link in links:
            link = link.strip()
            (ok if link and urls.is_supported(link) else bad).append(link)
        tasks = plan_sources(ok, options)
        added, dup = self.store.add_tasks(tasks)
        if added:
            self.start()
        return SubmitResult(added=added, duplicates=dup, invalid=tuple(b for b in bad if b))

    def start(self) -> None:
        """Start (or top up) the worker threads."""
        self._stop.clear()
        with self._threads_lock:
            for idx in range(self.config.workers):
                th = self._threads.get(idx)
                if th is None or not th.is_alive():
                    th = threading.Thread(target=self._worker, args=(idx,), name=f"dl-worker-{idx}", daemon=True)
                    self._threads[idx] = th
                    th.start()

    def set_workers(self, n: int) -> None:
        self.config.workers = max(1, min(int(n), 6))
        if not self._stop.is_set():
            self.start()
        self.store.wake()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the workers have drained the queue (only meaningful when keep_alive is False)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._threads_lock:
                alive = [t for t in self._threads.values() if t.is_alive()]
            if not alive:
                return True
            if deadline is not None and time.monotonic() >= deadline:
                return False
            alive[0].join(0.2)

    def pause(self) -> None:
        self._running.clear()
        self.store.set_meta(paused=True)

    def resume(self) -> None:
        self._running.set()
        self.store.set_meta(paused=False)
        self.start()
        self.store.wake()

    @property
    def paused(self) -> bool:
        return not self._running.is_set()

    def cancel_all(self) -> None:
        for t in self.store.tasks():
            if t.status in (Status.RUNNING, Status.RETRYING):
                self._cancel_ids.add(t.id)
        self.store.cancel_queued()

    def cancel(self, task_id: str) -> None:
        t = self.store.get(task_id)
        if not t:
            return
        if t.status == Status.QUEUED:
            self.store.cancel_queued([task_id])
        elif t.status in (Status.RUNNING, Status.RETRYING):
            self._cancel_ids.add(task_id)

    def retry_failed(self, ids: list[str] | None = None) -> int:
        n = self.store.retry_failed(ids)
        if n:
            self.start()
            self.store.wake()
        return n

    def shutdown(self, wait: bool = True, timeout: float = 15.0) -> None:
        """Stop workers; anything mid-flight returns to the queue so the next launch resumes it."""
        self._stop.set()
        self._running.set()
        self.store.wake()
        if wait:
            deadline = time.monotonic() + timeout
            with self._threads_lock:
                threads = list(self._threads.values())
            for th in threads:
                th.join(max(0.0, deadline - time.monotonic()))
        self.store.requeue_running()
        self.store.flush()

    # ---- rate-limit gate ---------------------------------------------------------------------

    def _penalize(self, reason: str) -> float:
        with self._state_lock:
            self._penalty = min(self._penalty + 1, 8)
            wait = min(self.config.cooldown_base * (2 ** (self._penalty - 1)), self.config.cooldown_max)
            wait *= random.uniform(0.85, 1.15)
            until = time.time() + wait
            if until > self._cooldown_until:
                self._cooldown_until = until
            remaining = self._cooldown_until - time.time()
        self.store.set_meta(cooldown_until=self._cooldown_until)
        self._log(f"Server is rate-limiting us ({reason}). Pausing all downloads for ~{int(remaining)}s.", "warning")
        return remaining

    def _reward(self) -> None:
        with self._state_lock:
            if self._penalty:
                self._penalty -= 1

    def _cooldown_remaining(self) -> float:
        with self._state_lock:
            return max(0.0, self._cooldown_until - time.time())

    # ---- internals ---------------------------------------------------------------------------

    def _log(self, msg: str, level: str = "info") -> None:
        self.store.log(msg, level)
        getattr(log, "warning" if level == "warning" else "error" if level == "error" else "info")(msg)

    def _cancelled(self, task_id: str) -> bool:
        return self._stop.is_set() or task_id in self._cancel_ids

    def _sleep(self, seconds: float, task_id: str, label: str | None = None) -> bool:
        """Interruptible sleep. Returns False if interrupted by cancel/shutdown."""
        deadline = time.monotonic() + seconds
        last_shown = -1
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return True
            if self._cancelled(task_id):
                return False
            if label and int(left) != last_shown:
                last_shown = int(left)
                self.store.update(task_id, note=f"{label} {int(left) + 1}s")
            time.sleep(min(0.25, left))

    def _wait_cooldown(self, task_id: str) -> bool:
        while True:
            left = self._cooldown_remaining()
            if left <= 0:
                self.store.set_meta(cooldown_until=0.0)
                return True
            if not self._sleep(min(left, 1.0), task_id, "Waiting out server rate limit:"):
                return False

    def _worker(self, idx: int) -> None:
        while not self._stop.is_set():
            if idx >= self.config.workers:
                return
            if not self._running.is_set():
                self._running.wait(0.3)
                continue
            task = self.store.claim_next(timeout=0.4)
            if task is None:
                if not self.config.keep_alive and self.store.active_count() == 0:
                    return
                continue
            try:
                self._process(task)
            except Exception as exc:  # noqa: BLE001 - a worker must never die
                log.exception("worker crashed on %s", task.id)
                self.store.finish(task.id, Status.FAILED, error=f"Internal error: {exc}", error_kind="unknown")
            if task.kind != Kind.RESOLVE and self.store.queued_count() and not self._stop.is_set():
                self._sleep(random.uniform(self.config.pace_min, self.config.pace_max), task.id)

    def _process(self, task: Task) -> None:
        self.store.update(task.id, status=Status.RUNNING, phase="Resolving" if task.kind == Kind.RESOLVE else "Starting")
        ok, result = self._with_retries(task)
        if not ok:
            return
        if task.kind == Kind.RESOLVE:
            downloads, skipped = plan_entries(task, result)
            n = self.store.replace(task.id, downloads, skipped)
            self._log(f"Playlist '{result.title}': {n} item(s) queued" + (f", {len(skipped)} skipped" if skipped else ""))
        else:
            self.store.finish(
                task.id,
                Status.DONE,
                percent=100.0,
                phase="",
                note="",
                filepath=result.filepath,
                filesize=result.filesize,
                title=result.title or task.title,
                video_id=result.video_id or task.video_id,
            )
            self._reward()

    def _with_retries(self, task: Task) -> tuple[bool, object]:
        """Run the item, retrying transient failures. Returns (succeeded, result)."""
        max_attempts = self.config.max_attempts
        attempt = 0
        while True:
            attempt += 1
            if not self._wait_cooldown(task.id):
                return False, self._interrupted(task)
            self.store.update(task.id, attempts=task.attempts + attempt, status=Status.RUNNING, note="")
            try:
                if task.kind == Kind.RESOLVE:
                    res = self.backend.resolve(task.url, task.opts(), lambda: self._cancelled(task.id))
                else:
                    res = self.backend.download(
                        task,
                        lambda **kv: self.store.update(task.id, **kv),
                        lambda: self._cancelled(task.id),
                    )
                return True, res
            except Cancelled:
                return False, self._interrupted(task)
            except Exception as exc:  # noqa: BLE001
                if self._cancelled(task.id):
                    return False, self._interrupted(task)
                info = classify(exc)
                limit = info.max_attempts or max_attempts
                label = task.label if len(task.label) < 70 else task.label[:67] + "..."
                if not info.retryable or attempt >= limit:
                    self.store.finish(
                        task.id, Status.FAILED, error=info.message, error_kind=info.kind, hint=info.hint, phase=""
                    )
                    self._log(f"FAILED {label}: {info.message}", "error")
                    if info.rate_limited:
                        self._penalize(info.kind)
                    return False, None
                delay = min(self.config.backoff_max, self.config.backoff_base * (2 ** (attempt - 1)))
                delay *= random.uniform(0.75, 1.25)
                if info.rate_limited:
                    delay = max(delay, self._penalize(info.kind))
                short = info.message if len(info.message) <= 60 else info.message[:57] + "..."
                self.store.update(
                    task.id,
                    status=Status.RETRYING,
                    phase="Retrying",
                    speed=None,
                    eta=None,
                    error=info.message,
                    error_kind=info.kind,
                    hint=info.hint,
                    note=f"Attempt {attempt}/{limit} failed ({short}). Retrying in {int(delay)}s",
                )
                self._log(f"Retry {attempt}/{limit} for {label}: {info.message}", "warning")
                if not self._sleep(delay, task.id, f"Attempt {attempt}/{limit} failed. Retrying in"):
                    return False, self._interrupted(task)
                self.store.update(task.id, error="", error_kind="", hint="")

    def _interrupted(self, task: Task) -> None:
        if task.id in self._cancel_ids:
            self._cancel_ids.discard(task.id)
            self.store.finish(task.id, Status.CANCELLED, phase="", note="")
        else:  # app shutting down: leave it queued so it resumes next time
            self.store.update(task.id, status=Status.QUEUED, phase="", note="Interrupted: will resume", speed=None, eta=None)
        return None
