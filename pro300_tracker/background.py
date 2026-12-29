"""Background monitor for Canon PPL PrintHistory and periodic SNMP polling."""

from __future__ import annotations

from datetime import date
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import DB_PATH
from .database import (
    _is_major_cleaning_event,
    _is_nozzle_check_event,
    get_full_state,
    record_snapshot,
    sync_media_profiles,
    update_settings,
)
from .ppl_watcher import default_ppl_history_dir, sync_new_ppl_prints
from .snmp_client import discover_pro300, poll_pro300


class BackgroundMonitor:
    """Low-overhead daemon monitor: 15s PPL filename check (0 XML reads when idle) & 60m SNMP poll."""

    PPL_INTERVAL_SEC = 15.0
    PPL_FOLLOWUP_SNMP_DELAY_SEC = 15.0
    SNMP_INTERVAL_SEC = 3600.0
    IDLE_CHECK_INTERVAL_SEC = 60.0

    def __init__(
        self,
        db_path: Path | str = DB_PATH,
        ppl_history_dir: Path | str | None = None,
        on_notify: Callable[[str, str], Any] | None = None,
        on_clear_idle: Callable[[], Any] | None = None,
    ) -> None:
        self.db_path = db_path
        self.ppl_history_dir = ppl_history_dir
        self.on_notify = on_notify
        self.on_clear_idle = on_clear_idle
        self._stop_event = threading.Event()
        self._poll_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._pending_snmp_at: float | None = None
        self._seen_ppl_files: set[str] | None = None
        self._last_reminder_date: str | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="PRO300BackgroundMonitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def poll_now(self) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        """Run one SNMP poll safely (discovering printer via mDNS if IP is blank)."""
        with self._poll_lock:
            try:
                state = get_full_state(db_path=self.db_path)
                target_ip = (state["settings"].get("printer_ip") or "").strip()
                if not target_ip:
                    found = discover_pro300()
                    if not found:
                        return None
                    target_ip = found["ip"]
                    update_settings(printer_ip=target_ip, db_path=self.db_path)

                try:
                    poll_data = poll_pro300(target_ip)
                except RuntimeError:
                    found = discover_pro300()
                    if not found or found["ip"] == target_ip:
                        return None
                    target_ip = found["ip"]
                    update_settings(printer_ip=target_ip, db_path=self.db_path)
                    poll_data = poll_pro300(target_ip)

                return record_snapshot(poll_data, source="snmp", db_path=self.db_path)
            except Exception:
                return None

    def _list_ppl_filenames(self) -> set[str]:
        target_dir = (
            Path(self.ppl_history_dir)
            if self.ppl_history_dir is not None
            else default_ppl_history_dir()
        )
        try:
            if not target_dir.is_dir():
                return set()
            with os.scandir(target_dir) as it:
                return {e.name for e in it if e.is_file() and e.name.lower().endswith(".xml")}
        except OSError:
            return set()

    def _sync_ppl_once(self) -> list[dict[str, Any]]:
        try:
            current_files = self._list_ppl_filenames()
            if self._seen_ppl_files is not None and current_files <= self._seen_ppl_files:
                # Zero new XML files — skip all disk reads & XML parsing
                return []
            self._seen_ppl_files = current_files
            state = get_full_state(db_path=self.db_path)
            since_iso = state["settings"].get("tracking_started_at")
            return sync_new_ppl_prints(
                history_dir=self.ppl_history_dir,
                since_iso=since_iso,
                db_path=self.db_path,
            )
        except Exception:
            return []

    def _clear_idle_safely(self) -> None:
        if self.on_clear_idle is None:
            return
        try:
            self.on_clear_idle()
        except Exception:
            pass

    @staticmethod
    def _event_resets_idle(ev: dict[str, Any]) -> bool:
        event_type = ev.get("event_type")
        if event_type in ("print", "cartridge_change"):
            return True
        if event_type == "maintenance":
            details = ev.get("details")
            if not isinstance(details, dict):
                details = {}
            if _is_nozzle_check_event(details):
                return True
            ink_delta = float(ev.get("ink_delta_pct") or 0.0)
            return _is_major_cleaning_event(ink_delta, details)
        return False

    def _poll_and_handle_events(self) -> None:
        result = self.poll_now()
        if result is not None:
            _, events = result
            if any(self._event_resets_idle(ev) for ev in events):
                self._clear_idle_safely()

    def check_idle_reminder(self) -> bool:
        """Fire optional idle print reminder notification once per day when threshold is reached."""
        if self.on_notify is None:
            return False

        today_date = date.today()
        today_str = today_date.isoformat()
        if self._last_reminder_date == today_str:
            return False

        try:
            state = get_full_state(db_path=self.db_path)
        except Exception:
            return False

        idle_info = state.get("idle_reminder")
        if isinstance(idle_info, dict):
            is_due = bool(idle_info.get("is_due"))
            idle_days = idle_info.get("idle_days")
        else:
            settings = state.get("settings") or {}
            if not settings.get("idle_reminder_enabled"):
                return False
            activity = state.get("activity_summary") or {}
            idle_days = activity.get("days_since_last_activity")
            if idle_days is None:
                idle_days = activity.get("days_since_last_print")
            if idle_days is None:
                started_at = settings.get("tracking_started_at")
                if started_at:
                    try:
                        started_date = date.fromisoformat(str(started_at).strip()[:10])
                        idle_days = max(0, (today_date - started_date).days)
                    except ValueError:
                        idle_days = None
            threshold = int(settings.get("idle_reminder_days") or 7)
            is_due = bool(idle_days is not None and idle_days >= threshold)

        if is_due and idle_days is not None:
            day_word = "day" if idle_days == 1 else "days"
            try:
                delivered = self.on_notify(
                    "Canon PRO-300 Idle Reminder",
                    f"No prints or nozzle checks logged for {idle_days} {day_word}. Consider running a quick Nozzle Check from the printer menu to help prevent heavy cleaning cycles.",
                )
            except Exception:
                return False
            if delivered is False:
                return False
            self._last_reminder_date = today_str
            return True
        return False

    def _run_loop(self) -> None:
        try:
            sync_media_profiles(db_path=self.db_path)
        except Exception:
            pass

        self._poll_and_handle_events()
        self.check_idle_reminder()
        now = time.monotonic()
        next_snmp_at = now + self.SNMP_INTERVAL_SEC
        next_idle_check_at = now + self.IDLE_CHECK_INTERVAL_SEC

        while not self._stop_event.wait(self.PPL_INTERVAL_SEC):
            new_ppl = self._sync_ppl_once()
            now = time.monotonic()
            if new_ppl:
                self._pending_snmp_at = now + self.PPL_FOLLOWUP_SNMP_DELAY_SEC
                self._clear_idle_safely()

            if self._pending_snmp_at is not None and now >= self._pending_snmp_at:
                self._pending_snmp_at = None
                self._poll_and_handle_events()
                self.check_idle_reminder()
                now = time.monotonic()
                next_snmp_at = now + self.SNMP_INTERVAL_SEC
                next_idle_check_at = now + self.IDLE_CHECK_INTERVAL_SEC
            elif now >= next_snmp_at:
                self._poll_and_handle_events()
                self.check_idle_reminder()
                now = time.monotonic()
                next_snmp_at = now + self.SNMP_INTERVAL_SEC
                next_idle_check_at = now + self.IDLE_CHECK_INTERVAL_SEC
            elif now >= next_idle_check_at:
                self.check_idle_reminder()
                next_idle_check_at = time.monotonic() + self.IDLE_CHECK_INTERVAL_SEC
