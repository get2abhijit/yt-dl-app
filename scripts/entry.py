"""PyInstaller entry point.

  YT-DL-App(.exe)        double-click -> desktop app; with arguments -> command line
  ytdl(.exe)             always the command line (prints help when run without arguments)
"""

import os
import sys


def run() -> int:
    name = os.path.splitext(os.path.basename(sys.argv[0]))[0].lower()
    if name != "ytdl" and len(sys.argv) == 1:
        from ytdlapp import gui

        gui.main()
        return 0
    from ytdlapp import cli

    return cli.main()


if __name__ == "__main__":
    raise SystemExit(run())
