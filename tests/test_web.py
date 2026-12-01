from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pytest
from conftest import FakeBackend, make_playlist
from fastapi.testclient import TestClient

from ytdlapp.engine import Engine, EngineConfig
from ytdlapp.models import Status, Task
from ytdlapp.store import Store
from ytdlapp.web.server import Limits, create_app

VID = "https://www.youtube.com/watch?v=aaaaaaaaaaa"
PL = "https://www.youtube.com/playlist?list=PLabcdefghijk"


@pytest.fixture
def make_client(tmp_path):
    opened = []

    def _make(backend=None, token=None, limits=None, allowed_hosts=None):
        store = Store(None)
        engine = Engine(
            store,
            backend or FakeBackend(),
            EngineConfig(workers=2, keep_alive=True, backoff_base=0.01, backoff_max=0.05, pace_min=0, pace_max=0,
                         cooldown_base=0.05, cooldown_max=0.1),
        )
        app = create_app(store=store, engine=engine, token=token, download_dir=tmp_path / "web-out",
                         limits=limits or Limits(retention_hours=0), allowed_hosts=allowed_hosts)
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        return client, store

    yield _make
    for c in opened:
        c.__exit__(None, None, None)


def wait_for(fn, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        val = fn()
        if val:
            return val
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


def body(**kw):
    return {"text": VID, "accept_terms": True, **kw}


def test_static_ui_and_security_headers(make_client):
    c, _ = make_client()
    r = c.get("/")
    assert r.status_code == 200 and "YT-DL App" in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/app.js").status_code == 200 and c.get("/style.css").status_code == 200
    assert c.get("/api/health").json()["status"] == "ok"
    assert "copyright" in c.get("/api/terms").json()["full"].lower()


def test_terms_must_be_accepted(make_client):
    c, _ = make_client()
    r = c.post("/api/jobs", json={"text": VID, "accept_terms": False})
    assert r.status_code == 400 and "terms" in r.json()["detail"].lower()


def test_only_youtube_links_accepted(make_client):
    c, _ = make_client()
    r = c.post("/api/jobs", json=body(text="https://evil.example.com/a.mp4 file:///etc/passwd"))
    assert r.status_code == 400
    r = c.post("/api/jobs", json={"text": "no links here", "accept_terms": True})
    assert r.status_code == 400


def test_download_save_and_zip_flow(make_client):
    c, store = make_client()
    r = c.post("/api/jobs", json=body())
    assert r.status_code == 200 and r.json()["added"] == 1
    st = wait_for(lambda: (s := c.get("/api/state").json())["summary"]["finished"] and s)
    (row,) = st["tasks"]
    assert row["status"] == "done" and row["file"] and row["filename"].endswith(".mp4")
    assert "/" not in row["filename"] and "filepath" not in row  # no server paths leak
    f = c.get(row["file"])
    assert f.status_code == 200 and len(f.content) == 2048
    assert "attachment" in f.headers["content-disposition"]
    z = c.get("/api/zip")
    assert z.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert names == ["aaaaaaaaaaa.mp4"]


def test_playlist_progress_state_and_retry_failed(make_client):
    pl = make_playlist(PL, 6)
    bad = pl.entries[2].url
    c, _ = make_client(FakeBackend(script={bad: [RuntimeError("Video unavailable")]}, playlists={PL: pl}))
    c.post("/api/jobs", json=body(text=PL)).raise_for_status()
    st = wait_for(lambda: (s := c.get("/api/state").json())["summary"]["finished"] and s)
    assert st["counts"]["done"] == 5 and st["counts"]["failed"] == 1
    assert st["tasks"][0]["status"] == "failed"  # failures float to the top
    assert "slow down" not in str(st)  # no cooldown banner data without a rate limit
    assert c.post("/api/retry", json={}).json()["requeued"] == 1
    st = wait_for(lambda: (s := c.get("/api/state").json())["counts"]["done"] == 6 and s)
    assert st["summary"]["percent"] == 100.0


def test_state_unchanged_shortcut(make_client):
    c, _ = make_client()
    v = c.get("/api/state").json()["version"]
    assert c.get(f"/api/state?since={v}").json() == {"version": v, "unchanged": True}


def test_status_filter_and_row_limit(make_client):
    pl = make_playlist(PL, 30)
    c, _ = make_client(FakeBackend(playlists={PL: pl}))
    c.post("/api/jobs", json=body(text=PL)).raise_for_status()
    wait_for(lambda: c.get("/api/state").json()["summary"]["finished"])
    st = c.get("/api/state?status=done&limit=10").json()
    assert len(st["tasks"]) == 10 and st["total_rows"] == 30


def test_file_endpoint_refuses_paths_outside_download_dir(make_client, tmp_path):
    c, store = make_client()
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    t = Task(id="evil1", kind="video", url="u", source_url="u", options={}, status=Status.DONE, filepath=str(secret))
    store.add_tasks([t])
    assert c.get("/api/files/evil1").status_code == 404
    assert "evil1" not in [r["id"] for r in c.get("/api/state").json()["tasks"] if r["file"]]
    assert c.get("/api/zip").status_code == 404  # nothing legitimate to zip
    assert c.get("/api/files/..%2f..%2fetc%2fpasswd").status_code == 404


def test_access_token_protects_api(make_client):
    c, _ = make_client(token="s3cret-token")
    assert c.get("/api/health").json()["auth_required"] is True
    assert c.get("/").status_code == 200  # the page itself must load to show the login box
    assert c.get("/api/state").status_code == 401
    assert c.post("/api/jobs", json=body()).status_code == 401
    assert c.get("/api/state", headers={"Authorization": "Bearer s3cret-token"}).status_code == 200
    assert c.get("/api/state", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.post("/api/login", json={"token": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"token": "s3cret-token"}).status_code == 200
    assert c.get("/api/state").status_code == 200  # session cookie now set
    cookie = c.headers.get("set-cookie") or ""
    assert "token" not in cookie.lower() or "s3cret" not in cookie  # raw token never stored in the cookie


def test_host_header_allow_list_blocks_dns_rebinding(make_client):
    c, _ = make_client(allowed_hosts={"localhost", "127.0.0.1"})
    assert c.get("/api/health", headers={"Host": "localhost:8080"}).status_code == 200
    assert c.get("/api/health", headers={"Host": "evil.example.com"}).status_code == 403


def test_request_limits(make_client):
    c, _ = make_client(limits=Limits(max_urls_per_request=2, retention_hours=0))
    links = " ".join(f"https://youtu.be/{i:011d}" for i in range(3))
    assert c.post("/api/jobs", json=body(text=links)).status_code == 413


def test_clear_finished_optionally_deletes_files(make_client):
    c, store = make_client()
    c.post("/api/jobs", json=body()).raise_for_status()
    wait_for(lambda: c.get("/api/state").json()["summary"]["finished"])
    path = Path(store.tasks()[0].filepath)
    assert path.exists()
    assert c.post("/api/clear", json={"delete_files": True}).json()["removed"] == 1
    assert not path.exists() and c.get("/api/state").json()["tasks"] == []


def test_pause_resume_and_cancel_endpoints(make_client):
    pl = make_playlist(PL, 8)
    c, store = make_client(FakeBackend(playlists={PL: pl}, work_time=0.3))
    assert c.post("/api/pause").json() == {"paused": True}
    c.post("/api/jobs", json=body(text=PL)).raise_for_status()
    time.sleep(0.4)
    assert c.get("/api/state").json()["paused"] is True
    assert c.get("/api/state").json()["summary"]["total"] <= 1
    c.post("/api/resume")
    time.sleep(0.8)
    c.post("/api/cancel", json={})
    wait_for(lambda: c.get("/api/state").json()["summary"]["finished"] or c.get("/api/state").json()["counts"]["cancelled"] > 0)
