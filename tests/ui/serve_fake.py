import sys
import tempfile

import uvicorn

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
from conftest import FakeBackend, make_playlist

from ytdlapp.engine import Engine, EngineConfig
from ytdlapp.store import Store
from ytdlapp.web.server import Limits, create_app

PL = "https://www.youtube.com/playlist?list=PLabcdefghijk"
XSS = '<img src=x onerror=window.__xss=1>'
pl = make_playlist(PL, 6, "List <b>bold</b>")
pl.entries[1].id = XSS
pl.entries[1].title = XSS
bad = pl.entries[3].url
be = FakeBackend(script={bad: [RuntimeError("Video unavailable. This video is private")]}, playlists={PL: pl}, work_time=0.1)
store = Store(None)
eng = Engine(store, be, EngineConfig(workers=2, keep_alive=True, backoff_base=0.1, pace_min=0, pace_max=0, cooldown_base=1, cooldown_max=1))
app = create_app(store=store, engine=eng, download_dir=tempfile.mkdtemp(), limits=Limits(retention_hours=0))
uvicorn.run(app, host="127.0.0.1", port=18090, log_level="warning")
