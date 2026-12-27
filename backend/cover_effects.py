"""Pillow cover pipeline shared by desktop previews and both export formats."""

from __future__ import annotations

import io
import sys
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps, UnidentifiedImageError

from .ffmpeg_utils import extract_frame, make_video_filter

COVER_FILTERS = {
    "none": "原图", "vivid": "鲜明通透", "fuji": "富士 NC",
    "kodak": "柯达金 200", "mono": "银盐黑白", "warm": "日落暖阳",
}
COVER_FRAMES = {
    "none": "无相框", "polaroid": "拍立得", "film": "35mm 胶片", "minimal": "极简画廊",
}


def validate_cover(cover_filter: str, cover_frame: str) -> None:
    if cover_filter not in COVER_FILTERS:
        raise ValueError(f"不支持的封面滤镜：{cover_filter}")
    if cover_frame not in COVER_FRAMES:
        raise ValueError(f"不支持的相框：{cover_frame}")


def _load_rgb_image(source: str | Path | io.BytesIO) -> Image.Image:
    """Open an image, honour EXIF orientation and flatten alpha onto white."""
    with Image.open(source) as opened:
        opened.load()
        transposed = ImageOps.exif_transpose(opened)
        if transposed.mode == "P" and "transparency" in transposed.info:
            transposed = transposed.convert("RGBA")
        if transposed.mode in ("RGBA", "LA"):
            rgba = transposed.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            return canvas
        if transposed.mode != "RGB":
            return transposed.convert("RGB")
        return transposed.copy()


# Saturation, then per-channel shadow and highlight endpoints.
_TONES = {
    "vivid": (1.30, (-12, -12, -12), (272, 272, 272)),
    "fuji": (0.84, (9, 17, 23), (243, 255, 248)),
    "kodak": (1.15, (17, 8, 2), (268, 253, 224)),
    "warm": (1.05, (24, 5, 8), (282, 241, 209)),
}


def ffmpeg_video_filter_for_cover_filter(cover_filter: str) -> str | None:
    """Use the same saturation and RGB endpoints as the Pillow presets."""
    validate_cover(cover_filter, "none")
    if cover_filter == "none":
        return None
    if cover_filter == "mono":
        return "hue=s=0,eq=contrast=1.18"
    saturation, shadows, highlights = _TONES[cover_filter]
    # Pillow Color blends each channel with the image's BT.601 luminance.
    mix = ":".join(
        f"{row}{col}={(1 - saturation) * weight + (saturation if row == col else 0):.6f}"
        for row in "rgb" for col, weight in zip("rgb", (0.299, 0.587, 0.114))
    )
    levels = ":".join(f"{c}={lo}+val*{hi-lo}/255"
                      for c, lo, hi in zip("rgb", shadows, highlights))
    return f"format=rgb24,colorchannelmixer={mix},lutrgb={levels},format=yuv420p"


def _filter(image: Image.Image, name: str) -> Image.Image:
    if name == "none":
        return image
    if name == "mono":
        gray = ImageOps.grayscale(image)
        return ImageEnhance.Contrast(gray).enhance(1.18).convert("RGB")
    saturation, shadows, highlights = _TONES[name]
    lut = [round(lo + (hi - lo) * i / 255)
           for lo, hi in zip(shadows, highlights) for i in range(256)]
    return ImageEnhance.Color(image).enhance(saturation).point(lut)


def _caption(draw: ImageDraw.ImageDraw, text: str, width: int, top: int,
             bottom: int, color: str, size: int) -> None:
    text = " ".join(text.split())[:80]
    if not text or bottom - top < 6:
        return
    faces = ("msyh.ttc", "simhei.ttf", "NotoSansCJK-Regular.ttc", "arial.ttf")
    if sys.platform == "darwin":
        faces = ("/System/Library/Fonts/PingFang.ttc", "STHeiti Medium.ttc", *faces)
    for face in faces:
        try:
            font = ImageFont.truetype(face, size)
            break
        except OSError:
            continue
    else:
        try:
            font = ImageFont.load_default(size=size)
        except (OSError, ImportError):
            font = ImageFont.load_default_imagefont()
            # Pillow’s last-resort bitmap font only accepts Latin-1.
            text = text.encode("latin-1", "replace").decode("latin-1")

    # Keep the actual ink (including CJK ascenders) centred inside the mat.
    label = text
    while label:
        left, upper, right, lower = draw.textbbox((0, 0), label, font=font)
        if right - left <= width * 0.78:
            x = (width - left - right) // 2
            y = (top + bottom - upper - lower) // 2
            draw.text((x, y), label, font=font, fill=color)
            return
        text = text[:-1]
        label = text + "..." if text else ""


def compute_frame_layout(inner_w: int, inner_h: int, cover_frame: str) -> tuple[int, int, int, int, int, int]:
    """Return canvas size, window origin and window size on the YUV 4:2:0 grid."""
    validate_cover("none", cover_frame)
    w, h = max(2, inner_w // 2 * 2), max(2, inner_h // 2 * 2)
    if cover_frame == "none":
        return w, h, 0, 0, w, h
    short = min(w, h)
    polaroid = cover_frame == "polaroid"
    margin = max(4, 2 * round(short * (0.047 if polaroid else 0.078) / 2))
    bottom = max(8, 2 * round(short * 0.19 / 2)) if polaroid else margin
    return w + 2 * margin, h + margin + bottom, margin, margin, w, h


def frame_label(frame: str, caption: str, capture_date: date | None = None) -> str:
    if frame == "polaroid" and not caption.strip():
        return (capture_date or date.today()).isoformat()
    return caption


def _frame_overlay(inner_w: int, inner_h: int, frame: str, caption: str) -> Image.Image:
    w, h, left, margin, inner_w, inner_h = compute_frame_layout(inner_w, inner_h, frame)
    if frame == "none":
        return Image.new("RGBA", (w, h))
    short = min(inner_w, inner_h)
    film = frame == "film"
    polaroid = frame == "polaroid"
    canvas = Image.new("RGBA", (w, h), "#191817" if film else "white")
    draw = ImageDraw.Draw(canvas)
    if film:
        holes = max(4, round(w / (margin * 1.23)))
        rx, ry = max(1, round(margin * 0.28)), max(1, round(margin * 0.19))
        for i in range(holes):
            x = round((i + 0.5) * w / holes)
            for y in (margin // 2, h - 1 - margin // 2):
                draw.rounded_rectangle((x - rx, y - ry, x + rx, y + ry),
                                       radius=ry // 3, fill="#FAF9F6")
        amber = "#ECA450"
        draw.polygon([(margin // 4, margin), (3 * margin // 4, margin),
                      (margin // 2, margin + rx)], fill=amber)
        # Put the exposure tag in the side rail, clear of the perforations.
        rail = Image.new("RGB", (inner_h, margin), "#191817")
        _caption(ImageDraw.Draw(rail), caption or "35 MM", inner_h, 0, margin,
                 amber, max(1, round(margin * 0.44)))
        canvas.paste(rail.transpose(Image.Transpose.ROTATE_270), (w - margin, margin))
    else:
        label = frame_label(frame, caption) if polaroid else (caption.strip() or "LIVE PHOTO")
        _caption(draw, label, w, margin + inner_h, h, "#39363F" if polaroid else "#726D79",
                 max(1, round(short * (0.055 if polaroid else 0.032))))
    canvas.paste((0, 0, 0, 0), (left, margin, left + inner_w, margin + inner_h))
    return canvas


def render_frame_overlay_png(inner_w: int, inner_h: int, cover_frame: str, frame_caption: str,
                             duration_s: float, output_path: str | Path) -> None:
    """Write one static mat. FFmpeg repeats it for the entire clip duration."""
    _frame_overlay(inner_w, inner_h, cover_frame, frame_caption).save(output_path, "PNG")


def encode_cover(image: Image.Image, width: int, height: int, *, cover_filter: str = "none",
                 cover_frame: str = "none", frame_caption: str = "") -> bytes:
    """Fit the photo once, preserving its full crop inside the shared mat."""
    validate_cover(cover_filter, cover_frame)
    _, _, x, y, w, h = compute_frame_layout(width, height, cover_frame)
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    fitted = rgb if rgb.size == (w, h) else ImageOps.fit(rgb, (w, h), method=Image.Resampling.LANCZOS)
    rendered = _filter(fitted, cover_filter)
    if cover_frame != "none":
        canvas = _frame_overlay(w, h, cover_frame, frame_caption).convert("RGB")
        canvas.paste(rendered, (x, y))
        rendered = canvas
    buffer = io.BytesIO()
    rendered.save(buffer, "JPEG", quality=92, subsampling=0, optimize=True, progressive=False)
    return buffer.getvalue()


def render_cover_jpeg(
    video_path: str | Path, cover_time: float, width: int, height: int, *,
    raw_frame_path: str | Path, fallback_time: float = 0.0, source_duration: float | None = None,
    custom_cover_path: str | Path | None = None, cover_filter: str = "none",
    cover_frame: str = "none", frame_caption: str = "", aspect_ratio: str = "original",
) -> bytes:
    validate_cover(cover_filter, cover_frame)
    if custom_cover_path is not None:
        try:
            img = _load_rgb_image(custom_cover_path)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ValueError("自定义封面不是有效的图片文件（支持 JPG / PNG / WebP / BMP / GIF）") from exc
    else:
        if source_duration is not None:
            cover_time = min(cover_time, max(0.0, source_duration - 0.05))
        extract_frame(video_path, cover_time, raw_frame_path, fallback_timestamp=fallback_time,
                      video_filter=make_video_filter(width, height, aspect_ratio))
        img = _load_rgb_image(raw_frame_path)
    return encode_cover(img, width, height, cover_filter=cover_filter,
                        cover_frame=cover_frame, frame_caption=frame_caption)
