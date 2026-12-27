# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build specification for LivePhoto Studio (Windows, onedir, windowed).

Build with::

    .venv\\Scripts\\python.exe -m PyInstaller --noconfirm --clean LivePhotoStudio.spec

or run the one-stop wrapper ``scripts\\build_windows.py``.

Result layout (PyInstaller 6 onedir)::

    dist\\LivePhotoStudio\\
        LivePhotoStudio.exe          # windowed entry point (console=False)
        _internal\\
            bin\\ffmpeg.exe            # bundled FFmpeg (from imageio-ffmpeg)
            frontend\\...              # read-only web UI
            assets\\app.ico            # window / executable icon
            webview\\lib\\...          # WebView2 + WinForms interop DLLs
            ...
"""

import re
import shutil
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

ROOT = Path(SPECPATH).resolve()  # noqa: F821 - SPECPATH is injected by PyInstaller
APP_NAME = "LivePhotoStudio"
APP_TITLE = "LivePhoto Studio — 视频转实况图"

# Keep in sync with backend/__init__.py (single source of truth for the version).
_version_source = (ROOT / "backend" / "__init__.py").read_text(encoding="utf-8")
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', _version_source).group(1)
VERSION_PARTS = tuple(int(part) for part in (VERSION.split(".") + ["0", "0", "0"])[:4])

# ---------------------------------------------------------------------------
# Bundled FFmpeg: the imageio-ffmpeg wheel ships a static ffmpeg.exe.  Copy it
# to build/stage/bin/ffmpeg.exe so it lands at _internal/bin/ffmpeg.exe, which
# is where backend/ffmpeg_utils.py looks for BUNDLE_DIR / "bin" / "ffmpeg.exe".
# The imageio_ffmpeg Python package itself is excluded below (see `excludes`),
# so FFmpeg is shipped exactly once.
# ---------------------------------------------------------------------------
import imageio_ffmpeg  # noqa: E402

ffmpeg_source = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve()
if not ffmpeg_source.is_file():
    raise SystemExit(f"[spec] imageio-ffmpeg binary not found: {ffmpeg_source}")

stage_dir = ROOT / "build" / "stage" / "bin"
stage_dir.mkdir(parents=True, exist_ok=True)
ffmpeg_staged = stage_dir / "ffmpeg.exe"
if (
    not ffmpeg_staged.is_file()
    or ffmpeg_staged.stat().st_size != ffmpeg_source.stat().st_size
    or ffmpeg_staged.stat().st_mtime < ffmpeg_source.stat().st_mtime
):
    shutil.copy2(ffmpeg_source, ffmpeg_staged)

icon_file = ROOT / "assets" / "app.ico"
if not icon_file.is_file():
    raise SystemExit("[spec] assets/app.ico is missing - run scripts/generate_icon.py first")

# ---------------------------------------------------------------------------
# Read-only resources bundled into _MEIPASS
# ---------------------------------------------------------------------------
datas = [
    (str(ROOT / "frontend"), "frontend"),
    (str(ROOT / "assets"), "assets"),
    (str(ffmpeg_staged), "bin"),  # -> _internal/bin/ffmpeg.exe
]

# ---------------------------------------------------------------------------
# Hidden imports
# ---------------------------------------------------------------------------
hiddenimports = []
# backend is imported lazily from desktop_app (inside BackendServer.start), so
# make sure every backend module is frozen into the archive.
hiddenimports += collect_submodules("backend")
# uvicorn/starlette load loops, protocols and middlewares dynamically.
hiddenimports += collect_submodules("uvicorn")
hiddenimports += collect_submodules("piexif")
hiddenimports += collect_submodules("python_multipart")
hiddenimports += [
    "fastapi",
    "starlette",
    "starlette.staticfiles",
    "starlette.responses",
    "starlette.requests",
    "starlette.middleware",
    "starlette.concurrency",
    "anyio",
    "h11",
    "httptools",
    "websockets",
    "watchfiles",
    "multipart",
    "PIL.Image",
    "PIL.ImageFile",
    "PIL.JpegImagePlugin",
    "PIL.PngImagePlugin",
    "PIL.WebPImagePlugin",
    "PIL.BmpImagePlugin",
    "PIL.GifImagePlugin",
    # pywebview: Windows GUI backend (Edge WebView2 via WinForms/pythonnet).
    "webview",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "webview.platforms.mshtml",
    "webview.platforms.win32",
    "clr",
    "pythonnet",
    "clr_loader",
    "clr_loader.ffi",
    "clr_loader.ffi.netfx",
    "clr_loader.ffi.hostfxr",
]

# Modules that are not needed at runtime.  Excluding imageio_ffmpeg also stops
# PyInstaller's hook-imageio_ffmpeg from bundling a second 100 MB ffmpeg copy.
excludes = [
    "imageio_ffmpeg",
    "imageio",
    "pytest",
    "_pytest",
    "httpx",
    "httpcore",
    "tkinter",
    "IPython",
    "matplotlib",
    "numpy",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "webview.platforms.qt",
    "webview.platforms.gtk",
    "webview.platforms.cocoa",
    "webview.platforms.android",
    "webview.platforms.cef",
]

# ---------------------------------------------------------------------------
# Windows version resource for LivePhotoStudio.exe
# ---------------------------------------------------------------------------
version_info = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=VERSION_PARTS,
        prodvers=VERSION_PARTS,
        mask=0x3F,
        flags=0x0,
        OS=0x40004,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "080404B0",
                    [
                        StringStruct("CompanyName", "LivePhoto Studio"),
                        StringStruct("FileDescription", APP_TITLE),
                        StringStruct("FileVersion", VERSION),
                        StringStruct("InternalName", APP_NAME),
                        StringStruct("OriginalFilename", f"{APP_NAME}.exe"),
                        StringStruct("ProductName", "LivePhoto Studio"),
                        StringStruct("ProductVersion", VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x0804, 1200])]),
    ],
)

a = Analysis(
    [str(ROOT / "desktop_app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # native windowed desktop app: no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon_file),
    version=version_info,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
