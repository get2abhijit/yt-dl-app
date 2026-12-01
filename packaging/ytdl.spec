# -*- mode: python ; coding: utf-8 -*-
# Build with:  python scripts/build_exe.py      (stages deno + ffmpeg, then runs this spec)
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
BIN_DIR = Path(os.environ.get("YTDL_BUNDLE_BIN", ROOT / "build" / "bin"))

datas, binaries, hiddenimports = [], [], []
for pkg in ("yt_dlp", "yt_dlp_ejs"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("ytdlapp")  # web/static/*
hiddenimports += collect_submodules("uvicorn") + collect_submodules("ytdlapp")
hiddenimports += ["imageio_ffmpeg", "deno"]

# deno + ffmpeg are shipped as plain data files (untouched by PyInstaller) under <app>/_internal/bin
if BIN_DIR.is_dir():
    for f in BIN_DIR.iterdir():
        datas.append((str(f), "bin"))

a = Analysis(
    [str(ROOT / "scripts" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "matplotlib", "numpy", "pandas", "scipy", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)

common = dict(exclude_binaries=True, strip=False, upx=False)
cli = EXE(pyz, a.scripts, [], name="ytdl", console=True, **common)
gui = EXE(pyz, a.scripts, [], name="YT-DL-App", console=False, **common)

coll = COLLECT(cli, gui, a.binaries, a.datas, strip=False, upx=False, name="YT-DL-App")
