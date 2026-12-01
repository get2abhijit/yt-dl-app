"""Plain data types shared by the engine, store and every front end."""

from __future__ import annotations

import copy
import time
import uuid
from dataclasses import asdict, dataclass, field, fields

# --- string "enums" (plain strings keep JSON persistence trivial) -------------------------------


class Mode:
    VIDEO = "video"
    AUDIO = "audio"
    BOTH = "both"
    ALL = (VIDEO, AUDIO, BOTH)


class Kind:
    VIDEO = "video"
    AUDIO = "audio"
    RESOLVE = "resolve"  # expand a playlist/channel link into individual video tasks


class Status:
    QUEUED = "queued"
    RUNNING = "running"
    RETRYING = "retrying"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"

    ACTIVE = (QUEUED, RUNNING, RETRYING)
    FINISHED = (DONE, FAILED, CANCELLED, SKIPPED)


QUALITIES = ("best", "2160", "1440", "1080", "720", "480", "360", "240")
AUDIO_FORMATS = ("mp3", "m4a", "opus")
AUDIO_BITRATES = ("320", "256", "192", "128")


@dataclass
class Options:
    mode: str = Mode.VIDEO
    quality: str = "best"  # max video height, or "best"
    audio_format: str = "mp3"
    audio_bitrate: str = "192"
    out_dir: str = ""
    playlist_subfolders: bool = True  # put playlist items into a folder named after the playlist
    noplaylist: bool = False  # link to a video inside a playlist -> only that video
    playlist_start: int | None = None  # 1-based, inclusive
    playlist_end: int | None = None
    max_items: int | None = None  # hard cap on items taken from any one playlist

    def normalized(self) -> Options:
        o = Options(**asdict(self))
        o.mode = o.mode if o.mode in Mode.ALL else Mode.VIDEO
        q = str(o.quality).lower().rstrip("p")
        o.quality = q if q in QUALITIES else "best"
        o.audio_format = o.audio_format if o.audio_format in AUDIO_FORMATS else "mp3"
        o.audio_bitrate = str(o.audio_bitrate) if str(o.audio_bitrate) in AUDIO_BITRATES else "192"
        for name in ("playlist_start", "playlist_end", "max_items"):
            v = getattr(o, name)
            setattr(o, name, int(v) if v not in (None, "") and int(v) > 0 else None)
        return o

    def kinds(self) -> list[str]:
        if self.mode == Mode.AUDIO:
            return [Kind.AUDIO]
        if self.mode == Mode.BOTH:
            return [Kind.VIDEO, Kind.AUDIO]
        return [Kind.VIDEO]

    @classmethod
    def from_dict(cls, data: dict) -> Options:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in names})


@dataclass
class Task:
    id: str
    kind: str
    url: str
    source_url: str
    options: dict
    title: str = ""
    video_id: str = ""
    status: str = Status.QUEUED
    phase: str = ""  # human text: "Downloading", "Merging video + audio", ...
    note: str = ""  # transient info: "Retry 2/5 in 30s (HTTP 503)"
    percent: float = 0.0
    speed: float | None = None  # bytes/s
    eta: int | None = None  # seconds
    bytes_done: int = 0
    bytes_total: int | None = None
    attempts: int = 0
    error: str = ""
    error_kind: str = ""
    hint: str = ""
    filepath: str = ""
    filesize: int | None = None
    playlist_title: str = ""
    playlist_index: int | None = None
    playlist_count: int | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    rev: int = 0  # bumped on every change so UIs can skip unchanged rows

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:12]

    def opts(self) -> Options:
        return Options.from_dict(self.options)

    def to_dict(self) -> dict:
        return dict(self.__dict__)  # shallow on purpose: asdict() is far too slow for thousands of tasks

    def copy(self) -> Task:
        return copy.copy(self)

    @classmethod
    def from_dict(cls, data: dict) -> Task:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    @property
    def label(self) -> str:
        return self.title or self.video_id or self.url
