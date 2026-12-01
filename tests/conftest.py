from __future__ import annotations

import threading
from collections import Counter
from pathlib import Path

import pytest

from ytdlapp.backend import Cancelled, DownloadResult
from ytdlapp.engine import Engine, EngineConfig
from ytdlapp.models import Options
from ytdlapp.planner import Entry, ResolveResult
from ytdlapp.store import Store


class FakeBackend:
    """Scriptable stand-in for yt-dlp. `script[url]` is a list consumed one entry per attempt:
    None = succeed, an Exception = raise it."""

    def __init__(self, script=None, playlists=None, work_time: float = 0.0):
        self.script: dict[str, list] = script or {}
        self.playlists: dict[str, ResolveResult] = playlists or {}
        self.calls: Counter = Counter()
        self.work_time = work_time
        self.lock = threading.Lock()
        self.starts: list[tuple[float, str]] = []

    def _next(self, key: str):
        with self.lock:
            n = self.calls[key]
            self.calls[key] += 1
        seq = self.script.get(key, [])
        return seq[n] if n < len(seq) else None

    def resolve(self, url, options, should_cancel):
        exc = self._next("resolve:" + url)
        if exc:
            raise exc
        return self.playlists[url]

    def download(self, task, on_update, should_cancel):
        import time

        self.starts.append((time.monotonic(), task.url))
        exc = self._next(task.url + "#" + task.kind)
        if exc is None:
            exc = self._next(task.url)
        if exc:
            raise exc
        on_update(percent=40.0, phase="Downloading", speed=1_000_000.0, title=f"Title of {task.video_id}")
        steps = 0
        while steps * 0.01 < self.work_time:
            if should_cancel():
                raise Cancelled()
            time.sleep(0.01)
            steps += 1
        out = Path(task.opts().out_dir)
        out.mkdir(parents=True, exist_ok=True)
        ext = "mp3" if task.kind == "audio" else "mp4"
        f = out / f"{task.video_id}.{ext}"
        f.write_bytes(b"x" * 2048)
        return DownloadResult(filepath=str(f), title=f"Title of {task.video_id}", video_id=task.video_id, filesize=2048)


def make_playlist(url: str, n: int, title: str = "My Playlist") -> ResolveResult:
    return ResolveResult(
        title=title,
        entries=[Entry(url=f"https://www.youtube.com/watch?v=vid{i:08d}", id=f"vid{i:08d}", title=f"Video {i}", index=i)
                 for i in range(1, n + 1)],
    )


@pytest.fixture
def fast_config():
    return EngineConfig(workers=3, max_attempts=4, backoff_base=0.01, backoff_max=0.05,
                        pace_min=0.0, pace_max=0.0, cooldown_base=0.05, cooldown_max=0.2)


@pytest.fixture
def make_engine(tmp_path, fast_config):
    created: list[tuple[Store, Engine]] = []

    def _make(backend, config=None, persist=False):
        store = Store(tmp_path / "q.json" if persist else None, use_lock=False, save_interval=0.05)
        eng = Engine(store, backend, config or fast_config)
        created.append((store, eng))
        return store, eng

    yield _make
    for store, eng in created:
        eng.shutdown(wait=True, timeout=3)
        store.close()


@pytest.fixture
def opts(tmp_path):
    return Options(out_dir=str(tmp_path / "out"))
