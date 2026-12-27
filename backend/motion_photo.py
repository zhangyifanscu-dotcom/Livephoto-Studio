"""Huawei Moving Photo and Android Motion Photo JPG generator.

    [ JPEG with EXIF and Google XMP ][ faststart MP4 ][ Huawei only: 40 bytes ]

The XMP carries both the legacy v1 ``GCamera:MicroVideo*`` fields and the
current v2 ``GCamera:MotionPhoto*`` + ``Container:Directory`` fields so that
both older and newer gallery apps can recognise the motion photo.
"""

from __future__ import annotations

import io
import math
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import piexif

from . import __version__
from .cover_effects import (
    compute_frame_layout, ffmpeg_video_filter_for_cover_filter, frame_label,
    render_cover_jpeg, render_frame_overlay_png, validate_cover,
)
from .ffmpeg_utils import ProbeError, make_video_filter, probe_video, run_ffmpeg

MIN_CLIP_SECONDS = 0.5
MAX_CLIP_SECONDS = 6.0
DEFAULT_CLIP_SECONDS = 3.0

# target ratio is always width : height
ASPECT_RATIOS: dict[str, tuple[int, int] | None] = {
    "original": None,
    "3:4": (3, 4),
    "1:1": (1, 1),
    "4:5": (4, 5),
    "9:16": (9, 16),
}

QUALITY_PRESETS: dict[str, dict[str, Any]] = {
    "high": {
        "label": "高质量",
        "crf": 18,
        "preset": "medium",
        "profile": "high",
        "level": None,
        "audio_bitrate": "160k",
        "max_edge": None,
    },
    "balanced": {
        "label": "均衡",
        "crf": 22,
        "preset": "medium",
        "profile": "main",
        "level": None,
        "audio_bitrate": "128k",
        "max_edge": None,
    },
    "compat": {
        "label": "兼容优先",
        "crf": 24,
        "preset": "fast",
        "profile": "baseline",
        "level": "4.2",
        "audio_bitrate": "128k",
        "max_edge": 1920,
    },
}

XMP_NAMESPACE = b"http://ns.adobe.com/xap/1.0/\x00"
JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
HUAWEI_TRAILER_SIZE = 40


# ---------------------------------------------------------------------------
# Option / time helpers (shared with ios_livephoto.py and app.py)
# ---------------------------------------------------------------------------


def validate_options(aspect_ratio: str, quality: str) -> None:
    if aspect_ratio not in ASPECT_RATIOS:
        raise ValueError(f"不支持的画面比例：{aspect_ratio}")
    if quality not in QUALITY_PRESETS:
        raise ValueError(f"不支持的画质档位：{quality}")


def normalize_clip_times(
    start_time: float,
    end_time: float,
    source_duration: float,
    cover_time: float | None = None,
) -> tuple[float, float, float, float]:
    """Validate clip boundaries and return ``(start, end, cover, clip_duration)``."""
    try:
        start = float(start_time)
        end = float(end_time)
        duration = float(source_duration)
    except (TypeError, ValueError) as exc:
        raise ValueError("时间参数必须是数字") from exc

    if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(duration)):
        raise ValueError("时间参数无效")
    if duration <= 0:
        raise ValueError("源视频时长无效")
    if start < -0.001:
        raise ValueError("开始时间不能小于 0")
    if start >= duration - 0.04:
        raise ValueError("开始时间超出视频时长")
    if end <= start:
        raise ValueError("结束时间必须晚于开始时间")
    if end > duration + 0.06:
        raise ValueError(f"结束时间超出视频时长（视频共 {duration:.2f} 秒）")

    start = max(0.0, start)
    end = min(duration, end)
    clip_duration = end - start
    if clip_duration < MIN_CLIP_SECONDS - 0.001:
        raise ValueError(f"片段时长至少需要 {MIN_CLIP_SECONDS:.1f} 秒")
    if clip_duration > MAX_CLIP_SECONDS + 0.001:
        raise ValueError(f"片段时长最多 {MAX_CLIP_SECONDS:.1f} 秒，建议 3 秒左右")

    if cover_time is None or (isinstance(cover_time, float) and not math.isfinite(cover_time)):
        cover = start
    else:
        try:
            cover = float(cover_time)
        except (TypeError, ValueError) as exc:
            raise ValueError("封面时间必须是数字") from exc
        if not math.isfinite(cover):
            cover = start
        if cover < start - 0.06 or cover > end + 0.06:
            raise ValueError("封面时间必须位于剪辑片段之内")
        cover = min(max(cover, start), end)

    return start, end, cover, clip_duration


def target_dimensions(
    src_width: int,
    src_height: int,
    aspect_ratio: str = "original",
    quality: str = "balanced",
    video_frame: str = "none",
) -> tuple[int, int]:
    """Compute even inner dimensions matching the requested aspect ratio.

    For fixed ratios the output frame is always an exact ``width:height``
    match (e.g. 3:4 -> 540x720, 9:16 -> 396x704 for a 1280x720 source).
    """
    validate_options(aspect_ratio, quality)
    preset = QUALITY_PRESETS[quality]
    max_edge: int | None = preset.get("max_edge")

    src_w = max(2, int(src_width or 0))
    src_h = max(2, int(src_height or 0))

    def fits_preset(w: int, h: int) -> bool:
        if not max_edge or video_frame == "none":
            return True
        # Include the mat in both the edge cap and Level 4.2 picture budget.
        ow, oh = compute_frame_layout(w, h, video_frame)[:2]
        return max(ow, oh) <= max_edge and math.ceil(ow / 16) * math.ceil(oh / 16) <= 8704

    ratio = ASPECT_RATIOS[aspect_ratio]
    if ratio is None:
        w, h = src_w // 2 * 2, src_h // 2 * 2
        edge = max(w, h)
        for size in range(min(edge, max_edge or edge), 1, -2):
            scale = size / edge
            width = max(2, 2 * round(w * scale / 2))
            height = max(2, 2 * round(h * scale / 2))
            if fits_preset(width, height):
                return width, height
    else:
        # Search in whole, even ratio units (3:4 -> 6:8, 9:16 -> 18:32).
        unit_w, unit_h = 2 * ratio[0], 2 * ratio[1]
        units = min(src_w // unit_w, src_h // unit_h)
        if max_edge:
            units = min(units, max_edge // max(unit_w, unit_h))
        for k in range(max(1, units), 0, -1):
            if fits_preset(unit_w * k, unit_h * k):
                return unit_w * k, unit_h * k
    raise ValueError("相框尺寸超出所选画质档位限制")


MOTION_EFFECTS = {
    "normal": "正常播放", "boomerang": "往返循环", "reverse": "倒放", "loop2": "双倍循环",
}


def effective_duration(duration: float, motion_effect: str) -> float:
    if motion_effect not in MOTION_EFFECTS:
        raise ValueError(f"不支持的动态特效：{motion_effect}")
    return duration * 2 if motion_effect in ("boomerang", "loop2") else duration


def _motion_graph(kind: str, chain: str, effect: str) -> str:
    """Transform a single bounded stream. Both branches start at timestamp zero."""
    audio = kind == "a"
    prefix = "a" if audio else ""
    reverse = prefix + "reverse"
    source = f"{chain},{prefix}setpts=PTS-STARTPTS"
    if effect in ("boomerang", "loop2"):
        source += f",{prefix}split=2[{kind}1][{kind}2];"
        if effect == "boomerang":
            source += f"[{kind}2]{reverse}[{kind}r];[{kind}1][{kind}r]"
        else:
            source += f"[{kind}1][{kind}2]"
        return source + f"concat=n=2:v={int(not audio)}:a={int(audio)}"
    return source + (f",{reverse}" if effect == "reverse" else "")


def encode_clip(
    source_path: str | Path,
    output_path: str | Path,
    *,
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
    container: str = "mp4",
    metadata: dict[str, str] | None = None,
    timeout: float = 600.0,
) -> None:
    """Encode a clip to broadly compatible H.264 yuv420p + AAC.

    ``container`` is ``"mp4"`` (Android motion photo, faststart) or ``"mov"``
    (Apple Live Photo, faststart + mdta metadata keys).
    """
    validate_options(aspect_ratio, quality)
    if container not in {"mp4", "mov"}:
        raise ValueError(f"不支持的封装格式：{container}")

    validate_cover(cover_filter, cover_frame)
    preset = QUALITY_PRESETS[quality]
    frame = cover_frame if apply_frame_to_video else "none"
    out_w, out_h, x, y, width, height = compute_frame_layout(width, height, frame)
    vf = "[0:v:0]" + make_video_filter(width, height, aspect_ratio)
    if quality == "compat":
        # Baseline level 4.2 + <= 1920px + <= 30 fps is the safest combination
        # for older phones and players.  fps filter only drops/duplicates frames;
        # clip duration is preserved.
        vf = f"{vf},fps=30"
    audio_enabled = bool(has_audio and not mute)

    # Bound the input before reverse/split can buffer frames. An output-only
    # -t would reverse the entire remaining video and truncate the wrong end.
    length = effective_duration(duration, motion_effect)
    vf += f",trim=duration={duration:.6f}"
    color = ffmpeg_video_filter_for_cover_filter(cover_filter) if apply_filter_to_video else None
    if color:
        vf += "," + color
    if frame != "none":
        vf += (
            f",setpts=PTS-STARTPTS,pad={out_w}:{out_h}:{x}:{y}:color=black[padded];"
            "[1:v:0]format=yuva420p[overlay];"
            "[padded][overlay]overlay=0:0:shortest=1,format=yuv420p"
        )
    graph = _motion_graph("v", vf, motion_effect) + "[v]"
    if audio_enabled:
        audio = f"[0:a:0]aresample=48000:first_pts=0,apad,atrim=duration={duration:.6f}"
        graph += ";" + _motion_graph("a", audio, motion_effect)
        if audio_fade:
            fade = min(0.35, length / 3.0)
            graph += f",afade=t=in:st=0:d={fade:.6f},afade=t=out:st={length-fade:.6f}:d={fade:.6f}"
        graph += "[a]"

    args = [
        "-y", "-ss", f"{start_time:.6f}", "-t", f"{duration:.6f}", "-i", str(source_path),
    ]
    overlay_path = None
    if frame != "none":
        # The source stream bounds the looped, static second input.
        with tempfile.NamedTemporaryFile(dir=Path(output_path).parent, suffix=".png", delete=False) as tmp:
            overlay_path = Path(tmp.name)
        args += ["-loop", "1", "-framerate", "1", "-i", str(overlay_path)]
    args += ["-filter_complex", graph, "-t", f"{length:.6f}", "-map", "[v]"]
    if audio_enabled:
        args += ["-map", "[a]"]

    args += [
        "-c:v",
        "libx264",
        "-preset",
        str(preset["preset"]),
        "-crf",
        str(preset["crf"]),
        "-profile:v",
        str(preset["profile"]),
        "-pix_fmt",
        "yuv420p",
        "-tag:v",
        "avc1",
    ]
    if preset.get("level"):
        args += ["-level", str(preset["level"])]

    if audio_enabled:
        # AAC-LC, stereo, 48 kHz is the safest common denominator.
        args += [
            "-c:a",
            "aac",
            "-b:a",
            str(preset["audio_bitrate"]),
            "-ar",
            "48000",
            "-ac",
            "2",
        ]
    else:
        args += ["-an"]

    args += ["-map_metadata", "-1", "-map_chapters", "-1"]

    if container == "mp4":
        args += ["-movflags", "+faststart", "-f", "mp4"]
    else:
        args += ["-movflags", "+faststart+use_metadata_tags"]
        for key, value in (metadata or {}).items():
            args += ["-metadata", f"{key}={value}"]
        args += ["-f", "mov"]

    args += [str(output_path)]
    try:
        if overlay_path:
            render_frame_overlay_png(width, height, frame, frame_caption, duration, overlay_path)
        run_ffmpeg(args, timeout=timeout)
    finally:
        if overlay_path:
            overlay_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Google Motion Photo XMP + JPEG assembly
# ---------------------------------------------------------------------------


def _add_cover_exif(jpeg: bytes, capture_time: datetime) -> bytes:
    """Write the local camera timestamp after the cover has been rotated upright."""
    stamp = capture_time.strftime("%Y:%m:%d %H:%M:%S").encode("ascii")
    exif = piexif.dump({
        "0th": {piexif.ImageIFD.Orientation: 1, piexif.ImageIFD.DateTime: stamp},
        "Exif": {
            piexif.ExifIFD.DateTimeOriginal: stamp,
            piexif.ExifIFD.DateTimeDigitized: stamp,
        },
    })
    buffer = io.BytesIO()
    piexif.insert(exif, jpeg, buffer)
    return buffer.getvalue()


def build_motion_photo_xmp(mp4_size: int, presentation_timestamp_us: int = 0) -> str:
    """Both v1 and v2 count from EOF to ftyp, including any Huawei trailer."""
    mp4_offset = max(0, int(mp4_size))
    timestamp = max(0, int(presentation_timestamp_us))
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        f'<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="LivePhoto Studio {__version__}">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"\n'
        '    xmlns:Container="http://ns.google.com/photos/1.0/container/"\n'
        '    xmlns:Item="http://ns.google.com/photos/1.0/container/item/"\n'
        f'    GCamera:MicroVideo="1"\n'
        f'    GCamera:MicroVideoVersion="1"\n'
        f'    GCamera:MicroVideoOffset="{mp4_offset}"\n'
        f'    GCamera:MicroVideoPresentationTimestampUs="{timestamp}"\n'
        f'    GCamera:MotionPhoto="1"\n'
        f'    GCamera:MotionPhotoVersion="1"\n'
        f'    GCamera:MotionPhotoPresentationTimestampUs="{timestamp}">\n'
        "   <Container:Directory>\n"
        "    <rdf:Seq>\n"
        '     <rdf:li rdf:parseType="Resource">\n'
        "      <Container:Item\n"
        '        Item:Mime="image/jpeg"\n'
        '        Item:Semantic="Primary"\n'
        '        Item:Padding="0"/>\n'
        "     </rdf:li>\n"
        '     <rdf:li rdf:parseType="Resource">\n'
        "      <Container:Item\n"
        '        Item:Mime="video/mp4"\n'
        '        Item:Semantic="MotionPhoto"\n'
        f'        Item:Length="{mp4_offset}"\n'
        '        Item:Padding="0"/>\n'
        "     </rdf:li>\n"
        "    </rdf:Seq>\n"
        "   </Container:Directory>\n"
        "  </rdf:Description>\n"
        " </rdf:RDF>\n"
        "</x:xmpmeta>\n"
        '<?xpacket end="w"?>'
    )


def inject_xmp_into_jpeg(jpeg_bytes: bytes, xmp_xml: str) -> bytes:
    """Insert an XMP APP1 segment into a JPEG, replacing any existing XMP."""
    if not jpeg_bytes.startswith(JPEG_SOI):
        raise ValueError("不是有效的 JPEG 图片")

    payload = XMP_NAMESPACE + xmp_xml.encode("utf-8")
    if len(payload) + 2 > 0xFFFF:
        raise ValueError("XMP 数据过大，无法写入 JPEG APP1 段")
    xmp_segment = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload

    data = jpeg_bytes
    n = len(data)
    i = 2
    segments: list[bytes] = []
    rest = b""
    while i < n:
        if data[i] != 0xFF:
            raise ValueError("JPEG 结构无效：段标记缺失")
        j = i
        while j < n and data[j] == 0xFF:
            j += 1
        if j >= n:
            raise ValueError("JPEG 结构无效：文件被截断")
        marker = data[j]

        if marker in (0xDA, 0xD9):  # SOS (scan data follows) or EOI
            rest = data[i:]
            break
        if marker == 0x01 or marker == 0xD8 or 0xD0 <= marker <= 0xD7:
            segments.append(data[i : j + 1])
            i = j + 1
            continue
        if j + 3 > n:
            raise ValueError("JPEG 结构无效：段长度缺失")
        seg_len = int.from_bytes(data[j + 1 : j + 3], "big")
        seg_end = j + 1 + seg_len
        if seg_len < 2 or seg_end > n:
            raise ValueError("JPEG 结构无效：段长度越界")
        segment_payload = data[j + 3 : seg_end]
        is_xmp = marker == 0xE1 and segment_payload.startswith(XMP_NAMESPACE)
        if not is_xmp:
            segments.append(data[i:seg_end])
        i = seg_end
    else:
        raise ValueError("JPEG 结构无效：缺少图像扫描数据")

    if not rest:
        raise ValueError("JPEG 结构无效：缺少图像扫描数据")

    # Keep EXIF ahead of XMP for readers that inspect only the first APP1.
    index = 0
    for segment in segments:
        if not (segment.startswith(b"\xff\xe0") or
                (segment.startswith(b"\xff\xe1") and segment[4:10] == b"Exif\x00\x00")):
            break
        index += 1
    segments.insert(index, xmp_segment)
    return JPEG_SOI + b"".join(segments) + rest


def extract_xmp_from_jpeg(jpeg_bytes: bytes) -> str | None:
    """Return the first XMP XML packet found in a JPEG header, if any."""
    if not jpeg_bytes.startswith(JPEG_SOI):
        return None
    data = jpeg_bytes
    n = len(data)
    i = 2
    while i + 3 < n:
        if data[i] != 0xFF:
            return None
        j = i
        while j < n and data[j] == 0xFF:
            j += 1
        if j >= n:
            return None
        marker = data[j]
        if marker in (0xDA, 0xD9):
            return None
        if marker == 0x01 or marker == 0xD8 or 0xD0 <= marker <= 0xD7:
            i = j + 1
            continue
        if j + 3 > n:
            return None
        seg_len = int.from_bytes(data[j + 1 : j + 3], "big")
        seg_end = j + 1 + seg_len
        if seg_len < 2 or seg_end > n:
            return None
        payload = data[j + 3 : seg_end]
        if marker == 0xE1 and payload.startswith(XMP_NAMESPACE):
            return payload[len(XMP_NAMESPACE) :].decode("utf-8", errors="replace")
        i = seg_end
    return None


def _has_ftyp(data: bytes, start: int, length: int) -> bool:
    return (
        data[start + 4 : start + 8] == b"ftyp"
        and 16 <= int.from_bytes(data[start : start + 4], "big") <= length
    )


def parse_huawei_trailer(data: bytes) -> dict[str, int] | None:
    """Return clip timing and byte boundaries, or None for an invalid Moving Photo."""
    if len(data) < HUAWEI_TRAILER_SIZE or not data.startswith(JPEG_SOI):
        return None
    times = re.fullmatch(rb"(\d+):(\d+) *", data[-HUAWEI_TRAILER_SIZE:-20])
    live = re.fullmatch(rb"LIVE_(\d+) *", data[-20:])
    if not times or not live:
        return None
    cover_ms, duration_ms = map(int, times.groups())
    mp4_len = int(live[1])
    mp4_start = len(data) - HUAWEI_TRAILER_SIZE - mp4_len
    if duration_ms <= 0 or cover_ms > duration_ms or mp4_start < 4:
        return None
    if data[mp4_start - 2 : mp4_start] != JPEG_EOI or not _has_ftyp(data, mp4_start, mp4_len):
        return None
    return {
        "cover_ms": cover_ms,
        "duration_ms": duration_ms,
        "mp4_len": mp4_len,
        "mp4_start": mp4_start,
    }


# ---------------------------------------------------------------------------
# High level builder
# ---------------------------------------------------------------------------


def create_motion_photo(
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
    cover_preview_path: str | Path | None = None,
    output_format: str = "android_jpg",
    capture_time: datetime | None = None,
    timeout: float = 600.0,
) -> dict[str, Any]:
    """Create a Huawei Moving Photo or Android Motion Photo JPG.

    Returns a JSON-serialisable metadata dictionary.
    """
    if output_format not in ("android_jpg", "huawei_jpg"):
        raise ValueError(f"不支持的动态照片格式：{output_format}")
    validate_options(aspect_ratio, quality)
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
    capture_time = capture_time or datetime.now()
    frame_caption = frame_label(cover_frame, frame_caption, capture_time.date())
    cover_w, cover_h = compute_frame_layout(width, height, cover_frame)[:2]

    own_tmp = work_dir is None
    tmp = Path(tempfile.mkdtemp(prefix="motion_", dir=str(work_dir) if work_dir else None))
    try:
        mp4_path = tmp / "motion.mp4"
        raw_frame_path = tmp / "raw_frame.jpg"

        encode_clip(
            video,
            mp4_path,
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
            container="mp4",
            timeout=timeout,
        )
        mp4_bytes = mp4_path.read_bytes()
        if not _has_ftyp(mp4_bytes, 0, len(mp4_bytes)):
            raise ProbeError("视频编码失败：输出缺少有效的 MP4 ftyp 文件头")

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

        # Presentation timestamp tells galleries where in the clip the still
        # frame lives, so playback starts from the chosen cover frame.
        relative_cover = end - cover if motion_effect == "reverse" else cover - start
        timestamp_us = round(relative_cover * 1_000_000)
        trailer = b""
        if output_format == "huawei_jpg":
            cover_ms = round(relative_cover * 1000)
            duration_ms = round(length * 1000)
            trailer = (
                f"{cover_ms}:{duration_ms}".ljust(20).encode("ascii")
                + f"LIVE_{len(mp4_bytes)}".ljust(20).encode("ascii")
            )

        cover_jpeg = _add_cover_exif(cover_jpeg, capture_time)
        mp4_offset = len(mp4_bytes) + len(trailer)
        xmp = build_motion_photo_xmp(mp4_offset, timestamp_us)
        jpeg_with_xmp = inject_xmp_into_jpeg(cover_jpeg, xmp)
        if not jpeg_with_xmp.endswith(JPEG_EOI):
            raise ProbeError("封面缺少 JPEG 结束标记")

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("wb") as fh:
            fh.write(jpeg_with_xmp)
            fh.write(mp4_bytes)
            fh.write(trailer)

        if cover_preview_path is not None:
            preview = Path(cover_preview_path)
            preview.parent.mkdir(parents=True, exist_ok=True)
            preview.write_bytes(jpeg_with_xmp)

        audio_kept = bool(info.get("has_audio")) and not bool(mute)
        return {
            "format": output_format,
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
            "presentation_timestamp_us": timestamp_us,
            "mp4_size": len(mp4_bytes),
            "mp4_offset": mp4_offset,
            "jpeg_size": len(jpeg_with_xmp),
            "file_size": len(jpeg_with_xmp) + mp4_offset,
            "has_audio": audio_kept,
            "muted": bool(mute),
            "aspect_ratio": aspect_ratio,
            "quality": quality,
            "file": out.name,
        }
    finally:
        if own_tmp:
            shutil.rmtree(tmp, ignore_errors=True)
