"""Command-line interface: `ytdl download|resume|retry|status|clear|doctor|terms|gui|web`."""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import __version__, config, runtime, urls
from .backend import BackendConfig, YtDlpBackend
from .disclaimer import FULL_TERMS, SHORT_NOTICE
from .engine import Engine, EngineConfig
from .models import AUDIO_BITRATES, AUDIO_FORMATS, QUALITIES, Mode, Options, Status
from .progress import (
    KIND_LABEL,
    describe_task,
    fmt_bytes,
    fmt_duration,
    fmt_speed,
    summarize,
)
from .store import QueueLocked, Store

EXIT_OK, EXIT_PARTIAL, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------


def _parse_rate(text: str | None) -> int | None:
    if not text:
        return None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmMgG]?)[bB]?\s*", text)
    if not m:
        raise argparse.ArgumentTypeError("rate limit looks like 500K, 2M or 1.5M (bytes per second)")
    mult = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[m.group(2).lower()]
    return int(float(m.group(1)) * mult)


def _setup_logging(verbose: bool) -> None:
    root = logging.getLogger("ytdlapp")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if root.handlers:
        return
    try:
        fh = logging.handlers.RotatingFileHandler(
            config.data_dir() / "ytdl.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(fh)
    except OSError:
        root.addHandler(logging.NullHandler())


def _enable_ansi() -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes

        k = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        return bool(k.SetConsoleMode(h, mode.value | 0x0004))
    except Exception:  # noqa: BLE001
        return False


def _out(msg: str = "") -> None:
    print(msg, flush=True)


def ensure_terms(accept_flag: bool) -> bool:
    if config.terms_accepted():
        return True
    if accept_flag:
        config.accept_terms()
        return True
    if sys.stdin and sys.stdin.isatty():
        _out(FULL_TERMS)
        answer = input("Type 'yes' to confirm you have read and accept these terms: ").strip().lower()
        if answer in {"yes", "y"}:
            config.accept_terms()
            return True
        _out("Terms not accepted. Exiting.")
        return False
    print(
        "You must accept the terms of responsible use first (see 'ytdl terms').\n"
        "Re-run with --accept-terms (or set YTDL_ACCEPT_TERMS=1) to confirm you accept them.",
        file=sys.stderr,
    )
    return False


def _open_store(args, name: str = "cli", lock: bool = True) -> Store:
    path = Path(args.queue) if getattr(args, "queue", None) else config.queue_path(name)
    return Store(path, use_lock=lock)


def _build_engine(store: Store, args, keep_alive: bool = False) -> Engine:
    fast = getattr(args, "fast", False)
    cfg = EngineConfig(
        workers=getattr(args, "workers", 2),
        max_attempts=getattr(args, "retries", 5),
        pace_min=0.0 if fast else 1.0,
        pace_max=0.0 if fast else 4.0,
        keep_alive=keep_alive,
    )
    backend = YtDlpBackend(
        BackendConfig(rate_limit=getattr(args, "rate_limit", None), cookies_file=getattr(args, "cookies", None)),
        log_sink=lambda level, msg: store.log(msg, level),
    )
    return Engine(store, backend, cfg)


# ---------------------------------------------------------------------------------------------
# live progress display
# ---------------------------------------------------------------------------------------------


class Renderer:
    """Interactive terminals get a live block; pipes/CI logs get clean one-line events."""

    def __init__(self, store: Store, engine: Engine):
        self.store, self.engine = store, engine
        self.live = sys.stdout.isatty() and _enable_ansi()
        self._height = 0
        self._seen: dict[str, tuple] = {}
        self._last_headline = 0.0
        self._first = True

    # -- low level
    def _clear(self) -> None:
        if self.live and self._height:
            sys.stdout.write(f"\x1b[{self._height}A\r\x1b[J")
            self._height = 0

    def _event(self, line: str) -> None:
        self._clear()
        _out(line)

    @staticmethod
    def _bar(pct: float, width: int = 28) -> str:
        filled = int(width * pct / 100)
        return "[" + "#" * filled + "-" * (width - filled) + f"] {pct:5.1f}%"

    def _trunc(self, text: str, n: int) -> str:
        return text if len(text) <= n else text[: n - 1] + "…"

    # -- main
    def render(self) -> None:
        _, tasks, meta = self.store.snapshot()
        summary = summarize(tasks, self.engine.config.workers)
        finished_n = summary.done + summary.failed

        for t in tasks:
            key = (t.status, t.attempts if t.status == Status.RETRYING else 0)
            if self._seen.get(t.id) == key:
                continue
            self._seen[t.id] = key
            pos = f"[{finished_n:>{len(str(summary.total))}}/{summary.total}]"
            name = self._trunc(t.label, 60)
            kind = KIND_LABEL.get(t.kind, t.kind)
            if t.status == Status.DONE:
                self._event(f"{pos} OK      {kind:<5} {name}  ({fmt_bytes(t.filesize)})")
            elif t.status == Status.FAILED:
                self._event(f"{pos} FAILED  {kind:<5} {name}  - {t.error}")
            elif t.status == Status.SKIPPED:
                self._event(f"        SKIPPED {kind:<5} {name}  - {t.note}")
            elif t.status == Status.RETRYING:
                self._event(f"        RETRY   {kind:<5} {name}  - {t.note}")

        cooldown = max(0.0, (meta.get("cooldown_until") or 0) - time.time())
        eta = fmt_duration(summary.eta_seconds) if summary.eta_seconds is not None else "-"
        line1 = f"{summary.headline}   {self._bar(summary.percent)}"
        line2 = f"Speed {fmt_speed(summary.speed)}   ETA {eta}"
        if cooldown >= 1:
            line2 += f"   | Server asked us to slow down - resuming in {int(cooldown)}s"
        active = [t for t in tasks if t.status in (Status.RUNNING, Status.RETRYING)]

        if self.live:
            self._clear()
            width = max(60, min(shutil.get_terminal_size((100, 24)).columns, 160)) - 1
            lines = [self._trunc(line1, width), self._trunc(line2, width)]
            for t in active[:6]:
                kind = KIND_LABEL.get(t.kind, t.kind)
                lines.append(self._trunc(f"  > {kind:<5} {self._trunc(t.label, 42):<42} {describe_task(t)}", width))
            sys.stdout.write("\n".join(lines) + "\n")
            sys.stdout.flush()
            self._height = len(lines)
        elif time.time() - self._last_headline > 30 or self._first:
            self._last_headline = time.time()
            self._first = False
            _out(f"-- {summary.headline} ({summary.percent:.0f}%) | speed {fmt_speed(summary.speed)} | ETA {eta}"
                 + (f" | cooling down {int(cooldown)}s" if cooldown >= 1 else ""))

    def finish(self) -> None:
        self._clear()


def _print_summary(store: Store, started: float) -> tuple[int, int]:
    tasks = store.tasks()
    s = summarize(tasks)
    failed = [t for t in tasks if t.status == Status.FAILED]
    _out("")
    _out("=" * 70)
    _out(f"Finished in {fmt_duration(time.time() - started)}: {s.done} done, {s.failed} failed, "
         f"{s.skipped} skipped, {s.cancelled} cancelled")
    done_bytes = sum((t.filesize or 0) for t in tasks if t.status == Status.DONE)
    if done_bytes:
        _out(f"Downloaded {fmt_bytes(done_bytes)}")
    if failed:
        _out("")
        _out("Failed items:")
        for t in failed:
            _out(f"  - {t.label[:70]}  [{t.error_kind}] {t.error}")
            if t.hint:
                _out(f"      hint: {t.hint}")
        _out("")
        _out("Run 'ytdl retry' to try only the failed items again (finished ones are not repeated).")
    _out("=" * 70)
    return s.done, s.failed


def _write_reports(store: Store, args) -> None:
    tasks = store.tasks()
    if getattr(args, "summary_json", None):
        Path(args.summary_json).write_text(
            json.dumps([t.to_dict() for t in tasks], indent=2), encoding="utf-8"
        )
    if getattr(args, "failed_file", None):
        links = list(dict.fromkeys(t.url for t in tasks if t.status == Status.FAILED))
        Path(args.failed_file).write_text("\n".join(links) + ("\n" if links else ""), encoding="utf-8")


def _drive(store: Store, engine: Engine, args) -> int:
    """Run the engine to completion with live output. Returns an exit code."""
    started = time.time()
    store.flush()
    renderer = Renderer(store, engine)
    engine.start()
    try:
        while not engine.wait(0.5):
            renderer.render()
        renderer.render()
        renderer.finish()
    except KeyboardInterrupt:
        renderer.finish()
        _out("\nStopping... progress is saved. Run 'ytdl resume' to continue where you left off.")
        engine.shutdown(timeout=20)
        store.close()
        return EXIT_INTERRUPTED
    done, failed = _print_summary(store, started)
    _write_reports(store, args)
    store.close()
    return EXIT_OK if failed == 0 else EXIT_PARTIAL


# ---------------------------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------------------------


def cmd_download(args) -> int:
    if not ensure_terms(args.accept_terms):
        return EXIT_USAGE
    links: list[str] = []
    for item in args.urls:
        links.extend(urls.extract_urls(item) or [item])
    for f in args.file or []:
        if f == "-":  # read links from standard input: cat links.txt | ytdl download -f -
            links.extend(urls.extract_urls(sys.stdin.read()))
            continue
        try:
            links.extend(urls.read_links_file(f))
        except OSError as exc:
            print(f"Cannot read links file {f}: {exc}", file=sys.stderr)
            return EXIT_USAGE
    links = list(dict.fromkeys(links))
    if not links:
        print("No links given. Pass URLs and/or --file links.txt", file=sys.stderr)
        return EXIT_USAGE

    out_dir = str(Path(args.output).expanduser().resolve())
    options = Options(
        mode=args.mode,
        quality=args.quality,
        audio_format=args.audio_format,
        audio_bitrate=args.audio_bitrate,
        out_dir=out_dir,
        playlist_subfolders=not args.no_subfolders,
        noplaylist=args.no_playlist,
        playlist_start=args.start,
        playlist_end=args.end,
        max_items=args.max_items,
    )
    try:
        store = _open_store(args)
    except QueueLocked as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    engine = _build_engine(store, args)
    res = engine.submit(links, options)
    for bad in res.invalid:
        print(f"Skipping unsupported link: {bad}", file=sys.stderr)
    if res.duplicates:
        _out(f"{res.duplicates} item(s) were already queued or downloaded and will not be repeated.")
    # Anything left over from a previous interrupted run is processed too.
    pending = store.active_count()
    if pending == 0:
        _out("Nothing to download.")
        store.close()
        return EXIT_OK if not res.invalid else EXIT_USAGE
    _out(f"Saving to: {out_dir}")
    _out(f"Reminder: {SHORT_NOTICE}\n")
    return _drive(store, engine, args)


def cmd_resume(args, retry_failed: bool = False) -> int:
    if not ensure_terms(args.accept_terms):
        return EXIT_USAGE
    try:
        store = _open_store(args)
    except QueueLocked as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    engine = _build_engine(store, args)
    if retry_failed or getattr(args, "retry_failed", False):
        n = store.retry_failed()
        _out(f"Re-queued {n} failed/cancelled item(s).")
    if store.active_count() == 0:
        _out("Nothing to do: no waiting or failed items in the queue.")
        store.close()
        return EXIT_OK
    return _drive(store, engine, args)


def cmd_retry(args) -> int:
    return cmd_resume(args, retry_failed=True)


def cmd_status(args) -> int:
    try:
        store = _open_store(args, lock=False)
    except QueueLocked as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    tasks = store.tasks()
    s = summarize(tasks)
    _out(f"Queue: {store.path}")
    _out(s.headline)
    for t in tasks:
        if args.all or t.status in (Status.FAILED, Status.RETRYING, Status.RUNNING, Status.QUEUED):
            _out(f"  {t.status:<9} {KIND_LABEL.get(t.kind, t.kind):<8} {t.label[:60]:<60} {describe_task(t)[:80]}")
    return EXIT_OK if s.failed == 0 else EXIT_PARTIAL


def cmd_clear(args) -> int:
    try:
        store = _open_store(args)
    except QueueLocked as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    statuses = (*Status.FINISHED, *Status.ACTIVE) if args.everything else Status.FINISHED
    removed = store.remove(statuses=statuses)
    store.close()
    _out(f"Removed {len(removed)} item(s) from the queue (downloaded files are untouched).")
    return EXIT_OK


def cmd_doctor(_args) -> int:
    _out(f"YT-DL App {__version__}  (Python {sys.version.split()[0]}, {sys.platform})")
    ok_all = True
    for name, ok, detail in runtime.diagnostics():
        _out(f"  [{'OK' if ok else '!!'}] {name}: {detail}")
        ok_all &= ok
    _out(f"  Data folder: {config.data_dir()}")
    _out(f"  Default download folder: {config.default_download_dir()}")
    if not ok_all:
        _out("\nSome checks failed; see messages above. Reinstalling with 'pip install -U yt-dl-app' usually fixes it.")
    return EXIT_OK if ok_all else EXIT_PARTIAL


def cmd_terms(_args) -> int:
    _out(FULL_TERMS)
    return EXIT_OK


def cmd_gui(_args) -> int:
    from . import gui

    gui.main()
    return EXIT_OK


def cmd_web(args) -> int:
    try:
        from .web import server
    except ImportError as exc:
        print(f"The web UI needs extra packages ({exc}). Install with: pip install 'yt-dl-app[web]'", file=sys.stderr)
        return EXIT_USAGE
    return server.run(
        host=args.host,
        port=args.port,
        token=args.token or os.environ.get("YTDL_ACCESS_TOKEN") or None,
        open_browser=args.open,
        download_dir=args.output,
        workers=args.workers,
    )


# ---------------------------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------------------------


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--queue", metavar="FILE", help="queue file to use (default: per-user data folder)")
    p.add_argument("--accept-terms", action="store_true", help="confirm you accept the terms of responsible use")
    p.add_argument("-w", "--workers", type=int, default=2, help="parallel downloads (default 2; more risks rate limits)")
    p.add_argument("--retries", type=int, default=5, help="attempts per item before giving up (default 5)")
    p.add_argument("--fast", action="store_true", help="no polite pause between items (more likely to hit rate limits)")
    p.add_argument("--rate-limit", type=_parse_rate, metavar="RATE", help="cap download speed, e.g. 2M")
    p.add_argument("--cookies", metavar="FILE", help="cookies.txt exported from a logged-in browser")
    p.add_argument("--summary-json", metavar="FILE", help="write the final queue state as JSON")
    p.add_argument("--failed-file", metavar="FILE", help="write links of failed items to this file")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ytdl",
        description="Resilient YouTube downloader: many links and playlists, automatic retries, resumable.",
        epilog=SHORT_NOTICE,
    )
    p.add_argument("--version", action="version", version=f"ytdl {__version__}")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging to the log file")
    sub = p.add_subparsers(dest="command", metavar="COMMAND")

    d = sub.add_parser("download", aliases=["dl"], help="download videos and/or playlists")
    d.add_argument("urls", nargs="*", metavar="URL", help="video or playlist links")
    d.add_argument("-f", "--file", action="append", metavar="FILE", help="text file with links (one or more per line)")
    d.add_argument("-m", "--mode", choices=Mode.ALL, default="video", help="video (MP4), audio, or both")
    d.add_argument("-q", "--quality", default="best", help=f"max video height: best, {', '.join(QUALITIES[1:])}")
    d.add_argument("-a", "--audio-format", choices=AUDIO_FORMATS, default="mp3")
    d.add_argument("--audio-bitrate", choices=AUDIO_BITRATES, default="192", help="kbps for MP3/M4A/Opus")
    d.add_argument("-o", "--output", default=str(config.default_download_dir()), help="download folder")
    d.add_argument("--no-playlist", action="store_true", help="a link to a video inside a playlist -> only that video")
    d.add_argument("--no-subfolders", action="store_true", help="do not create a folder per playlist")
    d.add_argument("--start", type=int, metavar="N", help="first playlist item to download (1-based)")
    d.add_argument("--end", type=int, metavar="N", help="last playlist item to download")
    d.add_argument("--max-items", type=int, metavar="N", help="at most N items from each playlist")
    _common(d)
    d.set_defaults(func=cmd_download)

    r = sub.add_parser("resume", help="continue waiting/interrupted items from the saved queue")
    r.add_argument("--retry-failed", action="store_true", help="also re-run items that failed")
    _common(r)
    r.set_defaults(func=cmd_resume)

    rt = sub.add_parser("retry", help="re-run only the failed items from the saved queue")
    _common(rt)
    rt.set_defaults(func=cmd_retry)

    st = sub.add_parser("status", help="show the saved queue")
    st.add_argument("--all", action="store_true", help="also list finished items")
    st.add_argument("--queue", metavar="FILE")
    st.set_defaults(func=cmd_status)

    cl = sub.add_parser("clear", help="remove finished items from the queue (files are kept)")
    cl.add_argument("--everything", action="store_true", help="also drop waiting items")
    cl.add_argument("--queue", metavar="FILE")
    cl.set_defaults(func=cmd_clear)

    sub.add_parser("doctor", help="check ffmpeg, JavaScript runtime and yt-dlp").set_defaults(func=cmd_doctor)
    sub.add_parser("terms", help="print the terms of responsible use").set_defaults(func=cmd_terms)
    sub.add_parser("gui", help="open the desktop app").set_defaults(func=cmd_gui)

    w = sub.add_parser("web", help="start the browser-based web service")
    w.add_argument("--host", default="127.0.0.1", help="bind address (use 0.0.0.0 inside containers)")
    w.add_argument("--port", type=int, default=8080)
    w.add_argument("--token", help="require this access token (or set YTDL_ACCESS_TOKEN)")
    w.add_argument("--open", action="store_true", help="open the browser automatically")
    w.add_argument("-o", "--output", default=None, help="server-side download folder")
    w.add_argument("-w", "--workers", type=int, default=2)
    w.set_defaults(func=cmd_web)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # never crash on odd console encodings
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_USAGE
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    raise SystemExit(main())
