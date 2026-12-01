# YT-DL App

A resilient YouTube downloader for **videos, audio and whole playlists**, with a desktop app, a command line and a browser-based web service. It is built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) and keeps going when long playlists hit rate limits (HTTP 503/429).

> **Legal notice — please read.**
> Download only content you own, that is in the public domain or openly licensed (e.g. Creative Commons), or that you have the rightsholder's permission to download. Downloading copyrighted material without permission, or in breach of YouTube's Terms of Service, may be unlawful where you live. This project does not help bypass DRM and is not meant for piracy or redistribution. You are solely responsible for how you use it. See [DISCLAIMER.md](DISCLAIMER.md).

## Get started

| I want to… | Do this |
|---|---|
| **Just click an app** (no Python) | Download the zip for your system from [Releases](../../releases), unzip, run **`YT-DL-App`** (`YT-DL-App.exe` on Windows). |
| **Use it in a browser** on my own machine | `ytdl web --open` (after `pip install "yt-dl-app[web]"`), or `docker compose up`. |
| **Use it in a browser without installing anything** | Open the repo in a [GitHub Codespace](#in-the-browser-without-installing-anything) (button: *Code → Codespaces*). |
| **Run it from the command line / scripts** | `ytdl download -f links.txt` |
| **Run a one-off job in the cloud** | Actions tab → *Download in GitHub Actions* ([limits apply](#running-in-github-actions)). |

The portable bundle contains its own ffmpeg and JavaScript runtime, so nothing else has to be installed. Windows SmartScreen / macOS Gatekeeper may warn because the builds are not code-signed (macOS: `xattr -dr com.apple.quarantine YT-DL-App`).

## What's new in 2.0

1. **Executables** – portable Windows/macOS/Linux bundles: a double-click GUI (`YT-DL-App`) and a CLI (`ytdl`) for link files and playlists.
2. **No more stopping on long playlists** – every playlist is expanded into single-video tasks; each is retried with exponential back-off, and a 503/429 slows *all* workers down for a while instead of killing the run. See [How rate limits are handled](#how-rate-limits-503429-are-handled).
3. **Browser web service** – paste links in a page, watch progress, and save files (or one ZIP) to your own computer. Runs locally, in Docker or in a Codespace.
4. **Better GUI** – paste or load many links, mix videos and playlists, one table row per video, parallel downloads.
5. **Re-run failed jobs** – *Retry failed* in every interface (`ytdl retry`). The queue is saved, so you can also close the app and resume later; finished items are never downloaded twice.
6. **Clear progress** – one overall bar with `done / failed / retrying / waiting` counts, speed and ETA, plus per-item status. A video+audio download shows a single 0→100% instead of jumping back to 0 for the audio stream.

## Desktop app

Start `YT-DL-App`, paste any number of links (one per line, videos and playlists mixed) or *Load file…*, choose *Video (MP4) / Audio only / Both*, and press **Add to queue & start**.

* The table shows one row per video: status, percentage, speed, ETA and the reason when something failed (double-click a row for details and what to do about it).
* **Pause / Resume**, **Cancel all**, **Retry failed (N)**, **Clear finished**, right-click a row for single-item actions.
* When the server asks us to slow down, a banner explains it and counts down — no action needed.
* Closing the window mid-download is safe: unfinished items are kept and offered again next time.

## Command line

```bash
# one or more links, or a file with links (see links.example.txt)
ytdl download https://youtu.be/VIDEO_ID https://www.youtube.com/playlist?list=PLAYLIST_ID
ytdl download -f links.txt -m audio -a mp3 -o ~/Music
ytdl download -f links.txt -m both -q 720 -w 3

ytdl retry            # re-run only what failed last time
ytdl resume           # continue what was waiting/interrupted (add --retry-failed to include failures)
ytdl status           # show the saved queue
ytdl clear            # drop finished items from the list (files are kept)
ytdl doctor           # check ffmpeg / JavaScript runtime / yt-dlp
ytdl gui              # open the desktop app
ytdl web --open       # start the web service
```

Useful options: `-m video|audio|both`, `-q best|1080|720|…`, `-a mp3|m4a|opus`, `-o DIR`, `-w N` (parallel downloads, default 2), `--retries N` (default 5), `--no-playlist` (a link to a video inside a playlist → just that video), `--start/--end/--max-items` (playlist slice), `--rate-limit 2M`, `--cookies cookies.txt`, `--failed-file failed.txt`, `--summary-json report.json`.
The first run asks you to accept the [terms](DISCLAIMER.md); in scripts pass `--accept-terms` (or set `YTDL_ACCEPT_TERMS=1`).

Exit codes: `0` everything done · `1` some items failed (see `ytdl retry`) · `2` usage error / terms not accepted · `130` interrupted.

### Links file

One or more links per line; `#` starts a comment.

```text
# lectures
https://www.youtube.com/playlist?list=PLxxxxxxxx
https://youtu.be/aaaaaaaaaaa https://youtu.be/bbbbbbbbbbb   # two on one line is fine
```

## Web service

```bash
pip install "yt-dl-app[web]"
ytdl web --open                    # http://localhost:8080
ytdl web --host 0.0.0.0 --token "a-long-random-string"     # reachable by others → use a token
```

The page lets you paste links, choose format and quality, watch live progress, retry failures, and then **save each finished file or everything as one ZIP to your computer** through the browser. The downloads themselves run on whatever machine hosts the service.

* It is **one shared queue per instance** (not multi-user). Put an access token on anything that others can reach.
* Only YouTube links are accepted; downloads are served only from the service's own download folder; finished files are deleted after `YTDL_RETENTION_HOURS` (default 24).

| Environment variable | Default | Meaning |
|---|---|---|
| `YTDL_ACCESS_TOKEN` | *(none)* | Require this token (login box in the UI, or `Authorization: Bearer …`). |
| `YTDL_DOWNLOAD_DIR` | `…/web-downloads` | Where the web service stores downloads. |
| `YTDL_DATA_DIR` | per-user data dir | Queue, settings and log file. |
| `YTDL_MAX_URLS` | 50 | Links accepted per request. |
| `YTDL_MAX_QUEUE` | 3000 | Total items allowed in the list. |
| `YTDL_MAX_PLAYLIST_ITEMS` | 500 | Items taken from any one playlist. |
| `YTDL_RETENTION_HOURS` | 24 | Auto-delete finished items/files after this long (`0` = never). |
| `YTDL_ACCEPT_TERMS` | *(unset)* | `1` = accept the terms non-interactively (CLI). |
| `YTDL_FFMPEG`, `YTDL_DENO` | *(auto)* | Use a specific ffmpeg / Deno binary. |

### Docker

```bash
docker compose up -d                                  # http://localhost:8080 (bound to localhost only)
YTDL_ACCESS_TOKEN=change-me docker compose up -d      # with a token
# or the published image:
docker run --rm -p 8080:8080 -e YTDL_ACCESS_TOKEN=change-me -v ytdl-data:/data ghcr.io/get2abhijit/yt-dl-app
```

### In the browser without installing anything

Open the repository on GitHub → **Code → Codespaces → Create codespace**. The dev container installs everything and starts the web UI; the forwarded port 8080 opens in your browser (private to your GitHub account). Use **Save**/**ZIP** to get the files onto your computer. Codespaces has its own free-hour quota, and YouTube may block its IP range (see below).

### Running in GitHub Actions

*Actions → Download in GitHub Actions → Run workflow*: paste links (or point at a links file in the repo), tick the confirmation box and run. When it finishes, download the **`downloads`** artifact (a ZIP) from the run page. Failed links are listed in the run summary and in `failed-links.txt`, ready to paste into a new run.

Please be aware of the limits — this is why it is a *batch job* and not a live web page:

* A workflow run is a private, temporary machine with no inbound access, so it **cannot serve a web page** to your browser. (Tunnelling one out is unreliable and goes against GitHub's Actions terms.) For a live browser UI use Codespaces, Docker or `ytdl web`.
* **YouTube frequently blocks cloud/data-centre IP addresses** ("Sign in to confirm you're not a bot"). Some or all downloads may then fail. That is YouTube's decision; the app reports it and does not try to evade it.
* Artifacts count against your GitHub storage quota and expire (1–7 days here). Runs are capped at 6 hours.
* GitHub's Actions terms limit use to activities related to your repository's software project. Heavy or unrelated media downloading may breach them. **Use a private copy of the repository, for small jobs, and only for content you may download.**

## How rate limits (503/429) are handled

Old versions handed a whole playlist to one yt-dlp call, so a single 503 aborted everything. Now:

1. **Playlists are split into single-video tasks**, so one failure can't stop the rest.
2. **Per-item retries** with exponential back-off (8 s, 16 s, 32 s … capped at 5 min, with jitter), 5 attempts by default.
3. **Shared cool-down**: a 429/503 (or YouTube's "session rate-limited" message) pauses *all* workers for 30 s, doubling while it keeps happening (max 10 min) and easing off after successes. The UIs show the countdown.
4. **Polite pacing**: 1–4 s random pause between items and 2 parallel downloads by default. Raise `-w` or use `--fast` only if you accept more rate-limit hits.
5. **Smart classification**: permanent problems (private/removed video, region block, 404) fail immediately with an explanation instead of wasting retries; "bot check" errors give up after 2 attempts with a hint (`--cookies`, other network).
6. **Nothing is lost**: the queue is saved to disk; `ytdl retry` / *Retry failed* re-runs only failed items; items already downloaded are skipped.

## Troubleshooting

* **`ytdl doctor`** shows what is found: yt-dlp, ffmpeg and the JavaScript runtime. Since late 2025 YouTube extraction needs a JavaScript runtime (Deno); the bundle and `pip install` include one.
* **"Sign in to confirm you're not a bot"** – YouTube is challenging your network (common on VPN/cloud IPs). Wait, change network, or export a `cookies.txt` from a logged-in browser and pass `--cookies`.
* **Many failures at once after a YouTube change** – update: download a newer release / `pip install -U yt-dl-app yt-dlp`. Weekly Dependabot PRs keep the pinned versions fresh.
* **"Requested format is not available"** – choose *Best* quality, or update yt-dlp.
* **Another instance is using the queue** – only one GUI/CLI/web process may use a given queue file (`--queue` picks another).
* Logs: `ytdl.log` in the data folder (`ytdl doctor` prints its location).

## Develop

```bash
git clone https://github.com/get2abhijit/yt-dl-app && cd yt-dl-app
pip install -e ".[web,dev]"
pytest                               # unit + end-to-end tests (real yt-dlp against a local server, no internet needed)
xvfb-run -a pytest tests/test_gui.py # GUI tests on headless Linux
(cd tests/ui && npm install && npm test)   # web UI tests in jsdom
ruff check .
python scripts/build_exe.py          # portable bundle in dist/
```

Layout: `src/ytdlapp/` — `engine.py` (workers, retries, cool-down) · `backend.py` (the only yt-dlp code) · `store.py` (persistent queue) · `cli.py` · `gui.py` · `web/` (FastAPI + static UI). More in [docs/architecture.md](docs/architecture.md).
Releases: push a tag `vX.Y.Z` → bundles for Windows/macOS/Linux are built and attached to a GitHub Release, and a Docker image is pushed to GHCR.

## Credits & licence

MIT licensed (see [LICENSE](LICENSE)). Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [Deno](https://deno.com) and FastAPI; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Not affiliated with YouTube, Google or the yt-dlp project.
