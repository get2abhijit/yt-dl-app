"""The only module that talks to yt-dlp. Everything else works against the small Backend interface,
which keeps the engine testable and makes yt-dlp upgrades a one-file concern."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import runtime
from .models import Kind, Options, Task
from .planner import Entry, ResolveResult


class Cancelled(Exception):
    """Raised inside a download when the user cancelled or the app is shutting down."""


@dataclass
class DownloadResult:
    filepath: str = ""
    title: str = ""
    video_id: str = ""
    filesize: int | None = None


class Backend(Protocol):
    def resolve(self, url: str, options: Options, should_cancel: Callable[[], bool]) -> ResolveResult: ...

    def download(
        self, task: Task, on_update: Callable[..., None], should_cancel: Callable[[], bool]
    ) -> DownloadResult: ...


@dataclass
class BackendConfig:
    socket_timeout: int = 30
    rate_limit: int | None = None  # bytes per second
    cookies_file: str | None = None
    concurrent_fragments: int = 2


# --------------------------------------------------------------------------------------------------


def video_format_selector(quality: str) -> str:
    cap = "" if quality == "best" else f"[height<={quality}]"
    return (
        f"bv*{cap}[ext=mp4]+ba[ext=m4a]/b{cap}[ext=mp4]/"  # MP4/AAC streams: widest compatibility
        f"bv*{cap}+ba/b{cap}/b"  # fall back to anything (merged into MP4 by ffmpeg)
    )


def _esc(text: str) -> str:
    return text.replace("%", "%%")


def subfolder_name(task: Task, opts: Options) -> str:
    from yt_dlp.utils import sanitize_filename

    if opts.playlist_subfolders and task.playlist_title:
        return (sanitize_filename(task.playlist_title, restricted=False).strip(" .") or "playlist")[:100]
    return ""


def existing_output(task: Task, opts: Options) -> Path | None:
    """A previously downloaded file for this video (matched by the [id] in its name), if any."""
    if not task.video_id:
        return None
    folder = Path(opts.out_dir).expanduser()
    if sub := subfolder_name(task, opts):
        folder = folder / sub
    ext = opts.audio_format if task.kind == Kind.AUDIO else "mp4"
    suffix = f"[{task.video_id}].{ext}"
    try:
        for f in folder.iterdir():
            if f.is_file() and f.name.endswith(suffix):
                return f
    except OSError:
        pass
    return None


def output_template(task: Task, opts: Options) -> str:
    """Relative template (the folder comes from yt-dlp's 'paths: home')."""
    parts: list[str] = []
    if sub := subfolder_name(task, opts):
        parts.append(_esc(sub))
    prefix = ""
    if task.playlist_index:
        width = max(2, len(str(task.playlist_count or task.playlist_index)))
        prefix = f"{task.playlist_index:0{width}d} - "
    parts.append(_esc(prefix) + "%(title).150B [%(id)s].%(ext)s")
    return os.path.join(*parts)


class _Tracker:
    """Collapses yt-dlp's per-stream progress (video stream, then audio stream, then merge) into one
    monotonic 0-100% figure, so progress never jumps back to 0 halfway through an item."""

    def __init__(self, on_update: Callable[..., None], should_cancel: Callable[[], bool]):
        self.on_update = on_update
        self.should_cancel = should_cancel
        self.streams: dict[str, tuple[int, int | None]] = {}
        self.finished_streams = 0
        self.best_pct = 0.0
        self.title_sent = ""

    def download_hook(self, d: dict) -> None:
        if self.should_cancel():
            raise Cancelled()
        info = d.get("info_dict") or {}
        update: dict = {}
        title = info.get("title") or ""
        if title and title != self.title_sent:
            self.title_sent = title
            update["title"] = title
            if info.get("id"):
                update["video_id"] = info["id"]

        status = d.get("status")
        key = d.get("filename") or d.get("tmpfilename") or "stream"
        formats = info.get("requested_formats") or []
        n_streams = max(1, len(formats))
        expected_total = None
        if formats and all((f.get("filesize") or f.get("filesize_approx")) for f in formats):
            expected_total = sum(int(f.get("filesize") or f.get("filesize_approx")) for f in formats)

        if status == "downloading":
            done = int(d.get("downloaded_bytes") or 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            self.streams[key] = (done, int(total) if total else None)
            update["phase"] = "Downloading"
            if d.get("speed"):
                update["speed"] = float(d["speed"])
        elif status == "finished":
            size = int(d.get("total_bytes") or d.get("downloaded_bytes") or 0)
            if key not in self.streams or self.streams[key][0] != size:
                self.streams[key] = (size, size or None)
            self.finished_streams = sum(1 for dn, tt in self.streams.values() if tt and dn >= tt)

        done_all = sum(dn for dn, _ in self.streams.values())
        if expected_total:
            pct = 100.0 * done_all / expected_total
            update["bytes_total"] = expected_total
        else:
            # sizes unknown up front: average stream-by-stream
            frac = 0.0
            for dn, tt in self.streams.values():
                frac += min(1.0, dn / tt) if tt else 0.0
            pct = 100.0 * frac / n_streams
            totals = [tt for _, tt in self.streams.values()]
            if len(self.streams) == n_streams and all(totals):
                update["bytes_total"] = sum(totals)
        self.best_pct = max(self.best_pct, min(pct, 100.0))
        update["percent"] = round(self.best_pct, 1)
        update["bytes_done"] = done_all

        speed = update.get("speed") or d.get("speed")
        total_known = update.get("bytes_total")
        if speed and total_known and total_known > done_all:
            update["eta"] = int((total_known - done_all) / speed)
        elif d.get("eta") is not None and n_streams == 1:
            update["eta"] = int(d["eta"])
        self.on_update(**update)

    def postprocessor_hook(self, d: dict) -> None:
        if self.should_cancel():
            raise Cancelled()
        if d.get("status") != "started":
            return
        phase = {
            "Merger": "Merging video + audio",
            "FFmpegExtractAudio": "Converting audio",
            "FFmpegVideoConvertor": "Converting video",
            "FFmpegVideoRemuxer": "Remuxing",
            "FFmpegMetadata": "Writing tags",
            "MoveFiles": "Finishing",
        }.get(d.get("postprocessor", ""), "Processing")
        self.on_update(phase=phase, speed=None, eta=None)


class _QuietLogger:
    """Route yt-dlp's chatter: warnings go to the app log (de-duplicated), the rest is dropped."""

    def __init__(self, sink: Callable[[str, str], None] | None):
        self.sink = sink
        self._seen: set[str] = set()

    def debug(self, msg: str) -> None:  # noqa: D102
        pass

    info = debug

    def warning(self, msg: str) -> None:
        if self.sink and msg not in self._seen and len(self._seen) < 200:
            self._seen.add(msg)
            self.sink("warning", msg)

    def error(self, msg: str) -> None:
        pass  # the raised exception carries the same text


class YtDlpBackend:
    def __init__(self, config: BackendConfig | None = None, log_sink: Callable[[str, str], None] | None = None):
        self.config = config or BackendConfig()
        self.log_sink = log_sink

    # ---- shared options ---------------------------------------------------------------------
    def _base(self) -> dict:
        c = self.config
        o: dict = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "logger": _QuietLogger(self.log_sink),
            "socket_timeout": c.socket_timeout,
            "retries": 3,
            "fragment_retries": 5,
            "extractor_retries": 2,
            "file_access_retries": 3,
            "retry_sleep_functions": {
                "http": lambda n: min(2.0 * (2**n), 30.0),
                "fragment": lambda n: min(1.0 * (2**n), 20.0),
                "extractor": lambda n: min(3.0 * (2**n), 30.0),
            },
            "windowsfilenames": True,
            "continuedl": True,
            "overwrites": False,
        }
        if ff := runtime.find_ffmpeg():
            o["ffmpeg_location"] = ff
        if js := runtime.js_runtimes_option():
            o["js_runtimes"] = js
        if c.cookies_file:
            o["cookiefile"] = c.cookies_file
        if c.rate_limit:
            o["ratelimit"] = c.rate_limit
        return o

    # ---- resolve ----------------------------------------------------------------------------
    def resolve(self, url: str, options: Options, should_cancel: Callable[[], bool]) -> ResolveResult:
        import yt_dlp

        opts = self._base()
        opts.update({"extract_flat": "in_playlist", "skip_download": True, "noplaylist": options.noplaylist})
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if should_cancel():
            raise Cancelled()
        if not info:
            raise RuntimeError("Nothing found at this link")

        title = info.get("title") or info.get("id") or "playlist"
        flat: list[dict] = []

        def walk(node: dict) -> None:
            entries = node.get("entries")
            if entries is None:
                flat.append(node)
                return
            for e in entries:
                if e:
                    walk(e)

        walk(info)
        result = ResolveResult(title=title, is_playlist=info.get("entries") is not None)
        for i, e in enumerate(flat, 1):
            link = e.get("url") or e.get("webpage_url") or ""
            if link and not link.startswith("http") and e.get("id"):
                link = f"https://www.youtube.com/watch?v={e['id']}"
            if not link and e.get("id"):
                link = f"https://www.youtube.com/watch?v={e['id']}"
            if link:
                result.entries.append(Entry(url=link, id=e.get("id") or "", title=e.get("title") or "", index=i))
        if not result.entries:
            raise RuntimeError("No videos found at this link")
        return result

    # ---- download ---------------------------------------------------------------------------
    def download(
        self, task: Task, on_update: Callable[..., None], should_cancel: Callable[[], bool]
    ) -> DownloadResult:
        import yt_dlp

        options = task.opts().normalized()
        out_dir = Path(options.out_dir).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)

        if (already := existing_output(task, options)) is not None:
            on_update(phase="Already downloaded", percent=100.0)
            return DownloadResult(
                filepath=str(already), title=task.title, video_id=task.video_id, filesize=already.stat().st_size
            )

        # Each task downloads and post-processes entirely inside its own private folder, then only the
        # finished file is moved into out_dir. Sharing out_dir would let the audio task pick up the video
        # task's finished file as its "already downloaded" source and delete it after MP3 conversion.
        work = out_dir / ".ytdl-tmp" / task.id
        tracker = _Tracker(on_update, should_cancel)
        opts = self._base()
        opts.update(
            {
                "paths": {"home": str(work)},
                "outtmpl": output_template(task, options),
                "noplaylist": True,
                "progress_hooks": [tracker.download_hook],
                "postprocessor_hooks": [tracker.postprocessor_hook],
                "concurrent_fragment_downloads": self.config.concurrent_fragments,
            }
        )
        post: list[dict] = []
        if task.kind == Kind.AUDIO:
            opts["format"] = "bestaudio/best"
            post.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": options.audio_format,
                    "preferredquality": options.audio_bitrate,
                }
            )
        else:
            opts["format"] = video_format_selector(options.quality)
            opts["merge_output_format"] = "mp4"
        post.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True})
        opts["postprocessors"] = post

        on_update(phase="Starting", percent=0.0, speed=None, eta=None)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(task.url, download=True)
        except Exception:
            if should_cancel():
                raise Cancelled() from None
            raise
        if should_cancel():
            raise Cancelled()
        if not info:
            raise RuntimeError("yt-dlp returned no information")

        path = ""
        for dl in reversed(info.get("requested_downloads") or []):
            if dl.get("filepath"):
                path = dl["filepath"]
                break
        path = path or info.get("filepath") or info.get("_filename") or ""
        if not path or not Path(path).is_file():
            raise RuntimeError("Download finished but the output file was not found")
        try:
            rel = Path(path).resolve().relative_to(work.resolve())
        except ValueError:
            rel = Path(Path(path).name)
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path, dest)  # replaces an older copy of the same file
        shutil.rmtree(work, ignore_errors=True)  # kept on failure so a retry can resume the .part file
        try:
            work.parent.rmdir()  # only succeeds when no other task is using it
        except OSError:
            pass
        return DownloadResult(
            filepath=str(dest), title=info.get("title") or "", video_id=info.get("id") or "", filesize=dest.stat().st_size
        )
