"""Read public GitHub release metadata without downloading or executing files."""

from __future__ import annotations

import json
import platform
import re
import sys
import urllib.error
import urllib.request
from http.client import HTTPException
from typing import Any
from urllib.parse import urlsplit

REPO = "zhangyifanscu-dotcom/Livephoto-Studio"
REPO_URL = f"https://github.com/{REPO}"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
_GITHUB_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
_SEMVER = re.compile(
    r"[vV]?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*))?"
    r"(?:\+[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?", re.ASCII
)


def parse_version(version: str) -> tuple:
    """Return a SemVer comparison key, ignoring the tag prefix and build metadata."""
    match = _SEMVER.fullmatch(version.strip())
    if not match:
        raise ValueError("Invalid semantic version")
    major, minor, patch, prerelease = match.groups()
    # Stable releases follow all prereleases. Numeric identifiers sort before text.
    identifiers = []
    if prerelease:
        for part in prerelease.split("."):
            if part.isdigit() and len(part) > 1 and part.startswith("0"):
                raise ValueError("Invalid numeric prerelease identifier")
            identifiers.append((0, int(part)) if part.isdigit() else (1, part))
    return int(major), int(minor), int(patch), prerelease is None, tuple(identifiers)


def is_allowed_github_url(url: str) -> bool:
    """Require an exact HTTPS authority, excluding credentials and custom ports."""
    if not url or re.search(r'[\s\x00-\x1f\x7f\\"]', url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() in _GITHUB_HOSTS


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _select_asset(assets: Any, platform_name: str, machine: str) -> dict:
    if not isinstance(assets, list):
        return {}
    arch = machine.lower()
    arch = {"aarch64": "arm64", "amd64": "x86_64", "x64": "x86_64"}.get(arch, arch)
    fallback = {}
    mac_zip = {}
    for asset in assets:
        if not isinstance(asset, dict) or not is_allowed_github_url(_text(asset.get("browser_download_url"))):
            continue
        name = _text(asset.get("name")).lower()
        if platform_name == "win32" and name.endswith(".exe"):
            if "setup" in name:
                return asset
            fallback = fallback or asset
        elif platform_name == "darwin":
            if name.endswith(".dmg"):
                if arch and arch in name:
                    return asset
                fallback = fallback or asset
            elif name.endswith(".zip") and re.search(r"macos|darwin|osx|(?:^|[^a-z])mac[^a-z]", name):
                mac_zip = mac_zip or asset
    return fallback or mac_zip


def check_github_update(
    current_version: str,
    timeout: float = 6.0,
    platform_name: str | None = None,
    machine: str | None = None,
) -> dict[str, Any]:
    result = {
        "status": "error",
        "current_version": current_version,
        "latest_version": "",
        "has_update": False,
        "release_name": "",
        "release_notes": "",
        "download_url": "",
        "asset_name": "",
        "asset_size": 0,
        "release_url": "",
        "repo_url": REPO_URL,
        "published_at": "",
        "message": "暂时无法连接 GitHub，请检查网络后重试。",
    }
    request = urllib.request.Request(LATEST_RELEASE_API, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"LivePhotoStudio/{current_version}",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            release = json.load(response)
        if not isinstance(release, dict):
            raise ValueError("Invalid release payload")
        tag = _text(release.get("tag_name"))
        newer = parse_version(tag) > parse_version(current_version)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            result.update(status="up_to_date", latest_version=current_version,
                          message="当前已是最新版本（暂未发布线上新版本）")
        else:
            result["message"] = f"GitHub 暂时无法提供版本信息（HTTP {exc.code}），请稍后重试。"
        exc.close()
        return result
    except (OSError, HTTPException):
        return result
    except (ValueError, RecursionError):
        result["message"] = "无法读取 GitHub 版本信息，请前往项目页面查看。"
        return result

    latest = tag.lstrip("vV")
    release_url = _text(release.get("html_url"))
    if not is_allowed_github_url(release_url):
        release_url = f"{REPO_URL}/releases/latest"
    asset = _select_asset(release.get("assets"), platform_name or sys.platform, machine or platform.machine())
    size = asset.get("size")
    result.update(
        status="update_available" if newer else "up_to_date",
        latest_version=latest,
        has_update=newer,
        release_name=_text(release.get("name")) or tag,
        release_notes=_text(release.get("body")),
        download_url=_text(asset.get("browser_download_url")) or release_url,
        asset_name=_text(asset.get("name")),
        asset_size=size if isinstance(size, int) and size > 0 else 0,
        release_url=release_url,
        published_at=_text(release.get("published_at")),
        message=f"发现新版本 v{latest}" if newer else "已是最新版本",
    )
    return result
