"""Apple Live Photo packager.

Creates a paired still + movie:

* ``IMG_xxxxxxxx.JPG`` — cover JPEG with Apple MakerNote tag ``0x0011``
  (``ContentIdentifier``) written in pure Python.
* ``IMG_xxxxxxxx.MOV`` — H.264/AAC QuickTime movie carrying the same UUID in
  top-level ``com.apple.quicktime.content.identifier`` metadata.

Both files are bundled into a ``.zip`` (and optional ``.livp``, which is the
same archive with a different extension).
"""

from __future__ import annotations

import io
import shutil
import struct
import tempfile
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import piexif

from . import __version__
from .cover_effects import compute_frame_layout, frame_label, render_cover_jpeg, validate_cover
from .ffmpeg_utils import ProbeError, probe_video
from .motion_photo import (
    encode_clip,
    normalize_clip_times,
    effective_duration,
    target_dimensions,
    validate_options,
)

APPLE_MAKERNOTE_PREFIX = b"Apple iOS\x00"
APPLE_MAKERNOTE_VERSION = b"\x00\x01"
CONTENT_IDENTIFIER_TAG = 0x0011
ASCII_TYPE = 2


def generate_content_id() -> str:
    """Return a fresh uppercase UUID used as the Live Photo asset identifier."""
    return str(uuid.uuid4()).upper()


# ---------------------------------------------------------------------------
# Apple MakerNote (tag 0x0011 = ContentIdentifier)
# ---------------------------------------------------------------------------


def build_apple_makernote(content_id: str) -> bytes:
    """Build a minimal Apple iOS MakerNote containing tag 0x0011.

    Layout::

        b"Apple iOS\\x00"   10 bytes  signature
        b"\\x00\\x01"        2 bytes   version
        b"MM"              2 bytes   big-endian TIFF marker
        <IFD>              starts at byte 14 (values are offsets from byte 0)

    The IFD has a single ASCII entry whose data immediately follows it.
    """
    uuid_bytes = content_id.encode("ascii") + b"\x00"
    header = APPLE_MAKERNOTE_PREFIX + APPLE_MAKERNOTE_VERSION + b"MM"
    data_offset = len(header) + 2 + 12 + 4  # = 32
    ifd = struct.pack(">H", 1)
    ifd += struct.pack(">HHII", CONTENT_IDENTIFIER_TAG, ASCII_TYPE, len(uuid_bytes), data_offset)
    ifd += struct.pack(">I", 0)  # no next IFD
    return header + ifd + uuid_bytes


def read_makernote_tag(makernote: bytes, tag: int = CONTENT_IDENTIFIER_TAG) -> bytes | None:
    """Read one tag's raw bytes from an Apple MakerNote."""
    if not makernote or len(makernote) < 18 or not makernote.startswith(APPLE_MAKERNOTE_PREFIX):
        return None
    endian_marker = makernote[12:14]
    if endian_marker == b"MM":
        endian = ">"
    elif endian_marker == b"II":
        endian = "<"
    else:
        return None

    ifd_offset = 14
    entry_count = struct.unpack_from(endian + "H", makernote, ifd_offset)[0]
    entries_start = ifd_offset + 2
    data_start = entries_start + entry_count * 12 + 4
    if data_start > len(makernote):
        return None

    for index in range(entry_count):
        entry_offset = entries_start + index * 12
        entry_tag, type_id, count = struct.unpack_from(endian + "HHI", makernote, entry_offset)
        if entry_tag != tag:
            continue
        value_field = makernote[entry_offset + 8 : entry_offset + 12]
        type_sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
        unit = type_sizes.get(type_id, 1)
        byte_count = count * unit
        if byte_count <= 4:
            return value_field[:byte_count]
        value_offset = struct.unpack(endian + "I", value_field)[0]
        if value_offset + byte_count > len(makernote):
            return None
        return makernote[value_offset : value_offset + byte_count]
    return None


def content_identifier_from_makernote(makernote: bytes) -> str | None:
    raw = read_makernote_tag(makernote, CONTENT_IDENTIFIER_TAG)
    if raw is None:
        return None
    return raw.rstrip(b"\x00").decode("ascii", errors="replace") or None


def build_exif_bytes(content_id: str, width: int, height: int) -> bytes:
    """Build EXIF bytes (with Apple MakerNote) for the Live Photo still."""
    now = datetime.now().strftime("%Y:%m:%d %H:%M:%S").encode("ascii")
    exif_dict: dict[str, Any] = {
        "0th": {
            piexif.ImageIFD.Make: b"Apple",
            piexif.ImageIFD.Model: b"iPhone",
            piexif.ImageIFD.Software: f"LivePhoto Studio {__version__}".encode("ascii"),
            piexif.ImageIFD.Orientation: 1,
            piexif.ImageIFD.XResolution: (72, 1),
            piexif.ImageIFD.YResolution: (72, 1),
            piexif.ImageIFD.ResolutionUnit: 2,
            piexif.ImageIFD.DateTime: now,
            piexif.ImageIFD.YCbCrPositioning: 1,
        },
        "Exif": {
            piexif.ExifIFD.DateTimeOriginal: now,
            piexif.ExifIFD.DateTimeDigitized: now,
            piexif.ExifIFD.ExifVersion: b"0232",
            piexif.ExifIFD.PixelXDimension: int(width),
            piexif.ExifIFD.PixelYDimension: int(height),
            piexif.ExifIFD.MakerNote: build_apple_makernote(content_id),
        },
        "GPS": {},
        "Interop": {},
        "1st": {},
        "thumbnail": None,
    }
    return piexif.dump(exif_dict)


def embed_content_identifier(cover_jpeg: bytes, content_id: str, width: int, height: int) -> bytes:
    """Insert EXIF + Apple MakerNote ContentIdentifier into a JPEG."""
    exif_bytes = build_exif_bytes(content_id, width, height)
    try:
        buffer = io.BytesIO()
        piexif.insert(exif_bytes, cover_jpeg, buffer)
        return buffer.getvalue()
    except Exception as exc:
        raise ProbeError(f"写入 Apple EXIF 元数据失败：{exc}") from exc


def extract_content_identifier(jpeg_source: bytes | str | Path) -> str | None:
    """Read the ContentIdentifier (tag 0x0011) from a JPEG with Apple EXIF."""
    try:
        exif = piexif.load(jpeg_source)
    except Exception:
        return None
    makernote = (exif.get("Exif") or {}).get(piexif.ExifIFD.MakerNote)
    if not isinstance(makernote, (bytes, bytearray)):
        return None
    return content_identifier_from_makernote(bytes(makernote))


def extract_content_identifier_from_mov(mov_source: bytes | str | Path) -> str | None:
    """Best-effort extraction of the content identifier embedded in a MOV."""
    if isinstance(mov_source, (str, Path)):
        try:
            data = Path(mov_source).read_bytes()
        except OSError:
            return None
    else:
        data = bytes(mov_source)
    key = b"com.apple.quicktime.content.identifier"
    position = data.find(key)
    if position < 0:
        return None
    # keys/ilst stores the key in the 'keys' box and the value separately in
    # 'ilst', so scanning for a UUID-shaped string is the most robust pure
    # Python option without building a full QuickTime atom parser.
    import re

    uuid_re = re.compile(rb"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
    match = uuid_re.search(data)
    return match.group(0).decode("ascii").upper() if match else None


# ---------------------------------------------------------------------------
# Encoding + packaging
# ---------------------------------------------------------------------------


def encode_ios_mov(
    video_path: str | Path,
    mov_path: str | Path,
    *,
    content_id: str,
    start_time: float,
    duration: float,
    width: int,
    height: int,
    aspect_ratio: str,
    quality: str,
    has_audio: bool,
    mute: bool = False,
    motion_effect: str = "normal",
    audio_fade: bool = False,
    cover_filter: str = "none",
    cover_frame: str = "none",
    frame_caption: str = "",
    apply_frame_to_video: bool = True,
    apply_filter_to_video: bool = True,
    timeout: float = 600.0,
) -> None:
    """Transcode the clip into a QuickTime ``.MOV`` with Apple metadata."""
    metadata = {
        "com.apple.quicktime.content.identifier": content_id,
        "com.apple.quicktime.live-photo.auto": "1",
        "com.apple.quicktime.full-frame-rate-playback-intent": "1",
        "com.apple.quicktime.software": f"LivePhoto Studio {__version__}",
        "title": f"LivePhoto {content_id[:8]}",
    }
    encode_clip(
        video_path,
        mov_path,
        start_time=start_time,
        duration=duration,
        width=width,
        height=height,
        aspect_ratio=aspect_ratio,
        quality=quality,
        has_audio=has_audio,
        mute=mute,
        motion_effect=motion_effect,
        audio_fade=audio_fade,
        cover_filter=cover_filter,
        cover_frame=cover_frame,
        frame_caption=frame_caption,
        apply_frame_to_video=apply_frame_to_video,
        apply_filter_to_video=apply_filter_to_video,
        container="mov",
        metadata=metadata,
        timeout=timeout,
    )


def create_ios_livephoto(
    video_path: str | Path,
    output_path: str | Path,
    *,
    start_time: float,
    end_time: float,
    cover_time: float | None = None,
    aspect_ratio: str = "original",
    quality: str = "balanced",
    mute: bool = False,
    motion_effect: str = "normal",
    audio_fade: bool = False,
    custom_cover_path: str | Path | None = None,
    cover_filter: str = "none",
    cover_frame: str = "none",
    frame_caption: str = "",
    apply_frame_to_video: bool = True,
    apply_filter_to_video: bool = True,
    source_info: dict[str, Any] | None = None,
    work_dir: str | Path | None = None,
    preview_path: str | Path | None = None,
    archive_format: str = "zip",
    timeout: float = 600.0,
) -> dict[str, Any]:
    """Create a paired iOS Live Photo archive (``.zip`` or ``.livp``)."""
    validate_options(aspect_ratio, quality)
    if archive_format not in {"zip", "livp"}:
        raise ValueError(f"不支持的归档格式：{archive_format}")
    video = Path(video_path)
    if not video.is_file():
        raise ProbeError("源视频不存在")

    info = source_info or probe_video(video)
    start, end, cover, clip_duration = normalize_clip_times(
        start_time, end_time, float(info["duration"]), cover_time
    )
    length = effective_duration(clip_duration, motion_effect)
    validate_cover(cover_filter, cover_frame)
    width, height = target_dimensions(int(info["width"]), int(info["height"]), aspect_ratio, quality,
                                      cover_frame if apply_frame_to_video else "none")
    frame_caption = frame_label(cover_frame, frame_caption)
    cover_w, cover_h = compute_frame_layout(width, height, cover_frame)[:2]
    content_id = generate_content_id()
    short_id = content_id.replace("-", "")[:8]
    jpg_name = f"IMG_{short_id}.JPG"
    mov_name = f"IMG_{short_id}.MOV"

    own_tmp = work_dir is None
    tmp = Path(tempfile.mkdtemp(prefix="ioslp_", dir=str(work_dir) if work_dir else None))
    try:
        mov_path = tmp / mov_name
        raw_frame_path = tmp / "raw_frame.jpg"
        jpg_path = tmp / jpg_name
        archive_tmp = tmp / f"package.{archive_format}"

        encode_ios_mov(
            video,
            mov_path,
            content_id=content_id,
            start_time=start,
            duration=clip_duration,
            width=width,
            height=height,
            aspect_ratio=aspect_ratio,
            quality=quality,
            has_audio=bool(info.get("has_audio")),
            mute=bool(mute),
            motion_effect=motion_effect,
            audio_fade=audio_fade,
            cover_filter=cover_filter,
            cover_frame=cover_frame,
            frame_caption=frame_caption,
            apply_frame_to_video=apply_frame_to_video,
            apply_filter_to_video=apply_filter_to_video,
            timeout=timeout,
        )
        mov_bytes = mov_path.read_bytes()
        if content_id.encode("ascii") not in mov_bytes or b"com.apple.quicktime.content.identifier" not in mov_bytes:
            raise ProbeError("写入 MOV 的 com.apple.quicktime.content.identifier 元数据失败")

        cover_jpeg = render_cover_jpeg(
            video,
            cover,
            width,
            height,
            aspect_ratio=aspect_ratio,
            raw_frame_path=raw_frame_path,
            fallback_time=start,
            source_duration=float(info["duration"]),
            cover_filter=cover_filter,
            cover_frame=cover_frame,
            frame_caption=frame_caption,
            custom_cover_path=custom_cover_path,
        )
        jpg_bytes = embed_content_identifier(cover_jpeg, content_id, cover_w, cover_h)
        # Self-check: the pure-Python writer and reader must agree.
        if extract_content_identifier(jpg_bytes) != content_id:
            raise ProbeError("写入 JPG 的 Apple MakerNote ContentIdentifier 校验失败")
        jpg_path.write_bytes(jpg_bytes)
        if preview_path is not None:
            preview = Path(preview_path)
            preview.parent.mkdir(parents=True, exist_ok=True)
            preview.write_bytes(jpg_bytes)

        with zipfile.ZipFile(archive_tmp, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.write(jpg_path, arcname=jpg_name)
            archive.write(mov_path, arcname=mov_name)

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(archive_tmp, out)

        archive_size = out.stat().st_size
        audio_kept = bool(info.get("has_audio")) and not bool(mute)
        return {
            "format": "ios_livp" if archive_format == "livp" else "ios_zip",
            "content_id": content_id,
            "width": cover_w if apply_frame_to_video else width,
            "height": cover_h if apply_frame_to_video else height,
            "cover_width": cover_w,
            "cover_height": cover_h,
            "apply_frame_to_video": apply_frame_to_video,
            "apply_filter_to_video": apply_filter_to_video,
            "duration": round(length, 3),
            "motion_effect": motion_effect,
            "audio_fade": bool(audio_fade and audio_kept),
            "cover_filter": cover_filter,
            "cover_frame": cover_frame,
            "frame_caption": frame_caption,
            "start_time": round(start, 3),
            "end_time": round(end, 3),
            "cover_time": round(cover, 3),
            "jpg_size": len(jpg_bytes),
            "mov_size": len(mov_bytes),
            "archive_size": archive_size,
            "file_size": archive_size,
            "has_audio": audio_kept,
            "muted": bool(mute),
            "aspect_ratio": aspect_ratio,
            "quality": quality,
            "members": [jpg_name, mov_name],
            "file": out.name,
        }
    finally:
        if own_tmp:
            shutil.rmtree(tmp, ignore_errors=True)
