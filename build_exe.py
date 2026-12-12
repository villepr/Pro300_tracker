"""Build script for packaging Canon PRO-300 Tracker into a standalone Windows .exe."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from pro300_tracker import __version__

ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets"
ICON_PATH = ASSETS_DIR / "pro300_tracker.ico"


def generate_icon(path: Path = ICON_PATH) -> Path:
    """Create a crisp multi-resolution Windows .ico matching the PRO-300 tray icon."""
    path.parent.mkdir(parents=True, exist_ok=True)
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((8, 8, size - 9, size - 9), radius=48, fill="#18181b")

    bar_colors = ("#009fe3", "#d81b7a", "#f2c900", "#d92b2b", "#e4e4e7")
    bar_width = 28
    gap = 12
    start_x = 36
    for idx, color in enumerate(bar_colors):
        x0 = start_x + idx * (bar_width + gap)
        x1 = x0 + bar_width
        draw.rounded_rectangle((x0, 56, x1, 200), radius=12, fill=color)

    img.save(
        path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return path


def _version_tuple(version_str: str) -> tuple[int, int, int, int]:
    parts = [int(x) for x in re.findall(r"\d+", version_str)[:4]]
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def _write_version_file(target: Path, version_str: str = __version__) -> Path:
    vt = _version_tuple(version_str)
    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vt},
    prodvers={vt},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Canon PRO-300 Tracker'),
            StringStruct('FileDescription', 'Canon PRO-300 Ink & Cost Tracker'),
            StringStruct('FileVersion', '{version_str}'),
            StringStruct('InternalName', 'PRO300-Tracker'),
            StringStruct('OriginalFilename', 'PRO300-Tracker.exe'),
            StringStruct('ProductName', 'Canon PRO-300 Ink & Cost Tracker'),
            StringStruct('ProductVersion', '{version_str}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    target.write_text(content, encoding="utf-8")
    return target


def build_exe() -> Path:
    icon_path = generate_icon()
    with tempfile.TemporaryDirectory() as tmp_dir:
        version_file = _write_version_file(Path(tmp_dir) / "version_info.txt")
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "PRO300-Tracker",
            "--icon",
            str(icon_path),
            "--version-file",
            str(version_file),
            "--add-data",
            f"{ROOT / 'pro300_tracker' / 'static'};pro300_tracker/static",
            "--hidden-import",
            "uvicorn.logging",
            "--hidden-import",
            "uvicorn.loops",
            "--hidden-import",
            "uvicorn.loops.auto",
            "--hidden-import",
            "uvicorn.protocols",
            "--hidden-import",
            "uvicorn.protocols.http",
            "--hidden-import",
            "uvicorn.protocols.http.auto",
            "--hidden-import",
            "uvicorn.protocols.websockets",
            "--hidden-import",
            "uvicorn.protocols.websockets.auto",
            "--hidden-import",
            "uvicorn.lifespan",
            "--hidden-import",
            "uvicorn.lifespan.on",
            "--hidden-import",
            "pystray._win32",
            "--exclude-module",
            "tkinter",
            "--exclude-module",
            "_tkinter",
            "--exclude-module",
            "pytest",
            "--exclude-module",
            "httpx",
            str(ROOT / "run.py"),
        ]
        subprocess.run(cmd, cwd=ROOT, check=True)
    # Keep root folder clean after one-file build
    spec_file = ROOT / "PRO300-Tracker.spec"
    if spec_file.is_file():
        spec_file.unlink(missing_ok=True)
    build_dir = ROOT / "build"
    if build_dir.is_dir():
        shutil.rmtree(build_dir, ignore_errors=True)
    return ROOT / "dist" / "PRO300-Tracker.exe"


if __name__ == "__main__":
    exe_path = build_exe()
    print(f"Built standalone executable: {exe_path}")
