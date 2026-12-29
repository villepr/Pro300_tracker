"""Windowless Windows system tray daemon and autostart helpers for Canon PRO-300."""

from __future__ import annotations

import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable

import pystray
import uvicorn
from PIL import Image, ImageDraw

from .api import app
from .background import BackgroundMonitor
from .config import BASE_DIR, DB_PATH, IS_FROZEN
from .notifications import (
    IDLE_REMINDER_TAG,
    clear_windows_toast,
    notify_user,
    register_windows_aumid,
)

try:
    import winreg
except ImportError:  # Non-Windows fallback
    winreg = None  # type: ignore[assignment]

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "PRO300Tracker"


def create_tray_icon_image() -> Image.Image:
    """Generate a crisp 64x64 PRO-300 tray icon with 5 color ink bars."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2, 2, 61, 61), radius=12, fill="#18181b")

    bar_colors = ("#009fe3", "#d81b7a", "#f2c900", "#d92b2b", "#e4e4e7")
    bar_width = 7
    gap = 3
    start_x = 9
    for idx, color in enumerate(bar_colors):
        x0 = start_x + idx * (bar_width + gap)
        x1 = x0 + bar_width
        draw.rounded_rectangle((x0, 14, x1, 50), radius=3, fill=color)

    return img


def is_autostart_enabled() -> bool:
    """Return True if PRO300Tracker is registered in HKCU Run."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart(enabled: bool, script_dir: Path | None = None) -> bool:
    """Enable or disable Windows startup entry for windowless tray mode."""
    if winreg is None:
        return False

    if IS_FROZEN:
        command = f'"{Path(sys.executable).resolve()}" --tray --no-open'
    else:
        base_dir = Path(script_dir) if script_dir is not None else BASE_DIR
        venv_pythonw = base_dir / ".venv" / "Scripts" / "pythonw.exe"
        if venv_pythonw.is_file():
            pythonw_path = venv_pythonw
        else:
            pythonw_path = Path(sys.executable).with_name("pythonw.exe")
            if not pythonw_path.is_file():
                pythonw_path = Path(sys.executable)

        run_py = base_dir / "run.py"
        command = f'"{pythonw_path}" "{run_py}" --tray --no-open'

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def toggle_autostart(
    icon: Any | None = None,
    script_dir: Path | None = None,
    on_error: Callable[[str, str], Any] | None = None,
) -> bool:
    """Toggle Windows startup entry and refresh the tray menu checkmark."""
    ok = set_autostart(not is_autostart_enabled(), script_dir=script_dir)
    if icon is not None:
        icon.update_menu()
    if not ok and on_error is not None:
        on_error("Canon PRO-300 Tracker", "Could not update Start with Windows setting.")
    return ok


def _default_wait_for_server(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            if sock.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.1)
    return False


def _default_open_app_window(url: str, force_browser: bool = False) -> None:
    webbrowser.open(url)


def run_tray_app(
    port: int,
    open_on_start: bool = True,
    host: str = "127.0.0.1",
    wait_for_server_fn: Callable[[str, int], bool] | None = None,
    open_app_window_fn: Callable[[str, bool], None] | None = None,
) -> None:
    """Run FastAPI server, BackgroundMonitor, and pystray icon in windowless tray mode."""
    wait_fn = wait_for_server_fn or _default_wait_for_server
    open_fn = open_app_window_fn or _default_open_app_window

    url = f"http://{host}:{port}"
    log_cfg: dict[str, Any] | None = None if sys.stderr is None else uvicorn.config.LOGGING_CONFIG
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        log_config=log_cfg,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    wait_fn(host, port)

    icon_ready = threading.Event()
    icon_holder: dict[str, pystray.Icon | None] = {"icon": None}

    def _fallback_pystray_notify(title: str, message: str) -> bool:
        tray_icon = icon_holder["icon"]
        if tray_icon is None or not icon_ready.is_set():
            return False
        try:
            if not getattr(tray_icon, "visible", True):
                return False
            tray_icon.notify(message, title)
            return True
        except Exception:
            return False

    def _tray_notify(title: str, message: str) -> bool:
        is_idle = "idle reminder" in title.lower()
        ok, _ = notify_user(
            title,
            message,
            launch_url=url,
            tag=IDLE_REMINDER_TAG if is_idle else None,
            scenario="reminder" if is_idle else "default",
            fallback_tray_notify=_fallback_pystray_notify,
        )
        return ok

    monitor = BackgroundMonitor(
        db_path=DB_PATH,
        on_notify=_tray_notify,
        on_clear_idle=lambda: clear_windows_toast(IDLE_REMINDER_TAG),
    )

    def _on_open(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        open_fn(url, False)

    def _on_poll(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        threading.Thread(target=monitor.poll_now, daemon=True).start()

    def _on_toggle_autostart(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        toggle_autostart(icon=icon, script_dir=BASE_DIR, on_error=_tray_notify)

    def _on_quit(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        monitor.stop()
        server.should_exit = True
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open PRO-300 Tracker", _on_open, default=True),
        pystray.MenuItem("Poll Printer Now", _on_poll),
        pystray.MenuItem(
            "Start with Windows",
            _on_toggle_autostart,
            checked=lambda item: is_autostart_enabled(),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", _on_quit),
    )

    icon = pystray.Icon(
        "pro300_tracker",
        create_tray_icon_image(),
        "Canon PRO-300 Tracker",
        menu=menu,
    )
    icon_holder["icon"] = icon

    def _setup(tray_icon: pystray.Icon) -> None:
        tray_icon.visible = True
        icon_ready.set()
        try:
            register_windows_aumid()
        except Exception:
            pass
        monitor.start()
        if open_on_start:
            open_fn(url, False)

    try:
        icon.run(setup=_setup)
    finally:
        monitor.stop()
        server.should_exit = True
        server_thread.join(timeout=3.0)
