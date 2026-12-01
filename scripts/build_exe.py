"""Build the portable desktop/CLI bundle with PyInstaller.

    pip install -e ".[web,dev]"
    python scripts/build_exe.py

Output: dist/YT-DL-App/ (folder) and dist/YT-DL-App-<version>-<os>-<arch>.zip|.tar.gz
The bundle contains YT-DL-App(.exe) (GUI, CLI when given arguments) and ytdl(.exe) (CLI),
plus a private copy of ffmpeg and the Deno JavaScript runtime, so nothing else needs installing.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ytdlapp import __version__  # noqa: E402

EXE = ".exe" if sys.platform == "win32" else ""


def stage_binaries(dest: Path) -> None:
    import deno
    import imageio_ffmpeg

    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    shutil.copy2(deno.find_deno_bin(), dest / f"deno{EXE}")
    shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), dest / f"ffmpeg{EXE}")  # renamed: yt-dlp looks for 'ffmpeg'
    for f in dest.iterdir():
        f.chmod(0o755)
    print("staged:", ", ".join(f"{f.name} ({f.stat().st_size / 1e6:.0f} MB)" for f in dest.iterdir()))


def main() -> int:
    bin_dir = ROOT / "build" / "bin"
    stage_binaries(bin_dir)
    env_cmd = [
        sys.executable, "-m", "PyInstaller", str(ROOT / "packaging" / "ytdl.spec"),
        "--noconfirm", "--clean", "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build" / "pyi"),
    ]
    import os

    env = dict(os.environ, YTDL_BUNDLE_BIN=str(bin_dir))
    subprocess.run(env_cmd, check=True, cwd=ROOT, env=env)

    out = ROOT / "dist" / "YT-DL-App"
    cli = out / f"ytdl{EXE}"
    print("\nSmoke test:")
    subprocess.run([str(cli), "--version"], check=True)
    subprocess.run([str(cli), "doctor"], check=True)

    arch = platform.machine().lower().replace("amd64", "x64").replace("x86_64", "x64").replace("aarch64", "arm64")
    osname = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    base = f"YT-DL-App-{__version__}-{osname}-{arch}"
    if sys.platform == "win32":
        archive = ROOT / "dist" / f"{base}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for f in out.rglob("*"):
                z.write(f, Path("YT-DL-App") / f.relative_to(out))
    else:
        archive = ROOT / "dist" / f"{base}.tar.gz"
        with tarfile.open(archive, "w:gz") as t:
            t.add(out, arcname="YT-DL-App")
    print(f"\nBuilt {archive} ({archive.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
