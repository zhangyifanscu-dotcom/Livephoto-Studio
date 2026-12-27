#!/usr/bin/env python3
"""Bootstrap + launcher used by ``run.bat``.

The batch file only locates a system Python; this script then:
  1. creates/uses ``.venv`` inside the project,
  2. installs ``requirements.txt`` when needed (tracked by a hash marker),
  3. prints the local URL,
  4. opens the browser and starts Uvicorn on ``127.0.0.1:8765``.

It intentionally uses only the standard library until it re-executes itself
with the virtual environment's interpreter.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
DEPS_MARKER = VENV_DIR / ".deps.sha256"
DEFAULT_PORT = 8765
HOST = "127.0.0.1"


def resolve_port(cli_port: int | None) -> int:
    if cli_port:
        return cli_port
    raw = os.environ.get("LIVE_PHOTO_PORT", "").strip()
    if raw:
        try:
            value = int(raw)
            if 1 <= value <= 65535:
                return value
        except ValueError:
            pass
    return DEFAULT_PORT


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def requirements_hash() -> str:
    return hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()


def deps_up_to_date() -> bool:
    try:
        return DEPS_MARKER.read_text(encoding="utf-8").strip() == requirements_hash()
    except OSError:
        return False


def ensure_environment() -> int:
    """Create .venv and install requirements if needed. Returns 0 on success."""
    print()
    print("============================================")
    print("  LivePhoto Studio - 视频转实况图")
    print("============================================")
    print()

    py = venv_python()
    if not py.is_file():
        print("[1/3] 未检测到本地虚拟环境，正在创建 .venv ...")
        proc = subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)])
        if proc.returncode != 0 or not py.is_file():
            print("[错误] 创建虚拟环境失败。请删除项目目录下的 .venv 文件夹后重试。")
            return 1
        print("      虚拟环境创建完成。")
    else:
        print("[1/3] 本地虚拟环境已就绪。")

    if not deps_up_to_date():
        print("[2/3] 正在安装依赖（首次运行需要几分钟，请保持网络畅通）...")
        proc = subprocess.run(
            [
                str(py),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-r",
                str(REQUIREMENTS),
            ]
        )
        if proc.returncode != 0:
            print("[错误] 依赖安装失败。请检查网络连接后重新运行 run.bat。")
            return 1
        DEPS_MARKER.write_text(requirements_hash(), encoding="utf-8")
        print("      依赖安装完成。")
    else:
        print("[2/3] 依赖已就绪。")
    print("[3/3] 正在启动服务 ...")
    print()
    return 0


def port_is_free(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((HOST, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def open_browser_later(url: str) -> None:
    time.sleep(1.8)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def serve(port: int, no_browser: bool) -> int:
    os.chdir(ROOT)
    os.environ["LIVE_PHOTO_PORT"] = str(port)

    if not port_is_free(port):
        print(f"[错误] 端口 {port} 已被占用。请关闭占用该端口的程序（可能已经开着一个 LivePhoto Studio），然后重试。")
        return 1

    try:
        import uvicorn
    except Exception as exc:  # pragma: no cover - depends on local environment
        print(f"[错误] 无法加载依赖：{exc}")
        print("请删除项目目录下的 .venv 文件夹后重新运行 run.bat。")
        return 1

    local_url = f"http://{HOST}:{port}/"

    print("=" * 56)
    print("  LivePhoto Studio 已启动")
    print("=" * 56)
    print(f"  本机访问:  {local_url}")
    print("  保持此窗口开启；按 Ctrl+C 停止服务。")
    print("=" * 56)
    print()

    if not no_browser:
        threading.Thread(target=open_browser_later, args=(local_url,), daemon=True).start()

    try:
        uvicorn.run("backend.app:app", host=HOST, port=port, log_level="info")
    except KeyboardInterrupt:
        pass
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if code not in (0, None):
            print(f"[错误] 服务启动失败（退出码 {code}）。请查看上方日志；常见原因是端口 {port} 被占用。")
            return code
    except Exception as exc:
        print(f"[错误] 服务启动失败：{exc}")
        return 1
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=None)
    args, _unknown = parser.parse_known_args()

    if args.serve:
        port = resolve_port(args.port)
        return serve(port, args.no_browser)

    if sys.version_info < (3, 10):
        print("[错误] 需要 Python 3.10 或更高版本（推荐 Python 3.12）。")
        return 1

    code = ensure_environment()
    if code != 0:
        return code

    py = venv_python()
    port = resolve_port(args.port)
    command = [str(py), str(Path(__file__).resolve()), "--serve", "--port", str(port)]
    if args.no_browser:
        command.append("--no-browser")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    try:
        proc = subprocess.run(command, cwd=str(ROOT), env=env)
    except KeyboardInterrupt:
        return 0
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
