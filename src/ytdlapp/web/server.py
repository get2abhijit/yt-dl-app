"""Browser-based web service.

Downloads run on the machine hosting this service (your PC, a container, a Codespace...) and every
finished file is then saved to *your* computer through the browser, one by one or as a ZIP.

Not multi-tenant: one instance = one shared queue. Protect it with an access token if it is reachable
by anyone but you."""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .. import __version__, config, runtime, urls
from ..backend import Backend, BackendConfig, YtDlpBackend
from ..disclaimer import FULL_TERMS, SHORT_NOTICE
from ..engine import Engine, EngineConfig
from ..models import AUDIO_BITRATES, AUDIO_FORMATS, QUALITIES, Options, Status, Task
from ..progress import KIND_LABEL, STATUS_LABEL, describe_task, summarize
from ..store import Store

STATIC = Path(__file__).parent / "static"
COOKIE = "ytdl_session"
MAX_ROWS = 500


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Limits:
    max_urls_per_request: int = 50
    max_queue: int = 3000
    max_playlist_items: int = 500
    retention_hours: int = 24

    @classmethod
    def from_env(cls) -> Limits:
        return cls(
            _env_int("YTDL_MAX_URLS", 50),
            _env_int("YTDL_MAX_QUEUE", 3000),
            _env_int("YTDL_MAX_PLAYLIST_ITEMS", 500),
            _env_int("YTDL_RETENTION_HOURS", 24),
        )


class JobRequest(BaseModel):
    text: str = Field("", max_length=200_000, description="Any text containing links (one per line is typical)")
    urls: list[str] = Field(default_factory=list, max_length=1000)
    mode: Literal["video", "audio", "both"] = "video"
    quality: str = "best"
    audio_format: Literal["mp3", "m4a", "opus"] = "mp3"
    audio_bitrate: Literal["320", "256", "192", "128"] = "192"
    noplaylist: bool = False
    playlist_start: int | None = Field(None, ge=1)
    playlist_end: int | None = Field(None, ge=1)
    accept_terms: bool = False


class IdsRequest(BaseModel):
    ids: list[str] | None = None


class ClearRequest(BaseModel):
    delete_files: bool = False


class LoginRequest(BaseModel):
    token: str = Field(max_length=500)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def create_app(
    *,
    store: Store | None = None,
    backend: Backend | None = None,
    engine: Engine | None = None,
    token: str | None = None,
    download_dir: str | Path | None = None,
    limits: Limits | None = None,
    workers: int = 2,
    allowed_hosts: set[str] | None = None,
    start_engine: bool = True,
) -> FastAPI:
    out_dir = Path(download_dir or os.environ.get("YTDL_DOWNLOAD_DIR") or config.data_dir() / "web-downloads")
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    limits = limits or Limits.from_env()
    store = store or Store(config.queue_path("web"))
    if engine is None:
        backend = backend or YtDlpBackend(BackendConfig(), log_sink=lambda lv, m: store.log(m, lv))
        engine = Engine(store, backend, EngineConfig(workers=workers, keep_alive=True))
    secret = secrets.token_bytes(32)

    def session_value() -> str:
        return hmac.new(secret, (token or "").encode(), hashlib.sha256).hexdigest()

    @asynccontextmanager
    async def lifespan(_app):
        if start_engine:
            engine.start()
        stop = threading.Event()
        if limits.retention_hours > 0:
            threading.Thread(target=_janitor, args=(stop,), daemon=True, name="janitor").start()
        yield
        stop.set()
        engine.shutdown(wait=True, timeout=10)
        store.close()

    app = FastAPI(title="YT-DL App", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store, app.state.engine, app.state.out_dir = store, engine, out_dir

    # ---------------------------------------------------------------- housekeeping
    def _delete_task_file(t: Task) -> None:
        if t.filepath and _inside(Path(t.filepath), out_dir):
            try:
                Path(t.filepath).unlink(missing_ok=True)
                parent = Path(t.filepath).parent
                if parent != out_dir and _inside(parent, out_dir) and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass

    def _janitor(stop: threading.Event) -> None:
        while not stop.wait(600):
            cutoff = time.time() - limits.retention_hours * 3600
            old = [t for t in store.tasks() if t.status in Status.FINISHED and (t.finished_at or t.created_at) < cutoff]
            for t in store.remove([t.id for t in old]):
                _delete_task_file(t)

    # ---------------------------------------------------------------- security middleware
    @app.middleware("http")
    async def security(request: Request, call_next):
        if allowed_hosts is not None:  # DNS-rebinding protection when bound to loopback
            host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if host not in allowed_hosts:
                return JSONResponse({"detail": "Host not allowed"}, status_code=403)
        path = request.url.path
        if token and path.startswith("/api/") and path not in ("/api/login", "/api/health"):
            supplied = request.headers.get("authorization", "")
            ok = supplied.startswith("Bearer ") and hmac.compare_digest(supplied[7:], token)
            ok = ok or hmac.compare_digest(request.cookies.get(COOKIE, ""), session_value())
            if not ok:
                return JSONResponse({"detail": "Access token required"}, status_code=401)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # ---------------------------------------------------------------- static UI
    def _static(name: str, media: str):
        f = STATIC / name
        if not f.exists():
            raise HTTPException(404)
        return FileResponse(f, media_type=media, headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    def index():
        return _static("index.html", "text/html; charset=utf-8")

    @app.get("/app.js", include_in_schema=False)
    def app_js():
        return _static("app.js", "text/javascript; charset=utf-8")

    @app.get("/style.css", include_in_schema=False)
    def style_css():
        return _static("style.css", "text/css; charset=utf-8")

    # ---------------------------------------------------------------- API
    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "version": __version__,
            "ffmpeg": bool(runtime.find_ffmpeg()),
            "js_runtime": bool(runtime.find_js_runtime()),
            "auth_required": bool(token),
        }

    @app.post("/api/login")
    def login(body: LoginRequest, request: Request, response: Response):
        if not token or not hmac.compare_digest(body.token, token):
            time.sleep(0.5)  # blunt brute-force speed bump
            raise HTTPException(401, "Wrong access token")
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(COOKIE, session_value(), httponly=True, samesite="strict", secure=secure, max_age=30 * 86400)
        return {"ok": True}

    @app.get("/api/terms")
    def terms():
        return {"short": SHORT_NOTICE, "full": FULL_TERMS}

    @app.get("/api/config")
    def get_config():
        return {
            "qualities": list(QUALITIES),
            "audio_formats": list(AUDIO_FORMATS),
            "audio_bitrates": list(AUDIO_BITRATES),
            "max_urls_per_request": limits.max_urls_per_request,
            "max_playlist_items": limits.max_playlist_items,
            "retention_hours": limits.retention_hours,
            "version": __version__,
        }

    def public_task(t: Task) -> dict:
        has_file = t.status == Status.DONE and t.filepath and Path(t.filepath).exists() and _inside(Path(t.filepath), out_dir)
        playlist = ""
        if t.playlist_title:
            playlist = t.playlist_title + (f"  #{t.playlist_index}/{t.playlist_count}" if t.playlist_index else "")
        return {
            "id": t.id,
            "kind": t.kind,
            "kind_label": KIND_LABEL.get(t.kind, t.kind),
            "label": t.label,
            "status": t.status,
            "status_label": STATUS_LABEL.get(t.status, t.status),
            "status_text": describe_task(t),
            "percent": round(t.percent, 1),
            "attempts": t.attempts,
            "error": t.error,
            "hint": t.hint,
            "filesize": t.filesize,
            "playlist": playlist,
            "file": f"/api/files/{t.id}" if has_file else None,
            "filename": Path(t.filepath).name if has_file else None,
        }

    order = {Status.RUNNING: 0, Status.RETRYING: 1, Status.FAILED: 2, Status.QUEUED: 3, Status.DONE: 4}

    @app.get("/api/state")
    def state(since: int | None = None, status: str | None = None, limit: int = MAX_ROWS):
        version, tasks, meta = store.snapshot()
        if since is not None and since == version and not meta.get("cooldown_until"):
            return {"version": version, "unchanged": True}
        summary = summarize(tasks, engine.config.workers)
        counts = {s: sum(1 for t in tasks if t.status == s) for s in (*Status.ACTIVE, *Status.FINISHED)}
        shown = [t for t in tasks if (status in (None, "", "all") or t.status == status or
                                      (status == "active" and t.status in Status.ACTIVE))]
        if status in (None, "", "all"):
            shown.sort(key=lambda t: order.get(t.status, 5))  # stable: queue order kept within a group
        limit = max(1, min(limit, 2000))
        cooldown = max(0.0, (meta.get("cooldown_until") or 0.0) - time.time())
        done_files = sum(1 for t in tasks if t.status == Status.DONE and t.filepath)
        return {
            "version": version,
            "summary": summary.to_dict(),
            "counts": counts,
            "paused": engine.paused,
            "cooldown_seconds": int(cooldown),
            "total_rows": len(shown),
            "downloadable": done_files,
            "tasks": [public_task(t) for t in shown[:limit]],
            "logs": store.recent_logs(40),
        }

    @app.post("/api/jobs")
    def add_jobs(req: JobRequest):
        if not req.accept_terms:
            raise HTTPException(400, "You must confirm you have the right to download this content and accept the terms.")
        links = list(dict.fromkeys([*req.urls, *urls.extract_urls(req.text)]))
        links = [u for ln in links for u in (urls.extract_urls(ln) or [ln])]
        links = list(dict.fromkeys(links))
        if not links:
            raise HTTPException(400, "No links found.")
        if len(links) > limits.max_urls_per_request:
            raise HTTPException(413, f"At most {limits.max_urls_per_request} links per request.")
        if len(store.tasks()) + len(links) > limits.max_queue:
            raise HTTPException(429, "The queue is full. Clear finished items first.")
        options = Options(
            mode=req.mode,
            quality=req.quality,
            audio_format=req.audio_format,
            audio_bitrate=req.audio_bitrate,
            out_dir=str(out_dir),
            noplaylist=req.noplaylist,
            playlist_start=req.playlist_start,
            playlist_end=req.playlist_end,
            max_items=limits.max_playlist_items,
        ).normalized()
        res = engine.submit(links, options)
        if res.added == 0 and res.invalid and not res.duplicates:
            raise HTTPException(400, "Only YouTube links are supported.")
        return {"added": res.added, "duplicates": res.duplicates, "invalid": list(res.invalid)}

    @app.post("/api/retry")
    def retry(req: IdsRequest):
        return {"requeued": engine.retry_failed(req.ids)}

    @app.post("/api/cancel")
    def cancel(req: IdsRequest):
        if req.ids:
            for tid in req.ids:
                engine.cancel(tid)
        else:
            engine.cancel_all()
        return {"ok": True}

    @app.post("/api/pause")
    def pause():
        engine.pause()
        return {"paused": True}

    @app.post("/api/resume")
    def resume():
        engine.resume()
        return {"paused": False}

    @app.post("/api/clear")
    def clear(req: ClearRequest):
        removed = store.remove()
        if req.delete_files:
            for t in removed:
                _delete_task_file(t)
        return {"removed": len(removed)}

    def _done_task(task_id: str) -> Task:
        t = store.get(task_id)
        if not t or t.status != Status.DONE or not t.filepath:
            raise HTTPException(404, "File not available")
        p = Path(t.filepath)
        if not p.is_file() or not _inside(p, out_dir):
            raise HTTPException(404, "File not available")
        return t

    @app.get("/api/files/{task_id}")
    def get_file(task_id: str):
        t = _done_task(task_id)
        p = Path(t.filepath)
        media = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        return FileResponse(p, media_type=media, filename=p.name)

    @app.get("/api/zip")
    def get_zip(ids: str | None = None):
        wanted = set(ids.split(",")) if ids else None
        files: list[Path] = []
        for t in store.tasks():
            if t.status == Status.DONE and t.filepath and (wanted is None or t.id in wanted):
                p = Path(t.filepath)
                if p.is_file() and _inside(p, out_dir):
                    files.append(p)
        if not files:
            raise HTTPException(404, "Nothing to download yet")
        tmpdir = Path(tempfile.mkdtemp(prefix="ytdl-zip-", dir=config.data_dir()))
        zpath = tmpdir / "yt-dl-app-downloads.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED, allowZip64=True) as z:  # media is already compressed
            for p in dict.fromkeys(files):
                z.write(p, arcname=str(p.resolve().relative_to(out_dir)))
        return FileResponse(
            zpath,
            media_type="application/zip",
            filename="yt-dl-app-downloads.zip",
            background=BackgroundTask(shutil.rmtree, tmpdir, True),
        )

    return app


# --------------------------------------------------------------------------------------------------


def _is_loopback(host: str) -> bool:
    return host in {"127.0.0.1", "localhost", "::1"}


def run(
    host: str = "127.0.0.1",
    port: int = 8080,
    token: str | None = None,
    open_browser: bool = False,
    download_dir: str | None = None,
    workers: int = 2,
) -> int:
    import uvicorn

    allowed = {"localhost", "127.0.0.1", "::1"} if _is_loopback(host) and not token else None
    if not _is_loopback(host) and not token:
        print(
            f"WARNING: listening on {host}:{port} WITHOUT an access token. Anyone who can reach this port can queue "
            "downloads and read the files. Set --token / YTDL_ACCESS_TOKEN unless the network already restricts access.",
            file=sys.stderr,
        )
    app = create_app(token=token, download_dir=download_dir, workers=workers, allowed_hosts=allowed)
    url = f"http://{'localhost' if _is_loopback(host) else host}:{port}/"
    print(f"YT-DL App web UI: {url}   (Ctrl+C to stop)")
    print(f"Reminder: {SHORT_NOTICE}")
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0
