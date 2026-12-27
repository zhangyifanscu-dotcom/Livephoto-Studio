#!/usr/bin/env python3
"""Generate the LivePhoto Studio ICO, 1024px PNG and optional macOS ICNS.

Design
------
A rounded-square tile carrying the LivePhoto Studio indigo -> violet -> pink
diagonal gradient, overlaid with white **concentric rings** (the "Live Photo"
ring motif) around a central play button (video -> live photo).

Every ICO size (16, 32, 48, 64, 128, 256) is drawn separately at 8x supersampling
and then downscaled with Lanczos, so the 16 px and 32 px entries stay crisp
instead of being blurry reductions of the 256 px artwork.  Small sizes use
bolder rings and skip the dotted detail.

Usage (from the project root)::

    .venv\\Scripts\\python.exe scripts\\generate_icon.py
    .venv\\Scripts\\python.exe scripts\\generate_icon.py --preview .scratch/icon-preview.png
    python scripts/generate_icon.py --png --icns
"""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = PROJECT_ROOT / "assets" / "app.ico"

ICON_SIZES: tuple[int, ...] = (16, 32, 48, 64, 128, 256)
SUPERSAMPLE = 8

# Brand gradient sampled from frontend/favicon.svg (#5b4be7 -> #835cff -> #e0589f)
GRADIENT_STOPS: tuple[tuple[float, tuple[int, int, int]], ...] = (
    (0.0, (91, 75, 231)),
    (0.55, (131, 92, 255)),
    (1.0, (224, 88, 159)),
)
PLAY_COLOR = (74, 59, 219, 255)  # deep indigo so the play mark pops on white
WHITE = (255, 255, 255)


def _lerp_color(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))  # type: ignore[return-value]


def gradient_color(t: float) -> tuple[int, int, int]:
    """Return the brand gradient colour at position ``t`` in ``[0, 1]``."""
    t = min(1.0, max(0.0, float(t)))
    for (t0, c0), (t1, c1) in zip(GRADIENT_STOPS, GRADIENT_STOPS[1:]):
        if t <= t1:
            local = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return _lerp_color(c0, c1, local)
    return GRADIENT_STOPS[-1][1]


def _gradient_tile(size: int) -> Image.Image:
    """Diagonal gradient rendered on a small grid and smoothly upscaled."""
    grid = 96
    image = Image.new("RGB", (grid, grid))
    pixels: list[tuple[int, int, int]] = []
    for y in range(grid):
        fy = y / (grid - 1)
        for x in range(grid):
            fx = x / (grid - 1)
            pixels.append(gradient_color(0.45 * fx + 0.55 * fy))
    image.putdata(pixels)
    return image.resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")


def _ring(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, width: float, rgba: tuple[int, int, int, int]) -> None:
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=rgba,
        width=max(1, int(round(width))),
    )


def _dotted_ring(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    dot_radius: float,
    count: int,
    rgba: tuple[int, int, int, int],
) -> None:
    """Draw a ring made of evenly spaced round dots (Live Photo style)."""
    for index in range(count):
        angle = -math.pi / 2 + index * (2 * math.pi / count)
        x = cx + math.cos(angle) * radius
        y = cy + math.sin(angle) * radius
        draw.ellipse([x - dot_radius, y - dot_radius, x + dot_radius, y + dot_radius], fill=rgba)


def render_icon(size: int, supersample: int = SUPERSAMPLE) -> Image.Image:
    """Render one square RGBA icon image at ``size`` x ``size`` pixels."""
    if size < 8:
        raise ValueError("icon size must be at least 8 pixels")
    canvas = size * supersample
    s = float(canvas)

    # -- rounded-square gradient tile -------------------------------------
    tile = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    margin = s * 0.03
    radius = s * 0.225
    mask = Image.new("L", (canvas, canvas), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [margin, margin, s - 1 - margin, s - 1 - margin],
        radius=radius,
        fill=255,
    )
    tile.paste(_gradient_tile(canvas), (0, 0), mask)

    # -- concentric rings + play mark -------------------------------------
    overlay = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    cx = cy = (s - 1) / 2.0

    if size <= 24:
        # Tiny sizes: one bold outer ring, a solid centre disc and no inner dots.
        _ring(draw, cx, cy, 0.330 * s, 0.105 * s, WHITE + (255,))
        disc_r = 0.150 * s
        draw.ellipse([cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r], fill=WHITE + (255,))
        play_scale = 0.115
    elif size <= 32:
        # Small sizes: bold outer ring + dotted middle ring + centre disc.
        _ring(draw, cx, cy, 0.335 * s, 0.080 * s, WHITE + (255,))
        _dotted_ring(draw, cx, cy, 0.210 * s, 0.036 * s, 8, WHITE + (245,))
        disc_r = 0.115 * s
        draw.ellipse([cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r], fill=WHITE + (255,))
        play_scale = 0.0  # no room for a crisp triangle at 32 px
    else:
        # Standard sizes: solid outer ring, dotted middle ring, centre disc + play.
        _ring(draw, cx, cy, 0.352 * s, 0.056 * s, WHITE + (255,))
        if size >= 128:
            _dotted_ring(draw, cx, cy, 0.236 * s, 0.031 * s, 12, WHITE + (245,))
        else:
            # Fewer, slightly larger dots keep 48 px and 64 px from looking noisy.
            _dotted_ring(draw, cx, cy, 0.232 * s, 0.036 * s, 8, WHITE + (245,))
        disc_r = 0.132 * s
        draw.ellipse([cx - disc_r, cy - disc_r, cx + disc_r, cy + disc_r], fill=WHITE + (255,))
        play_scale = 1.0

    if play_scale > 0.0:
        # Triangle centred on its visual centroid: video -> live photo.
        left = cx - 0.040 * s * play_scale
        right = cx + 0.058 * s * play_scale
        half = 0.056 * s * play_scale
        draw.polygon(
            [
                (left, cy - half),
                (left, cy + half),
                (right, cy),
            ],
            fill=PLAY_COLOR,
        )

    tile.alpha_composite(overlay)

    if supersample > 1:
        tile = tile.resize((size, size), Image.Resampling.LANCZOS)
    return tile


def build_icon(output: Path = DEFAULT_OUTPUT, preview: Path | None = None) -> Path:
    """Render all icon sizes and write a multi-resolution ``.ico`` file."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    images: dict[int, Image.Image] = {size: render_icon(size) for size in ICON_SIZES}
    largest = max(ICON_SIZES)
    # Pillow's ICO encoder writes PNG-compressed frames; supplying every size
    # explicitly keeps our hand-tuned small variants (see render_icon).
    images[largest].save(
        output,
        format="ICO",
        sizes=[(size, size) for size in sorted(ICON_SIZES)],
        append_images=[images[size] for size in sorted(ICON_SIZES) if size != largest],
        bitmap_format="png",
    )

    if preview is not None:
        write_preview(images, Path(preview))
    return output


def write_preview(images: dict[int, Image.Image], preview: Path) -> Path:
    """Write a contact sheet showing every size on light and dark backgrounds."""
    preview = Path(preview)
    preview.parent.mkdir(parents=True, exist_ok=True)
    sizes = sorted(images)
    pad = 18
    gap = 16
    light_bg = (246, 245, 255, 255)
    dark_bg = (24, 22, 44, 255)
    row_height = max(sizes) + pad * 2
    width = pad * 2 + sum(sizes) + gap * (len(sizes) - 1)
    sheet = Image.new("RGBA", (width, row_height * 2), light_bg)
    ImageDraw.Draw(sheet).rectangle([0, row_height, width, row_height * 2], fill=dark_bg)
    for row in range(2):
        x = pad
        base_y = row * row_height + pad
        for size in sizes:
            image = images[size]
            y = base_y + (max(sizes) - size) // 2
            sheet.alpha_composite(image, (x, y))
            x += size + gap
    sheet.save(preview, format="PNG")
    return preview


def build_icns(output: Path, master: Image.Image) -> None:
    """Write both standard and Retina representations using Apple's iconutil."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, suffix=".iconset") as tmp:
        for points in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                size = points * scale
                image = render_icon(size) if size <= 64 else master.resize((size, size), Image.Resampling.LANCZOS)
                image.save(Path(tmp) / f"icon_{points}x{points}{suffix}.png")
        subprocess.run(["iconutil", "-c", "icns", "-o", str(output), tmp], check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate LivePhoto Studio app icons.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output .ico path (default: assets/app.ico)")
    parser.add_argument("--png", type=Path, nargs="?", const=DEFAULT_OUTPUT.with_suffix(".png"),
                        help="1024px PNG path (defaults to the ICO's sibling)")
    parser.add_argument("--icns", type=Path, nargs="?", const=DEFAULT_OUTPUT.with_suffix(".icns"),
                        help="Also create assets/app.icns or the given path on macOS")
    parser.add_argument("--preview", type=Path, default=None, help="Optional contact-sheet PNG preview path")
    args = parser.parse_args(argv)

    output = build_icon(args.output, args.preview)
    print(f"[icon] wrote {output} ({output.stat().st_size} bytes, sizes: {', '.join(str(s) for s in ICON_SIZES)})")
    png = args.png or output.with_suffix(".png")
    png.parent.mkdir(parents=True, exist_ok=True)
    master = render_icon(1024, supersample=2)
    master.save(png, format="PNG")
    print(f"[icon] wrote {png}")
    if args.icns:
        if sys.platform == "darwin":
            build_icns(args.icns, master)
            print(f"[icon] wrote {args.icns}")
        else:
            print("[icon] skipping ICNS (requires macOS iconutil)")
    if args.preview:
        print(f"[icon] preview: {args.preview}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
