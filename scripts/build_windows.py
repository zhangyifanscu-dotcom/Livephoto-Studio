#!/usr/bin/env python3
"""One-stop Windows build pipeline for LivePhoto Studio.

Steps
-----
1. Ensure build dependencies (``requirements.txt`` + ``requirements-build.txt``)
   are installed in the project ``.venv`` (``--skip-install`` to skip).
2. Regenerate ``assets/app.ico`` with ``scripts/generate_icon.py``.
3. Run PyInstaller with ``LivePhotoStudio.spec`` ->
   ``dist/LivePhotoStudio/LivePhotoStudio.exe`` (onedir, windowed).
4. Run ``LivePhotoStudio.exe --smoke-test --smoke-report build/smoke-test-report.json``
   from a neutral working directory, with ``.venv`` removed from ``PATH`` and
   ``PYTHONPATH``/``PYTHONHOME`` cleared, proving the frozen binary is standalone.
5. Compile ``installer/LivePhotoStudio.iss`` with Inno Setup 6 (``ISCC.exe``) ->
   ``dist/installer/LivePhotoStudio-Setup.exe``.  If Inno Setup is missing, the
   script explains how to install it and exits non-zero (or pass
   ``--skip-installer`` to build only the portable folder).

Examples (from the project root)::

    .venv\\Scripts\\python.exe scripts\\build_windows.py
    .venv\\Scripts\\python.exe scripts\\build_windows.py --skip-installer
    .venv\\Scripts\\python.exe scripts\\build_windows.py --installer-only
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS_BUILD = ROOT / "requirements-build.txt"
SPEC_FILE = ROOT / "LivePhotoStudio.spec"
ISS_FILE = ROOT / "installer" / "LivePhotoStudio.iss"
ICON_SCRIPT = ROOT / "scripts" / "generate_icon.py"
ICON_FILE = ROOT / "assets" / "app.ico"
DIST_DIR = ROOT / "dist"
APP_DIR = DIST_DIR / "LivePhotoStudio"
APP_EXE = APP_DIR / "LivePhotoStudio.exe"
INSTALLER_PATH = DIST_DIR / "installer" / "LivePhotoStudio-Setup.exe"
SMOKE_REPORT = ROOT / "build" / "smoke-test-report.json"
BUILD_LOG_DIR = ROOT / "build"

BUILD_IMPORTS = ("webview", "PyInstaller", "imageio_ffmpeg", "PIL", "fastapi", "uvicorn")
ISCC_INSTALL_HINT = (
    "winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements"
)


def log(message: str) -> None:
    print(f"[build] {message}", flush=True)


def format_size(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def run(
    cmd: list[str],
    *,
    cwd: Path = ROOT,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    log("$ " + " ".join(str(part) for part in cmd))
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def in_project_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def reexec_in_venv(argv: list[str]) -> int:
    """Re-run this script with ``.venv``'s interpreter when available."""
    venv_python = VENV_DIR / "Scripts" / "python.exe"
    if in_project_venv() or not venv_python.is_file():
        return 127  # sentinel: continue in the current interpreter
    log(f"switching to project virtual environment: {venv_python}")
    proc = subprocess.run([str(venv_python), str(Path(__file__).resolve()), *argv])
    return proc.returncode


def missing_build_modules() -> list[str]:
    return [name for name in BUILD_IMPORTS if importlib.util.find_spec(name) is None]


def install_build_deps(force: bool = False) -> bool:
    missing = missing_build_modules()
    if not missing and not force:
        log(f"build dependencies already installed ({', '.join(BUILD_IMPORTS)})")
        return True
    reason = "--install-deps requested" if force else f"missing: {', '.join(missing)}"
    log(f"installing build dependencies into {VENV_DIR} ({reason})")
    proc = run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-r",
            str(REQUIREMENTS_BUILD),
        ]
    )
    if proc.returncode != 0:
        log("ERROR: pip install failed - check the network connection and retry")
        return False
    still_missing = missing_build_modules()
    if still_missing:
        log(f"ERROR: dependencies still missing after install: {', '.join(still_missing)}")
        return False
    return True


# ---------------------------------------------------------------------------
# Build steps
# ---------------------------------------------------------------------------


def step_generate_icon() -> bool:
    log("step 1/4: generating assets/app.ico")
    proc = run([sys.executable, str(ICON_SCRIPT)])
    if proc.returncode != 0 or not ICON_FILE.is_file():
        log("ERROR: icon generation failed")
        return False
    log(f"icon ready: {ICON_FILE} ({format_size(ICON_FILE.stat().st_size)})")
    return True


def step_build_exe(clean: bool = True) -> bool:
    log("step 2/4: freezing with PyInstaller (onedir, windowed)")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN"]
    if clean:
        cmd.append("--clean")
    cmd.append(str(SPEC_FILE))
    proc = run(cmd)
    if proc.returncode != 0:
        log("ERROR: PyInstaller build failed")
        return False
    if not APP_EXE.is_file():
        log(f"ERROR: expected executable not found: {APP_EXE}")
        return False
    log(f"executable ready: {APP_EXE} ({format_size(APP_EXE.stat().st_size)})")
    ffmpeg_bundled = next(iter(APP_DIR.glob("_internal/bin/ffmpeg.exe")), None)
    if ffmpeg_bundled is None:
        log("ERROR: _internal/bin/ffmpeg.exe missing from the frozen bundle")
        return False
    log(f"bundled ffmpeg: {ffmpeg_bundled} ({format_size(ffmpeg_bundled.stat().st_size)})")
    return True


def step_smoke_test() -> bool:
    log("step 3/4: running standalone smoke test (frozen exe, no .venv on PATH)")
    if not APP_EXE.is_file():
        log(f"ERROR: {APP_EXE} not found - run the PyInstaller step first")
        return False
    SMOKE_REPORT.parent.mkdir(parents=True, exist_ok=True)
    SMOKE_REPORT.unlink(missing_ok=True)

    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "LIVEPHOTO_DATA_DIR", "LIVE_PHOTO_DATA_DIR", "LIVE_PHOTO_PORT"):
        env.pop(key, None)
    # Isolate the frozen server's logs and history from the installed desktop app.
    env["LIVEPHOTO_DATA_DIR"] = str(BUILD_LOG_DIR / "smoke-data")
    # Drop any .venv entries from PATH so the exe cannot accidentally use venv tools.
    venv_marker = str(VENV_DIR).lower()
    env["PATH"] = os.pathsep.join(
        entry for entry in env.get("PATH", "").split(os.pathsep) if entry and venv_marker not in entry.lower()
    )

    proc = run(
        [str(APP_EXE), "--smoke-test", "--smoke-report", str(SMOKE_REPORT)],
        cwd=SMOKE_REPORT.parent,
        env=env,
        timeout=240,
    )
    report: dict = {}
    if SMOKE_REPORT.is_file():
        try:
            report = json.loads(SMOKE_REPORT.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log(f"ERROR: cannot parse smoke-test report: {exc}")
            return False
    log(f"smoke-test exit code: {proc.returncode}; report: {SMOKE_REPORT}")
    checks = report.get("checks") or {}
    for name, passed in checks.items():
        log(f"  {'PASS' if passed else 'FAIL'} {name}")
    if "ffmpeg" in report:
        ff = report["ffmpeg"]
        log(f"  ffmpeg: source={ff.get('source')} version={ff.get('version')} probe={ff.get('probe_method')}")
    if not report:
        log("ERROR: smoke test did not write a report (process crashed before completing?)")
        return False
    if proc.returncode != 0 or not report.get("ok"):
        log(f"ERROR: smoke test failed: {report.get('error')}")
        return False
    log(f"smoke test passed in {report.get('duration_ms')} ms (frozen={report.get('frozen')})")
    return True


def find_iscc(explicit: str | None = None) -> Path | None:
    """Locate Inno Setup 6's command-line compiler (ISCC.exe)."""
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate.resolve() if candidate.is_file() else None

    candidates: list[Path] = []
    for name in ("ISCC.exe", "iscc", "iscc.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for env_name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            candidates.append(Path(base) / "Inno Setup 6" / "ISCC.exe")
            candidates.append(Path(base) / "Programs" / "Inno Setup 6" / "ISCC.exe")
    if os.name == "nt":
        try:
            import winreg

            for hive, subkey in (
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"),
            ):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        location, _ = winreg.QueryValueEx(key, "InstallLocation")
                    if location:
                        candidates.append(Path(location) / "ISCC.exe")
                except OSError:
                    continue
        except ImportError:  # pragma: no cover - non-Windows
            pass
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def step_build_installer(iscc_arg: str | None) -> int:
    log("step 4/4: compiling Inno Setup installer")
    if not APP_EXE.is_file():
        log(f"ERROR: {APP_EXE} not found - build the executable first")
        return 1
    if not ISS_FILE.is_file():
        log(f"ERROR: installer script not found: {ISS_FILE}")
        return 1
    iscc = find_iscc(iscc_arg)
    if iscc is None:
        log("ERROR: Inno Setup 6 (ISCC.exe) was not found on this machine.")
        log("Install it with:")
        log(f"  {ISCC_INSTALL_HINT}")
        log("then re-run this script, or pass --skip-installer to build only the portable folder.")
        return 2
    log(f"using ISCC: {iscc}")
    INSTALLER_PATH.unlink(missing_ok=True)
    # ISCC prints one "Compressing: ..." line per file; keep the log readable and
    # only surface its tail (or the full output when compilation fails).
    proc = run([str(iscc), str(ISS_FILE)], cwd=ISS_FILE.parent, capture=True)
    output_lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if proc.returncode != 0:
        log("ISCC output:")
        for line in (proc.stdout or "").splitlines() + (proc.stderr or "").splitlines():
            log("  " + line)
    else:
        for line in output_lines[-3:]:
            log("  " + line)
    if proc.returncode != 0:
        log("ERROR: Inno Setup compilation failed")
        return 1
    if not INSTALLER_PATH.is_file() or INSTALLER_PATH.stat().st_size <= 0:
        log(f"ERROR: installer was not produced at {INSTALLER_PATH}")
        return 1
    log(f"installer ready: {INSTALLER_PATH} ({format_size(INSTALLER_PATH.stat().st_size)})")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build LivePhoto Studio for Windows (exe + installer).")
    parser.add_argument("--skip-install", action="store_true", help="Do not install/check build dependencies")
    parser.add_argument("--install-deps", action="store_true", help="Force pip install -r requirements-build.txt")
    parser.add_argument("--skip-icon", action="store_true", help="Reuse the existing assets/app.ico")
    parser.add_argument("--skip-exe", action="store_true", help="Skip PyInstaller (reuse dist/LivePhotoStudio)")
    parser.add_argument("--skip-smoke", action="store_true", help="Skip the standalone --smoke-test run")
    parser.add_argument("--skip-installer", action="store_true", help="Do not compile the Inno Setup installer")
    parser.add_argument("--installer-only", action="store_true", help="Only compile the installer from an existing dist/")
    parser.add_argument("--no-clean", action="store_true", help="Pass without --clean to PyInstaller")
    parser.add_argument("--iscc", default=None, help="Explicit path to Inno Setup 6 ISCC.exe")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parse_args(raw_argv)
    started = time.monotonic()
    BUILD_LOG_DIR.mkdir(parents=True, exist_ok=True)

    if not args.installer_only:
        if not args.skip_install:
            if not install_build_deps(force=args.install_deps):
                return 1
        elif args.install_deps:
            log("note: --skip-install overrides --install-deps")
        if not args.skip_icon:
            if not step_generate_icon():
                return 1
        if not args.skip_exe:
            if not step_build_exe(clean=not args.no_clean):
                return 1
        if not args.skip_smoke:
            if not step_smoke_test():
                return 1
    else:
        log("--installer-only: skipping dependency/icon/PyInstaller/smoke steps")

    if args.skip_installer:
        log("installer step skipped (--skip-installer)")
    else:
        code = step_build_installer(args.iscc)
        if code != 0:
            return code

    elapsed = time.monotonic() - started
    log(f"done in {elapsed:.1f}s")
    if APP_EXE.is_file():
        log(f"  portable app : {APP_EXE}")
        log(f"  folder size  : {format_size(sum(p.stat().st_size for p in APP_DIR.rglob('*') if p.is_file()))}")
    if not args.skip_installer and INSTALLER_PATH.is_file():
        log(f"  installer    : {INSTALLER_PATH} ({format_size(INSTALLER_PATH.stat().st_size)})")
    return 0


if __name__ == "__main__":
    reexec_code = reexec_in_venv(sys.argv[1:])
    if reexec_code != 127:
        raise SystemExit(reexec_code)
    raise SystemExit(main())
