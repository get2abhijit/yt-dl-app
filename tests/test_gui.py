"""Drives the real tkinter window with a fake backend. Skipped when tkinter or a display is missing
(run under `xvfb-run` on headless Linux)."""

from __future__ import annotations

import os
import sys
import time

import pytest

tk = pytest.importorskip("tkinter")

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("no display (use xvfb-run)", allow_module_level=True)

from conftest import FakeBackend, make_playlist  # noqa: E402

from ytdlapp import config  # noqa: E402
from ytdlapp.engine import Engine, EngineConfig  # noqa: E402
from ytdlapp.gui import App  # noqa: E402
from ytdlapp.store import Store  # noqa: E402

PL = "https://www.youtube.com/playlist?list=PLabcdefghijk"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("YTDL_DATA_DIR", str(tmp_path / "data"))
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"cannot open display: {exc}")
    store = Store(None)
    bad = make_playlist(PL, 8).entries[2].url
    backend = FakeBackend(
        script={bad: [RuntimeError("Video unavailable")], "https://www.youtube.com/watch?v=vid00000007": [RuntimeError("HTTP Error 503: Service Unavailable")]},
        playlists={PL: make_playlist(PL, 8, "Road Trip: Mix #1")},
    )
    engine = Engine(store, backend, EngineConfig(workers=2, keep_alive=True, backoff_base=0.3, backoff_max=0.3, pace_min=0,
                                                 pace_max=0, cooldown_base=2.5, cooldown_max=2.5))
    engine.start()
    a = App(root, store, engine, ask_terms=False)
    a.out_dir.set(str(tmp_path / "dl"))
    yield a
    engine.shutdown(wait=True, timeout=3)
    store.close()
    root.destroy()


def pump(app, seconds=0.0, until=None, timeout=15):
    end = time.time() + (timeout if until else seconds)
    while time.time() < end:
        app.root.update()
        if until and until():
            return True
        time.sleep(0.02)
    return not until


def test_multi_link_submit_progress_table_retry(app):
    app.links.insert("1.0", f"{PL}\nhttps://youtu.be/aaaaaaaaaaa\nnot a link\nhttps://www.youtube.com/watch?v=bbbbbbbbbbb\n")
    pump(app, 0.2)
    assert "3 link(s) detected" in app.link_info.cget("text")

    app.add_from_text()
    assert "3 item(s)" in app.status.cget("text") or "added" in app.status.cget("text")
    assert pump(app, until=lambda: app.store.queued_count() == 0 and app.store.active_count() == 0)
    pump(app, 0.6)

    tasks = app.store.tasks()
    rows = app.tree.get_children()
    assert len(rows) == len(tasks) == 10  # 2 single videos + 8 playlist items
    assert app.headline.cget("text") == "9 of 10 done · 1 failed"

    # the playlist rows carry the playlist name; the failed row shows its reason
    failed_id = next(t.id for t in tasks if t.status == "failed")
    vals = app.tree.item(failed_id, "values")
    assert "unavailable" in vals[8].lower()
    assert any("Road Trip" in app.tree.item(r, "values")[1] for r in rows)
    assert "Retry failed (1)" == app.retry_btn.cget("text")

    app.tree.selection_set(failed_id)
    app.retry_failed()
    assert pump(app, until=lambda: app.store.active_count() == 0)
    pump(app, 0.5)
    assert app.retry_btn.cget("text") == "Retry failed"  # nothing failed any more (script consumed)
    assert float(app.overall["value"]) == 100.0


def test_rate_limit_banner_is_shown_while_cooling_down(app):
    app.links.insert("1.0", f"{PL}\n")
    app.add_from_text()
    seen = pump(app, until=lambda: "slow down" in app.banner.cget("text") and app.banner.winfo_ismapped(), timeout=10)
    assert seen, "the user must be told why nothing is moving during a 503 cool-down"


def test_pause_button_and_details_dialog(app):
    app.pause_btn.invoke()
    assert app.engine.paused and app.pause_btn.cget("text") == "Resume"
    pump(app, 0.5)
    assert "Paused" in app.banner.cget("text")
    app.pause_btn.invoke()
    assert not app.engine.paused


def test_terms_gate_flag(monkeypatch, tmp_path):
    monkeypatch.setenv("YTDL_DATA_DIR", str(tmp_path / "d2"))
    monkeypatch.delenv("YTDL_ACCEPT_TERMS", raising=False)
    assert not config.terms_accepted()
    config.accept_terms()
    assert config.terms_accepted()
