from __future__ import annotations

import time
from pathlib import Path

from conftest import FakeBackend, make_playlist

from ytdlapp.models import Options, Status
from ytdlapp.progress import summarize
from ytdlapp.store import Store

VID = "https://www.youtube.com/watch?v=aaaaaaaaaaa"
PL = "https://www.youtube.com/playlist?list=PLabcdefghijk"


def run_to_idle(engine, timeout=20):
    assert engine.wait(timeout), "engine did not drain in time"


def test_transient_503_is_retried_and_succeeds(make_engine, opts):
    err = RuntimeError("ERROR: [youtube] aaaaaaaaaaa: Unable to download webpage: HTTP Error 503: Service Unavailable")
    backend = FakeBackend(script={VID: [err, err, None]})
    store, eng = make_engine(backend)
    eng.submit([VID], opts)
    run_to_idle(eng)
    (t,) = store.tasks()
    assert t.status == Status.DONE
    assert t.attempts == 3
    assert any("rate-limiting" in entry["message"] for entry in store.logs_since(0))


def test_permanent_error_fails_fast_without_retries(make_engine, opts):
    backend = FakeBackend(script={VID: [RuntimeError("ERROR: Video unavailable. This video is private")] * 5})
    store, eng = make_engine(backend)
    eng.submit([VID], opts)
    run_to_idle(eng)
    (t,) = store.tasks()
    assert t.status == Status.FAILED and t.error_kind == "permanent"
    assert backend.calls[VID] == 1
    assert t.hint


def test_gives_up_after_max_attempts(make_engine, opts):
    backend = FakeBatch = FakeBackend(script={VID: [RuntimeError("Connection reset by peer")] * 10})
    store, eng = make_engine(backend)
    eng.submit([VID], opts)
    run_to_idle(eng)
    (t,) = store.tasks()
    assert t.status == Status.FAILED
    assert FakeBatch.calls[VID] == 4  # fast_config.max_attempts


def test_long_playlist_with_sporadic_503_completes_every_item(make_engine, opts):
    n = 120
    pl = make_playlist(PL, n)
    script = {}
    for e in pl.entries[::7]:  # every 7th item hits a 503 on its first attempt
        script[e.url] = [RuntimeError("HTTP Error 503: Service Unavailable")]
    backend = FakeBackend(script=script, playlists={PL: pl})
    store, eng = make_engine(backend)
    eng.submit([PL], opts)
    run_to_idle(eng, timeout=60)
    tasks = store.tasks()
    s = summarize(tasks)
    assert (s.total, s.done, s.failed) == (n, n, 0)
    assert all(t.playlist_title == "My Playlist" for t in tasks)


def test_one_bad_video_does_not_stop_the_playlist_and_retry_failed_reruns_only_it(make_engine, opts):
    pl = make_playlist(PL, 10)
    bad = pl.entries[3].url
    backend = FakeBackend(script={bad: [RuntimeError("Video unavailable")]}, playlists={PL: pl})
    store, eng = make_engine(backend)
    eng.submit([PL], opts)
    run_to_idle(eng)
    s = summarize(store.tasks())
    assert (s.done, s.failed) == (9, 1)

    before = dict(backend.calls)
    assert eng.retry_failed() == 1  # script entry is consumed: the next attempt succeeds
    run_to_idle(eng)
    s = summarize(store.tasks())
    assert (s.done, s.failed) == (10, 0)
    # the 9 finished items were not downloaded again
    assert sum(backend.calls[e.url] for e in pl.entries if e.url != bad) == sum(
        before[e.url] for e in pl.entries if e.url != bad
    )


def test_failed_resolve_can_be_retried(make_engine, opts):
    pl = make_playlist(PL, 3)
    backend = FakeBackend(script={"resolve:" + PL: [RuntimeError("Video unavailable")]}, playlists={PL: pl})
    store, eng = make_engine(backend)
    eng.submit([PL], opts)
    run_to_idle(eng)
    (t,) = store.tasks()
    assert t.status == Status.FAILED and t.kind == "resolve"
    eng.retry_failed()
    run_to_idle(eng)
    assert summarize(store.tasks()).done == 3


def test_both_mode_creates_video_and_audio_task_per_video(make_engine, tmp_path):
    backend = FakeBackend()
    store, eng = make_engine(backend)
    eng.submit([VID], Options(mode="both", out_dir=str(tmp_path / "o")))
    run_to_idle(eng)
    kinds = sorted(t.kind for t in store.tasks())
    assert kinds == ["audio", "video"]
    assert all(t.status == Status.DONE for t in store.tasks())


def test_rate_limit_sets_global_cooldown_visible_to_uis(make_engine, opts):
    backend = FakeBackend(script={VID: [RuntimeError("HTTP Error 429: Too Many Requests"), None]})
    store, eng = make_engine(backend)
    eng.submit([VID], opts)
    deadline = time.time() + 5
    seen = False
    while time.time() < deadline and not seen:
        seen = store.meta().get("cooldown_until", 0) > time.time()
        time.sleep(0.005)
    run_to_idle(eng)
    assert seen, "UIs need cooldown_until in the store meta to explain the pause"


def test_resubmitting_downloaded_items_is_a_noop_until_file_deleted(make_engine, opts):
    backend = FakeBackend()
    store, eng = make_engine(backend)
    eng.submit([VID], opts)
    run_to_idle(eng)
    res = eng.submit([VID], opts)
    assert (res.added, res.duplicates) == (0, 1)
    Path(store.tasks()[0].filepath).unlink()
    res = eng.submit([VID], opts)
    assert res.added == 1
    run_to_idle(eng)
    assert [t.status for t in store.tasks()] == [Status.DONE]


def test_invalid_links_are_reported_not_queued(make_engine, opts):
    store, eng = make_engine(FakeBackend())
    res = eng.submit(["https://example.com/video", "not a url", VID], opts)
    assert res.added == 1 and len(res.invalid) == 2


def test_cancel_all_marks_waiting_items_cancelled(make_engine, opts, fast_config):
    fast_config.workers = 1
    pl = make_playlist(PL, 30)
    backend = FakeBackend(playlists={PL: pl}, work_time=0.2)
    store, eng = make_engine(backend)
    eng.submit([PL], opts)
    time.sleep(0.6)
    eng.cancel_all()
    run_to_idle(eng)
    s = summarize(store.tasks())
    assert s.cancelled > 20 and s.done < 10
    assert eng.retry_failed() == s.cancelled  # cancelled items can be re-run too


def test_shutdown_returns_running_items_to_queue_and_persists(make_engine, opts, tmp_path, fast_config):
    fast_config.keep_alive = True
    backend = FakeBackend(work_time=5.0)
    store, eng = make_engine(backend, persist=True)
    eng.submit([VID], opts)
    time.sleep(0.4)
    assert store.tasks()[0].status == Status.RUNNING
    eng.shutdown(wait=True, timeout=5)
    assert store.tasks()[0].status == Status.QUEUED
    store.close()
    again = Store(tmp_path / "q.json", use_lock=False)
    assert again.tasks()[0].status == Status.QUEUED
    again.close()


def test_pause_stops_new_items_resume_continues(make_engine, opts, fast_config):
    fast_config.workers = 1
    fast_config.keep_alive = True
    pl = make_playlist(PL, 6)
    backend = FakeBackend(playlists={PL: pl})
    store, eng = make_engine(backend)
    eng.pause()
    eng.submit([PL], opts)
    time.sleep(0.5)
    assert summarize(store.tasks()).done == 0
    eng.resume()
    deadline = time.time() + 10
    while time.time() < deadline and summarize(store.tasks()).done < 6:
        time.sleep(0.05)
    assert summarize(store.tasks()).done == 6


def test_blocked_error_gives_up_after_two_attempts_with_hint(make_engine, opts):
    err = RuntimeError("Sign in to confirm you're not a bot")
    backend = FakeBackend(script={VID: [err] * 5})
    store, eng = make_engine(backend)
    eng.submit([VID], opts)
    run_to_idle(eng)
    (t,) = store.tasks()
    assert t.status == Status.FAILED and t.error_kind == "blocked"
    assert backend.calls[VID] == 2 and "cookies" in t.hint


def test_private_and_deleted_playlist_entries_are_skipped_not_failed(make_engine, opts):
    pl = make_playlist(PL, 4)
    pl.entries[1].title = "[Private video]"
    pl.entries[2].title = "[Deleted video]"
    store, eng = make_engine(FakeBackend(playlists={PL: pl}))
    eng.submit([PL], opts)
    run_to_idle(eng)
    s = summarize(store.tasks())
    assert (s.done, s.failed, s.skipped) == (2, 0, 2)


def test_playlist_range_and_cap(make_engine, tmp_path):
    pl = make_playlist(PL, 20)
    store, eng = make_engine(FakeBackend(playlists={PL: pl}))
    eng.submit([PL], Options(out_dir=str(tmp_path / "o"), playlist_start=5, playlist_end=15, max_items=4))
    run_to_idle(eng)
    idx = [t.playlist_index for t in store.tasks()]
    assert idx == [5, 6, 7, 8]


def test_link_that_resolves_to_a_single_video_gets_no_playlist_folder_or_index(make_engine, tmp_path):
    from conftest import FakeBackend as FB

    from ytdlapp.planner import Entry, ResolveResult

    chan = "https://www.youtube.com/@somechannel/videos"
    single = ResolveResult(title="One Video", is_playlist=False,
                           entries=[Entry(url="https://www.youtube.com/watch?v=ccccccccccc", id="ccccccccccc", title="One Video", index=1)])
    store, eng = make_engine(FB(playlists={chan: single}))
    eng.submit([chan], Options(out_dir=str(tmp_path / "o")))
    run_to_idle(eng)
    (t,) = store.tasks()
    assert t.status == Status.DONE
    assert (t.playlist_title, t.playlist_index, t.playlist_count) == ("", None, None)
