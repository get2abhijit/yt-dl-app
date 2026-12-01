"""Turn links into tasks, and resolved playlist entries into per-video tasks."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import urls
from .models import Kind, Options, Status, Task

_UNAVAILABLE_TITLES = {"[private video]", "[deleted video]", "private video", "deleted video"}


@dataclass
class Entry:
    url: str
    id: str = ""
    title: str = ""
    index: int = 0


@dataclass
class ResolveResult:
    title: str = ""
    entries: list[Entry] = field(default_factory=list)
    is_playlist: bool = True  # False when the link turned out to be one plain video


def plan_sources(source_urls: list[str], options: Options) -> list[Task]:
    """Single videos become download tasks straight away (no extra network request);
    playlists/channels become one 'resolve' task that is expanded by the engine."""
    options = options.normalized()
    tasks: list[Task] = []
    for url in source_urls:
        kind = urls.classify(url, options.noplaylist)
        if kind == urls.VIDEO:
            vid = urls.video_id(url)
            for k in options.kinds():
                tasks.append(
                    Task(
                        id=Task.new_id(),
                        kind=k,
                        url=urls.canonical_video_url(url),
                        source_url=url,
                        video_id=vid,
                        options=options.__dict__.copy(),
                    )
                )
        else:
            tasks.append(
                Task(
                    id=Task.new_id(),
                    kind=Kind.RESOLVE,
                    url=url,
                    source_url=url,
                    options=options.__dict__.copy(),
                )
            )
    return tasks


def plan_entries(parent: Task, result: ResolveResult) -> tuple[list[Task], list[Task]]:
    """Expand a resolved playlist. Returns (download_tasks, skipped_tasks)."""
    opts = parent.opts().normalized()
    entries = result.entries
    if result.is_playlist:
        start = opts.playlist_start or 1
        end = opts.playlist_end or len(entries)
        chosen = [e for e in entries if start <= e.index <= end]
        if opts.max_items:
            chosen = chosen[: opts.max_items]
    else:
        chosen = entries[:1]

    count = len(entries) if result.is_playlist else None
    downloads: list[Task] = []
    skipped: list[Task] = []
    for e in chosen:
        unavailable = e.title.strip().lower() in _UNAVAILABLE_TITLES
        for k in opts.kinds():
            t = Task(
                id=Task.new_id(),
                kind=k,
                url=e.url,
                source_url=parent.source_url,
                video_id=e.id or urls.video_id(e.url),
                title=e.title,
                options=opts.__dict__.copy(),
                playlist_title=result.title if result.is_playlist else "",
                playlist_index=e.index if result.is_playlist else None,
                playlist_count=count,
            )
            if unavailable:
                t.status = Status.SKIPPED
                t.note = "Private or deleted video"
                skipped.append(t)
                break  # one skipped row is enough for both kinds
            downloads.append(t)
    return downloads, skipped
