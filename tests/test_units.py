from __future__ import annotations

import json
import os
import time

import pytest

from ytdlapp import urls
from ytdlapp.backend import _Tracker, output_template, video_format_selector
from ytdlapp.errors import classify
from ytdlapp.models import Options, Status, Task
from ytdlapp.progress import fmt_bytes, fmt_duration, summarize
from ytdlapp.store import QueueLocked, Store


# ---- urls ----------------------------------------------------------------------------------------
def test_extract_urls_from_messy_text_dedupes_and_strips_punctuation():
    text = "watch https://youtu.be/dQw4w9WgXcQ, and (https://www.youtube.com/playlist?list=PL123abc456). again https://youtu.be/dQw4w9WgXcQ"
    assert urls.extract_urls(text) == [
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/playlist?list=PL123abc456",
    ]


def test_links_file_supports_comments_and_multiple_per_line(tmp_path):
    f = tmp_path / "links.txt"
    f.write_text("# my list\nhttps://youtu.be/dQw4w9WgXcQ  # favourite\n\nhttps://youtu.be/aaaaaaaaaaa https://youtu.be/bbbbbbbbbbb\n")
    assert urls.read_links_file(f) == [
        "https://youtu.be/dQw4w9WgXcQ",
        "https://youtu.be/aaaaaaaaaaa",
        "https://youtu.be/bbbbbbbbbbb",
    ]


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", urls.VIDEO),
        ("https://youtu.be/dQw4w9WgXcQ?si=abc", urls.VIDEO),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", urls.VIDEO),
        ("https://www.youtube.com/playlist?list=PLabc123456789", urls.PLAYLIST),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabc123456789", urls.PLAYLIST),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ", urls.VIDEO),  # auto mix
        ("https://www.youtube.com/@somechannel/videos", urls.OTHER),
    ],
)
def test_classify(url, expected):
    assert urls.classify(url) == expected


def test_noplaylist_turns_video_in_playlist_into_single_video():
    u = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabc123456789"
    assert urls.classify(u, noplaylist=True) == urls.VIDEO
    assert urls.canonical_video_url(u) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_only_youtube_hosts_supported_by_default():
    assert urls.is_supported("https://youtu.be/dQw4w9WgXcQ")
    assert not urls.is_supported("https://evil.example.com/watch?v=dQw4w9WgXcQ")
    assert not urls.is_supported("file:///etc/passwd")
    assert not urls.is_supported("https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ")


# ---- errors --------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "msg,kind,retry,global_",
    [
        ("ERROR: [youtube] x: Unable to download webpage: HTTP Error 503: Service Unavailable", "rate_limited", True, True),
        ("HTTP Error 429: Too Many Requests", "rate_limited", True, True),
        ("This content isn't available, try again later. The current session has been rate-limited by YouTube for up to an hour.", "rate_limited", True, True),
        ("ERROR: [youtube] x: Video unavailable", "permanent", False, False),
        ("ERROR: Private video. Sign in if you've been granted access", "permanent", False, False),
        ("Sign in to confirm you're not a bot", "blocked", True, True),
        ("<urlopen error [Errno 104] Connection reset by peer>", "network", True, False),
        ("HTTP Error 502: Bad Gateway", "network", True, False),
        ("ffmpeg not found. Please install", "ffmpeg", False, False),
        ("something totally unexpected", "unknown", True, False),
    ],
)
def test_error_classification(msg, kind, retry, global_):
    info = classify(RuntimeError(msg))
    assert (info.kind, info.retryable, info.rate_limited) == (kind, retry, global_)


def test_disk_full_is_not_retried():
    import errno

    assert classify(OSError(errno.ENOSPC, "No space left on device")).kind == "disk"


def test_ansi_codes_are_stripped_from_messages():
    assert classify("\x1b[0;31mERROR:\x1b[0m boom").message == "boom"


# ---- backend helpers -----------------------------------------------------------------------------
def test_format_selectors_cap_height():
    assert "[height<=720]" in video_format_selector("720")
    assert "height" not in video_format_selector("best")


def test_output_template_is_safe_and_ordered():
    t = Task(id="1", kind="video", url="u", source_url="u", options={}, playlist_title="Mix: 100% hits/ok?",
             playlist_index=7, playlist_count=250)
    tpl = output_template(t, Options(playlist_subfolders=True))
    assert "%%" in tpl  # literal percent signs escaped for yt-dlp's template engine
    folder, filename = tpl.split(os.sep)  # exactly one sub-folder; '/' and '?' in the title were sanitised away
    assert "?" not in folder and "/" not in folder
    assert filename.startswith("007 - ") and filename.endswith("%(title).150B [%(id)s].%(ext)s")
    assert "007 - " in tpl and tpl.endswith("%(title).150B [%(id)s].%(ext)s")
    flat = output_template(t, Options(playlist_subfolders=False))
    assert flat.count("/") == 0 and flat.startswith("007 - ")


def test_tracker_gives_single_monotonic_percentage_across_video_and_audio_streams():
    seen: list[float] = []
    tr = _Tracker(lambda **kv: seen.append(kv["percent"]) if "percent" in kv else None, lambda: False)
    fmts = [{"filesize": 9_000_000}, {"filesize": 1_000_000}]
    info = {"title": "T", "id": "abc", "requested_formats": fmts}
    # video stream 0 -> 100 %
    for b in (0, 3_000_000, 6_000_000, 9_000_000):
        tr.download_hook({"status": "downloading", "filename": "v.mp4", "downloaded_bytes": b, "total_bytes": 9_000_000, "speed": 1e6, "info_dict": info})
    tr.download_hook({"status": "finished", "filename": "v.mp4", "downloaded_bytes": 9_000_000, "total_bytes": 9_000_000, "info_dict": info})
    # audio stream starts again at 0: overall must NOT drop
    for b in (0, 500_000, 1_000_000):
        tr.download_hook({"status": "downloading", "filename": "a.m4a", "downloaded_bytes": b, "total_bytes": 1_000_000, "speed": 1e6, "info_dict": info})
    assert seen == sorted(seen), seen
    assert seen[-1] == 100.0
    assert 89 < seen[3] < 91  # after the video stream the bar sits at ~90 %, not 100 %


def test_tracker_raises_when_cancelled():
    from ytdlapp.backend import Cancelled

    tr = _Tracker(lambda **kv: None, lambda: True)
    with pytest.raises(Cancelled):
        tr.download_hook({"status": "downloading", "info_dict": {}})


# ---- progress / summary --------------------------------------------------------------------------
def _t(status, pct=0.0, kind="video", dur=None):
    now = time.time()
    return Task(id=Task.new_id(), kind=kind, url="u", source_url="u", options={}, status=status, percent=pct,
                started_at=now - dur if dur else None, finished_at=now if dur else None)


def test_summary_counts_percent_and_eta():
    tasks = [_t(Status.DONE, dur=10), _t(Status.DONE, dur=10), _t(Status.RUNNING, 50), _t(Status.QUEUED), _t(Status.FAILED),
             _t(Status.SKIPPED), _t(Status.CANCELLED)]
    s = summarize(tasks, workers=1)
    assert (s.total, s.done, s.failed, s.running, s.waiting, s.skipped, s.cancelled) == (5, 2, 1, 1, 1, 1, 1)
    assert s.percent == round(100 * (2 + 0.5 + 0 + 1) / 5, 1)  # failed counts as processed
    assert s.eta_seconds == int((0.5 + 1) * 10)
    assert not s.finished
    assert "2 of 5 done" in s.headline and "1 failed" in s.headline


def test_summary_finished_flag():
    assert summarize([_t(Status.DONE, dur=1), _t(Status.FAILED)]).finished
    assert not summarize([]).finished


def test_formatters():
    assert fmt_bytes(1536) == "1.5 KiB" and fmt_bytes(None) == "-"
    assert fmt_duration(75) == "1:15" and fmt_duration(3725) == "1:02:05"


# ---- store ---------------------------------------------------------------------------------------
def test_store_persists_and_resumes_running_as_queued(tmp_path):
    p = tmp_path / "q.json"
    s = Store(p, use_lock=False)
    t = Task(id="a1", kind="video", url="https://youtu.be/aaaaaaaaaaa", source_url="x", options={}, video_id="aaaaaaaaaaa")
    s.add_tasks([t])
    s.claim_next()
    s.update("a1", percent=33.0)
    s.close()
    s2 = Store(p, use_lock=False)
    (loaded,) = s2.tasks()
    assert loaded.status == Status.QUEUED and "Resumed" in loaded.note
    s2.close()


def test_store_survives_corrupt_file(tmp_path):
    p = tmp_path / "q.json"
    p.write_text("{not json")
    s = Store(p, use_lock=False)
    assert s.tasks() == []
    assert list(tmp_path.glob("q.corrupt-*.json"))
    s.close()


def test_store_lock_prevents_two_processes_on_one_queue(tmp_path):
    p = tmp_path / "q.json"
    a = Store(p)
    with pytest.raises(QueueLocked):
        Store(p)
    a.close()
    Store(p).close()  # released


def test_store_atomic_write_is_valid_json(tmp_path):
    p = tmp_path / "q.json"
    s = Store(p, use_lock=False)
    s.add_tasks([Task(id="a", kind="video", url="u", source_url="u", options={}, video_id="v")])
    s.flush()
    assert json.loads(p.read_text())["tasks"][0]["id"] == "a"
    s.close()


def test_options_normalization():
    o = Options(mode="nonsense", quality="1080p", audio_format="wav", audio_bitrate="999", playlist_start=0).normalized()
    assert (o.mode, o.quality, o.audio_format, o.audio_bitrate, o.playlist_start) == ("video", "1080", "mp3", "192", None)
