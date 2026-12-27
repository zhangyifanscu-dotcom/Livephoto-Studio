"""End-to-end and unit tests for LivePhoto Studio.

Run from the project root with:
    .venv\\Scripts\\python.exe -m pytest -q
"""

from __future__ import annotations

import io
from array import array
import json
import os
import py_compile
import re
import socket
import struct
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import piexif
import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image, ImageChops, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import __version__  # noqa: E402
from backend.app import create_app  # noqa: E402
from backend.cover_effects import (  # noqa: E402
    COVER_FILTERS, COVER_FRAMES, compute_frame_layout, encode_cover,
    ffmpeg_video_filter_for_cover_filter, render_frame_overlay_png,
)
from backend.ffmpeg_utils import (  # noqa: E402
    find_ffprobe,
    get_ffmpeg_path,
    probe_video,
    resolve_ffmpeg,
)
from backend.ios_livephoto import (  # noqa: E402
    build_apple_makernote,
    extract_content_identifier,
    extract_content_identifier_from_mov,
)
from backend.motion_photo import (  # noqa: E402
    MOTION_EFFECTS,
    build_motion_photo_xmp,
    extract_xmp_from_jpeg,
    inject_xmp_into_jpeg,
    normalize_clip_times,
    parse_huawei_trailer,
    render_cover_jpeg,
    target_dimensions,
)
from backend.storage import sanitize_filename  # noqa: E402
from backend.updater import REPO_URL, check_github_update, parse_version  # noqa: E402

UUID_RE = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def run_command(args: list[str], timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def make_sample_video(path: Path) -> Path:
    """Create a 5-second 1280x720 H.264 + AAC test clip with ffmpeg lavfi."""
    ffmpeg = get_ffmpeg_path()
    proc = run_command(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=30:duration=5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=5",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(path),
        ]
    )
    assert proc.returncode == 0, f"failed to generate sample video: {proc.stderr}"
    assert path.is_file() and path.stat().st_size > 10_000
    return path


def upload_sample(client: TestClient, sample_video: Path, filename: str = "../../测试 视频.MP4") -> dict:
    with sample_video.open("rb") as fh:
        response = client.post("/api/upload", files={"file": (filename, fh, "video/mp4")})
    assert response.status_code == 200, response.text
    return response.json()


def base_convert_data(video_id: str, **overrides: str) -> dict[str, str]:
    data = {
        "video_id": video_id,
        "start_time": "1.0",
        "end_time": "4.0",
        "cover_time": "2.0",
        "aspect_ratio": "3:4",
        "quality": "balanced",
        "mute": "false",
        "output_format": "android_jpg",
    }
    data.update({key: str(value) for key, value in overrides.items()})
    return data


def convert(client: TestClient, video_id: str, expected_status: int = 200, **overrides):
    response = client.post("/api/convert", data=base_convert_data(video_id, **overrides))
    if expected_status is not None:
        assert response.status_code == expected_status, response.text
    return response


def download(client: TestClient, item_id: str, kind: str | None = None) -> bytes:
    params = {"kind": kind} if kind else None
    response = client.get(f"/api/download/{item_id}", params=params)
    assert response.status_code == 200, response.text
    return response.content


def ffmpeg_probe_stderr(path: Path) -> str:
    proc = run_command([get_ffmpeg_path(), "-hide_banner", "-i", str(path)])
    # `ffmpeg -i` intentionally exits non-zero when no output is given.
    assert proc.stderr.strip()
    return proc.stderr


def ffmpeg_decode_ok(path: Path) -> subprocess.CompletedProcess[str]:
    return run_command(
        [get_ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "null", "-"]
    )


def top_level_atoms(mp4_bytes: bytes) -> list[str]:
    """Return the sequence of top-level ISO-BMFF atom types."""
    atoms: list[str] = []
    offset = 0
    total = len(mp4_bytes)
    while offset + 8 <= total:
        size = int.from_bytes(mp4_bytes[offset : offset + 4], "big")
        atom_type = mp4_bytes[offset + 4 : offset + 8].decode("latin1")
        header = 8
        if size == 1:
            size = int.from_bytes(mp4_bytes[offset + 8 : offset + 16], "big")
            header = 16
        elif size == 0:
            size = total - offset
        if size < header:
            break
        atoms.append(atom_type)
        offset += size
    return atoms


def assert_camera_exif(jpeg: bytes, filename: str, prefix: str) -> None:
    match = re.fullmatch(rf"{prefix}_(\d{{8}}_\d{{6}})_[0-9a-f]{{4}}\.jpg", filename)
    assert match, filename
    capture = datetime.strptime(match[1], "%Y%m%d_%H%M%S")
    stamp = capture.strftime("%Y:%m:%d %H:%M:%S").encode("ascii")
    exif = piexif.load(jpeg)
    assert exif["0th"][piexif.ImageIFD.Orientation] == 1
    assert exif["0th"][piexif.ImageIFD.DateTime] == stamp
    assert exif["Exif"][piexif.ExifIFD.DateTimeOriginal] == stamp
    assert exif["Exif"][piexif.ExifIFD.DateTimeDigitized] == stamp
    assert jpeg.index(b"Exif\x00\x00") < jpeg.index(b"http://ns.adobe.com/xap/1.0/")


def assert_xmp_directory(xmp: str, offset: int) -> None:
    ns = {
        "Container": "http://ns.google.com/photos/1.0/container/",
        "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    }
    item = "{http://ns.google.com/photos/1.0/container/item/}"
    primary, motion = ET.fromstring(xmp).findall(
        ".//Container:Directory/rdf:Seq/rdf:li/Container:Item", ns
    )
    assert primary.attrib == {
        item + "Mime": "image/jpeg", item + "Semantic": "Primary", item + "Padding": "0",
    }
    assert motion.attrib == {
        item + "Mime": "video/mp4", item + "Semantic": "MotionPhoto",
        item + "Length": str(offset), item + "Padding": "0",
    }


def parse_motion_photo(data: bytes) -> dict:
    """Split a Motion Photo into JPEG + MP4 and check the XMP offsets."""
    xmp = extract_xmp_from_jpeg(data)
    assert xmp, "XMP packet missing from JPEG header"
    micro_match = re.search(r'GCamera:MicroVideoOffset="(\d+)"', xmp)
    motion_match = re.search(r'GCamera:MotionPhotoVersion="1"', xmp)
    assert micro_match and motion_match
    offset = int(micro_match.group(1))
    assert offset > 0 and offset < len(data)
    jpeg_part = data[:-offset]
    mp4_part = data[-offset:]
    assert jpeg_part.endswith(b"\xff\xd9"), "JPEG must end with EOI right before the MP4"
    assert mp4_part[4:8] == b"ftyp", "appended payload must be an MP4 (ftyp box first)"
    return {"xmp": xmp, "offset": offset, "jpeg": jpeg_part, "mp4": mp4_part}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("sample")
    return make_sample_video(directory / "synthetic_5s.mp4")


@pytest.fixture(scope="session")
def client(tmp_path_factory: pytest.TempPathFactory, sample_video: Path):
    data_dir = tmp_path_factory.mktemp("livephoto-data")
    app = create_app(data_dir=data_dir, port=8765)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def uploaded_video(client: TestClient, sample_video: Path) -> dict:
    return upload_sample(client, sample_video)


# ---------------------------------------------------------------------------
# Pure Python units
# ---------------------------------------------------------------------------


def test_target_dimensions_are_even_and_exact_ratio():
    assert target_dimensions(1280, 720, "original") == (1280, 720)
    assert target_dimensions(1281, 721, "original") == (1280, 720)
    assert target_dimensions(1280, 720, "3:4") == (540, 720)
    assert target_dimensions(1280, 720, "1:1") == (720, 720)
    assert target_dimensions(1280, 720, "4:5") == (576, 720)
    assert target_dimensions(1280, 720, "9:16") == (396, 704)
    assert target_dimensions(1080, 1920, "9:16") == (1080, 1920)
    # Compatibility mode caps the longest edge at 1920 while keeping the ratio.
    assert target_dimensions(3840, 2160, "original", "compat") == (1920, 1080)
    assert target_dimensions(3840, 2160, "9:16", "compat") == (1080, 1920)

    for ratio, expected_ratio in (("3:4", 3 / 4), ("1:1", 1.0), ("4:5", 4 / 5), ("9:16", 9 / 16)):
        width, height = target_dimensions(1280, 720, ratio)
        assert width % 2 == 0 and height % 2 == 0
        assert abs(width / height - expected_ratio) < 1e-9


@pytest.mark.parametrize("frame", ["polaroid", "film", "minimal"])
def test_compat_limit_includes_frame(frame: str):
    for ratio in ("original", "9:16", "1:1"):
        w, h = target_dimensions(2160, 3840, ratio, "compat", frame)
        ow, oh = compute_frame_layout(w, h, frame)[:2]
        assert max(ow, oh) <= 1920
        assert ((ow + 15) // 16) * ((oh + 15) // 16) <= 8704
        if ratio == "9:16":
            assert w * 16 == h * 9
        elif ratio == "1:1":
            assert w == h
        else:
            assert abs(w - h * 9 / 16) <= 1


def test_normalize_clip_times_validation():
    start, end, cover, duration = normalize_clip_times(1.0, 4.0, 5.0, 2.0)
    assert (start, end, cover, duration) == (1.0, 4.0, 2.0, 3.0)

    with pytest.raises(ValueError):
        normalize_clip_times(0.0, 0.3, 5.0)  # too short
    with pytest.raises(ValueError):
        normalize_clip_times(0.0, 7.0, 10.0)  # longer than 6s
    with pytest.raises(ValueError):
        normalize_clip_times(-1.0, 3.0, 5.0)
    with pytest.raises(ValueError):
        normalize_clip_times(0.0, 6.0, 5.0)  # past the end of the source
    with pytest.raises(ValueError):
        normalize_clip_times(1.0, 4.0, 5.0, 4.5)  # cover outside clip


def test_sanitize_filename_blocks_path_traversal():
    assert sanitize_filename("../../etc/passwd.mp4") == "passwd.mp4"
    assert sanitize_filename("..\\..\\evil.MOV") == "evil.mov"
    cleaned = sanitize_filename('C:\\dir\\bad<>:"|?*name.MP4')
    assert "/" not in cleaned and "\\" not in cleaned and ".." not in cleaned
    assert cleaned.endswith(".mp4")
    assert sanitize_filename("") == "video.mp4"


def test_xmp_builder_contains_v1_and_v2_fields():
    xmp = build_motion_photo_xmp(123456, 500000)
    assert_xmp_directory(xmp, 123456)
    for fragment in (
        'GCamera:MotionPhoto="1"',
        'GCamera:MotionPhotoVersion="1"',
        'GCamera:MotionPhotoPresentationTimestampUs="500000"',
        'GCamera:MicroVideo="1"',
        'GCamera:MicroVideoVersion="1"',
        'GCamera:MicroVideoOffset="123456"',
        'GCamera:MicroVideoPresentationTimestampUs="500000"',
        "<Container:Directory>",
        'Item:Mime="image/jpeg"',
        'Item:Semantic="Primary"',
        'Item:Mime="video/mp4"',
        'Item:Semantic="MotionPhoto"',
        'Item:Length="123456"',
    ):
        assert fragment in xmp

    # Injecting twice replaces the previous XMP rather than duplicating it.
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 60, 200)).save(buffer, format="JPEG")
    first = inject_xmp_into_jpeg(buffer.getvalue(), xmp)
    second = inject_xmp_into_jpeg(first, build_motion_photo_xmp(999, 10))
    assert second.count(b"http://ns.adobe.com/xap/1.0/\x00") == 1
    assert 'GCamera:MicroVideoOffset="999"' in (extract_xmp_from_jpeg(second) or "")


def test_apple_makernote_is_standalone_tag_17():
    content_id = "12345678-ABCD-4EF0-8123-456789ABCDEF"
    note = build_apple_makernote(content_id)
    assert note[:10] == b"Apple iOS\x00"
    assert note[10:14] == b"\x00\x01MM"
    entry_count = struct.unpack_from(">H", note, 14)[0]
    assert entry_count == 1
    tag, type_id, count, value_offset = struct.unpack_from(">HHII", note, 16)
    assert tag == 0x0011  # tag 17: ContentIdentifier
    assert type_id == 2  # ASCII
    assert count == len(content_id) + 1
    assert note[value_offset : value_offset + count].rstrip(b"\x00").decode("ascii") == content_id


def test_custom_cover_exif_orientation_and_center_crop(tmp_path: Path):
    """Stored 400x200 with EXIF orientation 6 (rotate 90° CW) -> display 200x400."""
    stored = Image.new("RGB", (400, 200), (220, 30, 30))
    draw = ImageDraw.Draw(stored)
    draw.rectangle([200, 0, 399, 199], fill=(30, 50, 220))  # right half blue
    exif = Image.Exif()
    exif[0x0112] = 6
    cover_path = tmp_path / "oriented_cover.jpg"
    stored.save(cover_path, format="JPEG", quality=96, exif=exif)

    jpeg_bytes = render_cover_jpeg(
        tmp_path / "unused.mp4",
        0.0,
        100,
        200,
        raw_frame_path=tmp_path / "unused_frame.jpg",
        custom_cover_path=cover_path,
    )
    result = Image.open(io.BytesIO(jpeg_bytes))
    assert result.format == "JPEG"
    assert result.mode == "RGB"
    assert result.size == (100, 200)
    top = result.getpixel((50, 35))
    bottom = result.getpixel((50, 165))
    assert top[0] > 150 and top[2] < 110, f"top should be red after EXIF rotation, got {top}"
    assert bottom[2] > 150 and bottom[0] < 110, f"bottom should be blue after EXIF rotation, got {bottom}"


def test_probe_video_works_without_ffprobe(monkeypatch: pytest.MonkeyPatch, sample_video: Path):
    monkeypatch.setattr("backend.ffmpeg_utils.find_ffprobe", lambda *args, **kwargs: None)
    info = probe_video(sample_video)
    assert info["probe_method"] == "ffmpeg"
    assert info["width"] == 1280 and info["height"] == 720
    assert abs(info["duration"] - 5.0) < 0.1
    assert abs(info["fps"] - 30.0) < 0.5
    assert info["has_audio"] is True
    assert info["video_codec"] == "h264"
    assert info["audio_codec"] == "aac"


def test_ffmpeg_resolution_prefers_path_or_imageio():
    path, source = resolve_ffmpeg()
    assert source in {"system", "imageio-ffmpeg"}
    assert Path(path).is_file()
    ffprobe = find_ffprobe(path)
    assert ffprobe is None or Path(ffprobe).is_file()


# ---------------------------------------------------------------------------
# API: info, upload, streaming, frame
# ---------------------------------------------------------------------------


def test_semantic_versions():
    assert parse_version("v2.2.1") > parse_version("2.2.0")
    assert parse_version("2.2.0") == parse_version("v2.2.0")
    assert parse_version("2.10.0") > parse_version("2.2.0")
    assert parse_version("2.2.0-rc.2") < parse_version("2.2.0-rc.10") < parse_version("2.2.0")
    assert parse_version("2.2.0+build.42") == parse_version("2.2.0")
    with pytest.raises(ValueError):
        parse_version("release")


def mock_release(monkeypatch, **release):
    opener = Mock(return_value=io.BytesIO(json.dumps(release).encode()))
    monkeypatch.setattr(urllib.request, "urlopen", opener)
    return opener


def test_update_prefers_windows_setup(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    url = REPO_URL + "/releases/download/v2.2.1/LivePhotoStudio-Setup.exe"
    page = REPO_URL + "/releases/tag/v2.2.1"
    opener = mock_release(
        monkeypatch, tag_name="v2.2.1", name="Windows 2.2.1", body="\n  更新说明\n第二行  ",
        html_url=page, published_at="2026-12-28T12:00:00Z",
        assets=[
            {"name": "macos-arm64.dmg", "browser_download_url": url + ".dmg"},
            {"name": "LivePhotoStudio.exe", "browser_download_url": url.replace("-Setup", "")},
            {"name": "Setup.apk", "browser_download_url": url + ".apk"},
            {"name": "LivePhotoStudio-Setup.exe", "size": 4321, "browser_download_url": url},
        ],
    )
    result = check_github_update("2.2.0")
    request, = opener.call_args.args
    assert request.full_url == "https://api.github.com/repos/zhangyifanscu-dotcom/Livephoto-Studio/releases/latest"
    assert request.get_header("Accept") == "application/vnd.github+json"
    assert request.get_header("User-agent") == "LivePhotoStudio/2.2.0"
    assert opener.call_args.kwargs["timeout"] == 6.0
    assert result == {
        "status": "update_available", "current_version": "2.2.0", "latest_version": "2.2.1",
        "has_update": True, "release_name": "Windows 2.2.1", "release_notes": "更新说明\n第二行",
        "download_url": url, "asset_name": "LivePhotoStudio-Setup.exe", "asset_size": 4321,
        "release_url": page, "repo_url": REPO_URL, "published_at": "2026-12-28T12:00:00Z",
        "message": "发现新版本 v2.2.1",
    }


def test_update_asset_fallbacks(monkeypatch):
    page = REPO_URL + "/releases/tag/v3.0.0"
    assets = [{"name": "Setup.exe", "browser_download_url": "https://example.org/setup.exe"}]
    mock_release(monkeypatch, tag_name="v3.0.0", html_url=page, assets=assets)
    assert check_github_update("2.2.0", platform_name="win32")["download_url"] == page
    url = "https://objects.githubusercontent.com/files/portable.EXE"
    assets.append({"name": "portable.EXE", "browser_download_url": url})
    mock_release(monkeypatch, tag_name="v3.0.0", assets=assets)
    assert check_github_update("2.2.0", platform_name="win32")["download_url"] == url


@pytest.mark.parametrize(("machine", "names", "expected"), [
    ("arm64", ["macos.zip", "macos-x86_64.dmg", "macos-arm64.dmg"], "macos-arm64.dmg"),
    ("x86_64", ["macos-arm64.dmg", "macos-x86_64.DMG"], "macos-x86_64.DMG"),
    ("arm64", ["macos.zip", "universal.dmg"], "universal.dmg"),
    ("arm64", ["windows.zip", "Studio-macOS.zip"], "Studio-macOS.zip"),
    ("arm64", ["windows.zip"], ""),
])
def test_update_macos_assets(monkeypatch, machine, names, expected):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("platform.machine", lambda: machine)
    page = REPO_URL + "/releases/tag/v3.0.0"
    base = REPO_URL + "/releases/download/v3.0.0/"
    assets = [{"name": "macos-arm64.dmg", "browser_download_url": "https://example.org/fake.dmg"}]
    assets.extend({"name": name, "browser_download_url": base + name} for name in ["Setup.exe", *names])
    mock_release(monkeypatch, tag_name="v3.0.0", html_url=page, assets=assets)
    result = check_github_update("2.2.0")
    assert result["asset_name"] == expected
    assert result["download_url"] == (base + expected if expected else page)


@pytest.mark.parametrize("tag", ["v2.2.0", "2.1.9"])
def test_update_current_or_older(monkeypatch, tag):
    mock_release(monkeypatch, tag_name=tag, body=None)
    result = check_github_update("2.2.0")
    assert result["status"] == "up_to_date" and result["has_update"] is False
    assert result["message"] == "已是最新版本"
    assert result["release_notes"] == ""


def test_update_no_published_release(monkeypatch):
    error = urllib.error.HTTPError(REPO_URL, 404, "Not Found", {}, None)
    monkeypatch.setattr(urllib.request, "urlopen", Mock(side_effect=error))
    result = check_github_update("2.2.0")
    assert result["status"] == "up_to_date" and result["has_update"] is False
    assert result["message"] == "当前已是最新版本（暂未发布线上新版本）"


@pytest.mark.parametrize("error", [
    TimeoutError(), urllib.error.URLError("offline"),
    urllib.error.HTTPError(REPO_URL, 403, "Forbidden", {}, None),
])
def test_update_network_failure(client, monkeypatch, error):
    monkeypatch.setattr(urllib.request, "urlopen", Mock(side_effect=error))
    result = check_github_update(__version__)
    assert result["status"] == "error" and result["has_update"] is False
    assert result["repo_url"] == REPO_URL and "GitHub" in result["message"]
    response = client.get("/api/update/check")
    assert response.status_code == 200 and response.json() == result


def test_about_and_update_endpoints(client, monkeypatch):
    assert client.get("/api/about").json() == {
        "app": "LivePhoto Studio", "version": __version__, "author": "Yifan Zhang",
        "wechat": "zhangyifan5045", "repo_url": "https://github.com/zhangyifanscu-dotcom/Livephoto-Studio",
    }
    next_tag = f"v{parse_version(__version__)[0] + 1}.0.0"
    mock_release(monkeypatch, tag_name=next_tag)
    response = client.get("/api/update/check")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["current_version"] == __version__
    assert response.json()["message"] == f"发现新版本 {next_tag}"
    mock_release(monkeypatch, tag_name="invalid")
    assert client.get("/api/update/check").json()["status"] == "error"


def test_open_url_loopback_and_allowlist(tmp_path, monkeypatch):
    open_browser = Mock(return_value=True)
    monkeypatch.setattr(webbrowser, "open", open_browser)
    app = create_app(data_dir=tmp_path)
    with TestClient(app, client=("192.168.1.10", 5000)) as remote:
        assert remote.post("/api/open-url", json={"url": REPO_URL}).status_code == 403
    with TestClient(app, client=("127.0.0.1", 5000)) as local:
        for url in ("file:///C:/test.exe", "javascript:alert(1)", "http://github.com/",
                    "https://github.com.evil.test/", "https://github.com@evil.test/",
                    "https://evil.test@github.com/", "https://github.com:8000/",
                    "https://github.com\\@evil.test/", "https://github.com/\nfoo",
                    "https://[broken", "https://raw.githubusercontent.com/file"):
            assert local.post("/api/open-url", json={"url": url}).status_code == 400
        open_browser.assert_not_called()
        for url in (REPO_URL, REPO_URL + "/releases/download/v3.0.0/Setup.exe",
                    "https://objects.githubusercontent.com/download/1",
                    "https://release-assets.githubusercontent.com/download/2?token=abc"):
            response = local.post("/api/open-url", json={"url": url})
            assert response.status_code == 200 and response.json()["opened"]
            open_browser.assert_called_with(url)
        open_browser.return_value = False
        assert local.post("/api/open-url", json={"url": REPO_URL}).status_code == 503


def test_info_endpoint(client: TestClient):
    response = client.get("/api/info")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["app"] == "LivePhoto Studio"
    assert data["default_port"] == 8765
    assert isinstance(data["port"], int) and data["port"] > 0
    assert data["ffmpeg"]["path"] and Path(data["ffmpeg"]["path"]).is_file()
    assert data["ffmpeg"]["source"] in {"bundled", "system", "imageio-ffmpeg"}
    assert data["ffmpeg"]["version"]
    assert data["runtime"]["frozen"] is False
    assert Path(data["runtime"]["bundle_dir"]) == PROJECT_ROOT
    assert data["runtime"]["data_dir"] and Path(data["runtime"]["data_dir"]).is_dir()
    assert isinstance(data["ffprobe"]["available"], bool)
    assert data["version"]
    assert {"urls", "primary_url", "lan_ips", "lan_urls", "qrcode"}.isdisjoint(data)
    assert data["local_url"] == "http://127.0.0.1:8765"
    assert data["supported"]["output_formats"] == ["huawei_jpg", "android_jpg", "ios_zip", "ios_livp", "both"]
    assert "3:4" in data["supported"]["aspect_ratios"]
    assert data["supported"]["min_clip_seconds"] == 0.5
    assert data["supported"]["max_clip_seconds"] == 6.0


def test_qrcode_endpoint_removed(client: TestClient):
    assert client.get("/api/qrcode").status_code == 404
    assert client.get("/api/qrcode", params={"url": "http://127.0.0.1:8765"}).status_code == 404


def test_launcher_serves_only_on_loopback(monkeypatch: pytest.MonkeyPatch):
    import launcher
    import uvicorn

    calls = []
    monkeypatch.chdir(PROJECT_ROOT)
    monkeypatch.setenv("LIVE_PHOTO_PORT", "8765")
    monkeypatch.setattr(launcher, "port_is_free", lambda port: True)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append((kwargs["host"], kwargs["port"])))
    assert launcher.serve(8765, no_browser=True) == 0
    assert calls == [("127.0.0.1", 8765)]


def test_frontend_is_served_without_external_cdn(client: TestClient):
    index = client.get("/")
    assert index.status_code == 200
    assert "text/html" in index.headers["content-type"]
    html = index.text
    formats = re.findall(r'<input [^>]*name="output_format" value="([^"]+)"( checked)?>', html)
    assert formats == [
        ("huawei_jpg", " checked"), ("android_jpg", ""), ("ios_zip", ""), ("ios_livp", ""), ("both", ""),
    ]
    for phrase in ("华为 / 荣耀动态照片 (.jpg)", "小米 / OPPO / vivo / 小红书实况图 (.jpg)",
                   "iOS 实况包 (.zip)", "iOS 实况归档 (.livp)", "安卓 + iOS 双格式",
                   "HarmonyOS", "USB", "DCIM/Camera/", "华为图库", "Windows"):
        assert phrase in html
    for marker in ("手机扫码访问", "openQrBtn", "qrModal", "copyUrlBtn"):
        assert marker not in html
    for phrase in ("LivePhoto Studio", "独立的 Android 应用", "安卓 / 小红书实况图", "iOS 实况包", "设为当前播放帧", "转换记录"):
        assert phrase in html
    assert "cdn." not in html.lower()
    assert "https://" not in html
    for asset, content_type in (("/styles.css", "text/css"), ("/app.js", "javascript"), ("/favicon.svg", "image/svg+xml")):
        response = client.get(asset)
        assert response.status_code == 200, asset
        assert content_type in response.headers["content-type"]
        assert "https://" not in response.text and "cdn." not in response.text.lower()


def test_upload_probe_and_safe_filename(client: TestClient, uploaded_video: dict):
    data = uploaded_video
    video_id = data["video_id"]
    assert re.fullmatch(r"u[a-f0-9]{12}", video_id)
    # Path components in the uploaded filename are stripped.
    assert data["filename"] == "测试 视频.mp4"
    assert "/" not in data["filename"] and "\\" not in data["filename"] and ".." not in data["filename"]
    assert data["size"] > 10_000
    assert abs(data["duration"] - 5.0) < 0.15
    assert data["width"] == 1280 and data["height"] == 720
    assert abs(data["fps"] - 30.0) < 0.5
    assert data["has_audio"] is True
    assert data["video_url"] == f"/api/video/{video_id}"
    assert data["preview_url"].startswith(f"/api/frame/{video_id}")

    # The stored filename is derived from the generated ID, never the raw name.
    storage = client.app.state.storage
    stored_files = list(storage.uploads_dir.iterdir())
    assert any(path.name == f"{video_id}.mp4" for path in stored_files)
    assert all("测试" not in path.name for path in stored_files)


def test_upload_rejects_unsupported_and_corrupt_files(client: TestClient):
    bad_ext = client.post("/api/upload", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert bad_ext.status_code == 400
    assert "不支持" in bad_ext.json()["detail"]

    empty = client.post("/api/upload", files={"file": ("empty.mp4", b"", "video/mp4")})
    assert empty.status_code == 400

    corrupt = client.post("/api/upload", files={"file": ("broken.mp4", b"this is not a real video file", "video/mp4")})
    assert corrupt.status_code == 400
    assert "无法解析" in corrupt.json()["detail"]


def test_video_streaming_supports_http_ranges(client: TestClient, sample_video: Path, uploaded_video: dict):
    video_id = uploaded_video["video_id"]
    original = sample_video.read_bytes()
    size = len(original)

    full = client.get(f"/api/video/{video_id}")
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"
    assert int(full.headers["content-length"]) == size
    assert full.headers["content-type"] == "video/mp4"
    assert full.content == original

    head = client.head(f"/api/video/{video_id}")
    assert head.status_code == 200
    assert int(head.headers["content-length"]) == size
    assert head.content == b""

    prefix = client.get(f"/api/video/{video_id}", headers={"Range": "bytes=0-99"})
    assert prefix.status_code == 206
    assert prefix.headers["content-range"] == f"bytes 0-99/{size}"
    assert int(prefix.headers["content-length"]) == 100
    assert prefix.content == original[:100]

    middle = client.get(f"/api/video/{video_id}", headers={"Range": "bytes=1000-1999"})
    assert middle.status_code == 206
    assert middle.headers["content-range"] == f"bytes 1000-1999/{size}"
    assert middle.content == original[1000:2000]

    suffix = client.get(f"/api/video/{video_id}", headers={"Range": "bytes=-256"})
    assert suffix.status_code == 206
    assert suffix.headers["content-range"] == f"bytes {size - 256}-{size - 1}/{size}"
    assert suffix.content == original[-256:]

    open_ended = client.get(f"/api/video/{video_id}", headers={"Range": "bytes=500-"})
    assert open_ended.status_code == 206
    assert int(open_ended.headers["content-length"]) == size - 500
    assert open_ended.content == original[500:]

    too_far = client.get(f"/api/video/{video_id}", headers={"Range": f"bytes={size + 10}-"})
    assert too_far.status_code == 416
    assert too_far.headers["content-range"] == f"bytes */{size}"

    missing = client.get("/api/video/udeadbeef0000")
    assert missing.status_code == 404


def test_frame_endpoint_extracts_preview_jpeg(client: TestClient, uploaded_video: dict):
    video_id = uploaded_video["video_id"]
    for timestamp in ("0", "2.5", "4.9"):
        response = client.get(f"/api/frame/{video_id}", params={"t": timestamp})
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        image = Image.open(io.BytesIO(response.content))
        assert image.format == "JPEG"
        assert image.size == (1280, 720)

    # Negative / too-large timestamps are clamped to a valid frame.
    assert client.get(f"/api/frame/{video_id}", params={"t": "-5"}).status_code == 200
    assert client.get(f"/api/frame/{video_id}", params={"t": "999"}).status_code == 200
    assert client.get(f"/api/frame/{video_id}", params={"t": "abc"}).status_code == 422
    assert client.get("/api/frame/unope00000000", params={"t": "1"}).status_code == 404


# ---------------------------------------------------------------------------
# Android / Xiaohongshu Motion Photo
# ---------------------------------------------------------------------------


def test_huawei_moving_photo(client: TestClient, uploaded_video: dict, tmp_path: Path):
    item = convert(
        client, uploaded_video["video_id"], output_format="huawei_jpg",
        start_time="1.0", end_time="3.530", cover_time="1.469",
    ).json()
    assert item["output_format"] == item["primary_kind"] == "huawei_jpg"
    primary, = item["files"]
    assert primary["kind"] == "huawei_jpg" and primary["is_primary"]
    assert primary["label"] == item["format_label"] == "华为 / 荣耀动态照片 (.jpg)"
    response = client.get(primary["download_url"])
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"
    assert primary["filename"] in response.headers["content-disposition"]
    data = response.content
    assert len(data) == primary["size"] == item["total_size"]
    assert data == download(client, item["id"])

    # The separate JPEG preview gives an independent boundary for both EOF offsets.
    jpeg = client.get(item["preview_url"]).content
    assert data.startswith(jpeg) and jpeg.endswith(b"\xff\xd9")
    assert_camera_exif(jpeg, primary["filename"], "IMG")
    with Image.open(io.BytesIO(data)) as cover:
        assert cover.format == "JPEG" and cover.size == (540, 720)
        cover.load()
    mp4 = data[len(jpeg):-40]
    assert data[-40:-20] == b"469:2530            "
    assert data[-20:] == f"LIVE_{len(mp4)}".ljust(20).encode("ascii")
    live_len = int(data[-15:].rstrip(b" "))
    assert len(data) - 40 - live_len == len(jpeg)
    assert parse_huawei_trailer(data) == {
        "cover_ms": 469, "duration_ms": 2530, "mp4_len": len(mp4), "mp4_start": len(jpeg),
    }
    xmp = extract_xmp_from_jpeg(jpeg)
    assert xmp and f'GCamera:MicroVideoOffset="{live_len + 40}"' in xmp
    assert 'GCamera:MicroVideoPresentationTimestampUs="469000"' in xmp
    assert 'GCamera:MotionPhotoPresentationTimestampUs="469000"' in xmp
    assert_xmp_directory(xmp, live_len + 40)
    assert mp4[4:8] == b"ftyp"
    atoms = top_level_atoms(mp4)
    assert atoms[0] == "ftyp" and atoms.index("moov") < atoms.index("mdat")
    clip = tmp_path / "huawei.mp4"
    clip.write_bytes(mp4)
    decoded = ffmpeg_decode_ok(clip)
    assert decoded.returncode == 0 and not decoded.stderr.strip(), decoded.stderr
    assert abs(probe_video(clip)["duration"] - 2.530) < 0.05


def test_huawei_trailer_rejects_invalid_data():
    jpeg = b"\xff\xd8\xff\xd9"
    ftyp = b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x01"
    times = b"0:500".ljust(20)
    live = b"LIVE_16".ljust(20)
    data = jpeg + ftyp + times + live
    assert parse_huawei_trailer(data)["cover_ms"] == 0
    for invalid in (
        b"", data[:-1], data + b" ", data[:-1] + b"\x00",
        data.replace(b"0:500", b"9:000"), data.replace(b"0:500", b"0:5x0"),
        data.replace(b"0:500", b"501:5"), data.replace(b"LIVE_16", b"LIVE_15"),
        data.replace(b"LIVE_16", b"LIVE_99"), data.replace(b"ftyp", b"mdat"),
        data.replace(b"\xff\xd9", b"\x00\x00"),
    ):
        assert parse_huawei_trailer(invalid) is None


def test_android_motion_photo_with_audio(client: TestClient, uploaded_video: dict, tmp_path: Path):
    video_id = uploaded_video["video_id"]
    response = convert(
        client,
        video_id,
        start_time="1.0",
        end_time="4.0",
        cover_time="2.0",
        aspect_ratio="3:4",
        quality="balanced",
        mute="false",
        output_format="android_jpg",
    )
    item = response.json()
    assert item["output_format"] == "android_jpg"
    assert item["primary_kind"] == "android_jpg"
    assert item["width"] == 540 and item["height"] == 720
    assert abs(item["duration"] - 3.0) < 1e-6
    assert item["muted"] is False and item["has_audio"] is True
    assert item["preview_url"] == f"/api/preview/{item['id']}"
    assert item["download_url"] == f"/api/download/{item['id']}"
    assert len(item["files"]) == 1
    primary = item["files"][0]
    assert primary["kind"] == "android_jpg" and primary["is_primary"] is True
    assert primary["filename"].startswith("MVIMG_")
    assert primary["download_url"] == f"/api/download/{item['id']}?kind=android_jpg"

    download_response = client.get(item["download_url"])
    assert download_response.status_code == 200
    assert download_response.headers["content-type"] == "image/jpeg"
    assert "attachment" in download_response.headers["content-disposition"]
    assert ".jpg" in download_response.headers["content-disposition"]
    data = download_response.content
    assert len(data) == primary["size"] == item["total_size"]

    parsed = parse_motion_photo(data)
    xmp, mp4_len, jpeg_part, mp4_part = parsed["xmp"], parsed["offset"], parsed["jpeg"], parsed["mp4"]
    assert mp4_len == len(mp4_part)
    assert parse_huawei_trailer(data) is None
    assert_camera_exif(jpeg_part, primary["filename"], "MVIMG")

    # Both XMP versions must be present with exact, consistent lengths.
    assert 'GCamera:MotionPhoto="1"' in xmp
    assert 'GCamera:MotionPhotoVersion="1"' in xmp
    assert 'GCamera:MicroVideo="1"' in xmp
    assert 'GCamera:MicroVideoVersion="1"' in xmp
    assert f'GCamera:MicroVideoOffset="{mp4_len}"' in xmp
    assert 'GCamera:MicroVideoPresentationTimestampUs="1000000"' in xmp
    assert 'GCamera:MotionPhotoPresentationTimestampUs="1000000"' in xmp
    assert "<Container:Directory>" in xmp
    assert_xmp_directory(xmp, mp4_len)

    # The JPEG cover is a real 3:4 RGB JPEG with the XMP packed into an APP1 segment.
    cover = Image.open(io.BytesIO(jpeg_part))
    assert cover.format == "JPEG" and cover.mode == "RGB"
    assert cover.size == (540, 720)
    assert abs((cover.width / cover.height) - (3 / 4)) < 1e-9
    cover.load()

    # The appended bytes are a decodable MP4 with H.264 video + AAC audio.
    mp4_path = tmp_path / "android_clip.mp4"
    mp4_path.write_bytes(mp4_part)
    decode = ffmpeg_decode_ok(mp4_path)
    assert decode.returncode == 0, decode.stderr
    stderr = ffmpeg_probe_stderr(mp4_path)
    assert "Video: h264" in stderr
    assert "Audio: aac" in stderr
    atoms = top_level_atoms(mp4_part)
    assert atoms[0] == "ftyp"
    assert "moov" in atoms and "mdat" in atoms
    assert atoms.index("moov") < atoms.index("mdat"), "MP4 must be faststart (moov before mdat)"
    probed = probe_video(mp4_path)
    assert probed["width"] == 540 and probed["height"] == 720
    assert abs(probed["duration"] - 3.0) < 0.15
    assert probed["has_audio"] is True
    assert probed["video_codec"] == "h264" and probed["audio_codec"] == "aac"

    preview = client.get(item["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/jpeg"
    preview_image = Image.open(io.BytesIO(preview.content))
    assert preview_image.size == (540, 720)


def test_android_motion_photo_muted_9_16_compat(client: TestClient, uploaded_video: dict, tmp_path: Path):
    video_id = uploaded_video["video_id"]
    response = convert(
        client,
        video_id,
        start_time="0.5",
        end_time="3.5",
        cover_time="1.0",
        aspect_ratio="9:16",
        quality="compat",
        mute="true",
        output_format="android_jpg",
    )
    item = response.json()
    assert item["width"] == 396 and item["height"] == 704
    assert abs((item["width"] / item["height"]) - (9 / 16)) < 1e-9
    assert item["muted"] is True and item["has_audio"] is False
    assert item["params"]["mute"] is True

    data = download(client, item["id"])
    parsed = parse_motion_photo(data)
    assert f'GCamera:MicroVideoOffset="{len(parsed["mp4"])}"' in parsed["xmp"]
    cover = Image.open(io.BytesIO(parsed["jpeg"]))
    assert cover.format == "JPEG" and cover.size == (396, 704)
    cover.load()

    mp4_path = tmp_path / "muted.mp4"
    mp4_path.write_bytes(parsed["mp4"])
    decode = ffmpeg_decode_ok(mp4_path)
    assert decode.returncode == 0, decode.stderr
    stderr = ffmpeg_probe_stderr(mp4_path)
    assert "Video: h264" in stderr
    assert "Audio:" not in stderr, "muted output must not contain an audio stream"
    assert "Constrained Baseline" in stderr, "compat quality should use baseline profile"
    assert "yuv420p" in stderr
    atoms = top_level_atoms(parsed["mp4"])
    assert atoms.index("moov") < atoms.index("mdat")
    probed = probe_video(mp4_path)
    assert probed["width"] == 396 and probed["height"] == 704
    assert probed["has_audio"] is False
    assert abs(probed["duration"] - 3.0) < 0.15


# ---------------------------------------------------------------------------
# Custom cover
# ---------------------------------------------------------------------------


def _striped_cover_png(width: int = 1200, height: int = 600) -> bytes:
    """Red | wide green centre | blue.  A 3:4 center crop keeps only green."""
    image = Image.new("RGB", (width, height), (0, 180, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 299, height - 1], fill=(215, 35, 35))
    draw.rectangle([900, 0, width - 1, height - 1], fill=(35, 60, 215))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_custom_cover_image_replacement(client: TestClient, uploaded_video: dict):
    video_id = uploaded_video["video_id"]
    response = client.post(
        "/api/convert",
        data=base_convert_data(
            video_id,
            aspect_ratio="3:4",
            quality="balanced",
            mute="false",
            output_format="android_jpg",
        ),
        files={"custom_cover": ("my cover.png", _striped_cover_png(), "image/png")},
    )
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["params"]["custom_cover"] is True
    assert item["width"] == 540 and item["height"] == 720

    data = download(client, item["id"])
    parsed = parse_motion_photo(data)
    assert f'GCamera:MicroVideoOffset="{len(parsed["mp4"])}"' in parsed["xmp"]
    image = Image.open(io.BytesIO(parsed["jpeg"]))
    assert image.format == "JPEG" and image.mode == "RGB"
    assert image.size == (540, 720)
    # Every inspected pixel comes from the green centre strip of the custom
    # cover (the video test pattern and red/blue bands must not leak in).
    for point in ((20, 20), (270, 360), (519, 699), (100, 500), (440, 180)):
        red, green, blue = image.getpixel(point)
        assert green > 130 and green > red + 60 and green > blue + 60, (point, (red, green, blue))

    preview = client.get(item["preview_url"])
    assert preview.status_code == 200
    preview_image = Image.open(io.BytesIO(preview.content))
    red, green, blue = preview_image.getpixel((270, 360))
    assert green > 130 and green > red + 60 and green > blue + 60


def test_invalid_custom_cover_is_rejected(client: TestClient, uploaded_video: dict):
    video_id = uploaded_video["video_id"]
    response = client.post(
        "/api/convert",
        data=base_convert_data(video_id, output_format="android_jpg"),
        files={"custom_cover": ("not_an_image.png", b"definitely not image bytes", "image/png")},
    )
    assert response.status_code == 400
    assert "封面" in response.json()["detail"]


# ---------------------------------------------------------------------------
# iOS Live Photo (.zip / .livp)
# ---------------------------------------------------------------------------


def _assert_ios_archive(
    client: TestClient,
    item: dict,
    *,
    expected_ext: str,
    expected_ratio: float,
    tmp_path: Path,
    filename_hint: str,
    expect_audio: bool = True,
) -> None:
    primary = item["files"][0]
    assert primary["is_primary"] is True
    assert primary["kind"] == item["output_format"]
    assert primary["filename"].endswith(expected_ext)
    assert primary["download_url"] == f"/api/download/{item['id']}?kind={item['output_format']}"

    response = client.get(item["download_url"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition and filename_hint in disposition
    archive_bytes = response.content
    assert archive_bytes[:2] == b"PK"
    assert len(archive_bytes) == primary["size"] == item["total_size"]

    content_id = item["content_id"]
    assert UUID_RE.match(content_id), content_id
    assert re.fullmatch(r"IMG_[0-9A-F]{8}\.JPG", item["members"][0])
    assert re.fullmatch(r"IMG_[0-9A-F]{8}\.MOV", item["members"][1])
    assert item["members"][0].rsplit(".", 1)[0] == item["members"][1].rsplit(".", 1)[0]
    assert content_id.replace("-", "")[:8] in item["members"][0]

    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert len(names) == 2
        jpg_names = [name for name in names if name.upper().endswith(".JPG")]
        mov_names = [name for name in names if name.upper().endswith(".MOV")]
        assert len(jpg_names) == 1 and len(mov_names) == 1
        assert jpg_names[0].upper().endswith(".JPG") and mov_names[0].upper().endswith(".MOV")
        assert jpg_names[0].rsplit(".", 1)[0] == mov_names[0].rsplit(".", 1)[0]
        assert names == [jpg_names[0], mov_names[0]] == item["members"]
        jpg_bytes = archive.read(jpg_names[0])
        mov_bytes = archive.read(mov_names[0])

    # --- still image: JPEG + Apple MakerNote tag 0x0011 = ContentIdentifier
    image = Image.open(io.BytesIO(jpg_bytes))
    assert image.format == "JPEG" and image.mode == "RGB"
    assert abs((image.width / image.height) - expected_ratio) < 1e-9
    assert image.size == (item["width"], item["height"])
    image.load()

    exif = piexif.load(jpg_bytes)
    assert exif["0th"][piexif.ImageIFD.Make] == b"Apple"
    makernote = exif["Exif"][piexif.ExifIFD.MakerNote]
    assert isinstance(makernote, bytes) and makernote.startswith(b"Apple iOS\x00")
    assert makernote[10:14] == b"\x00\x01MM"
    entry_count = struct.unpack_from(">H", makernote, 14)[0]
    tag, type_id, count, value_offset = struct.unpack_from(">HHII", makernote, 16)
    assert entry_count == 1 and tag == 0x0011 and type_id == 2
    makernote_uuid = makernote[value_offset : value_offset + count].rstrip(b"\x00").decode("ascii")
    assert makernote_uuid == content_id
    assert extract_content_identifier(jpg_bytes) == content_id

    # --- movie: QuickTime MOV with the exact same identifier + decodable media
    key = b"com.apple.quicktime.content.identifier"
    assert key in mov_bytes, "MOV must carry com.apple.quicktime.content.identifier"
    assert content_id.encode("ascii") in mov_bytes
    assert extract_content_identifier_from_mov(mov_bytes) == content_id

    mov_path = tmp_path / f"{item['id']}.MOV"
    mov_path.write_bytes(mov_bytes)
    assert mov_path.read_bytes()[4:8] == b"ftyp"
    atoms = top_level_atoms(mov_bytes)
    assert atoms[0] == "ftyp"
    assert "moov" in atoms and "mdat" in atoms
    assert atoms.index("moov") < atoms.index("mdat"), "MOV must be faststart"
    decode = ffmpeg_decode_ok(mov_path)
    assert decode.returncode == 0, decode.stderr
    stderr = ffmpeg_probe_stderr(mov_path)
    assert "Video: h264" in stderr
    if expect_audio:
        assert "Audio: aac" in stderr
    else:
        assert "Audio:" not in stderr
    assert f"com.apple.quicktime.content.identifier: {content_id}" in stderr
    probed = probe_video(mov_path)
    assert probed["width"] == item["width"] and probed["height"] == item["height"]
    assert abs(probed["duration"] - 3.0) < 0.15
    assert probed["has_audio"] is expect_audio

    # preview endpoint returns a real cover JPEG usable by the UI/history
    preview = client.get(item["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-type"] == "image/jpeg"
    preview_image = Image.open(io.BytesIO(preview.content))
    assert preview_image.size == (item["width"], item["height"])


def test_ios_zip_export_contains_paired_jpg_and_mov(client: TestClient, uploaded_video: dict, tmp_path: Path):
    video_id = uploaded_video["video_id"]
    item = convert(
        client,
        video_id,
        start_time="0.5",
        end_time="3.5",
        cover_time="1.0",
        aspect_ratio="1:1",
        quality="high",
        mute="false",
        output_format="ios_zip",
    ).json()
    assert item["output_format"] == "ios_zip"
    assert item["width"] == 720 and item["height"] == 720
    assert item["content_id"] and UUID_RE.match(item["content_id"])
    _assert_ios_archive(
        client,
        item,
        expected_ext=".zip",
        expected_ratio=1.0,
        tmp_path=tmp_path,
        filename_hint="_iOS.zip",
    )


def test_ios_livp_export_is_same_paired_archive(client: TestClient, uploaded_video: dict, tmp_path: Path):
    video_id = uploaded_video["video_id"]
    item = convert(
        client,
        video_id,
        start_time="2.0",
        end_time="5.0",
        cover_time="3.0",
        aspect_ratio="4:5",
        quality="balanced",
        mute="true",
        output_format="ios_livp",
    ).json()
    assert item["output_format"] == "ios_livp"
    assert item["width"] == 576 and item["height"] == 720
    assert item["muted"] is True and item["has_audio"] is False
    _assert_ios_archive(
        client,
        item,
        expected_ext=".livp",
        expected_ratio=4 / 5,
        tmp_path=tmp_path,
        filename_hint="_iOS.livp",
        expect_audio=False,
    )


def test_both_formats_export_and_bundle(client: TestClient, uploaded_video: dict):
    video_id = uploaded_video["video_id"]
    item = convert(
        client,
        video_id,
        start_time="0.0",
        end_time="3.0",
        cover_time="0.5",
        aspect_ratio="3:4",
        quality="balanced",
        mute="false",
        output_format="both",
    ).json()
    assert item["output_format"] == "both"
    assert item["primary_kind"] == "bundle"
    kinds = [file["kind"] for file in item["files"]]
    assert kinds == ["bundle", "android_jpg", "ios_zip"]
    assert item["files"][0]["is_primary"] is True
    by_kind = {file["kind"]: file for file in item["files"]}
    assert item["total_size"] == by_kind["android_jpg"]["size"] + by_kind["ios_zip"]["size"]

    # Default download is the combined bundle containing both deliverables.
    bundle_bytes = download(client, item["id"])
    with zipfile.ZipFile(io.BytesIO(bundle_bytes)) as bundle:
        names = bundle.namelist()
        assert len(names) == 2
        android_name = next(name for name in names if name.endswith(".jpg"))
        assert android_name.startswith("MVIMG_")
        ios_name = next(name for name in names if name.endswith("_iOS.zip"))
        android_bytes = bundle.read(android_name)
        ios_bytes = bundle.read(ios_name)

    parsed = parse_motion_photo(android_bytes)
    android_cover = Image.open(io.BytesIO(parsed["jpeg"]))
    assert android_cover.size == (540, 720)

    with zipfile.ZipFile(io.BytesIO(ios_bytes)) as ios_archive:
        names = ios_archive.namelist()
        assert len(names) == 2 and any(n.endswith(".JPG") for n in names) and any(n.endswith(".MOV") for n in names)
        jpg_name = next(n for n in names if n.endswith(".JPG"))
        assert extract_content_identifier(ios_archive.read(jpg_name)) == item["content_id"]

    # Individual kinds are downloadable too.
    direct_android = download(client, item["id"], "android_jpg")
    assert direct_android == android_bytes
    direct_ios = download(client, item["id"], "ios_zip")
    assert direct_ios == ios_bytes
    assert client.get(f"/api/download/{item['id']}", params={"kind": "nope"}).status_code == 404

    preview = client.get(item["preview_url"])
    assert preview.status_code == 200
    assert Image.open(io.BytesIO(preview.content)).size == (540, 720)


# ---------------------------------------------------------------------------
# Validation errors
# ---------------------------------------------------------------------------


def test_convert_validation_errors(client: TestClient, uploaded_video: dict):
    video_id = uploaded_video["video_id"]

    too_short = convert(client, video_id, expected_status=400, start_time="1.0", end_time="1.3")
    assert "至少" in too_short.json()["detail"]

    beyond_end = convert(client, video_id, expected_status=400, start_time="2.0", end_time="9.0")
    assert "超出" in beyond_end.json()["detail"]

    cover_outside = convert(client, video_id, expected_status=400, start_time="1.0", end_time="3.0", cover_time="4.0")
    assert "封面时间" in cover_outside.json()["detail"]

    bad_aspect = convert(client, video_id, expected_status=400, aspect_ratio="16:9")
    assert "画面比例" in bad_aspect.json()["detail"]

    bad_quality = convert(client, video_id, expected_status=400, quality="ultra")
    assert "画质" in bad_quality.json()["detail"]

    bad_format = convert(client, video_id, expected_status=400, output_format="gif")
    assert "导出格式" in bad_format.json()["detail"]

    missing_video = convert(client, "udeadbeef0000", expected_status=404)
    assert "不存在" in missing_video.json()["detail"]


# ---------------------------------------------------------------------------
# History, download, delete and cleanup lifecycle (isolated app instance)
# ---------------------------------------------------------------------------


def test_history_download_delete_cleanup_lifecycle(tmp_path: Path, sample_video: Path):
    data_dir = tmp_path / "data"
    app = create_app(data_dir=data_dir, port=8765)
    with TestClient(app) as local_client:
        assert local_client.get("/api/history").json() == {"items": [], "total": 0}

        upload = upload_sample(local_client, sample_video, filename="lifecycle.mp4")
        video_id = upload["video_id"]
        assert local_client.get("/api/info").json()["stats"] == {"uploads": 1, "history": 0}

        android = convert(local_client, video_id, start_time="1.0", end_time="3.0", cover_time="1.5", output_format="android_jpg").json()
        ios = convert(local_client, video_id, start_time="1.0", end_time="3.0", cover_time="1.5", output_format="ios_zip").json()

        history = local_client.get("/api/history")
        assert history.status_code == 200
        history_data = history.json()
        assert history_data["total"] == 2
        assert [item["id"] for item in history_data["items"]] == [ios["id"], android["id"]]
        assert history_data["items"][0]["output_format"] == "ios_zip"
        assert history_data["items"][1]["output_format"] == "android_jpg"
        for listed in history_data["items"]:
            assert listed["preview_url"] and listed["download_url"].startswith("/api/download/")

        # Download + preview for each history entry.
        for item in (android, ios):
            file_response = local_client.get(f"/api/download/{item['id']}")
            assert file_response.status_code == 200
            assert len(file_response.content) == item["total_size"]
            assert "attachment" in file_response.headers["content-disposition"]
            preview = local_client.get(f"/api/preview/{item['id']}")
            assert preview.status_code == 200
            assert preview.headers["content-type"] == "image/jpeg"
            assert Image.open(io.BytesIO(preview.content)).format == "JPEG"

        # Delete one entry: files are removed and the other entry stays intact.
        assert local_client.delete("/api/history/doesnotexist").status_code == 404
        deleted = local_client.delete(f"/api/history/{android['id']}")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "id": android["id"], "remaining": 1}
        assert local_client.get(f"/api/download/{android['id']}").status_code == 404
        assert local_client.get(f"/api/preview/{android['id']}").status_code == 404
        assert local_client.delete(f"/api/history/{android['id']}").status_code == 404

        # Cleanup removes temporary uploads + tmp files but keeps history outputs.
        tmp_file = data_dir / "tmp" / "leftover.tmp"
        tmp_file.write_bytes(b"temporary")
        cleanup = local_client.post("/api/cleanup")
        assert cleanup.status_code == 200
        payload = cleanup.json()
        assert payload["removed_uploads"] == 1
        assert payload["removed_tmp_entries"] >= 1
        assert payload["freed_bytes"] >= sample_video.stat().st_size
        assert payload["remaining_uploads"] == 0
        assert payload["remaining_history"] == 1
        assert list((data_dir / "uploads").iterdir()) == []
        assert list((data_dir / "tmp").iterdir()) == []
        assert not tmp_file.exists()

        # Outputs and history still work after cleanup; the raw upload is gone.
        assert local_client.get("/api/history").json()["total"] == 1
        assert local_client.get(f"/api/download/{ios['id']}").status_code == 200
        assert local_client.get(f"/api/preview/{ios['id']}").status_code == 200
        assert local_client.get(f"/api/video/{video_id}").status_code == 404
        assert local_client.get(f"/api/frame/{video_id}", params={"t": "1"}).status_code == 404
        info_after = local_client.get("/api/info").json()
        assert info_after["stats"] == {"uploads": 0, "history": 1}
        # Converting after cleanup gives a clear 404 (source video is gone).
        assert convert(local_client, video_id, expected_status=404).json()["detail"].find("重新上传") >= 0

        # A second cleanup is harmless and idempotent.
        second_cleanup = local_client.post("/api/cleanup")
        assert second_cleanup.status_code == 200
        assert second_cleanup.json()["removed_uploads"] == 0
        assert second_cleanup.json()["remaining_history"] == 1

        # Deleting the last entry removes every generated file as well.
        last_delete = local_client.delete(f"/api/history/{ios['id']}")
        assert last_delete.status_code == 200
        assert last_delete.json()["remaining"] == 0
        assert local_client.get("/api/history").json() == {"items": [], "total": 0}
        assert list((data_dir / "outputs").iterdir()) == []
        assert local_client.get(f"/api/download/{ios['id']}").status_code == 404


# ---------------------------------------------------------------------------
# Frozen / custom data directory adaptation
# ---------------------------------------------------------------------------


def test_default_data_dir_dev_mode_and_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from backend import runtime_paths
    from backend.storage import Storage

    monkeypatch.delenv("LIVEPHOTO_DATA_DIR", raising=False)
    monkeypatch.delenv("LIVE_PHOTO_DATA_DIR", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    # Development mode: bundle == project root, data stays in <project>/data.
    assert runtime_paths.is_frozen() is False
    assert runtime_paths.get_bundle_dir() == PROJECT_ROOT
    assert runtime_paths.get_frontend_dir() == PROJECT_ROOT / "frontend"
    assert runtime_paths.get_assets_dir() == PROJECT_ROOT / "assets"
    assert runtime_paths.get_default_data_dir() == PROJECT_ROOT / "data"
    assert runtime_paths.resolve_data_dir(None) == PROJECT_ROOT / "data"

    # LIVEPHOTO_DATA_DIR overrides the default for both create_app() and Storage().
    custom = tmp_path / "custom-data"
    monkeypatch.setenv("LIVEPHOTO_DATA_DIR", str(custom))
    assert runtime_paths.get_default_data_dir() == custom.resolve()
    app = create_app(purge_tmp=False)
    storage = app.state.storage
    assert storage.base_dir == custom.resolve()
    for sub in ("uploads", "outputs", "tmp"):
        assert (custom / sub).is_dir()
    assert (custom / "history.json").is_file()
    with TestClient(app) as custom_client:
        info = custom_client.get("/api/info").json()
        assert info["runtime"]["data_dir"] == str(custom.resolve())
        assert info["runtime"]["frozen"] is False
    direct = Storage()
    assert direct.base_dir == custom.resolve()

    # A relative override is anchored at the project root in development mode.
    monkeypatch.setenv("LIVEPHOTO_DATA_DIR", "relative-data")
    assert runtime_paths.get_default_data_dir() == (PROJECT_ROOT / "relative-data").resolve()

    # Legacy alias LIVE_PHOTO_DATA_DIR keeps working; the new name wins if both are set.
    monkeypatch.delenv("LIVEPHOTO_DATA_DIR", raising=False)
    monkeypatch.setenv("LIVE_PHOTO_DATA_DIR", str(tmp_path / "legacy-data"))
    assert runtime_paths.get_default_data_dir() == (tmp_path / "legacy-data").resolve()
    monkeypatch.setenv("LIVEPHOTO_DATA_DIR", str(tmp_path / "primary-data"))
    assert runtime_paths.get_default_data_dir() == (tmp_path / "primary-data").resolve()


def test_frozen_mode_bundle_and_localappdata_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from backend import runtime_paths

    monkeypatch.setattr(sys, "platform", "win32")

    monkeypatch.delenv("LIVEPHOTO_DATA_DIR", raising=False)
    monkeypatch.delenv("LIVE_PHOTO_DATA_DIR", raising=False)

    fake_bundle = tmp_path / "bundle" / "_internal"
    (fake_bundle / "frontend").mkdir(parents=True)
    (fake_bundle / "frontend" / "index.html").write_text(
        "<!doctype html><html><head><title>Frozen Bundle UI</title></head><body>ok</body></html>",
        encoding="utf-8",
    )
    (fake_bundle / "assets").mkdir()
    (fake_bundle / "assets" / "app.ico").write_bytes(b"ico")
    (fake_bundle / "bin").mkdir()
    (fake_bundle / "bin" / "ffmpeg.exe").write_bytes(b"exe")
    local_app_data = tmp_path / "LocalAppData"
    local_app_data.mkdir()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_bundle), raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))

    # Frozen mode: read-only resources come from sys._MEIPASS; writable data
    # moves to %LOCALAPPDATA%\LivePhotoStudio\data.
    assert runtime_paths.is_frozen() is True
    assert runtime_paths.get_bundle_dir() == fake_bundle.resolve()
    assert runtime_paths.get_frontend_dir() == fake_bundle.resolve() / "frontend"
    assert runtime_paths.get_assets_dir() == fake_bundle.resolve() / "assets"
    assert runtime_paths.get_bin_dir() == fake_bundle.resolve() / "bin"
    expected_data = local_app_data / "LivePhotoStudio" / "data"
    assert runtime_paths.get_default_data_dir() == expected_data

    app = create_app(purge_tmp=False)
    storage = app.state.storage
    assert storage.base_dir == expected_data.resolve()
    for sub in ("uploads", "outputs", "tmp"):
        assert (expected_data / sub).is_dir()
    assert (expected_data / "history.json").is_file()

    with TestClient(app) as frozen_client:
        index = frozen_client.get("/")
        assert index.status_code == 200
        assert "Frozen Bundle UI" in index.text
        info = frozen_client.get("/api/info").json()
        assert info["runtime"]["frozen"] is True
        assert info["runtime"]["bundle_dir"] == str(fake_bundle.resolve())
        assert info["runtime"]["data_dir"] == str(expected_data.resolve())

    # LIVEPHOTO_DATA_DIR overrides the frozen LOCALAPPDATA default as well.
    custom = tmp_path / "portable-data"
    monkeypatch.setenv("LIVEPHOTO_DATA_DIR", str(custom))
    assert runtime_paths.get_default_data_dir() == custom.resolve()
    # Relative overrides anchor at the executable folder when frozen.
    monkeypatch.setenv("LIVEPHOTO_DATA_DIR", "user-data")
    assert runtime_paths.get_default_data_dir() == (Path(sys.executable).resolve().parent / "user-data").resolve()

    # Without LOCALAPPDATA the documented %USERPROFILE%\AppData\Local fallback is used.
    monkeypatch.delenv("LIVEPHOTO_DATA_DIR", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert runtime_paths.get_default_data_dir() == Path.home() / "AppData" / "Local" / "LivePhotoStudio" / "data"


def test_frozen_macos_data_dir(monkeypatch, tmp_path):
    from backend.runtime_paths import resolve_data_dir

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("LIVEPHOTO_DATA_DIR", raising=False)
    monkeypatch.delenv("LIVE_PHOTO_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "windows"))
    assert resolve_data_dir() == Path.home() / "Library" / "Application Support" / "LivePhotoStudio" / "data"
    monkeypatch.setenv("LIVEPHOTO_DATA_DIR", str(tmp_path))
    assert resolve_data_dir() == tmp_path.resolve()


def test_macos_bundled_ffmpeg_requires_execute_permission(monkeypatch, tmp_path):
    from backend import ffmpeg_utils

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    binary = tmp_path.resolve() / "bin" / "ffmpeg"
    binary.parent.mkdir()
    binary.with_suffix(".exe").touch()
    binary.touch(mode=0o755)
    binary.chmod(0o755)
    assert ffmpeg_utils.resolve_ffmpeg.__wrapped__() == (str(binary), "bundled")
    denied = Mock(return_value=False)
    monkeypatch.setattr(os, "access", denied)
    assert ffmpeg_utils.bundled_ffmpeg_path() is None
    denied.assert_called_once_with(binary, os.X_OK)


def test_frozen_ffmpeg_prefers_bundled_binary_without_system_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from backend import ffmpeg_utils

    fake_bundle = tmp_path / "bundle"
    fake_bin = fake_bundle / "bin"
    fake_bin.mkdir(parents=True)
    fake_ffmpeg = fake_bin / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    fake_ffmpeg.write_bytes(b"")
    fake_ffmpeg.chmod(0o755)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_bundle), raising=False)

    which_calls: list[str] = []

    def fake_which(name: str):
        which_calls.append(name)
        return str(tmp_path / "system-bin" / name)

    monkeypatch.setattr("backend.ffmpeg_utils.shutil.which", fake_which)
    ffmpeg_utils.resolve_ffmpeg.cache_clear()
    ffmpeg_utils.get_ffmpeg_version.cache_clear()
    try:
        path, source = ffmpeg_utils.resolve_ffmpeg()
        assert source == "bundled"
        assert Path(path) == fake_ffmpeg.resolve()
        assert which_calls == [], "the bundled binary must win before PATH is consulted"
        # ffprobe is optional: frozen builds never pull it from the system PATH.
        assert ffmpeg_utils.find_ffprobe(path) is None
        assert which_calls == []
    finally:
        ffmpeg_utils.resolve_ffmpeg.cache_clear()
        ffmpeg_utils.get_ffmpeg_version.cache_clear()

    # If the bundled file is missing, frozen mode still falls back to imageio-ffmpeg
    # without requiring system ffmpeg/ffprobe on PATH.
    fake_ffmpeg.unlink()
    fallback = tmp_path / "imageio-ffmpeg.exe"
    fallback.write_bytes(b"")
    monkeypatch.setattr("backend.ffmpeg_utils.shutil.which", lambda name: None)
    import imageio_ffmpeg

    monkeypatch.setattr(imageio_ffmpeg, "get_ffmpeg_exe", lambda: str(fallback))
    ffmpeg_utils.resolve_ffmpeg.cache_clear()
    try:
        path, source = ffmpeg_utils.resolve_ffmpeg()
        assert source == "imageio-ffmpeg"
        assert Path(path) == fallback
        assert ffmpeg_utils.find_ffprobe(path) is None
    finally:
        ffmpeg_utils.resolve_ffmpeg.cache_clear()
        ffmpeg_utils.get_ffmpeg_version.cache_clear()


# ---------------------------------------------------------------------------
# Local-only "打开文件位置" (/api/reveal) + desktop entry point
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("platform_name", ["win32", "darwin", "linux"])
def test_reveal_endpoint_is_local_only_and_selects_file(
    tmp_path: Path, sample_video: Path, monkeypatch: pytest.MonkeyPatch, platform_name: str
):
    from backend.app import _is_loopback_host

    data_dir = tmp_path / "reveal-data"
    app = create_app(data_dir=data_dir, port=8765)
    with TestClient(app, client=("127.0.0.1", 51000)) as local_client:
        upload = upload_sample(local_client, sample_video, filename="reveal.mp4")
        item = convert(
            local_client,
            upload["video_id"],
            start_time="1.0",
            end_time="2.0",
            cover_time="1.5",
            output_format="android_jpg",
        ).json()
        item_id = item["id"]
        expected_path = (data_dir / "outputs" / item["files"][0]["filename"]).resolve()
        assert expected_path.is_file()

        launched: list[tuple[str | list[str], dict]] = []

        class FakePopen:
            def __init__(self, args, **kwargs):
                launched.append((args, kwargs))

        monkeypatch.setattr("backend.app.subprocess.Popen", FakePopen)
        monkeypatch.setattr(sys, "platform", platform_name)

        response = local_client.post(f"/api/reveal/{item_id}")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload == {
            "revealed": True,
            "item_id": item_id,
            "kind": "android_jpg",
            "filename": expected_path.name,
            "path": str(expected_path),
        }
        assert len(launched) == 1
        command, kwargs = launched[0]
        assert kwargs["stdout"] == subprocess.DEVNULL
        if platform_name == "win32":
            assert command == f'explorer /select,"{expected_path}"'
            assert kwargs.get("creationflags") == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        elif platform_name == "darwin":
            assert command == ["open", "-R", str(expected_path)]
            assert "creationflags" not in kwargs
        else:
            assert command == ["xdg-open", str(expected_path.parent)]

        # Only POST triggers the action; GET never launches Explorer (the
        # catch-all static frontend mount answers 404/405 for unmatched GETs).
        assert local_client.get(f"/api/reveal/{item_id}").status_code in {404, 405}
        assert len(launched) == 1
        # Explicit kind works; unknown kind / unknown item / missing file give 404.
        assert local_client.post(f"/api/reveal/{item_id}", params={"kind": "android_jpg"}).status_code == 200
        assert len(launched) == 2
        assert local_client.post(f"/api/reveal/{item_id}", params={"kind": "ios_zip"}).status_code == 404
        assert local_client.post("/api/reveal/deadbeef0000").status_code == 404
        assert len(launched) == 2

        # Reject non-loopback requests before looking up the file.
        with TestClient(app, client=("192.168.1.50", 51000)) as remote_client:
            forbidden = remote_client.post(f"/api/reveal/{item_id}")
            assert forbidden.status_code == 403
            assert "仅允许在本机" in forbidden.json()["detail"]
            assert remote_client.post("/api/reveal/deadbeef0000").status_code == 403
        # The default TestClient peer ("testclient") is not loopback either.
        with TestClient(app) as unnamed_client:
            assert unnamed_client.post(f"/api/reveal/{item_id}").status_code == 403
        assert len(launched) == 2, "rejected requests must not launch Explorer"

        # Deleted output file -> 404 for local callers.
        expected_path.unlink()
        assert local_client.post(f"/api/reveal/{item_id}").status_code == 404
        assert len(launched) == 2

    assert _is_loopback_host("127.0.0.1") is True
    assert _is_loopback_host("127.0.0.2") is True
    assert _is_loopback_host("::1") is True
    assert _is_loopback_host("[::1]") is True
    assert _is_loopback_host("::ffff:127.0.0.1") is True
    assert _is_loopback_host("localhost") is True
    for non_local in ("192.168.1.50", "10.0.0.5", "::ffff:192.168.1.50", "8.8.8.8", "testclient", "", None):
        assert _is_loopback_host(non_local) is False, non_local


def test_frontend_has_subtle_reveal_button_only_for_localhost(client: TestClient):
    html = client.get("/").text
    script = client.get("/app.js").text
    assert 'id="i-folder"' in html
    assert "打开文件位置" in script
    assert "/api/reveal/" in script
    assert "function isLocalAccess()" in script
    # Localhost detection gates both the result card button and history action.
    assert script.count("isLocalAccess()") >= 3
    for host in ('"localhost"', '"127.0.0.1"', '"::1"'):
        assert host in script


def test_desktop_macos_cocoa_startup(monkeypatch):
    import desktop_app

    monkeypatch.setattr(sys, "platform", "darwin")
    webview = Mock(settings={})
    monkeypatch.setitem(sys.modules, "webview", webview)
    server = Mock(port=8765)
    assert desktop_app.run_gui(server) == 0
    assert webview.create_window.call_args.kwargs["url"] == "http://127.0.0.1:8765/"
    webview.start.assert_called_once_with(gui="cocoa", private_mode=True, debug=False)
    server.stop.assert_called_once()
    smoke = Mock(return_value=0)
    monkeypatch.setattr(desktop_app, "run_smoke_test", smoke)
    assert desktop_app.main(["-psn_0_1234", "--smoke-test", "--port", "8877"]) == 0
    smoke.assert_called_once_with(8877, None)


def test_macos_build_syntax_and_workflow(tmp_path):
    for name in ("scripts/build_macos.py", "LivePhotoStudio-mac.spec", "scripts/generate_icon.py"):
        py_compile.compile(str(PROJECT_ROOT / name), cfile=str(tmp_path / (Path(name).name + ".pyc")), doraise=True)
    workflow = PROJECT_ROOT / ".github" / "workflows" / "build-macos.yml"
    config = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    assert "workflow_dispatch" in config["on"]
    assert config["on"]["push"]["tags"] == ["v*"]
    assert config["permissions"]["contents"] == "write"
    assert config["jobs"]["build"]["runs-on"] == "macos-latest"


@pytest.mark.parametrize("failure", ["exit_code", "api_about", "ffmpeg_bundled", "frozen", None])
def test_macos_build_requires_successful_frozen_smoke(tmp_path, monkeypatch, failure):
    from scripts import build_macos

    app = tmp_path / "dist" / "LivePhotoStudio.app"
    monkeypatch.setattr(build_macos, "APP", app)
    monkeypatch.setattr(build_macos, "BUILD", tmp_path / "build")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("platform.machine", lambda: "arm64")
    package = Mock()
    monkeypatch.setattr(build_macos, "create_dmg", package)

    def run(command, **kwargs):
        if "--smoke-test" not in command:
            return subprocess.CompletedProcess(command, 0)
        assert command[0] == str(app / "Contents" / "MacOS" / "LivePhotoStudio")
        data = Path(kwargs["env"]["LIVEPHOTO_DATA_DIR"])
        assert data.is_relative_to(tmp_path)
        checks = {k: k != failure for k in ("api_info", "api_about", "ffmpeg_bundled", "ffmpeg_probe")}
        report = {
            "version": __version__, "ok": True, "frozen": failure != "frozen",
            "checks": checks, "runtime": {"data_dir": str(data.resolve())},
            "ffmpeg": {"path": str(app / "Contents" / "Frameworks" / "bin" / "ffmpeg")},
        }
        Path(command[-1]).write_text(json.dumps(report), encoding="utf-8")
        return subprocess.CompletedProcess(command, int(failure == "exit_code"))

    monkeypatch.setattr(subprocess, "run", run)
    if failure:
        with pytest.raises(SystemExit, match="Frozen smoke test failed"):
            build_macos.main()
        package.assert_not_called()
    else:
        build_macos.main()
        package.assert_called_once_with(
            app, app.parent / "installer" / f"LivePhotoStudio-{__version__}-macos-arm64.dmg"
        )


def test_desktop_app_port_fallback_and_smoke_test_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import desktop_app

    assert desktop_app.HOST == "127.0.0.1"
    assert desktop_app.candidate_ports(8765) == list(range(8765, 8776))
    assert desktop_app.candidate_ports(65533) == [65533, 65534, 65535]
    assert desktop_app.APP_TITLE == "LivePhoto Studio — 视频转实况图"
    assert (desktop_app.WINDOW_WIDTH, desktop_app.WINDOW_HEIGHT) == (1280, 840)
    assert desktop_app.MIN_WINDOW_SIZE == (960, 680)

    # Occupied ports are skipped by the fallback chooser.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    occupied = listener.getsockname()[1]
    try:
        assert desktop_app.port_is_available(occupied) is False
        if occupied < 65535:
            chosen = desktop_app.choose_port(occupied)
            assert chosen != occupied
            assert chosen in desktop_app.candidate_ports(occupied)
    finally:
        listener.close()

    monkeypatch.delenv("LIVE_PHOTO_PORT", raising=False)
    monkeypatch.delenv("LIVEPHOTO_PORT", raising=False)
    assert desktop_app.resolve_preferred_port(None) == 8765
    assert desktop_app.resolve_preferred_port(8770) == 8770
    with pytest.raises(ValueError):
        desktop_app.resolve_preferred_port(70000)

    # Headless end-to-end CLI: starts Uvicorn, checks endpoints + ffmpeg, stops cleanly.
    report = tmp_path / "smoke-report.json"
    data_dir = tmp_path / "smoke-data"
    env = os.environ.copy()
    env["LIVEPHOTO_DATA_DIR"] = str(data_dir)
    env["PYTHONUTF8"] = "1"
    env.pop("LIVE_PHOTO_PORT", None)
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "desktop_app.py"), "--smoke-test", "--smoke-report", str(report)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["error"] is None
    assert payload["frozen"] is False
    assert payload["version"] == __version__
    assert payload["checks"] == {
        "api_info": True,
        "api_about": True,
        "ffmpeg_available": True,
        "index_page": True,
        "health_endpoint": True,
        "ffmpeg_probe": True,
    }
    assert payload["server_stopped"] is True
    assert payload["preferred_port"] == 8765
    assert 8765 <= payload["port"] <= 8775
    assert payload["local_url"] == f"http://127.0.0.1:{payload['port']}"
    assert "lan_urls" not in payload
    assert payload["ffmpeg"]["ok"] is True
    assert payload["ffmpeg"]["motion_duration_ms"] == 1200
    assert payload["ffmpeg"]["framed_size"] == [172, 148]
    assert (payload["ffmpeg"]["width"], payload["ffmpeg"]["height"]) == (160, 120)
    assert payload["runtime"]["data_dir"] == str(data_dir.resolve())
    assert (data_dir / "history.json").is_file()


# ---------------------------------------------------------------------------
# V2 desktop cover, motion and batch workflows
# ---------------------------------------------------------------------------


def test_desktop_effect_controls_match_api(client: TestClient):
    html = client.get("/").text
    supported = client.get("/api/info").json()["supported"]
    for group, choices in (("cover_filter", COVER_FILTERS), ("cover_frame", COVER_FRAMES),
                           ("motion_effect", MOTION_EFFECTS)):
        assert supported[group + "s"] == list(choices)
        for key, label in choices.items():
            assert f'name="{group}" value="{key}"' in html and label in html
    assert re.search(r'<input [^>]*id="videoInput"[^>]*multiple', html)
    assert all(word in html for word in ("批量队列", "打包下载全部", "音频淡入淡出", "添加更多视频"))
    for effect, label in (("filter", "滤镜"), ("frame", "相框")):
        assert f"{label}作用于动态画面" in html
        assert f'name="apply_{effect}_to_video" checked' in html
        assert f'id="{effect}VideoRow" hidden' in html
    css = client.get("/styles.css").text
    assert all(color in css for color in ("#F7F6FD", "#6042CF", "#EFEAFF", "#211C3B"))


@pytest.mark.parametrize("frame", ["none", "polaroid", "film", "minimal"])
def test_cover_effects_even_rgb_and_borders(frame: str):
    source = Image.new("RGBA", (401, 301), (155, 95, 64, 255))
    out_w, out_h, x, y, w, h = compute_frame_layout(401, 301, frame)
    colors = set()
    for name in ("none", "vivid", "fuji", "kodak", "mono", "warm"):
        result = encode_cover(source, 401, 301, cover_filter=name, cover_frame=frame,
                              frame_caption="山与海 · 2026.12")
        with Image.open(io.BytesIO(result)) as image:
            assert (image.format, image.mode, image.size) == ("JPEG", "RGB", (out_w, out_h))
            center = image.getpixel((200, 150))
            colors.add(center)
            if name == "mono":
                assert max(center) - min(center) <= 1
            if frame == "none":
                assert image.getpixel((1, 1)) == center
            elif frame == "film":
                strip = [image.getpixel((i, y // 2))[0] for i in range(out_w)]
                assert min(strip) < 40 and max(strip) > 235
                red, green, blue = image.getpixel((x // 2, y + 1))
                assert red > green > blue
            else:
                assert min(image.getpixel((1, 1))) > 245
                assert min(image.getpixel((100, y + h + 5))) > 245
                assert image.getpixel((100, y + h - 16)) == center
                assert (out_h - y - h > y) == (frame == "polaroid")
            if frame != "none":
                assert result != encode_cover(source, 401, 301, cover_filter=name, cover_frame=frame)
    assert len(colors) == 6


def test_caption_fallback_without_system_fonts(monkeypatch: pytest.MonkeyPatch):
    from PIL import ImageFont

    def missing(*args, **kwargs):
        raise OSError("missing font")

    monkeypatch.setattr(ImageFont, "truetype", missing)
    image = Image.new("RGB", (400, 300), "black")
    jpeg = encode_cover(image, 400, 300, cover_frame="polaroid", frame_caption="海边 2026")
    assert Image.open(io.BytesIO(jpeg)).mode == "RGB"
    assert jpeg != encode_cover(image, 400, 300, cover_frame="polaroid")


@pytest.mark.parametrize("custom", [False, True])
def test_live_cover_matches_export_pixels(client: TestClient, uploaded_video: dict, custom: bool):
    video_id = uploaded_video["video_id"]
    options = dict(cover_filter="fuji", cover_frame="polaroid", frame_caption="旅行 2026",
                   aspect_ratio="9:16", quality="compat")
    data = base_convert_data(video_id, end_time="2.3", output_format="both", **options)
    files = {"custom_cover": ("cover.png", _striped_cover_png(), "image/png")} if custom else None
    preview = client.post("/api/cover-preview", data=data, files=files)
    assert preview.status_code == 200 and preview.headers["content-type"] == "image/jpeg"
    ref = Image.open(io.BytesIO(preview.content))
    assert ref.size == (432, 798)
    if not custom:
        assert client.get(f"/api/frame/{video_id}", params={"t": 2, **options}).content == preview.content
    response = client.post("/api/convert", data=data, files=files)
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["params"]["custom_cover"] is custom
    assert item["params"]["apply_frame_to_video"] and item["params"]["apply_filter_to_video"]
    assert item["params"].items() >= options.items()
    with zipfile.ZipFile(io.BytesIO(download(client, item["id"], "ios_zip"))) as archive:
        still = archive.read(next(name for name in archive.namelist() if name.endswith(".JPG")))
        assert extract_content_identifier(still) == item["content_id"]
    for jpeg in (still, download(client, item["id"], "android_jpg"), client.get(item["preview_url"]).content):
        assert Image.open(io.BytesIO(jpeg)).tobytes() == ref.tobytes()


@pytest.mark.parametrize("key", ["cover_filter", "cover_frame", "motion_effect"])
def test_unknown_effect_rejected(client: TestClient, uploaded_video: dict, key: str):
    video_id = uploaded_video["video_id"]
    convert(client, video_id, expected_status=400, **{key: "invalid"})
    if key != "motion_effect":
        assert client.get(f"/api/frame/{video_id}", params={key: "invalid"}).status_code == 400


def test_preview_rejects_bad_custom_cover(client: TestClient, uploaded_video: dict):
    result = client.post("/api/cover-preview", data={"video_id": uploaded_video["video_id"]},
                         files={"custom_cover": ("cover.jpg", b"not an image", "image/jpeg")})
    assert result.status_code == 400


@pytest.fixture(scope="session")
def ramp_video(client: TestClient, tmp_path_factory: pytest.TempPathFactory):
    """A rising grey ramp gives each frame a distinct, predictable brightness."""
    path = tmp_path_factory.mktemp("motion") / "ramp.mp4"
    result = run_command([
        get_ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
        "nullsrc=size=160x120:rate=20:duration=2,geq=lum=30+4*N:cb=128:cr=128",
        "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000:duration=2",
        "-c:v", "libx264", "-crf", "10", "-c:a", "aac", str(path),
    ])
    assert result.returncode == 0, result.stderr
    return upload_sample(client, path, path.name)["video_id"]


def decode_stream(path: Path, *args: str) -> bytes:
    return subprocess.run([get_ffmpeg_path(), "-v", "error", "-i", str(path), *args, "pipe:1"],
                          stdout=subprocess.PIPE, check=True, timeout=60).stdout


@pytest.mark.parametrize("frame", COVER_FRAMES)
def test_overlay_exact_alpha_window(tmp_path: Path, frame: str):
    layout = compute_frame_layout(401, 301, frame)
    assert all(n % 2 == 0 for n in layout)
    ow, oh, x, y, w, h = layout
    assert (w, h) == (400, 300)
    assert ow == w + 2 * x and oh >= h + 2 * y
    assert (x == y == 0) == (frame == "none")
    path = tmp_path / "overlay.png"
    render_frame_overlay_png(401, 301, frame, "测试", 1.25, path)
    expected = Image.new("L", (ow, oh), 255)
    expected.paste(0, (x, y, x + w, y + h))
    with Image.open(path) as mat:
        assert (mat.format, mat.mode, mat.size) == ("PNG", "RGBA", expected.size)
        assert mat.getchannel("A").tobytes() == expected.tobytes()


@pytest.fixture(scope="session")
def color_video(client: TestClient, tmp_path_factory: pytest.TempPathFactory):
    # A fixed, off-centre landmark exposes small shifts in the centre crop.
    path = tmp_path_factory.mktemp("effects") / "color.mp4"
    proc = run_command([
        get_ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
        "color=c=0xB85E35:s=322x240:r=24:d=2,drawbox=x=104:y=56:w=36:h=32:c=black:t=fill",
        "-c:v", "libx264", "-crf", "10", str(path),
    ])
    assert proc.returncode == 0, proc.stderr
    return upload_sample(client, path, path.name)["video_id"]


def first_frame(path: Path) -> Image.Image:
    png = decode_stream(path, "-an", "-frames:v", "1", "-c:v", "png", "-f", "image2pipe")
    return Image.open(io.BytesIO(png)).convert("RGB")


@pytest.mark.parametrize("frame", ["polaroid", "film", "minimal"])
def test_embedded_frame_alignment(client: TestClient, color_video: str, tmp_path: Path, frame: str):
    item = convert(client, color_video, start_time=0, end_time=1, cover_time=0,
                   cover_frame=frame, frame_caption="旅行", apply_frame_to_video=True).json()
    parts = parse_motion_photo(download(client, item["id"]))
    path = tmp_path / "framed.mp4"
    path.write_bytes(parts["mp4"])
    cover = Image.open(io.BytesIO(parts["jpeg"]))
    video = first_frame(path)
    ow, oh, x, y, w, h = compute_frame_layout(180, 240, frame)
    assert cover.size == video.size == (ow, oh) == (item["width"], item["height"])
    assert ow > w and oh > h
    for image in (cover, video):
        corner = image.getpixel((0, 0))
        if frame == "film":
            assert max(corner) < 45
            assert max(image.getpixel((i, y // 2))[0] for i in range(ow)) > 220
        else:
            assert min(corner) > 240
        # Threshold the red channel to locate all four edges to the pixel.
        red = image.getchannel("R")
        window = red.point(lambda v: 255 if 135 < v < 215 else 0)
        assert window.crop((0, y + 120, ow, y + 121)).getbbox() == (x, 0, x + w, 1)
        # Stay clear of the centred footer text and the film perforations.
        assert window.crop((x + 20, y - 2, x + 21, y + h + 2)).getbbox() == (0, 2, 1, h + 2)
        landmark = red.crop((x, y, x + w, y + h)).point(lambda v: 255 if v < 75 else 0)
        assert landmark.getbbox() == (34, 56, 70, 88)


@pytest.mark.parametrize("name", COVER_FILTERS)
def test_video_filter_presets(client: TestClient, color_video: str, tmp_path: Path, name: str):
    assert (ffmpeg_video_filter_for_cover_filter(name) is None) == (name == "none")
    item = convert(client, color_video, start_time=0, end_time=1, cover_time=0,
                   cover_filter=name, apply_filter_to_video=True).json()
    parts = parse_motion_photo(download(client, item["id"]))
    path = tmp_path / "filtered.mp4"
    path.write_bytes(parts["mp4"])
    video = first_frame(path)
    if name == "mono":
        r, g, b = video.split()
        assert ImageChops.difference(r, g).getextrema()[1] <= 2
        assert ImageChops.difference(g, b).getextrema()[1] <= 2
    else:
        still = Image.open(io.BytesIO(parts["jpeg"]))
        assert video.getpixel((90, 120)) == pytest.approx(still.getpixel((90, 120)), abs=9)


@pytest.mark.parametrize("framed,filtered", [(False, False), (False, True), (True, False)])
def test_independent_video_opt_out(client: TestClient, color_video: str, tmp_path: Path,
                                   framed: bool, filtered: bool):
    flags = dict(apply_frame_to_video=framed, apply_filter_to_video=filtered)
    item = convert(client, color_video, start_time=0, end_time=1, cover_time=0, output_format="both",
                   cover_frame="polaroid", cover_filter="mono", **flags).json()
    history = next(i for i in client.get("/api/history").json()["items"] if i["id"] == item["id"])
    assert item["params"] == history["params"]
    assert item["params"].items() >= flags.items()
    parts = parse_motion_photo(download(client, item["id"], "android_jpg"))
    with zipfile.ZipFile(io.BytesIO(download(client, item["id"], "ios_zip"))) as archive:
        ios = {Path(n).suffix: archive.read(n) for n in archive.namelist()}
    exif = piexif.load(ios[".JPG"])["Exif"]
    outer = compute_frame_layout(180, 240, "polaroid")[:2]
    assert (exif[piexif.ExifIFD.PixelXDimension], exif[piexif.ExifIFD.PixelYDimension]) == outer
    for jpeg, movie, ext in [(parts["jpeg"], parts["mp4"], "mp4"), (ios[".JPG"], ios[".MOV"], "mov")]:
        cover = Image.open(io.BytesIO(jpeg))
        assert cover.size == outer == (item["cover_width"], item["cover_height"])
        assert min(cover.getpixel((0, 0))) > 240
        assert len(set(cover.getpixel((90, 120)))) == 1
        path = tmp_path / f"clip.{ext}"
        path.write_bytes(movie)
        video = first_frame(path)
        assert video.size == (item["width"], item["height"]) == (outer if framed else (180, 240))
        assert (min(video.getpixel((0, 0))) > 240) == framed
        rgb = video.getpixel((90, 120))
        assert (max(rgb) - min(rgb) <= 2) == filtered


def test_framed_boomerang_with_audio(client: TestClient, ramp_video: str, tmp_path: Path):
    item = convert(client, ramp_video, start_time=0.5, end_time=1.25, cover_time=0.7,
                   aspect_ratio="original", cover_frame="polaroid", cover_filter="fuji",
                   motion_effect="boomerang", audio_fade=True,
                   apply_frame_to_video=True, apply_filter_to_video=True).json()
    assert item["duration"] == 1.5 and item["has_audio"] and item["params"]["audio_fade"]
    path = tmp_path / "boomerang.mp4"
    path.write_bytes(parse_motion_photo(download(client, item["id"]))["mp4"])
    decoded = ffmpeg_decode_ok(path)
    assert decoded.returncode == 0 and not decoded.stderr
    assert probe_video(path)["duration"] == pytest.approx(1.5, abs=0.04)
    frames = decode_stream(path, "-an", "-vf", "crop=80:60:24:24,scale=1:1,format=rgb24", "-f", "rawvideo")
    assert len(frames) == 30 * 3
    assert frames[0] < frames[42] and frames[0] < frames[1] < frames[2]
    assert list(frames[::3]) == pytest.approx(list(frames[::3][::-1]), abs=4)


@pytest.mark.parametrize("effect", ["normal", "reverse", "boomerang", "loop2"])
@pytest.mark.parametrize("kind,frame", [("huawei_jpg", "none"), ("ios_zip", "none"), ("ios_zip", "film")])
def test_motion_order_fades_and_duration(client: TestClient, ramp_video: str, tmp_path: Path,
                                         kind: str, frame: str, effect: str):
    item = convert(client, ramp_video, output_format=kind, aspect_ratio="original", start_time="0.5",
                   end_time="1.25", cover_time="0.7", motion_effect=effect, audio_fade="true",
                   cover_frame=frame).json()
    length = 1.5 if effect in ("loop2", "boomerang") else 0.75
    assert item["duration"] == length and item["has_audio"]
    history = next(row for row in client.get("/api/history").json()["items"] if row["id"] == item["id"])
    assert history["duration"] == length
    assert history["params"]["motion_effect"] == effect and history["params"]["audio_fade"]
    data = download(client, item["id"])
    if kind == "huawei_jpg":
        trailer = parse_huawei_trailer(data)
        assert trailer["duration_ms"] == int(length * 1000)
        assert trailer["cover_ms"] == (550 if effect == "reverse" else 200)
        path = tmp_path / "clip.mp4"
        path.write_bytes(data[trailer["mp4_start"]:-40])
    else:
        path = tmp_path / "clip.mov"
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            path.write_bytes(archive.read(next(n for n in archive.namelist() if n.endswith(".MOV"))))
        assert extract_content_identifier_from_mov(path) == item["content_id"]
    assert probe_video(path)["duration"] == pytest.approx(length, abs=0.04)
    # Sample the Y plane directly, avoiding any limited-to-full RGB expansion.
    assert first_frame(path).size == compute_frame_layout(160, 120, frame)[:2]
    frames = decode_stream(path, "-an", "-vf", "crop=160:120,extractplanes=y,scale=1:1", "-f", "rawvideo")
    forward = list(range(70, 130, 4))
    expected = {"normal": forward, "reverse": forward[::-1], "loop2": forward * 2,
                "boomerang": forward + forward[::-1]}[effect]
    assert list(frames) == pytest.approx(expected, abs=2)

    samples = array("h", decode_stream(path, "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le"))
    assert len(samples) == pytest.approx(length * 48000, abs=1024)

    def amplitude(t: float) -> float:
        center = round(t * 48000)
        return sum(abs(x) for x in samples[center - 480:center + 480]) / 960

    peak = amplitude(length / 2)
    assert peak > 1000
    fade = min(0.35, length / 3)
    for t in (0.02, fade / 2, fade):
        for position in (t, length - t):
            assert amplitude(position) / peak == pytest.approx(t / fade, abs=0.09)


def test_silent_and_muted_motion_skip_fades(client: TestClient, ramp_video: str, tmp_path: Path):
    muted = convert(client, ramp_video, end_time=1.8, cover_time=1.4, motion_effect="boomerang",
                    audio_fade=True, mute=True).json()
    assert not muted["has_audio"] and not muted["params"]["audio_fade"]
    path = tmp_path / "silent.mp4"
    path.write_bytes(parse_motion_photo(download(client, muted["id"]))["mp4"])
    assert not probe_video(path)["has_audio"]
    silent = upload_sample(client, path)
    result = convert(client, silent["video_id"], start_time=0, end_time=1, cover_time=0.5,
                     motion_effect="loop2", audio_fade=True).json()
    assert result["duration"] == 2 and not result["has_audio"] and not result["params"]["audio_fade"]


def test_download_batch(client: TestClient, ramp_video: str):
    items = [convert(client, ramp_video, end_time=1.7, cover_time=1.2, output_format=kind).json()
             for kind in ("huawei_jpg", "ios_livp", "both")]
    ids = [item["id"] for item in items]
    response = client.post("/api/download-batch", json={"item_ids": ids + ids[:1]})
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [item["files"][0]["filename"] for item in items]
        for name, key in zip(archive.namelist(), ids):
            assert archive.read(name) == download(client, key)
    assert not list(client.app.state.storage.tmp_dir.glob("batch_*"))
    assert client.post("/api/download-batch", json={"item_ids": []}).status_code == 400
    assert client.post("/api/download-batch", json={"item_ids": [ids[0], "../missing"]}).status_code == 404
    assert client.delete("/api/history/" + ids[1]).status_code == 200
    assert client.post("/api/download-batch", json={"item_ids": ids}).status_code == 404
