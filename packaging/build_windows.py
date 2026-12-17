"""Reproducible standalone Windows packaging command for the timestamp-only digital actogram.

Requires an installed PyInstaller (the development host has PyInstaller 6.22.3 available outside the desktop test venv). No dependencies are downloaded. Run: python packaging/build_windows.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    source = root / "src"
    entry = root / "packaging" / "webactogram_digital_entry.py"
    web_assets = source / "webactogram" / "digital" / "web"
    if not web_assets.is_dir():
        raise SystemExit("web assets directory not found")
    try:
        import PyInstaller  # noqa: F401
    except Exception as exc:
        raise SystemExit("PyInstaller is not installed in this interpreter; no download was attempted: {}".format(exc))
    dist = root / "build" / "p1c_packaging" / "dist"
    work = root / "build" / "p1c_packaging" / "work"
    spec = root / "build" / "p1c_packaging" / "spec"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--onefile",
        "--console",
        "--name",
        "WebActogramDigital",
        "--paths",
        str(source),
        "--add-data",
        "{};webactogram/digital/web".format(web_assets),
        "--distpath",
        str(dist),
        "--workpath",
        str(work),
        "--specpath",
        str(spec),
        str(entry),
    ]
    result = subprocess.run(command, cwd=str(root), check=False)
    if result.returncode != 0:
        raise SystemExit(result.returncode)
    print("Built {}".format(dist / "WebActogramDigital.exe"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
