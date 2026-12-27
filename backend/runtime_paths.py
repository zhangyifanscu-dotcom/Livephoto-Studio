"""Runtime path resolution shared by development and frozen desktop builds.

The application runs in two very different layouts:

* **Development** – everything lives under the project root (the folder that
  contains ``backend/``, ``frontend/``, ``assets/`` and ``data/``).
* **PyInstaller frozen** (``getattr(sys, "frozen", False)``) – read-only
  resources are available under ``sys._MEIPASS``. Writable data goes under
  the user's Local AppData or macOS Application Support directory.

Environment variables
---------------------
``LIVEPHOTO_DATA_DIR``
    Primary override for the writable data directory.  Relative paths are
    resolved against the project root in development and against the folder
    containing the executable when frozen.
``LIVE_PHOTO_DATA_DIR``
    Legacy alias kept for backwards compatibility with earlier versions.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "LivePhotoStudio"
DATA_DIR_ENV_VARS = ("LIVEPHOTO_DATA_DIR", "LIVE_PHOTO_DATA_DIR")


def is_frozen() -> bool:
    """Return ``True`` when running from a PyInstaller (or similar) bundle."""
    return bool(getattr(sys, "frozen", False))


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def get_bundle_dir() -> Path:
    """Return the directory containing bundled read-only resources.

    In frozen builds this is ``sys._MEIPASS`` (the ``_internal`` folder in a
    PyInstaller 6 onedir build).  Without ``_MEIPASS`` we fall back to the
    executable's folder.  In development it is the project root.
    """
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return _project_root()


def get_frontend_dir() -> Path:
    """Read-only ``frontend/`` directory (HTML/CSS/JS)."""
    return get_bundle_dir() / "frontend"


def get_assets_dir() -> Path:
    """Read-only ``assets/`` directory (application icon, brand assets)."""
    return get_bundle_dir() / "assets"


def get_bin_dir() -> Path:
    """Read-only ``bin/`` directory containing FFmpeg."""
    return get_bundle_dir() / "bin"


def get_local_app_data_dir() -> Path:
    """Return the per-user local application data base directory."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local)
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Local"
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    return Path(xdg) if xdg else Path.home() / ".local" / "share"


def get_data_dir_env() -> str:
    """Return the raw value of the data-directory override, if any."""
    for name in DATA_DIR_ENV_VARS:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def get_default_data_dir() -> Path:
    """Return the writable data directory for the current runtime mode.

    Resolution order:

    1. ``LIVEPHOTO_DATA_DIR`` / ``LIVE_PHOTO_DATA_DIR`` when set;
    2. frozen: ``LivePhotoStudio/data`` under the platform's user data directory;
    3. development: ``<project root>/data``.
    """
    override = get_data_dir_env()
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            anchor = Path(sys.executable).resolve().parent if is_frozen() else _project_root()
            candidate = anchor / candidate
        return candidate.resolve()
    if is_frozen():
        return get_local_app_data_dir() / APP_NAME / "data"
    return _project_root() / "data"


def resolve_data_dir(data_dir: str | os.PathLike[str] | None = None) -> Path:
    """Resolve an explicit data directory or fall back to :func:`get_default_data_dir`."""
    if data_dir is not None and str(data_dir).strip():
        candidate = Path(data_dir).expanduser()
        if not candidate.is_absolute():
            candidate = get_bundle_dir() / candidate
        return candidate.resolve()
    return get_default_data_dir()
