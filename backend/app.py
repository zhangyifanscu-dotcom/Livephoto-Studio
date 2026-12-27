"""FastAPI application for LivePhoto Studio."""

from __future__ import annotations

import ipaddress
import logging
import math
import os
import shutil
import subprocess
import sys
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from . import __version__
from .cover_effects import COVER_FILTERS, COVER_FRAMES, frame_label, render_cover_jpeg, validate_cover
from .ffmpeg_utils import (
    FFmpegError,
    ProbeError,
    get_ffmpeg_info,
    probe_video,
)
from .ios_livephoto import create_ios_livephoto
from .motion_photo import (
    ASPECT_RATIOS,
    DEFAULT_CLIP_SECONDS,
    MAX_CLIP_SECONDS,
    MIN_CLIP_SECONDS,
    QUALITY_PRESETS,
    MOTION_EFFECTS,
    target_dimensions,
    create_motion_photo,
    normalize_clip_times,
)
from .runtime_paths import (
    get_bundle_dir,
    get_default_data_dir,
    get_frontend_dir,
    is_frozen,
)
from .storage import (
    ALLOWED_VIDEO_EXTENSIONS,
    Storage,
    safe_extension,
    sanitize_filename,
    utc_now_iso,
)
from .updater import REPO_URL, check_github_update, is_allowed_github_url

logger = logging.getLogger("livephoto")

# Read-only resources come from the PyInstaller bundle (sys._MEIPASS) when
# frozen and from the project root in development.
PROJECT_ROOT = get_bundle_dir()
FRONTEND_DIR = get_frontend_dir()
DEFAULT_PORT = 8765
DEFAULT_DATA_DIR = get_default_data_dir()

FORMAT_LABELS = {
    "huawei_jpg": "华为 / 荣耀动态照片 (.jpg)",
    "android_jpg": "小米 / OPPO / vivo / 小红书实况图 (.jpg)",
    "ios_zip": "iOS 实况包 (.zip)",
    "ios_livp": "iOS 实况归档 (.livp)",
    "both": "安卓 + iOS 双格式",
}
OUTPUT_FORMATS = tuple(FORMAT_LABELS)
FILE_KIND_LABELS = {**FORMAT_LABELS, "bundle": "双格式打包 (.zip)"}

VIDEO_MIME_BY_EXT = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".3gp": "video/3gpp",
    ".3g2": "video/3gpp2",
    ".ts": "video/mp2t",
    ".mts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".flv": "video/x-flv",
    ".wmv": "video/x-ms-wmv",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
}

STREAM_CHUNK_SIZE = 256 * 1024
UPLOAD_CHUNK_SIZE = 1024 * 1024


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _max_upload_bytes() -> int:
    return _env_int("LIVE_PHOTO_MAX_UPLOAD_MB", 2048) * 1024 * 1024


MAX_COVER_BYTES = 30 * 1024 * 1024


def _save_custom_cover(custom_cover: UploadFile | None, work: Path) -> Path | None:
    custom_cover_path: Path | None = None
    if custom_cover is not None and (custom_cover.filename or "").strip():
        cover_bytes = custom_cover.file.read(MAX_COVER_BYTES + 1)
        if len(cover_bytes) > MAX_COVER_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"自定义封面文件过大（上限 {MAX_COVER_BYTES // (1024 * 1024)} MB）",
            )
        if not cover_bytes:
            raise HTTPException(status_code=400, detail="自定义封面文件为空")
        custom_cover_path = work / "custom_cover.img"
        custom_cover_path.write_bytes(cover_bytes)
        try:
            with Image.open(custom_cover_path) as check_image:
                check_image.verify()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise HTTPException(
                status_code=400,
                detail="自定义封面不是有效的图片文件（支持 JPG / PNG / WebP / BMP / GIF）",
            ) from exc
    return custom_cover_path


def _default_data_dir() -> Path:
    """Return the active writable data directory (see ``backend.runtime_paths``)."""
    return get_default_data_dir()


def _is_loopback_host(host: str | None) -> bool:
    """Return ``True`` when ``host`` is a loopback IPv4/IPv6 address literal."""
    if not host:
        return False
    candidate = str(host).strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    if "%" in candidate:  # IPv6 zone index, e.g. fe80::1%12
        candidate = candidate.split("%", 1)[0]
    if candidate.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def _is_local_request(request: Request) -> bool:
    """Whether the TCP peer is a loopback address."""
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client is not None else None
    return _is_loopback_host(host)


def reveal_in_explorer(path: str | os.PathLike[str]) -> None:
    """Select a file in Explorer or Finder, or open its containing directory."""
    target = Path(path).resolve()
    options = {}
    if sys.platform == "win32":
        # Explorer expects a single /select,"<path>" argument including the quotes.
        command = f'explorer /select,"{target}"'
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    elif sys.platform == "darwin":
        command = ["open", "-R", str(target)]
    else:
        command = ["xdg-open", str(target.parent)]
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **options,
    )


# ---------------------------------------------------------------------------
# HTTP helpers (Range, serialisation, media types)
# ---------------------------------------------------------------------------


def parse_range_header(range_header: str, file_size: int) -> tuple[int, int] | None:
    """Parse a single ``Range: bytes=...`` header.

    Returns ``(start, end)`` inclusive, ``None`` when the header should be
    ignored, and raises ``ValueError`` for an unsatisfiable/malformed range.
    """
    if not range_header:
        return None
    header = range_header.strip()
    if not header.lower().startswith("bytes="):
        return None
    spec = header[len("bytes=") :].strip()
    if not spec:
        raise ValueError("empty range")
    if "," in spec:
        # Multiple ranges are legal but uncommon for <video>; ignore and send 200.
        return None
    if "-" not in spec:
        raise ValueError("malformed range")
    if file_size <= 0:
        raise ValueError("empty file")
    start_text, end_text = (part.strip() for part in spec.split("-", 1))

    if start_text == "":
        if not end_text.isdigit():
            raise ValueError("malformed suffix range")
        suffix = int(end_text)
        if suffix <= 0:
            raise ValueError("invalid suffix range")
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        if not start_text.isdigit() or (end_text != "" and not end_text.isdigit()):
            raise ValueError("malformed range")
        start = int(start_text)
        if start >= file_size:
            raise ValueError("range starts past EOF")
        if end_text == "":
            end = file_size - 1
        else:
            end = int(end_text)
            if end < start:
                raise ValueError("range end before start")
            end = min(end, file_size - 1)
    return start, end


def _file_iterator(path: Path, start: int, length: int, chunk_size: int = STREAM_CHUNK_SIZE) -> Iterator[bytes]:
    remaining = length
    with path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _request_port(request: Request, fallback: int) -> int:
    """Best-effort detection of the port this server is reachable on."""
    host = (request.headers.get("host") or "").strip()
    if host:
        if host.startswith("["):
            closing = host.find("]")
            rest = host[closing + 1 :] if closing >= 0 else ""
            if rest.startswith(":") and rest[1:].isdigit():
                port = int(rest[1:])
                if 1 <= port <= 65535:
                    return port
        elif host.count(":") == 1:
            maybe_port = host.rsplit(":", 1)[1]
            if maybe_port.isdigit():
                port = int(maybe_port)
                if 1 <= port <= 65535:
                    return port
    try:
        if request.url.port:
            return int(request.url.port)
    except Exception:
        pass
    return fallback


def _video_media_type(record: dict[str, Any]) -> str:
    ext = safe_extension(record.get("original_name")) or safe_extension(record.get("stored_name"))
    if ext and ext in VIDEO_MIME_BY_EXT:
        return VIDEO_MIME_BY_EXT[ext]
    content_type = str(record.get("content_type") or "")
    if content_type.startswith("video/"):
        return content_type
    return "application/octet-stream"


def _serialize_upload(record: dict[str, Any]) -> dict[str, Any]:
    info = record.get("info") or {}
    video_id = record["id"]
    return {
        "video_id": video_id,
        "filename": record.get("original_name"),
        "original_filename": record.get("original_name"),
        "size": int(record.get("size") or 0),
        "duration": info.get("duration"),
        "width": info.get("width"),
        "height": info.get("height"),
        "fps": info.get("fps"),
        "has_audio": bool(info.get("has_audio")),
        "rotation": info.get("rotation", 0),
        "video_codec": info.get("video_codec"),
        "audio_codec": info.get("audio_codec"),
        "uploaded_at": record.get("created_at"),
        "video_url": f"/api/video/{video_id}",
        "frame_url": f"/api/frame/{video_id}",
        "preview_url": f"/api/frame/{video_id}?t=0.5",
    }


def _serialize_item(item: dict[str, Any]) -> dict[str, Any]:
    item_id = item["id"]
    primary_kind = item.get("primary_kind")
    raw_files = list(item.get("files") or [])
    primary_files = [f for f in raw_files if f.get("kind") == primary_kind]
    other_files = [f for f in raw_files if f.get("kind") != primary_kind]
    ordered_files = primary_files + other_files

    files = []
    for file_info in ordered_files:
        kind = file_info.get("kind", "")
        files.append(
            {
                "kind": kind,
                "label": FILE_KIND_LABELS.get(kind, kind),
                "filename": file_info.get("filename"),
                "size": int(file_info.get("size") or 0),
                "mime": file_info.get("mime"),
                "download_url": f"/api/download/{item_id}?kind={kind}",
                "is_primary": kind == primary_kind,
            }
        )

    preview = item.get("preview") or {}
    total_size = int(item.get("total_size") or 0)
    return {
        "id": item_id,
        "item_id": item_id,
        "video_id": item.get("video_id"),
        "created_at": item.get("created_at"),
        "output_format": item.get("output_format"),
        "format_label": FORMAT_LABELS.get(item.get("output_format", ""), item.get("output_format", "")),
        "title": item.get("title"),
        "source_filename": item.get("source_filename"),
        "params": item.get("params") or {},
        "width": item.get("width"),
        "height": item.get("height"),
        "cover_width": item.get("cover_width", item.get("width")),
        "cover_height": item.get("cover_height", item.get("height")),
        "duration": item.get("duration"),
        "fps": item.get("fps"),
        "source_duration": item.get("source_duration"),
        "has_audio": item.get("has_audio"),
        "muted": item.get("muted"),
        "aspect_ratio": item.get("aspect_ratio"),
        "quality": item.get("quality"),
        "content_id": item.get("content_id"),
        "members": item.get("members") or [],
        "primary_kind": primary_kind,
        "total_size": total_size,
        "size": total_size,
        "preview_url": f"/api/preview/{item_id}" if preview else None,
        "download_url": f"/api/download/{item_id}",
        "files": files,
    }


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(
    data_dir: str | os.PathLike[str] | None = None,
    port: int | None = None,
    *,
    purge_tmp: bool = True,
) -> FastAPI:
    """Create a configured FastAPI app.  Tests use a temporary ``data_dir``."""
    if data_dir is None:
        data_dir = _default_data_dir()
    if port is None:
        port = _env_int("LIVE_PHOTO_PORT", DEFAULT_PORT)

    storage = Storage(data_dir)
    if purge_tmp:
        storage.purge_tmp()

    app = FastAPI(
        title="LivePhoto Studio",
        version=__version__,
        description="本地视频转实况图工具（华为动态照片 / Android Motion Photo / iOS Live Photo）",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.storage = storage
    app.state.configured_port = int(port)

    # ------------------------------------------------------------- server info

    @app.get("/api/about")
    def api_about() -> dict[str, str]:
        return {
            "app": app.title,
            "version": __version__,
            "author": "Yifan Zhang",
            "wechat": "zhangyifan5045",
            "repo_url": REPO_URL,
        }

    @app.get("/api/update/check")
    def api_check_update(response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return check_github_update(__version__)

    @app.post("/api/open-url")
    def api_open_url(request: Request, url: str = Body(embed=True)) -> dict[str, bool]:
        if not _is_local_request(request):
            raise HTTPException(status_code=403, detail="仅允许在本机打开链接")
        if not is_allowed_github_url(url):
            raise HTTPException(status_code=400, detail="仅允许打开 GitHub 项目和发布链接")
        try:
            opened = webbrowser.open(url)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            raise HTTPException(status_code=503, detail="无法打开系统默认浏览器，请检查浏览器设置")
        return {"opened": True}

    @app.get("/api/info")
    def api_info(request: Request) -> dict[str, Any]:
        actual_port = _request_port(request, app.state.configured_port)
        ffmpeg_info = get_ffmpeg_info()
        stats = storage.stats()
        return {
            "status": "ok",
            "app": "LivePhoto Studio",
            "version": __version__,
            "server_time": utc_now_iso(),
            "port": actual_port,
            "default_port": DEFAULT_PORT,
            "ffmpeg": {
                "path": ffmpeg_info["path"],
                "source": ffmpeg_info["source"],
                "version": ffmpeg_info.get("version", ""),
                "ffprobe_available": bool(ffmpeg_info.get("ffprobe_available")),
            },
            "ffmpeg_path": ffmpeg_info["path"],
            "ffmpeg_source": ffmpeg_info["source"],
            "ffprobe": {"available": bool(ffmpeg_info.get("ffprobe_available"))},
            "local_url": f"http://127.0.0.1:{actual_port}",
            "stats": stats,
            "runtime": {
                "frozen": is_frozen(),
                "bundle_dir": str(get_bundle_dir()),
                "data_dir": str(storage.base_dir),
            },
            "supported": {
                "aspect_ratios": list(ASPECT_RATIOS.keys()),
                "qualities": list(QUALITY_PRESETS.keys()),
                "cover_filters": list(COVER_FILTERS),
                "cover_frames": list(COVER_FRAMES),
                "motion_effects": list(MOTION_EFFECTS),
                "output_formats": list(OUTPUT_FORMATS),
                "min_clip_seconds": MIN_CLIP_SECONDS,
                "max_clip_seconds": MAX_CLIP_SECONDS,
                "default_clip_seconds": DEFAULT_CLIP_SECONDS,
                "upload_extensions": sorted(ALLOWED_VIDEO_EXTENSIONS),
            },
        }

    # ------------------------------------------------------------- uploads

    @app.post("/api/upload")
    async def api_upload(file: UploadFile = File(...)) -> dict[str, Any]:
        raw_name = file.filename or ""
        original_name = sanitize_filename(raw_name, default="video")
        ext = safe_extension(original_name)
        if not ext:
            await file.close()
            supported = "、".join(sorted(e.lstrip(".") for e in ALLOWED_VIDEO_EXTENSIONS))
            raise HTTPException(
                status_code=400,
                detail=f"不支持的视频格式，请上传常见视频文件（{supported}）",
            )

        video_id = storage.new_upload_id()
        dest = storage.make_upload_path(video_id, ext)
        stored_name = dest.name
        max_bytes = _max_upload_bytes()
        total = 0
        success = False
        try:
            try:
                with dest.open("wb") as out:
                    while True:
                        chunk = await file.read(UPLOAD_CHUNK_SIZE)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise HTTPException(
                                status_code=413,
                                detail=f"视频文件过大（上限 {max_bytes // (1024 * 1024)} MB）",
                            )
                        out.write(chunk)
                if total <= 0:
                    raise HTTPException(status_code=400, detail="上传的文件为空")

                try:
                    info = await run_in_threadpool(probe_video, dest)
                except FFmpegError as exc:
                    raise HTTPException(status_code=400, detail=f"无法解析该视频：{exc}") from exc

                if not info.get("width") or not info.get("height") or float(info.get("duration") or 0) <= 0:
                    raise HTTPException(status_code=400, detail="无法识别有效的视频画面或时长")

                content_type = _video_media_type(
                    {
                        "original_name": original_name,
                        "stored_name": stored_name,
                        "content_type": file.content_type,
                    }
                )
                record = storage.register_upload(
                    video_id,
                    original_name=original_name,
                    stored_name=stored_name,
                    size=total,
                    content_type=content_type,
                    info=info,
                )
                success = True
                return _serialize_upload(record)
            except HTTPException:
                raise
            except ProbeError as exc:
                raise HTTPException(status_code=400, detail=f"无法解析该视频：{exc}") from exc
            except FFmpegError as exc:
                raise HTTPException(status_code=400, detail=f"无法解析该视频：{exc}") from exc
            except OSError as exc:
                logger.exception("upload failed to write file")
                raise HTTPException(status_code=500, detail="保存上传文件失败，请检查磁盘空间") from exc
        finally:
            await file.close()
            if not success:
                try:
                    dest.unlink(missing_ok=True)
                except OSError:
                    pass

    @app.api_route("/api/video/{video_id}", methods=["GET", "HEAD"])
    def api_video(video_id: str, request: Request) -> Response:
        record, path = storage.get_upload_with_path(video_id)
        if record is None:
            raise HTTPException(status_code=404, detail="视频不存在或已被清理")
        if path is None:
            raise HTTPException(status_code=404, detail="视频文件已被清理，请重新上传")

        file_size = path.stat().st_size
        media_type = _video_media_type(record)
        range_header = request.headers.get("range")
        try:
            byte_range = parse_range_header(range_header or "", file_size)
        except ValueError:
            return Response(
                status_code=416,
                headers={
                    "Content-Range": f"bytes */{file_size}",
                    "Accept-Ranges": "bytes",
                },
            )

        if byte_range is None:
            start, end = 0, file_size - 1
            status_code = 200
        else:
            start, end = byte_range
            status_code = 206

        length = max(0, end - start + 1)
        headers: dict[str, str] = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "private, max-age=0, no-cache",
            "Content-Disposition": "inline",
        }
        if status_code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

        if request.method == "HEAD":
            return Response(status_code=status_code, headers=headers, media_type=media_type)
        return StreamingResponse(
            _file_iterator(path, start, length),
            status_code=status_code,
            media_type=media_type,
            headers=headers,
        )

    @app.get("/api/frame/{video_id}")
    def api_frame(
        video_id: str, t: float = 0.0, aspect_ratio: str = "original", quality: str = "balanced",
        cover_filter: str = "none", cover_frame: str = "none", frame_caption: str = Query("", max_length=80),
        apply_frame_to_video: bool = True,
    ) -> Response:
        return preview(video_id, t, aspect_ratio, quality, cover_filter, cover_frame, frame_caption,
                       apply_frame_to_video)

    @app.post("/api/cover-preview")
    def api_cover_preview(
        video_id: str = Form(...), cover_time: float = Form(0.0),
        aspect_ratio: str = Form("original"), quality: str = Form("balanced"),
        cover_filter: str = Form("none"), cover_frame: str = Form("none"),
        frame_caption: str = Form("", max_length=80), custom_cover: UploadFile | None = File(None),
        apply_frame_to_video: bool = Form(True),
        start_time: float = Form(0.0),
    ) -> Response:
        return preview(video_id, cover_time, aspect_ratio, quality, cover_filter, cover_frame,
                       frame_caption, apply_frame_to_video, custom_cover, start_time)

    def preview(video_id: str, t: float, aspect_ratio: str, quality: str,
                cover_filter: str, cover_frame: str, frame_caption: str, apply_frame_to_video: bool,
                custom_cover: UploadFile | None = None, start_time: float = 0.0) -> Response:
        record, path = storage.get_upload_with_path(video_id)
        if record is None or path is None:
            raise HTTPException(status_code=404, detail="视频不存在或已被清理")
        info = record["info"]
        work = storage.make_work_dir("frame_")
        try:
            width, height = target_dimensions(info["width"], info["height"], aspect_ratio, quality,
                                              cover_frame if apply_frame_to_video else "none")
            data = render_cover_jpeg(
                path, max(0.0, t) if math.isfinite(t) else 0.0, width, height,
                raw_frame_path=work / "frame.jpg", fallback_time=start_time,
                aspect_ratio=aspect_ratio,
                source_duration=info["duration"], custom_cover_path=_save_custom_cover(custom_cover, work),
                cover_filter=cover_filter, cover_frame=cover_frame, frame_caption=frame_caption,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FFmpegError as exc:
            logger.warning("frame extraction failed: %s", exc)
            raise HTTPException(status_code=500, detail="提取视频预览帧失败") from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return Response(
            content=data,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    # ------------------------------------------------------------- conversion

    @app.post("/api/convert")
    def api_convert(
        video_id: str = Form(...),
        start_time: float = Form(0.0),
        end_time: float = Form(3.0),
        cover_time: float | None = Form(None),
        aspect_ratio: str = Form("original"),
        quality: str = Form("balanced"),
        mute: bool = Form(False),
        audio_fade: bool = Form(False),
        motion_effect: str = Form("normal"),
        cover_filter: str = Form("none"),
        cover_frame: str = Form("none"),
        apply_frame_to_video: bool = Form(True),
        apply_filter_to_video: bool = Form(True),
        frame_caption: str = Form("", max_length=80),
        output_format: str = Form("android_jpg"),
        custom_cover: UploadFile | None = File(None),
    ) -> dict[str, Any]:
        aspect_ratio = (aspect_ratio or "").strip().lower()
        quality = (quality or "").strip().lower()
        output_format = (output_format or "").strip().lower()

        if motion_effect not in MOTION_EFFECTS:
            raise HTTPException(status_code=400, detail=f"不支持的动态特效：{motion_effect}")
        if output_format not in OUTPUT_FORMATS:
            raise HTTPException(status_code=400, detail=f"不支持的导出格式：{output_format}")
        if aspect_ratio not in ASPECT_RATIOS:
            raise HTTPException(status_code=400, detail=f"不支持的画面比例：{aspect_ratio}")
        if quality not in QUALITY_PRESETS:
            raise HTTPException(status_code=400, detail=f"不支持的画质档位：{quality}")

        record, video_path = storage.get_upload_with_path(video_id)
        if record is None:
            raise HTTPException(status_code=404, detail="视频不存在，请先重新上传")
        if video_path is None:
            raise HTTPException(status_code=404, detail="源视频已被清理，请重新上传后再转换")

        info = record.get("info") or {}
        source_duration = float(info.get("duration") or 0)
        try:
            validate_cover(cover_filter, cover_frame)
            start, end, cover, _ = normalize_clip_times(
                start_time, end_time, source_duration, cover_time
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        work = storage.make_work_dir("convert_")
        created_paths: list[Path] = []
        success = False
        try:
            custom_cover_path = _save_custom_cover(custom_cover, work)
            capture_time = datetime.now()
            caption = " ".join(frame_caption.split()) if cover_frame != "none" else ""
            effects = {
                "cover_filter": cover_filter,
                "cover_frame": cover_frame,
                "frame_caption": frame_label(cover_frame, caption, capture_time.date()),
                "apply_frame_to_video": apply_frame_to_video,
                "apply_filter_to_video": apply_filter_to_video,
                "motion_effect": motion_effect,
                "audio_fade": bool(audio_fade and info.get("has_audio") and not mute),
            }
            item_id = storage.new_item_id()
            suffix = f"{capture_time:%Y%m%d_%H%M%S}_{item_id[:4]}"
            prefix = f"LivePhoto_{suffix}"

            jpg_preview_tmp = work / "jpg_preview.jpg"
            ios_preview_tmp = work / "ios_preview.jpg"
            jpg_meta: dict[str, Any] | None = None
            ios_meta: dict[str, Any] | None = None
            jpg_path: Path | None = None
            ios_path: Path | None = None
            files: list[dict[str, Any]] = []

            if output_format in ("huawei_jpg", "android_jpg", "both"):
                jpg_kind = "android_jpg" if output_format == "both" else output_format
                camera_prefix = "IMG" if jpg_kind == "huawei_jpg" else "MVIMG"
                jpg_name = f"{camera_prefix}_{suffix}.jpg"
                jpg_path = storage.output_path(jpg_name)
                created_paths.append(jpg_path)
                jpg_meta = create_motion_photo(
                    video_path,
                    jpg_path,
                    output_format=jpg_kind,
                    capture_time=capture_time,
                    start_time=start,
                    end_time=end,
                    cover_time=cover,
                    aspect_ratio=aspect_ratio,
                    quality=quality,
                    mute=bool(mute),
                    custom_cover_path=custom_cover_path,
                    **effects,
                    source_info=info,
                    work_dir=work,
                    cover_preview_path=jpg_preview_tmp,
                )
                files.append(
                    {
                        "kind": jpg_kind,
                        "stored_name": jpg_name,
                        "filename": jpg_name,
                        "size": jpg_path.stat().st_size,
                        "mime": "image/jpeg",
                    }
                )

            if output_format in ("ios_zip", "ios_livp", "both"):
                ios_kind = "ios_livp" if output_format == "ios_livp" else "ios_zip"
                archive_ext = ".livp" if ios_kind == "ios_livp" else ".zip"
                ios_name = f"{prefix}_iOS{archive_ext}"
                ios_path = storage.output_path(ios_name)
                created_paths.append(ios_path)
                ios_meta = create_ios_livephoto(
                    video_path,
                    ios_path,
                    start_time=start,
                    end_time=end,
                    cover_time=cover,
                    aspect_ratio=aspect_ratio,
                    quality=quality,
                    mute=bool(mute),
                    custom_cover_path=custom_cover_path,
                    **effects,
                    source_info=info,
                    work_dir=work,
                    preview_path=ios_preview_tmp,
                    archive_format="livp" if ios_kind == "ios_livp" else "zip",
                )
                files.append(
                    {
                        "kind": ios_kind,
                        "stored_name": ios_name,
                        "filename": ios_name,
                        "size": ios_path.stat().st_size,
                        "mime": "application/zip",
                    }
                )

            if output_format == "both":
                assert jpg_path is not None and ios_path is not None
                bundle_name = f"{prefix}_Bundle.zip"
                bundle_path = storage.output_path(bundle_name)
                created_paths.append(bundle_path)
                with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_STORED) as bundle:
                    bundle.write(jpg_path, arcname=jpg_path.name)
                    bundle.write(ios_path, arcname=ios_path.name)
                files.append(
                    {
                        "kind": "bundle",
                        "stored_name": bundle_name,
                        "filename": bundle_name,
                        "size": bundle_path.stat().st_size,
                        "mime": "application/zip",
                    }
                )

            preview_source = jpg_preview_tmp if jpg_preview_tmp.is_file() else ios_preview_tmp
            if not preview_source.is_file():
                raise ProbeError("生成封面预览失败")
            preview_name = f"{prefix}_preview.jpg"
            preview_path_out = storage.output_path(preview_name)
            created_paths.append(preview_path_out)
            shutil.copyfile(preview_source, preview_path_out)

            base_meta = jpg_meta or ios_meta or {}
            if output_format == "both":
                primary_kind = "bundle"
                total_size = int(jpg_meta["file_size"]) + int(ios_meta["file_size"])  # type: ignore[index]
            else:
                primary_kind = output_format
                total_size = int(base_meta.get("file_size") or 0)

            item: dict[str, Any] = {
                "id": item_id,
                "video_id": video_id,
                "created_at": utc_now_iso(),
                "output_format": output_format,
                "title": f"{FORMAT_LABELS[output_format]} · {prefix}",
                "source_filename": record.get("original_name"),
                "params": {
                    "start_time": round(start, 3),
                    "end_time": round(end, 3),
                    "cover_time": round(cover, 3),
                    "aspect_ratio": aspect_ratio,
                    "quality": quality,
                    "mute": bool(mute),
                    "output_format": output_format,
                    "custom_cover": custom_cover_path is not None,
                    **effects,
                },
                "width": base_meta.get("width"),
                "height": base_meta.get("height"),
                "cover_width": base_meta["cover_width"],
                "cover_height": base_meta["cover_height"],
                "duration": base_meta["duration"],
                "fps": info.get("fps"),
                "source_duration": source_duration,
                "has_audio": bool(base_meta.get("has_audio")),
                "muted": bool(mute),
                "aspect_ratio": aspect_ratio,
                "quality": quality,
                "content_id": ios_meta.get("content_id") if ios_meta else None,
                "members": ios_meta.get("members", []) if ios_meta else [],
                "primary_kind": primary_kind,
                "total_size": total_size,
                "files": files,
                "preview": {
                    "stored_name": preview_name,
                    "size": preview_path_out.stat().st_size,
                    "mime": "image/jpeg",
                },
            }
            storage.add_item(item)
            created_paths.clear()  # ownership transferred to history
            success = True
            return _serialize_item(item)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ProbeError as exc:
            logger.warning("conversion probe error: %s", exc)
            raise HTTPException(status_code=500, detail=f"视频处理失败：{exc}") from exc
        except FFmpegError as exc:
            logger.warning("conversion ffmpeg error: %s", exc)
            raise HTTPException(status_code=500, detail=f"视频处理失败：{exc}") from exc
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("conversion failed unexpectedly")
            raise HTTPException(status_code=500, detail="转换失败，请稍后重试") from exc
        finally:
            if not success:
                for created in created_paths:
                    try:
                        created.unlink(missing_ok=True)
                    except OSError:
                        pass
            shutil.rmtree(work, ignore_errors=True)
            if custom_cover is not None:
                try:
                    custom_cover.file.close()
                except Exception:
                    pass

    # ------------------------------------------------------------- history

    @app.get("/api/history")
    def api_history() -> dict[str, Any]:
        items = [_serialize_item(item) for item in storage.list_items()]
        return {"items": items, "total": len(items)}

    @app.get("/api/download/{item_id}")
    def api_download(item_id: str, kind: str | None = Query(default=None)) -> FileResponse:
        path, selected = download_file(storage.get_item(item_id), kind)
        return FileResponse(
            path,
            media_type=selected.get("mime") or "application/octet-stream",
            filename=selected.get("filename") or path.name,
            headers={"Cache-Control": "no-store"},
        )

    def download_file(item: dict[str, Any] | None, kind: str | None = None) -> tuple[Path, dict[str, Any]]:
        if item is None:
            raise HTTPException(status_code=404, detail="记录不存在")
        files = list(item.get("files") or [])
        if not files:
            raise HTTPException(status_code=404, detail="该记录没有可下载的文件")

        selected = None
        if kind:
            selected = next((f for f in files if f.get("kind") == kind), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="找不到指定格式的下载文件")
        else:
            primary_kind = item.get("primary_kind")
            selected = next((f for f in files if f.get("kind") == primary_kind), None) or files[0]

        try:
            path = storage.output_path(selected.get("stored_name", ""))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="文件不存在") from exc
        if not path.is_file():
            raise HTTPException(status_code=404, detail="文件已被删除")

        return path, selected

    @app.post("/api/download-batch")
    def api_download_batch(item_ids: list[str] = Body(..., embed=True)) -> FileResponse:
        """Package one primary download per result, in queue order, without re-encoding."""
        if not item_ids:
            raise HTTPException(status_code=400, detail="请选择已完成的实况图")
        # Resolve all IDs against one snapshot, without rereading history per video.
        by_id = {item["id"]: item for item in storage.list_items()}
        paths = [download_file(by_id.get(key))[0] for key in dict.fromkeys(item_ids)]
        work = storage.make_work_dir("batch_")
        archive_path = work / "LivePhotoStudio-Batch.zip"
        try:
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
                for path in paths:
                    archive.write(path, arcname=path.name)
            return FileResponse(
                archive_path, media_type="application/zip", filename=archive_path.name,
                headers={"Cache-Control": "no-store"},
                background=BackgroundTask(shutil.rmtree, work, ignore_errors=True),
            )
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            raise

    @app.get("/api/preview/{item_id}")
    def api_preview(item_id: str) -> FileResponse:
        item = storage.get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="记录不存在")
        preview = item.get("preview") or {}
        try:
            path = storage.output_path(preview.get("stored_name", ""))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="预览图不存在") from exc
        if not path.is_file():
            raise HTTPException(status_code=404, detail="预览图已被删除")
        return FileResponse(
            path,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store", "Content-Disposition": "inline"},
        )

    @app.post("/api/reveal/{item_id}")
    def api_reveal(item_id: str, request: Request, kind: str | None = Query(default=None)) -> dict[str, Any]:
        """Reveal an output in the local file manager. Loopback only."""
        if not _is_local_request(request):
            raise HTTPException(status_code=403, detail="仅允许在本机打开文件位置")
        path, selected = download_file(storage.get_item(item_id), kind)
        try:
            reveal_in_explorer(path)
        except OSError as exc:
            logger.warning("reveal output failed: %s", exc)
            raise HTTPException(status_code=500, detail=f"无法打开文件位置：{exc}") from exc
        return {
            "revealed": True,
            "item_id": item_id,
            "kind": selected.get("kind"),
            "filename": selected.get("filename") or path.name,
            "path": str(path),
        }

    @app.delete("/api/history/{item_id}")
    def api_delete_history(item_id: str) -> dict[str, Any]:
        removed = storage.delete_item(item_id)
        if removed is None:
            raise HTTPException(status_code=404, detail="记录不存在")
        return {"deleted": True, "id": item_id, "remaining": storage.stats()["history"]}

    @app.post("/api/cleanup")
    def api_cleanup(max_age_hours: float | None = Query(default=None, ge=0)) -> dict[str, Any]:
        return storage.cleanup(max_age_hours=max_age_hours)

    @app.get("/api/health")
    def api_health() -> dict[str, str]:
        return {"status": "ok"}

    # ------------------------------------------------------------- static files
    # Resolve at factory time so frozen builds serve from sys._MEIPASS.
    frontend_dir = get_frontend_dir()
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = create_app()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "backend.app:app",
        host="127.0.0.1",
        port=_env_int("LIVE_PHOTO_PORT", DEFAULT_PORT),
    )
