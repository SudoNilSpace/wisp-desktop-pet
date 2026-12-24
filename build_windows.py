"""Builds the Windows downloads. First: pip install -r requirements-windows.txt

python build_windows.py            dist/Wisp.exe, one file that needs no installing
python build_windows.py --folder   dist/app/Wisp, which installer.iss packages
"""
import os
import sys
from pathlib import Path

import PyInstaller.__main__
from PySide6.QtGui import QGuiApplication, QImage

from wisp import imaging
from wisp.creature import PET_H, PET_W, Creature
from wisp.desktop import render


def make_icon(path):
    app = QGuiApplication([])  # noqa: F841 (Qt needs one alive)
    image = QImage(PET_W, PET_H, QImage.Format.Format_RGBA8888)
    image.fill(0)
    render(Creature(), None, image)
    png = imaging.png(PET_W, PET_H, bytes(image.constBits()))
    header = (b"\0\0\1\0\1\0" + bytes([PET_W, PET_H, 0, 0]) + b"\1\0\x20\0"
              + len(png).to_bytes(4, "little") + (22).to_bytes(4, "little"))
    path.write_bytes(header + png)


if __name__ == "__main__":
    build = Path("build")
    build.mkdir(exist_ok=True)
    make_icon(build / "wisp.ico")
    layout = ["--onefile"]
    if "--folder" in sys.argv:
        layout = ["--onedir", "--distpath", "dist/app", "--workpath", "build/folder"]
    PyInstaller.__main__.run([
        "pet.py", "--name", "Wisp", *layout, "--windowed", "--noconfirm",
        "--icon", str((build / "wisp.ico").resolve()),
        "--specpath", "build",
        "--hidden-import", "wisp.desktop",
        "--exclude-module", "wisp.linux", "--exclude-module", "gi",
        "--collect-data", "faster_whisper",
        "--add-data", f"{Path('wisp/assets').resolve()}{os.pathsep}wisp/assets",
        "--collect-submodules", "keyring.backends",
    ])
