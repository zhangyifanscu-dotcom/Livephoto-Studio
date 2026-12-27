"""FFmpeg discovery, probing and small shared helpers.

The application deliberately works with only an ``ffmpeg`` binary.  If
``ffprobe`` happens to be installed next to it (or on PATH) we use it for
richer probing, otherwise all metadata is parsed from ``ffmpeg -i`` stderr.
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .runtime_paths import get_bundle_dir, is_frozen


class FFmpegError(RuntimeError):
    """Raised when FFmpeg is unavailable or a command fails."""


class ProbeError(FFmpegError):
    """Raised when a media file cannot be probed."""


def _subprocess_flags() -> dict[str, Any]:
    """Avoid flashing console windows on Windows."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


# The bundle folder holding bin/ffmpeg (bin/ffmpeg.exe on Windows).
BUNDLE_DIR = get_bundle_dir()


def _ffmpeg_exe_names() -> tuple[str, ...]:
    return ("ffmpeg.exe", "ffmpeg") if sys.platform == "win32" else ("ffmpeg",)


def bundled_ffmpeg_candidates() -> list[Path]:
    """Return candidate paths for the ffmpeg binary shipped inside the app.

    PyInstaller puts bundled files under ``sys._MEIPASS`` (``BUNDLE_DIR``) in
    both onedir and onefile builds; we also accept a ``bin/`` folder placed
    next to ``sys.executable`` for portable layouts.
    """
    names = _ffmpeg_exe_names()
    bundle_dir = get_bundle_dir() if is_frozen() else BUNDLE_DIR
    candidates = [bundle_dir / "bin" / name for name in names]
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir != bundle_dir:
            candidates.extend(exe_dir / "bin" / name for name in names)
    return candidates


def bundled_ffmpeg_path() -> Path | None:
    """Return the bundled ffmpeg binary when present, else ``None``."""
    for candidate in bundled_ffmpeg_candidates():
        if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
            return candidate
    return None


@functools.lru_cache(maxsize=1)
def resolve_ffmpeg() -> tuple[str, str]:
    """Return ``(ffmpeg_path, source)``.

    Preference order:
      1. The binary bundled with the app at ``BUNDLE_DIR/bin/ffmpeg[.exe]``
         (source ``"bundled"``).  This is always present in the frozen desktop
         build, so the installed app never depends on system FFmpeg.
      2. ``ffmpeg`` found on the system PATH (source ``"system"``).
      3. The binary bundled with ``imageio-ffmpeg`` (source ``"imageio-ffmpeg"``).
    """
    bundled = bundled_ffmpeg_path()
    if bundled is not None:
        return str(bundled), "bundled"

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg, "system"

    try:
        import imageio_ffmpeg

        imageio_exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on local install
        raise FFmpegError(
            "未找到 ffmpeg：应用内置 ffmpeg 缺失，系统 PATH 中没有 ffmpeg，"
            "且 imageio-ffmpeg 不可用。"
            "请运行 pip install -r requirements.txt 或安装系统版 ffmpeg。"
        ) from exc

    if imageio_exe and Path(imageio_exe).is_file():
        return imageio_exe, "imageio-ffmpeg"

    raise FFmpegError(
        "未找到可用的 ffmpeg 可执行文件，请安装 ffmpeg 或重新安装 imageio-ffmpeg。"
    )


def get_ffmpeg_path() -> str:
    return resolve_ffmpeg()[0]


def find_ffprobe(ffmpeg_path: str | None = None) -> str | None:
    """Return an ffprobe path if one is available, else ``None``.

    ``ffprobe`` is strictly optional: frozen builds ship only ``ffmpeg`` and
    fall back to parsing ``ffmpeg -i`` output.  When frozen we therefore skip
    the system PATH (which could be a mismatched FFmpeg build) and only accept
    an ``ffprobe`` placed next to the ffmpeg binary actually in use.
    """
    if not is_frozen():
        on_path = shutil.which("ffprobe")
        if on_path:
            return on_path

    if ffmpeg_path:
        exe_name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
        sibling = Path(ffmpeg_path).with_name(exe_name)
        if sibling.is_file():
            return str(sibling)
    return None


@functools.lru_cache(maxsize=1)
def get_ffmpeg_version() -> str:
    """Return the FFmpeg version string (best effort)."""
    ffmpeg = get_ffmpeg_path()
    try:
        proc = subprocess.run(
            [ffmpeg, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **_subprocess_flags(),
        )
    except Exception:
        return ""
    first_line = (proc.stdout or proc.stderr or "").splitlines()[0:1]
    if not first_line:
        return ""
    match = re.search(r"ffmpeg version\s+(\S+)", first_line[0])
    return match.group(1) if match else first_line[0].strip()


def get_ffmpeg_info() -> dict[str, Any]:
    path, source = resolve_ffmpeg()
    return {
        "path": path,
        "source": source,
        "version": get_ffmpeg_version(),
        "ffprobe_available": find_ffprobe(path) is not None,
    }


def run_ffmpeg(args: list[str], *, timeout: float = 300.0) -> subprocess.CompletedProcess[str]:
    """Run ffmpeg quietly and raise :class:`FFmpegError` on failure."""
    ffmpeg = get_ffmpeg_path()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *args]
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_subprocess_flags(),
        )
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"ffmpeg 处理超时（>{int(timeout)} 秒）") from exc
    except OSError as exc:
        raise FFmpegError(f"无法启动 ffmpeg：{exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        if len(detail) > 600:
            detail = detail[-600:]
        raise FFmpegError(f"ffmpeg 执行失败：{detail or '未知错误'}")
    return proc


def _parse_fraction(value: Any) -> float:
    try:
        text = str(value or "").strip()
        if not text or text in {"0/0", "N/A"}:
            return 0.0
        if "/" in text:
            numerator, denominator = text.split("/", 1)
            den = float(denominator)
            if den == 0:
                return 0.0
            return float(numerator) / den
        return float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _normalise_rotation(rotation: float) -> int:
    value = int(round(float(rotation or 0))) % 360
    # Normalise to 0..359 and snap to the usual right-angle values.
    for candidate in (0, 90, 180, 270):
        if abs(value - candidate) <= 1:
            return candidate
    return value


def _probe_with_ffprobe(ffprobe: str, video_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        **_subprocess_flags(),
    )
    if proc.returncode != 0:
        raise ProbeError((proc.stderr or "").strip() or "ffprobe 解析失败")

    import json

    payload = json.loads(proc.stdout or "{}")
    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}

    video_stream = None
    for stream in streams:
        if stream.get("codec_type") != "video":
            continue
        if (stream.get("disposition") or {}).get("attached_pic"):
            continue
        video_stream = stream
        break
    if video_stream is None:
        raise ProbeError("文件中没有可用的视频画面")

    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise ProbeError("无法识别视频分辨率")

    duration = _parse_fraction(fmt.get("duration"))
    if duration <= 0:
        duration = _parse_fraction(video_stream.get("duration"))
    if duration <= 0:
        raise ProbeError("无法识别视频时长")

    fps = _parse_fraction(video_stream.get("avg_frame_rate"))
    if fps <= 0:
        fps = _parse_fraction(video_stream.get("r_frame_rate"))

    rotation = 0
    for side_data in video_stream.get("side_data_list") or []:
        if "rotation" in side_data:
            rotation = _normalise_rotation(side_data.get("rotation") or 0)
            break
    if rotation == 0:
        tags = video_stream.get("tags") or {}
        rotation = _normalise_rotation(tags.get("rotate") or 0)

    display_width, display_height = width, height
    if rotation in (90, 270):
        display_width, display_height = height, width

    return {
        "duration": round(float(duration), 3),
        "width": display_width,
        "height": display_height,
        "coded_width": width,
        "coded_height": height,
        "fps": round(float(fps), 3),
        "has_audio": audio_stream is not None,
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_stream.get("codec_name") if audio_stream else None,
        "rotation": rotation,
        "size": video_path.stat().st_size,
        "probe_method": "ffprobe",
    }


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_STREAM_RE = re.compile(r"Stream #\d+:\d+.*?:\s*(Video|Audio):\s*(.*)$")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps\b")
_TBR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*tbr\b")
_DIMENSIONS_RE = re.compile(r"(?<![\w])(\d{2,5})x(\d{2,5})(?![\w])")
_ROTATION_SIDE_DATA_RE = re.compile(r"rotation of\s+(-?\d+(?:\.\d+)?)\s+degrees")
_ROTATION_TAG_RE = re.compile(r"^\s*rotate\s*:\s*(-?\d+(?:\.\d+)?)\s*$", re.MULTILINE)


def _probe_with_ffmpeg(video_path: Path) -> dict[str, Any]:
    """Parse ``ffmpeg -i`` stderr.  This is the no-ffprobe fallback path."""
    ffmpeg = get_ffmpeg_path()
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-i", str(video_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        **_subprocess_flags(),
    )
    stderr = proc.stderr or ""
    if not stderr.strip():
        raise ProbeError("ffmpeg 没有返回任何媒体信息")
    lowered = stderr.lower()
    if "no such file or directory" in lowered:
        raise ProbeError("视频文件不存在")
    if "invalid data found" in lowered or "moov atom not found" in lowered:
        raise ProbeError("文件不是有效的视频，或文件已损坏")

    duration = 0.0
    match = _DURATION_RE.search(stderr)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise ProbeError("无法识别视频时长")

    width = height = 0
    fps = 0.0
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio = False
    found_video = False

    for line in stderr.splitlines():
        stream_match = _STREAM_RE.search(line)
        if not stream_match:
            continue
        kind, body = stream_match.group(1), stream_match.group(2)
        if kind == "Audio":
            has_audio = True
            if audio_codec is None:
                audio_codec = body.split()[0].rstrip(",") if body.split() else None
            continue

        # Skip embedded cover art so music-like inputs cannot win over video.
        if "(attached pic)" in line or not found_video:
            if "(attached pic)" in line:
                continue
            found_video = True
            dims_match = _DIMENSIONS_RE.search(body)
            if dims_match:
                width, height = int(dims_match.group(1)), int(dims_match.group(2))
            fps_match = _FPS_RE.search(body)
            if fps_match and float(fps_match.group(1)) > 0:
                fps = float(fps_match.group(1))
            else:
                tbr_match = _TBR_RE.search(body)
                if tbr_match:
                    fps = float(tbr_match.group(1))
            if video_codec is None:
                video_codec = body.split()[0].rstrip(",") if body.split() else None

    if not found_video or width <= 0 or height <= 0:
        raise ProbeError("文件中没有可用的视频画面")

    rotation = 0.0
    rot_side = _ROTATION_SIDE_DATA_RE.search(stderr)
    if rot_side:
        rotation = float(rot_side.group(1))
    else:
        rot_tag = _ROTATION_TAG_RE.search(stderr)
        if rot_tag:
            rotation = float(rot_tag.group(1))
    rotation_int = _normalise_rotation(rotation)

    display_width, display_height = width, height
    if rotation_int in (90, 270):
        display_width, display_height = height, width

    return {
        "duration": round(duration, 3),
        "width": display_width,
        "height": display_height,
        "coded_width": width,
        "coded_height": height,
        "fps": round(fps, 3),
        "has_audio": has_audio,
        "video_codec": video_codec,
        "audio_codec": audio_codec,
        "rotation": rotation_int,
        "size": video_path.stat().st_size,
        "probe_method": "ffmpeg",
    }


def probe_video(video_path: str | os.PathLike[str]) -> dict[str, Any]:
    """Probe a video and return display-oriented metadata.

    Uses ffprobe when installed.  If ffprobe is missing (or fails for any
    reason), falls back to parsing ``ffmpeg -i`` stderr.  ``width`` and
    ``height`` are the displayed dimensions after applying rotation metadata.
    """
    path = Path(video_path)
    if not path.is_file():
        raise ProbeError("视频文件不存在")

    ffmpeg = get_ffmpeg_path()
    ffprobe = find_ffprobe(ffmpeg)
    if ffprobe:
        try:
            return _probe_with_ffprobe(ffprobe, path)
        except Exception:
            # Corrupt/unusual files may confuse ffprobe; let the ffmpeg stderr
            # parser produce the user-facing error message.
            pass
    return _probe_with_ffmpeg(path)


def make_video_filter(width: int, height: int, aspect_ratio: str) -> str:
    """Share the exact scale and crop coordinates between stills and movies."""
    if aspect_ratio == "original":
        return f"scale={width}:{height}:flags=lanczos,setsar=1"
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=increase:"
        f"flags=lanczos,crop={width}:{height},setsar=1"
    )


def extract_frame(
    video_path: str | os.PathLike[str],
    timestamp: float,
    output_path: str | os.PathLike[str],
    *,
    fallback_timestamp: float | None = 0.0,
    video_filter: str | None = None,
    timeout: float = 120.0,
) -> Path:
    """Extract one JPEG frame at ``timestamp`` (seconds, absolute)."""
    out = Path(output_path)
    try:
        ts = max(0.0, float(timestamp))
    except (TypeError, ValueError):
        ts = 0.0

    attempts = [ts]
    if fallback_timestamp is not None:
        fb = max(0.0, float(fallback_timestamp))
        if abs(fb - ts) > 0.001:
            attempts.append(fb)

    last_error: Exception | None = None
    for attempt in attempts:
        try:
            if out.exists():
                out.unlink()
            run_ffmpeg(
                [
                    "-y",
                    "-ss",
                    f"{attempt:.3f}",
                    "-i",
                    str(video_path),
                    "-map",
                    "0:v:0",
                    *(["-vf", video_filter] if video_filter else []),
                    "-frames:v",
                    "1",
                    "-an",
                    "-sn",
                    "-q:v",
                    "2",
                    str(out),
                ],
                timeout=timeout,
            )
            if out.is_file() and out.stat().st_size > 0:
                return out
            last_error = FFmpegError("ffmpeg 未输出封面帧")
        except FFmpegError as exc:
            last_error = exc

    if isinstance(last_error, FFmpegError):
        raise last_error
    raise FFmpegError("无法提取视频帧")
