"""Filesystem + JSON history storage for LivePhoto Studio."""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .runtime_paths import get_default_data_dir, resolve_data_dir


ALLOWED_VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".webm",
    ".avi",
    ".3gp",
    ".3g2",
    ".ts",
    ".mts",
    ".m2ts",
    ".flv",
    ".wmv",
    ".mpg",
    ".mpeg",
}

_UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_ID_RE = re.compile(r"^u?[a-f0-9]{6,32}$")
_SAFE_STORED_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sanitize_filename(filename: str | None, default: str = "video.mp4") -> str:
    """Return a safe display filename (no directories, control chars or reserved symbols)."""
    name = unicodedata.normalize("NFC", str(filename or ""))
    name = name.replace("\\", "/").split("/")[-1]
    name = _UNSAFE_FILENAME_CHARS.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return default
    stem, ext = os.path.splitext(name)
    ext = re.sub(r"[^A-Za-z0-9.]", "", ext)[:16]
    stem = stem.strip(" .")[:90] or "file"
    return f"{stem}{ext.lower()}"


def safe_extension(filename: str | None) -> str:
    ext = os.path.splitext(str(filename or ""))[1].lower()
    return ext if ext in ALLOWED_VIDEO_EXTENSIONS else ""


def default_data_dir() -> Path:
    """Return the active default data directory.

    Honors ``LIVEPHOTO_DATA_DIR`` / ``LIVE_PHOTO_DATA_DIR``; otherwise uses
    the platform's per-user data directory when frozen and
    ``<project root>/data`` in development.
    """
    return get_default_data_dir()


class Storage:
    """Thread-safe manager for uploads, generated outputs and history.json."""

    def __init__(self, base_dir: str | os.PathLike[str] | None = None):
        # ``None`` resolves via LIVEPHOTO_DATA_DIR / frozen default / project data.
        self.base_dir = resolve_data_dir(base_dir)
        self.data_dir = self.base_dir
        self.uploads_dir = self.base_dir / "uploads"
        self.outputs_dir = self.base_dir / "outputs"
        self.tmp_dir = self.base_dir / "tmp"
        self.index_path = self.base_dir / "history.json"
        self._lock = threading.RLock()
        for directory in (self.base_dir, self.uploads_dir, self.outputs_dir, self.tmp_dir):
            directory.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if not self.index_path.exists():
                self._save_unlocked(self._empty_index())
            else:
                # Make sure a corrupt index never breaks startup; rewrite it.
                index = self._read_unlocked()
                self._save_unlocked(index)

    # ------------------------------------------------------------------ index

    @staticmethod
    def _empty_index() -> dict[str, Any]:
        return {"version": 1, "uploads": {}, "items": []}

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.index_path.exists():
            return self._empty_index()
        try:
            with self.index_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return self._empty_index()
        if not isinstance(data, dict):
            return self._empty_index()
        uploads = data.get("uploads")
        items = data.get("items")
        return {
            "version": 1,
            "uploads": uploads if isinstance(uploads, dict) else {},
            "items": items if isinstance(items, list) else [],
        }

    def _save_unlocked(self, data: dict[str, Any]) -> None:
        tmp_path = self.base_dir / f".history.{secrets.token_hex(4)}.tmp"
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, self.index_path)

    def _read(self) -> dict[str, Any]:
        with self._lock:
            return self._read_unlocked()

    # ------------------------------------------------------------------ paths

    @staticmethod
    def _check_stored_name(stored_name: str) -> str:
        name = str(stored_name or "")
        if not name or name != os.path.basename(name) or not _SAFE_STORED_RE.match(name):
            raise ValueError("非法的存储文件名")
        if name in {".", ".."} or ".." in name:
            raise ValueError("非法的存储文件名")
        return name

    def _upload_path(self, stored_name: str) -> Path:
        name = self._check_stored_name(stored_name)
        path = (self.uploads_dir / name).resolve()
        if path.parent != self.uploads_dir.resolve():
            raise ValueError("非法的上传路径")
        return path

    def output_path(self, stored_name: str) -> Path:
        name = self._check_stored_name(stored_name)
        path = (self.outputs_dir / name).resolve()
        if path.parent != self.outputs_dir.resolve():
            raise ValueError("非法的输出路径")
        return path

    def make_work_dir(self, prefix: str = "work_") -> Path:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=prefix, dir=str(self.tmp_dir)))

    # ------------------------------------------------------------------ ids

    def _new_id_unlocked(self, index: dict[str, Any], prefix: str = "") -> str:
        existing_items = {item.get("id") for item in index.get("items", [])}
        while True:
            candidate = f"{prefix}{secrets.token_hex(6)}"
            if candidate not in index.get("uploads", {}) and candidate not in existing_items:
                return candidate

    def new_upload_id(self) -> str:
        with self._lock:
            return self._new_id_unlocked(self._read_unlocked(), prefix="u")

    def new_item_id(self) -> str:
        with self._lock:
            return self._new_id_unlocked(self._read_unlocked())

    def make_upload_path(self, video_id: str, extension: str) -> Path:
        if not _ID_RE.match(video_id or ""):
            raise ValueError("非法的视频 ID")
        ext = (extension or "").lower()
        if ext not in ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError("不支持的视频格式")
        return self.uploads_dir / f"{video_id}{ext}"

    # ------------------------------------------------------------------ uploads

    def register_upload(
        self,
        video_id: str,
        *,
        original_name: str,
        stored_name: str,
        size: int,
        content_type: str,
        info: dict[str, Any],
    ) -> dict[str, Any]:
        record = {
            "id": video_id,
            "original_name": original_name,
            "stored_name": stored_name,
            "size": int(size),
            "content_type": content_type,
            "created_at": utc_now_iso(),
            "info": info,
        }
        with self._lock:
            index = self._read_unlocked()
            index["uploads"][video_id] = record
            self._save_unlocked(index)
        return copy.deepcopy(record)

    def get_upload(self, video_id: str) -> dict[str, Any] | None:
        with self._lock:
            index = self._read_unlocked()
            record = index["uploads"].get(video_id)
            return copy.deepcopy(record) if isinstance(record, dict) else None

    def get_upload_with_path(self, video_id: str) -> tuple[dict[str, Any] | None, Path | None]:
        record = self.get_upload(video_id)
        if not record:
            return None, None
        try:
            path = self._upload_path(record.get("stored_name", ""))
        except ValueError:
            return record, None
        return record, (path if path.is_file() else None)

    def cleanup_uploads(self, max_age_hours: float | None = None) -> dict[str, Any]:
        return self.cleanup(max_age_hours=max_age_hours)

    # ------------------------------------------------------------------ items

    def add_item(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            index = self._read_unlocked()
            if any(existing.get("id") == item.get("id") for existing in index["items"]):
                raise ValueError("记录 ID 已存在")
            index["items"].insert(0, item)
            self._save_unlocked(index)
        return copy.deepcopy(item)

    def list_items(self) -> list[dict[str, Any]]:
        with self._lock:
            index = self._read_unlocked()
            return copy.deepcopy(index["items"])

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            index = self._read_unlocked()
            for item in index["items"]:
                if item.get("id") == item_id:
                    return copy.deepcopy(item)
        return None

    def delete_item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            index = self._read_unlocked()
            removed = None
            remaining = []
            for item in index["items"]:
                if item.get("id") == item_id and removed is None:
                    removed = item
                else:
                    remaining.append(item)
            if removed is None:
                return None
            index["items"] = remaining
            stored_names: list[str] = []
            for file_info in removed.get("files") or []:
                if file_info.get("stored_name"):
                    stored_names.append(file_info["stored_name"])
            preview = removed.get("preview") or {}
            if preview.get("stored_name"):
                stored_names.append(preview["stored_name"])
            for stored_name in stored_names:
                try:
                    path = self.output_path(stored_name)
                    if path.is_file():
                        path.unlink()
                except (ValueError, OSError):
                    pass
            self._save_unlocked(index)
            return copy.deepcopy(removed)

    # ------------------------------------------------------------------ cleanup

    def purge_tmp(self) -> int:
        """Remove everything inside data/tmp (used at server startup)."""
        removed = 0
        with self._lock:
            if not self.tmp_dir.exists():
                return 0
            for entry in list(self.tmp_dir.iterdir()):
                try:
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
        return removed

    def cleanup(self, max_age_hours: float | None = None) -> dict[str, Any]:
        """Clean temporary uploads, orphaned outputs and tmp files.

        History items and their downloadable files are always preserved.
        With ``max_age_hours=None`` every temporary upload is removed; when a
        number is given only uploads older than that many hours are removed.
        """
        removed_uploads = 0
        removed_orphans = 0
        removed_tmp = 0
        freed_bytes = 0
        now = time.time()

        with self._lock:
            index = self._read_unlocked()
            kept_uploads: dict[str, Any] = {}

            for video_id, record in index["uploads"].items():
                stored_name = record.get("stored_name", "")
                try:
                    path = self._upload_path(stored_name)
                except ValueError:
                    path = None
                expired = max_age_hours is None
                if not expired:
                    if path is None or not path.exists():
                        expired = True
                    else:
                        try:
                            age_hours = (now - path.stat().st_mtime) / 3600.0
                            expired = age_hours >= float(max_age_hours)
                        except OSError:
                            expired = True
                if expired:
                    removed_uploads += 1
                    if path is not None and path.exists():
                        try:
                            freed_bytes += path.stat().st_size
                            path.unlink()
                        except OSError:
                            pass
                else:
                    kept_uploads[video_id] = record
            index["uploads"] = kept_uploads

            referenced: set[str] = set()
            for item in index["items"]:
                for file_info in item.get("files") or []:
                    if file_info.get("stored_name"):
                        referenced.add(file_info["stored_name"])
                preview = item.get("preview") or {}
                if preview.get("stored_name"):
                    referenced.add(preview["stored_name"])

            if self.outputs_dir.exists():
                for entry in list(self.outputs_dir.iterdir()):
                    if entry.is_file() and entry.name not in referenced:
                        try:
                            freed_bytes += entry.stat().st_size
                            entry.unlink()
                            removed_orphans += 1
                        except OSError:
                            pass

            self._save_unlocked(index)

            if self.tmp_dir.exists():
                for entry in list(self.tmp_dir.iterdir()):
                    try:
                        if entry.is_dir() and not entry.is_symlink():
                            shutil.rmtree(entry, ignore_errors=True)
                        else:
                            entry.unlink(missing_ok=True)
                        removed_tmp += 1
                    except OSError:
                        pass

        return {
            "removed_uploads": removed_uploads,
            "removed_orphan_files": removed_orphans,
            "removed_tmp_entries": removed_tmp,
            "freed_bytes": freed_bytes,
            "remaining_uploads": len(kept_uploads),
            "remaining_history": len(index["items"]),
        }

    def stats(self) -> dict[str, int]:
        with self._lock:
            index = self._read_unlocked()
            return {
                "uploads": len(index["uploads"]),
                "history": len(index["items"]),
            }
