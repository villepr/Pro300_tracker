"""Windows 11 native Toast Notification helpers (stdlib + PIL only)."""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as _sax_escape

from PIL import Image, ImageDraw

from .config import BASE_DIR, BUNDLE_DIR, DATA_DIR

try:
    import winreg
except ImportError:  # Non-Windows fallback
    winreg = None  # type: ignore[assignment]

APP_USER_MODEL_ID = "CanonPRO300Tracker"
APP_DISPLAY_NAME = "Canon PRO-300 Tracker"
TOAST_GROUP = "pro300-tracker"
IDLE_REMINDER_TAG = "idle-reminder"


def _xml_escape(value: str) -> str:
    return _sax_escape(str(value), {'"': "&quot;", "'": "&apos;"})


def _sanitize_tag_or_group(value: str, fallback: str = "") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", str(value))
    return cleaned or fallback


def _sanitize_aumid(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "", str(value))
    return cleaned or APP_USER_MODEL_ID


def _render_icon_image() -> Image.Image:
    """Render a 64x64 PRO-300 icon matching the system tray icon."""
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


def ensure_notification_icon(data_dir: Path | str = DATA_DIR) -> Path | None:
    """Ensure a multi-size .ico exists in data_dir for Windows toast notifications."""
    try:
        target = Path(data_dir) / "pro300_tracker.ico"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            return target

        for candidate in (
            BASE_DIR / "assets" / "pro300_tracker.ico",
            BUNDLE_DIR / "assets" / "pro300_tracker.ico",
        ):
            if candidate.is_file():
                shutil.copyfile(candidate, target)
                return target

        img = _render_icon_image()
        img.save(
            target,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (64, 64)],
        )
        return target
    except Exception:
        return None


def register_windows_aumid(
    aumid: str = APP_USER_MODEL_ID,
    display_name: str = APP_DISPLAY_NAME,
    icon_path: Path | None = None,
) -> bool:
    """Register HKCU AppUserModelId metadata so Windows displays app name and icon."""
    if winreg is None:
        return False

    safe_aumid = _sanitize_aumid(aumid)
    resolved_icon = icon_path if icon_path is not None else ensure_notification_icon()
    reg_path = rf"Software\Classes\AppUserModelId\{safe_aumid}"

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display_name)
            winreg.SetValueEx(key, "IconBackgroundColor", 0, winreg.REG_SZ, "FF18181B")
            if resolved_icon is not None and Path(resolved_icon).is_file():
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(resolved_icon))
        return True
    except OSError:
        return False


def build_toast_xml(
    title: str,
    message: str,
    *,
    launch_url: str | None = None,
    action_label: str = "Open PRO-300 Tracker",
    scenario: str = "reminder",
) -> str:
    """Build an escaped Windows ToastGeneric XML payload."""
    attrs: list[str] = []
    escaped_url = _xml_escape(launch_url) if launch_url else ""
    if escaped_url:
        attrs.append('activationType="protocol"')
        attrs.append(f'launch="{escaped_url}"')
    if scenario and scenario != "default":
        attrs.append(f'scenario="{_xml_escape(scenario)}"')

    attr_str = f" {' '.join(attrs)}" if attrs else ""
    actions_xml = ""
    if escaped_url:
        actions_xml = (
            "<actions>"
            f'<action content="{_xml_escape(action_label)}" '
            f'activationType="protocol" arguments="{escaped_url}" />'
            "</actions>"
        )

    return (
        f"<toast{attr_str}>"
        '<visual><binding template="ToastGeneric">'
        f"<text>{_xml_escape(title)}</text>"
        f"<text>{_xml_escape(message)}</text>"
        "</binding></visual>"
        f"{actions_xml}"
        "</toast>"
    )


def _run_powershell_encoded(script: str, timeout: float) -> bool:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def send_windows_toast(
    title: str,
    message: str,
    *,
    launch_url: str | None = None,
    tag: str | None = None,
    group: str = TOAST_GROUP,
    scenario: str = "reminder",
    aumid: str = APP_USER_MODEL_ID,
    timeout: float = 15.0,
) -> bool:
    """Send a native Windows 11 Toast notification via WinRT in hidden PowerShell."""
    if sys.platform != "win32":
        return False

    safe_aumid = _sanitize_aumid(aumid)
    register_windows_aumid(aumid=safe_aumid)

    xml_str = build_toast_xml(
        title,
        message,
        launch_url=launch_url,
        scenario=scenario,
    )
    xml_b64 = base64.b64encode(xml_str.encode("utf-8")).decode("ascii")

    safe_tag = _sanitize_tag_or_group(tag) if tag else ""
    safe_group = _sanitize_tag_or_group(group, fallback=TOAST_GROUP)
    tag_lines = ""
    if safe_tag:
        tag_lines = (
            f"$toast.Tag = '{safe_tag}'\n"
            f"$toast.Group = '{safe_group}'\n"
        )

    ps_script = (
        "$ProgressPreference = 'SilentlyContinue'\n"
        "$ErrorActionPreference = 'Stop'\n"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        f"$xmlText = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{xml_b64}'))\n"
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        "$xml.LoadXml($xmlText)\n"
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml\n"
        f"{tag_lines}"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{safe_aumid}').Show($toast)\n"
    )
    return _run_powershell_encoded(ps_script, timeout=timeout)


def clear_windows_toast(
    tag: str = IDLE_REMINDER_TAG,
    group: str = TOAST_GROUP,
    aumid: str = APP_USER_MODEL_ID,
    timeout: float = 10.0,
) -> bool:
    """Best-effort removal of a previously delivered toast from Notification Center."""
    if sys.platform != "win32":
        return False

    safe_tag = _sanitize_tag_or_group(tag)
    safe_group = _sanitize_tag_or_group(group, fallback=TOAST_GROUP)
    safe_aumid = _sanitize_aumid(aumid)
    if not safe_tag:
        return False

    ps_script = (
        "$ProgressPreference = 'SilentlyContinue'\n"
        "$ErrorActionPreference = 'Stop'\n"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::History.Remove('{safe_tag}', '{safe_group}', '{safe_aumid}')\n"
    )
    return _run_powershell_encoded(ps_script, timeout=timeout)


def notify_user(
    title: str,
    message: str,
    *,
    launch_url: str | None = None,
    tag: str | None = None,
    scenario: str = "reminder",
    fallback_tray_notify: Callable[[str, str], bool] | None = None,
) -> tuple[bool, str]:
    """Send a notification via native Windows Toast, falling back to pystray balloon."""
    if send_windows_toast(
        title,
        message,
        launch_url=launch_url,
        tag=tag,
        scenario=scenario,
    ):
        return True, "windows_toast"

    if fallback_tray_notify is not None:
        try:
            if fallback_tray_notify(title, message):
                return True, "tray"
        except Exception:
            pass

    return False, "none"
