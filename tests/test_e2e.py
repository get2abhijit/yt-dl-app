"""End-to-end: real yt-dlp + real ffmpeg against a local HTTP server (no internet needed).

yt-dlp's generic extractor downloads direct media links, which lets us exercise the real download,
progress, post-processing, HTTP 503 and 404 paths without touching YouTube."""

from __future__ import annotations

import http.server
import shutil
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path

import pytest

from ytdlapp import runtime
from ytdlapp.backend import BackendConfig, YtDlpBackend
from ytdlapp.engine import Engine, EngineConfig
from ytdlapp.models import Options, Status
from ytdlapp.store import Store

pytestmark = pytest.mark.e2e

FFMPEG = runtime.find_ffmpeg()
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg not available")


@pytest.fixture(scope="module")
def media_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    if FFMPEG:
        subprocess.run(
            [FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=15",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(d / "clip.mp4")],
            check=True,
        )
    return d


@pytest.fixture
def server(media_dir):
    hits: Counter = Counter()
    fail_first = {"flaky": 2}

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(media_dir), **kw)

        def log_message(self, *a):  # silence
            pass

        def _route(self):
            parts = self.path.lstrip("/").split("/", 1)
            if parts[0] in fail_first:
                hits[parts[0]] += 1
                if hits[parts[0]] <= fail_first[parts[0]]:
                    self.send_error(503, "Service Unavailable")
                    return False
                self.path = "/" + parts[1]
            return True

        def do_GET(self):
            if self._route():
                super().do_GET()

        def do_HEAD(self):
            if self._route():
                super().do_HEAD()

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", hits
    httpd.shutdown()


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("YTDL_ALLOW_ANY_HOST", "1")
    stores: list[Store] = []

    def _run(links, options=None, ffmpeg_env=None):
        if ffmpeg_env:
            monkeypatch.setenv("YTDL_FFMPEG", ffmpeg_env)
        store = Store(None)
        stores.append(store)
        engine = Engine(
            store,
            YtDlpBackend(BackendConfig(socket_timeout=10)),
            EngineConfig(workers=2, max_attempts=4, backoff_base=0.05, backoff_max=0.2, pace_min=0, pace_max=0,
                         cooldown_base=0.1, cooldown_max=0.3),
        )
        engine.submit(links, options or Options(out_dir=str(tmp_path / "out")))
        assert engine.wait(120)
        _run.store = store
        return store.tasks()

    yield _run


@needs_ffmpeg
def test_video_download_end_to_end(server, run, tmp_path):
    base, _ = server
    tasks = run([f"{base}/clip.mp4"], Options(mode="video", out_dir=str(tmp_path / "out")))
    (t,) = tasks
    assert t.status == Status.DONE, t.error
    p = Path(t.filepath)
    assert p.exists() and p.suffix == ".mp4" and p.stat().st_size > 1000
    assert t.percent == 100.0 and t.filesize == p.stat().st_size


@needs_ffmpeg
def test_audio_mp3_conversion_end_to_end(server, run, tmp_path):
    base, _ = server
    tasks = run([f"{base}/clip.mp4"], Options(mode="audio", audio_format="mp3", out_dir=str(tmp_path / "out")))
    (t,) = tasks
    assert t.status == Status.DONE, t.error
    p = Path(t.filepath)
    assert p.suffix == ".mp3" and p.stat().st_size > 1000
    assert p.read_bytes()[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")  # real MP3 data


@needs_ffmpeg
def test_both_mode_produces_mp4_and_mp3(server, run, tmp_path):
    base, _ = server
    tasks = run([f"{base}/clip.mp4"], Options(mode="both", out_dir=str(tmp_path / "out")))
    assert sorted(t.kind for t in tasks) == ["audio", "video"]
    assert all(t.status == Status.DONE for t in tasks), [t.error for t in tasks]
    assert {Path(t.filepath).suffix for t in tasks} == {".mp3", ".mp4"}
    # Regression: the audio task used to delete the video task's file (shared intermediate name).
    for t in tasks:
        assert Path(t.filepath).is_file() and Path(t.filepath).stat().st_size > 1000, t.filepath
    out = tmp_path / "out"
    assert not (out / ".ytdl-tmp").exists(), "temp folders must be cleaned up after success"
    assert sorted(p.suffix for p in out.rglob("*") if p.is_file()) == [".mp3", ".mp4"]


@needs_ffmpeg
def test_both_mode_for_many_links_in_parallel_never_loses_a_file(server, media_dir, run, tmp_path):
    """Regression for a race where the audio task consumed and deleted the video task's finished file."""
    base, _ = server
    names = []
    for i in range(4):
        shutil.copy2(media_dir / "clip.mp4", media_dir / f"v{i}.mp4")
        names.append(f"{base}/v{i}.mp4")
    out = tmp_path / "out"
    tasks = run(names, Options(mode="both", out_dir=str(out)))
    assert len(tasks) == 8 and all(t.status == Status.DONE for t in tasks), [(t.kind, t.error) for t in tasks]
    files = sorted(p.name for p in out.rglob("*") if p.is_file())
    assert len(files) == 8, files
    assert all(Path(t.filepath).is_file() for t in tasks)
    assert not (out / ".ytdl-tmp").exists()


@needs_ffmpeg
def test_already_downloaded_file_is_not_downloaded_again(server, run, tmp_path):
    base, _ = server
    out = tmp_path / "out"
    first = run([f"{base}/clip.mp4"], Options(mode="video", out_dir=str(out)))
    f = Path(first[0].filepath)
    mtime = f.stat().st_mtime_ns
    time.sleep(0.05)
    second = run([f"{base}/clip.mp4"], Options(mode="video", out_dir=str(out)))  # fresh queue, same folder
    assert second[0].status == Status.DONE and Path(second[0].filepath) == f
    assert f.stat().st_mtime_ns == mtime


@needs_ffmpeg
def test_http_503_from_server_is_retried_by_the_real_stack(server, run, tmp_path):
    base, hits = server
    tasks = run([f"{base}/flaky/clip.mp4"], Options(out_dir=str(tmp_path / "out")))
    (t,) = tasks
    assert t.status == Status.DONE, t.error
    assert hits["flaky"] >= 3  # two 503s were swallowed, then it worked
    retries = [m["message"] for m in run.store.logs_since(0) if m["message"].startswith("Retry")]
    assert len(retries) == 2 and all("503" in m for m in retries)


@needs_ffmpeg
def test_404_is_reported_as_permanent_failure(server, run, tmp_path):
    base, _ = server
    tasks = run([f"{base}/does-not-exist.mp4"], Options(out_dir=str(tmp_path / "out")))
    (t,) = tasks
    assert t.status == Status.FAILED and t.error_kind == "permanent"
    assert t.attempts == 1


@needs_ffmpeg
def test_mp3_works_with_a_bare_ffmpeg_and_no_ffprobe(server, run, tmp_path):
    """The bundled imageio-ffmpeg binary ships WITHOUT ffprobe; make sure MP3 extraction still works."""
    lone = tmp_path / "only-ffmpeg"
    lone.mkdir()
    exe = lone / ("ffmpeg.exe" if FFMPEG.endswith(".exe") else "ffmpeg")
    shutil.copy2(FFMPEG, exe)
    assert not (lone / "ffprobe").exists()
    base, _ = server
    tasks = run([f"{base}/clip.mp4"], Options(mode="audio", out_dir=str(tmp_path / "out2")), ffmpeg_env=str(exe))
    (t,) = tasks
    assert t.status == Status.DONE, t.error
    assert Path(t.filepath).suffix == ".mp3"
