# -*- mode: python ; coding: utf-8 -*-
"""Build dist/LivePhotoStudio.app with the native Cocoa backend."""

import shutil
import sys
from pathlib import Path

import imageio_ffmpeg
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

if sys.platform != "darwin":
    raise SystemExit("Build LivePhotoStudio-mac.spec on macOS.")

ROOT = Path(SPECPATH).resolve()
sys.path.insert(0, str(ROOT))
from backend import __version__

# Use only the wheel's native executable, never a system/Homebrew fallback.
source = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve()
wheel_bin = Path(imageio_ffmpeg.__file__).resolve().parent / "binaries"
if source.parent != wheel_bin or not source.is_file():
    raise SystemExit(f"Expected the macOS imageio-ffmpeg wheel binary, got {source}")
ffmpeg = ROOT / "build" / "macos" / "bin" / "ffmpeg"
ffmpeg.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(source, ffmpeg)
ffmpeg.chmod(0o755)

# BINARY entries are processed and signed by PyInstaller in Contents/Frameworks,
# the bundle's sys._MEIPASS. Resource directories are linked there as well.
a = Analysis(
    [str(ROOT / "desktop_app.py")],
    pathex=[str(ROOT)],
    binaries=[(str(ffmpeg), "bin")],
    datas=[
        (str(ROOT / "frontend"), "frontend"),
        (str(ROOT / "assets"), "assets"),
        *collect_data_files("webview", subdir="js"),
    ],
    hiddenimports=[
        *collect_submodules("uvicorn"),
        *collect_submodules("python_multipart"),
        "webview.platforms.cocoa", "AppKit", "Foundation", "WebKit", "PyObjCTools.AppHelper",
        "PIL.JpegImagePlugin", "PIL.PngImagePlugin", "PIL.WebPImagePlugin",
    ],
    excludes=[
        "imageio_ffmpeg", "pytest", "_pytest", "tkinter",
        "webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.cef",
        "webview.platforms.winforms", "webview.platforms.android",
    ],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    name="LivePhotoStudio",
    exclude_binaries=True,
    console=False,
    argv_emulation=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="LivePhotoStudio-mac", upx=False)
app = BUNDLE(
    coll,
    name="LivePhotoStudio.app",
    icon="assets/app.icns",
    bundle_identifier="com.livephoto.studio",
    info_plist={
        "CFBundleDisplayName": "LivePhoto Studio",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    },
)
