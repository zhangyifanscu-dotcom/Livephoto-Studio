#!/usr/bin/env python3
"""Build, smoke-test and package the native macOS app with Apple system tools."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend import __version__  # noqa: E402

BUILD = ROOT / "build" / "macos"
APP = ROOT / "dist" / "LivePhotoStudio.app"


def smoke_test(app: Path) -> None:
    executable = app / "Contents" / "MacOS" / "LivePhotoStudio"
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="smoke-") as tmp:
        data = Path(tmp) / "data"
        report = Path(tmp) / "report.json"
        env = os.environ.copy()
        for key in ("PYTHONHOME", "PYTHONPATH", "IMAGEIO_FFMPEG_EXE"):
            env.pop(key, None)
        env.update(LIVEPHOTO_DATA_DIR=str(data), TMPDIR=tmp, PATH="/usr/bin:/bin:/usr/sbin:/sbin")
        result = subprocess.run(
            [str(executable), "--smoke-test", "--smoke-report", str(report)],
            env=env, cwd=tmp, timeout=240,
        )
        if not report.is_file():
            raise SystemExit(f"Frozen smoke test produced no report (exit {result.returncode})")
        payload = json.loads(report.read_text(encoding="utf-8"))
        checks = payload.get("checks", {})
        ffmpeg = Path(payload.get("ffmpeg", {}).get("path", "")).resolve()
        if not (
            result.returncode == 0 and payload.get("ok") and payload.get("frozen")
            and payload.get("version") == __version__
            and payload.get("runtime", {}).get("data_dir") == str(data.resolve())
            and all(checks.get(key) for key in ("api_info", "api_about", "ffmpeg_bundled", "ffmpeg_probe"))
            and ffmpeg == (app / "Contents" / "Frameworks" / "bin" / "ffmpeg").resolve()
        ):
            raise SystemExit(f"Frozen smoke test failed (exit {result.returncode}): {payload}")


def create_dmg(app: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="dmg-") as tmp:
        stage = Path(tmp) / "volume"
        # Preserve PyInstaller's links between Frameworks and Resources.
        shutil.copytree(app, stage / app.name, symlinks=True)
        (stage / "Applications").symlink_to("/Applications", target_is_directory=True)
        image = Path(tmp) / output.name
        subprocess.run([
            "hdiutil", "create", "-volname", "LivePhoto Studio", "-srcfolder", str(stage),
            "-fs", "HFS+", "-format", "UDZO", str(image),
        ], check=True)
        subprocess.run(["hdiutil", "verify", str(image)], check=True)
        image.replace(output)


def main() -> None:
    if sys.platform != "darwin":
        raise SystemExit("Run this build on macOS with requirements-build.txt installed.")
    BUILD.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "scripts/generate_icon.py", "--png", "--icns"], cwd=ROOT, check=True)
    env = os.environ.copy()
    env.pop("IMAGEIO_FFMPEG_EXE", None)
    env["PYINSTALLER_CONFIG_DIR"] = str(BUILD / "cache")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "LivePhotoStudio-mac.spec"],
        cwd=ROOT, env=env, check=True,
    )
    smoke_test(APP)
    output = APP.parent / "installer" / f"LivePhotoStudio-{__version__}-macos-{platform.machine()}.dmg"
    create_dmg(APP, output)
    print(f"Built {output}")


if __name__ == "__main__":
    main()
