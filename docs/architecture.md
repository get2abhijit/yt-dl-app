# Architecture

```
  CLI (cli.py)   GUI (gui.py)   Web (web/server.py + static UI)
        \            |             /
         +-------- Engine --------+     workers, retries, shared cool-down, pacing
                     |
        Planner  ----+---- Backend (backend.py: the only yt-dlp code)
          |                        \
          +------- Store (store.py: persistent JSON queue, file lock, logs)
```

* **Task kinds**: `resolve` (expand a playlist into entries) and `download` (one video). Resolve tasks add download tasks to the store; dedupe prevents duplicates.
* **Engine**: N worker threads claim the next queued task. Errors are classified (`errors.py`): permanent errors fail at once; rate-limit errors trigger a shared, exponentially growing cool-down; others retry with back-off and jitter. Shutdown re-queues running tasks, so the queue survives crashes.
* **Backend** runs yt-dlp per video in a private work directory, then moves the finished file(s) into the output folder. Progress from the video and audio streams is merged into one monotonic percentage.
* **Store** writes atomically and holds an advisory lock, so one process owns a queue file. CLI, GUI and web use separate queue files by default.
* **Frontends** only call Store/Engine and render `progress.summarize()`, so all three show the same numbers.
* **Web** security: optional token (HMAC session cookie or Bearer), Host allow-list, CSP, YouTube-only URLs, terms checkbox, path-traversal-safe file serving, retention janitor.
* **Packaging**: PyInstaller one-dir bundle with two executables (`ytdl`, `YT-DL-App`) sharing one runtime; ffmpeg and Deno are shipped under `_internal/bin`.
