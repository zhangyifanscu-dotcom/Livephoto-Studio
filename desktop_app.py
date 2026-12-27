#!/usr/bin/env python3
"""Native Windows and macOS desktop entry point for LivePhoto Studio.

Architecture
------------
* The FastAPI backend (``backend.app``) runs under Uvicorn inside a managed
  daemon thread bound to ``127.0.0.1:<port>`` (default ``8765``, automatically
  falling back to ``8766..8775`` when the preferred port is occupied).
* Once ``/api/info`` answers, the local UI is shown in a native window powered
  by **pywebview** (Edge WebView2 on Windows, Cocoa/WebKit on macOS): title
  ``LivePhoto Studio — 视频转实况图``, 1280x840, minimum 960x680, custom icon.
* Closing the window stops Uvicorn cleanly, so no zombie process is left behind.

CLI
---
``--port <int>``
    Preferred listening port (default ``8765`` / ``LIVE_PHOTO_PORT``).
``--smoke-test``
    Headless self-check used to verify frozen builds: starts the server without
    a GUI, checks ``/api/info``, ``/``, FFmpeg availability + a tiny functional
    probe, and ``/api/health``, shuts everything down and exits 0 (or 1).
``--smoke-report <path>``
    Where to write the ``--smoke-test`` JSON report.  Defaults to
    ``<data dir>/smoke-test.json``.  Useful for windowed (``console=False``)
    executables whose stdout is not attached to a terminal.

Run from source::

    .venv\\Scripts\\python.exe desktop_app.py
    .venv\\Scripts\\python.exe desktop_app.py --smoke-test
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:  # allows ``python desktop_app.py`` from anywhere
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import __version__  # noqa: E402
from backend.runtime_paths import (  # noqa: E402
    get_assets_dir,
    get_bundle_dir,
    get_default_data_dir,
    is_frozen,
)

APP_TITLE = "LivePhoto Studio — 视频转实况图"
APP_NAME = "LivePhoto Studio"
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_FALLBACK_COUNT = 10  # 8765 occupied -> try 8766..8775
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 840
MIN_WINDOW_SIZE = (960, 680)
WINDOW_BACKGROUND = "#F7F6FD"
SERVER_START_TIMEOUT = 25.0
READY_TIMEOUT = 30.0

logger = logging.getLogger("livephoto.desktop")


# ---------------------------------------------------------------------------
# stdio / logging helpers (windowed PyInstaller builds have no console)
# ---------------------------------------------------------------------------


def _ensure_devnull_streams() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _attach_console_for_smoke() -> None:
    """Attach to the parent console (if any) so ``--smoke-test`` output is visible.

    PyInstaller ``console=False`` executables start with ``sys.stdout`` /
    ``sys.stderr`` set to ``None`` even when launched from a terminal.  Writing
    to ``CONOUT$`` restores console output; when that is not possible (double
    click, no parent console) we fall back to ``os.devnull`` — the JSON report
    written by ``--smoke-report`` always carries the full result.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    attached = False
    if os.name == "nt":
        try:
            import ctypes

            attached = bool(ctypes.windll.kernel32.AttachConsole(-1))  # ATTACH_PARENT_PROCESS
        except Exception:
            attached = False
    if attached:
        try:
            if sys.stdout is None:
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            if sys.stderr is None:
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            return
        except OSError:
            pass
    _ensure_devnull_streams()


def _emit(text: str) -> None:
    """Best-effort console output (never raises in windowed builds)."""
    stream = sys.stdout
    if stream is None:
        return
    try:
        stream.write(text + "\n")
        stream.flush()
    except Exception:
        pass


def configure_logging() -> Path | None:
    """Configure logging to ``<data_dir>/app.log`` (windowed-build friendly)."""
    _ensure_devnull_streams()
    log_path: Path | None = None
    handlers: list[logging.Handler] = []
    try:
        log_path = get_default_data_dir() / "app.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.RotatingFileHandler(
                log_path, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
            )
        )
    except OSError:
        log_path = None
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers or [logging.NullHandler()],
        force=True,
    )
    return log_path


def _show_error_box(title: str, text: str) -> None:
    """Show a native Windows message box (used when the GUI cannot start)."""
    if os.name != "nt":  # pragma: no cover - Windows desktop app
        _emit(f"{title}: {text}")
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR
    except Exception:
        _emit(f"{title}: {text}")


# ---------------------------------------------------------------------------
# Port selection
# ---------------------------------------------------------------------------


def is_port_listening(port: int, host: str = "127.0.0.1") -> bool:
    """Return ``True`` when something accepts TCP connections on ``host:port``."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.settimeout(0.25)
    try:
        return probe.connect_ex((host, int(port))) == 0
    except OSError:
        return False
    finally:
        probe.close()


def port_is_available(port: int) -> bool:
    """Return ``True`` when ``127.0.0.1:<port>`` can be bound right now."""
    if not isinstance(port, int) or not (1 <= port <= 65535):
        return False
    if is_port_listening(port):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # No SO_REUSEADDR: on Windows that option can allow binding to a port
        # another socket is already listening on, which would break fallback.
        sock.bind((HOST, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def candidate_ports(preferred: int) -> list[int]:
    """Preferred port followed by up to ten subsequent ports (8766..8775)."""
    ports: list[int] = []
    for offset in range(PORT_FALLBACK_COUNT + 1):
        port = int(preferred) + offset
        if 1 <= port <= 65535 and port not in ports:
            ports.append(port)
    return ports


def choose_port(preferred: int) -> int:
    """Return the first available port starting at ``preferred``."""
    for port in candidate_ports(preferred):
        if port_is_available(port):
            return port
    last = candidate_ports(preferred)[-1]
    raise RuntimeError(f"端口 {preferred}–{last} 均被占用，无法启动本地服务")


def resolve_preferred_port(cli_port: int | None) -> int:
    """Resolve the preferred port from ``--port``, environment or default."""
    if cli_port is not None:
        if not (1 <= int(cli_port) <= 65535):
            raise ValueError(f"--port 必须是 1–65535 之间的整数，收到：{cli_port}")
        return int(cli_port)
    for env_name in ("LIVE_PHOTO_PORT", "LIVEPHOTO_PORT"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            try:
                value = int(raw)
            except ValueError:
                continue
            if 1 <= value <= 65535:
                return value
    return DEFAULT_PORT


# ---------------------------------------------------------------------------
# Local HTTP helpers (never routed through system proxies)
# ---------------------------------------------------------------------------

_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get_local(url: str, timeout: float = 2.0) -> tuple[int, bytes]:
    """GET a loopback URL bypassing any HTTP(S)_PROXY configuration."""
    request = urllib.request.Request(url, headers={"User-Agent": "LivePhotoStudio-Desktop"})
    try:
        with _LOCAL_OPENER.open(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def wait_for_info(port: int, timeout: float = READY_TIMEOUT) -> dict[str, Any]:
    """Poll ``/api/info`` until the backend reports ``status: ok``."""
    deadline = time.monotonic() + float(timeout)
    url = f"http://127.0.0.1:{port}/api/info"
    last_error: str = "no response"
    while time.monotonic() < deadline:
        try:
            status, body = http_get_local(url, timeout=1.5)
            if status == 200:
                payload = json.loads(body.decode("utf-8"))
                if isinstance(payload, dict) and payload.get("status") == "ok":
                    return payload
                last_error = "unexpected /api/info payload"
            else:
                last_error = f"HTTP {status}"
        except Exception as exc:  # connection refused while uvicorn is starting
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.1)
    raise RuntimeError(f"等待本地服务就绪超时（{timeout:.0f} 秒）：{last_error}")


# ---------------------------------------------------------------------------
# Managed Uvicorn server thread
# ---------------------------------------------------------------------------


class BackendServer:
    """Uvicorn running in a daemon thread with clean start/stop semantics."""

    def __init__(self, preferred_port: int):
        self.preferred_port = int(preferred_port)
        self.port: int | None = None
        self.thread: threading.Thread | None = None
        self.server: Any = None
        self._lock = threading.Lock()

    @property
    def local_url(self) -> str:
        if self.port is None:
            raise RuntimeError("server has not been started")
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> int:
        """Start the first working port in the fallback range.  Returns the port."""
        import uvicorn

        # Importing backend.app builds the FastAPI app (data dir + storage init).
        from backend.app import app as fastapi_app

        errors: list[str] = []
        for port in candidate_ports(self.preferred_port):
            if not port_is_available(port):
                errors.append(f"{port}: 已被占用")
                continue
            config = uvicorn.Config(
                fastapi_app,
                host=HOST,
                port=port,
                log_level="warning",
                access_log=False,
                log_config=None,  # keep our windowed-safe logging configuration
                server_header=False,
                timeout_graceful_shutdown=2,
            )
            server = uvicorn.Server(config)
            crash: list[BaseException] = []

            def _run(srv: Any = server, crash_box: list[BaseException] = crash) -> None:
                try:
                    srv.run()
                except BaseException as exc:  # pragma: no cover - defensive
                    crash_box.append(exc)

            thread = threading.Thread(target=_run, name=f"livephoto-uvicorn-{port}", daemon=True)
            thread.start()

            deadline = time.monotonic() + SERVER_START_TIMEOUT
            while time.monotonic() < deadline:
                if getattr(server, "started", False):
                    break
                if not thread.is_alive():
                    break
                time.sleep(0.05)

            if getattr(server, "started", False) and thread.is_alive():
                with self._lock:
                    self.port = port
                    self.thread = thread
                    self.server = server
                logger.info("backend listening on %s:%s", HOST, port)
                return port

            # Startup failed on this port: make sure its thread is gone, then try next.
            server.should_exit = True
            thread.join(timeout=2.0)
            detail = f"{type(crash[0]).__name__}: {crash[0]}" if crash else "startup failed"
            errors.append(f"{port}: {detail}")

        raise RuntimeError("无法启动本地服务：" + "；".join(errors))

    def stop(self, timeout: float = 8.0) -> bool:
        """Ask Uvicorn to exit and wait for the thread.  Returns ``True`` if stopped."""
        with self._lock:
            server, thread = self.server, self.thread
            self.server = None
            self.thread = None
            self.port = None
        if server is None:
            return True
        server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout * 0.6)
        if thread is not None and thread.is_alive():
            server.force_exit = True
            thread.join(timeout=timeout * 0.4)
        stopped = thread is None or not thread.is_alive()
        if stopped:
            logger.info("backend server stopped cleanly")
        else:  # pragma: no cover - daemon thread exits with the process anyway
            logger.warning("backend server thread did not stop within %.1fs", timeout)
        return stopped


# ---------------------------------------------------------------------------
# Smoke test (headless verification for frozen builds / CI)
# ---------------------------------------------------------------------------


def _ffmpeg_functional_check() -> dict[str, Any]:
    """Synthesize a tiny clip with FFmpeg and probe it (end-to-end FFmpeg health)."""
    from backend.ffmpeg_utils import get_ffmpeg_info, probe_video, run_ffmpeg
    from backend.motion_photo import create_motion_photo, parse_huawei_trailer

    info = get_ffmpeg_info()
    result: dict[str, Any] = {
        "ok": False,
        "source": info.get("source"),
        "path": info.get("path"),
        "version": info.get("version"),
        "ffprobe_available": bool(info.get("ffprobe_available")),
    }
    with tempfile.TemporaryDirectory(prefix="livephoto-smoke-") as tmp:
        clip = Path(tmp) / "smoke.mp4"
        run_ffmpeg(
            [
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=160x120:rate=15:duration=0.6",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "35",
                "-pix_fmt",
                "yuv420p",
                "-c:a", "aac",
                str(clip),
            ],
            timeout=60.0,
        )
        if not clip.is_file() or clip.stat().st_size <= 0:
            raise RuntimeError("ffmpeg 未生成测试视频")
        meta = probe_video(clip)
        # Exercise the frozen Pillow font loader and bundled FFmpeg filtergraph.
        photo = Path(tmp) / "motion.jpg"
        created = create_motion_photo(
            clip, photo, start_time=0, end_time=0.6, cover_time=0.2, source_info=meta,
            output_format="huawei_jpg", motion_effect="boomerang", audio_fade=True,
            cover_filter="fuji", cover_frame="polaroid", frame_caption=f"自检 {__version__}",
        )
        data = photo.read_bytes()
        trailer = parse_huawei_trailer(data)
        if not trailer or trailer["duration_ms"] != 1200 or not created["has_audio"]:
            raise RuntimeError("动态照片自检失败")
        result["motion_duration_ms"] = trailer["duration_ms"]
        movie = Path(tmp) / "embedded.mp4"
        movie.write_bytes(data[trailer["mp4_start"]:-40])
        stream = probe_video(movie)
        from PIL import Image

        with Image.open(photo) as still:
            if still.size != (stream["width"], stream["height"]) or still.width <= meta["width"]:
                raise RuntimeError("动态相框尺寸自检失败")
            result["framed_size"] = list(still.size)
        run_ffmpeg(["-xerror", "-i", str(movie), "-f", "null", "-"], timeout=60.0)
        result["probe_method"] = meta.get("probe_method")
        result["width"] = meta.get("width")
        result["height"] = meta.get("height")
        result["duration"] = meta.get("duration")
        result["ok"] = (
            int(meta.get("width") or 0) == 160
            and int(meta.get("height") or 0) == 120
            and float(meta.get("duration") or 0) > 0
        )
    return result


def _default_report_path() -> Path:
    return get_default_data_dir() / "smoke-test.json"


def run_smoke_test(preferred_port: int, report_path: Path | None = None) -> int:
    """Headless end-to-end check; returns 0 when every check passes."""
    started = time.monotonic()
    report: dict[str, Any] = {
        "ok": False,
        "app": APP_NAME,
        "title": APP_TITLE,
        "frozen": is_frozen(),
        "bundle_dir": str(get_bundle_dir()),
        "preferred_port": int(preferred_port),
        "checks": {},
        "error": None,
    }
    lines: list[str] = []
    server = BackendServer(preferred_port)
    port: int | None = None
    try:
        port = server.start()
        report["port"] = port
        info = wait_for_info(port, timeout=READY_TIMEOUT)
        ffmpeg_info = dict(info.get("ffmpeg") or {})
        report["version"] = info.get("version")
        report["local_url"] = info.get("local_url")
        report["runtime"] = info.get("runtime") or {}

        checks: dict[str, bool] = {}
        checks["api_info"] = bool(
            info.get("status") == "ok"
            and info.get("app") == APP_NAME
            and info.get("version") == __version__
            and int(info.get("port") or 0) == port
            and info.get("local_url") == server.local_url
        )

        status, body = http_get_local(f"{server.local_url}/api/about", timeout=5.0)
        about = json.loads(body)
        checks["api_about"] = (
            status == 200 and about.get("app") == APP_NAME and about.get("version") == __version__
        )

        ffmpeg_path = Path(str(ffmpeg_info.get("path") or ""))
        checks["ffmpeg_available"] = bool(ffmpeg_info.get("path")) and ffmpeg_path.is_file() and bool(ffmpeg_info.get("version"))
        if is_frozen():
            # The frozen build must be fully self-contained (bundled ffmpeg only).
            checks["ffmpeg_bundled"] = ffmpeg_info.get("source") == "bundled"

        status, body = http_get_local(f"http://127.0.0.1:{port}/", timeout=5.0)
        html = body.decode("utf-8", errors="replace")
        checks["index_page"] = bool(
            status == 200
            and "<title>LivePhoto Studio" in html
            and 'id="convertBtn"' in html
            and 'id="checkUpdateBtn"' in html
        )

        status, body = http_get_local(f"http://127.0.0.1:{port}/api/health", timeout=5.0)
        try:
            health_payload = json.loads(body.decode("utf-8"))
        except Exception:
            health_payload = {}
        checks["health_endpoint"] = bool(status == 200 and health_payload.get("status") == "ok")

        probe = _ffmpeg_functional_check()
        checks["ffmpeg_probe"] = bool(probe.get("ok"))

        report["checks"] = checks
        report["ffmpeg"] = {
            "path": ffmpeg_info.get("path"),
            "source": ffmpeg_info.get("source"),
            "version": ffmpeg_info.get("version"),
            "ffprobe_available": bool(ffmpeg_info.get("ffprobe_available")),
            **{k: v for k, v in probe.items() if k not in {"source", "path", "version", "ffprobe_available"}},
        }
        report["ok"] = all(bool(v) for v in checks.values())

        lines.append(f"[smoke] LivePhoto Studio {report.get('version') or ''} frozen={report['frozen']}")
        lines.append(f"[smoke] server: http://127.0.0.1:{port} (preferred {preferred_port})")
        lines.append(f"[smoke] ffmpeg: {ffmpeg_info.get('source')} | {ffmpeg_info.get('path')} | {ffmpeg_info.get('version')}")
        for name, passed in checks.items():
            lines.append(f"[smoke] {'PASS' if passed else 'FAIL'} {name}")
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        logger.exception("smoke test failed")
        lines.append(f"[smoke] FAIL error: {report['error']}")
    finally:
        stopped = server.stop()
        if port is not None:
            # Give the OS a brief moment to release the listening socket.
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and is_port_listening(port):
                time.sleep(0.05)
            server_released = not is_port_listening(port)
        else:
            server_released = True
        report["server_stopped"] = bool(stopped and server_released)
        if not report["ok"] and report["server_stopped"] and not report["error"]:
            report["error"] = "server did not shut down cleanly"
        report["ok"] = bool(report["ok"] and report["server_stopped"])
        report["duration_ms"] = int(round((time.monotonic() - started) * 1000))
        report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        report["exit_code"] = 0 if report["ok"] else 1

        target = Path(report_path).expanduser() if report_path else _default_report_path()
        if not target.is_absolute():
            target = (Path.cwd() / target).resolve()
        report["report_path"] = str(target)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            report["error"] = (report["error"] + "; " if report["error"] else "") + f"写入报告失败: {exc}"
            report["exit_code"] = 1
            report["ok"] = False
        lines.append(f"[smoke] server_stopped: {'PASS' if report['server_stopped'] else 'FAIL'}")
        lines.append(f"[smoke] RESULT: {'OK' if report['ok'] else 'FAILED'} ({report['duration_ms']} ms)")
        lines.append(f"[smoke] report: {target}")
        for line in lines:
            _emit(line)
        return int(report["exit_code"])


# ---------------------------------------------------------------------------
# Native desktop window (pywebview)
# ---------------------------------------------------------------------------


def create_window(port: int) -> Any:
    """Create the pywebview window hosting the local UI."""
    import webview

    kwargs: dict[str, Any] = {
        "title": APP_TITLE,
        "url": f"http://127.0.0.1:{port}/",
        "width": WINDOW_WIDTH,
        "height": WINDOW_HEIGHT,
        "min_size": MIN_WINDOW_SIZE,
        "resizable": True,
        "background_color": WINDOW_BACKGROUND,
        "text_select": True,
    }
    return webview.create_window(**kwargs)


def run_gui(server: BackendServer) -> int:
    """Show the native window and keep the backend alive until it is closed."""
    import webview

    assert server.port is not None
    webview.settings["ALLOW_DOWNLOADS"] = True
    create_window(server.port)
    start_kwargs: dict[str, Any] = {"private_mode": True, "debug": False}
    if sys.platform == "darwin":
        # Cocoa takes its icon from the .app bundle.
        start_kwargs["gui"] = "cocoa"
    elif sys.platform == "win32":
        icon_path = get_assets_dir() / "app.ico"
        if icon_path.is_file():
            start_kwargs["icon"] = str(icon_path)
    try:
        webview.start(**start_kwargs)
    finally:
        server.stop()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="LivePhotoStudio",
        description="LivePhoto Studio — 视频转实况图（原生桌面窗口）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"首选端口（默认 {DEFAULT_PORT}；被占用时自动尝试后续 {PORT_FALLBACK_COUNT} 个端口）",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="无界面自检：启动服务并校验 /api/info、/、FFmpeg 与健康检查后退出（0=成功）",
    )
    parser.add_argument(
        "--smoke-report",
        type=Path,
        default=None,
        help="--smoke-test 的 JSON 报告输出路径（默认 <数据目录>/smoke-test.json）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "darwin":
        # Finder may supply a process serial number when launching a bundle.
        raw_argv = [arg for arg in raw_argv if not arg.startswith("-psn_")]
        if is_frozen():
            # The build machine's Python/OpenSSL CA path may not exist on a
            # user's Mac. Supply roots for urllib's GitHub update checks.
            import certifi

            os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    # Windowed (console=False) PyInstaller builds start with stdout/stderr=None.
    if "--smoke-test" in raw_argv:
        _attach_console_for_smoke()
    else:
        _ensure_devnull_streams()

    args = parse_args(raw_argv)
    try:
        preferred_port = resolve_preferred_port(args.port)
    except ValueError as exc:
        _emit(f"[LivePhoto Studio] {exc}")
        return 2

    if args.smoke_test:
        return run_smoke_test(preferred_port, args.smoke_report)

    log_path = configure_logging()
    server = BackendServer(preferred_port)
    try:
        port = server.start()
        wait_for_info(port, timeout=READY_TIMEOUT)
    except Exception as exc:
        logger.exception("failed to start backend")
        server.stop()
        _show_error_box(APP_TITLE, f"无法启动本地服务：{exc}")
        return 1

    try:
        return run_gui(server)
    except Exception as exc:
        logger.exception("desktop window failed")
        hint = ""
        if sys.platform == "win32":
            hint = "Windows 10/11 通常已自带 Microsoft Edge WebView2 运行时；如果缺失，请安装 WebView2 Runtime 后重试。\n"
        elif sys.platform == "darwin":
            hint = "请检查 macOS 的 Cocoa / WebKit 运行环境。\n"
        _show_error_box(
            APP_TITLE,
            "无法打开桌面窗口。\n\n"
            f"错误信息：{exc}\n\n"
            f"{hint}"
            f"日志文件：{log_path or get_default_data_dir() / 'app.log'}",
        )
        return 1
    finally:
        server.stop()


if __name__ == "__main__":
    raise SystemExit(main())
