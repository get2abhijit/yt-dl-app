# Third-party notices

YT-DL App is MIT licensed (see LICENSE). It uses, and the portable bundles/Docker image redistribute, the following components under their own licences.

| Component | Use | Licence |
|---|---|---|
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) (+ `yt-dlp-ejs`) | Extraction and download | Unlicense (public domain); some bundled dependencies carry their own licences |
| [FFmpeg](https://ffmpeg.org) via `imageio-ffmpeg` (bundles) or the OS package (Docker) | Merging video/audio, MP3/M4A/Opus conversion | LGPL-2.1+ or **GPL-2+ / GPL-3**, depending on the build. Static builds fetched by `imageio-ffmpeg` are typically GPL builds. |
| [Deno](https://deno.com) (`deno` PyPI package) | JavaScript runtime needed by YouTube extraction | MIT |
| [FastAPI](https://fastapi.tiangolo.com), [Starlette](https://www.starlette.io), [uvicorn](https://www.uvicorn.org) | Web service | MIT / BSD |
| [PyInstaller](https://pyinstaller.org) | Building the portable apps | GPL-2+ with a special exception permitting distribution of the built apps under any licence |
| Python, Tcl/Tk | Runtime and GUI toolkit | PSF licence, Tcl/Tk licence |

## Note for maintainers: FFmpeg

When you distribute the portable bundles, you also distribute an FFmpeg binary. If that build is GPL, you must make its corresponding source available and include its licence text. Options: link to the exact FFmpeg build source in each release's notes, or switch the bundle to an LGPL FFmpeg build. Review this before publishing a release; it is not legal advice.

Full licence texts are available from each project's repository.
