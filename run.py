"""Launcher for the Canon PRO-300 Ink & Cost Tracker desktop/web app."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from pro300_tracker.api import app

HOST = "127.0.0.1"
DEFAULT_PORT = 8730


def _ensure_stdio() -> None:
    """Ensure stdout/stderr are valid streams when launched under pythonw.exe."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _pick_port(preferred: int = DEFAULT_PORT) -> int:
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    return preferred


def wait_for_server(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            if sock.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.1)
    return False


def _find_edge_executable() -> str | None:
    for name in ("msedge", "msedge.exe"):
        found = shutil.which(name)
        if found:
            return found

    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Microsoft/Edge/Application/msedge.exe",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def open_app_window(url: str, force_browser: bool = False) -> None:
    """Open the tracker UI in Microsoft Edge --app mode, falling back to default browser."""
    if not force_browser:
        edge = _find_edge_executable()
        if edge:
            try:
                subprocess.Popen([edge, f"--app={url}"])
                return
            except OSError:
                pass
    webbrowser.open(url)


def main() -> None:
    _ensure_stdio()

    parser = argparse.ArgumentParser(description="Canon PRO-300 Ink & Cost Tracker")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Preferred local port (default: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Start server only without opening a window or browser",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Open in the default web browser instead of app window",
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="Run with background monitor and Windows system tray icon",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="Disable automatic tray mode when running as a packaged executable",
    )
    args = parser.parse_args()

    if getattr(sys, "frozen", False) and not args.no_tray and not args.browser:
        args.tray = True

    port = _pick_port(args.port)
    url = f"http://{HOST}:{port}"

    if args.tray:
        from pro300_tracker.tray import run_tray_app

        run_tray_app(
            port=port,
            open_on_start=not args.no_open,
            host=HOST,
            wait_for_server_fn=wait_for_server,
            open_app_window_fn=open_app_window,
        )
        return

    if not args.no_open and not args.browser:
        try:
            import webview  # type: ignore[import-not-found]
        except ImportError:
            webview = None

        if webview is not None:
            config = uvicorn.Config(app, host=HOST, port=port, log_level="warning")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            wait_for_server(HOST, port)
            webview.create_window(
                "Canon PRO-300 Tracker",
                url,
                width=1240,
                height=840,
                min_size=(900, 620),
            )
            webview.start()
            server.should_exit = True
            thread.join(timeout=3.0)
            return

    if not args.no_open:
        def _launch_when_ready() -> None:
            if wait_for_server(HOST, port):
                open_app_window(url, force_browser=args.browser)

        threading.Thread(target=_launch_when_ready, daemon=True).start()

    print(f"Canon PRO-300 Tracker running at {url} (Ctrl+C to stop)")
    try:
        uvicorn.run(app, host=HOST, port=port, log_level="info")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
