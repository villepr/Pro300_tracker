"""Unit and API tests for Windows 11 notifications and canonical idle reminder state."""

from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
from PIL import Image

from pro300_tracker.api import create_app
from pro300_tracker.background import BackgroundMonitor
from pro300_tracker.database import init_db, log_manual_print, record_snapshot
from pro300_tracker.notifications import (
    IDLE_REMINDER_TAG,
    build_toast_xml,
    ensure_notification_icon,
    notify_user,
)


def _make_levels(base: int = 50, **overrides: int) -> dict[str, int]:
    levels = {
        "MBK": base, "PBK": base, "GY": base, "C": base, "PC": base,
        "Y": base, "PM": base, "R": base, "CO": base, "M": base,
    }
    levels.update(overrides)
    return levels


class TestNotificationsModule(unittest.TestCase):
    def test_build_toast_xml_escapes_special_chars_and_handles_options(self) -> None:
        xml_with_url = build_toast_xml(
            'Print & <Check> "PRO-300"',
            "It's been 7 days & counting <now>!",
            launch_url="http://127.0.0.1:8000/?a=1&b='2'",
            action_label='Open "App" & Check',
            scenario="reminder",
        )
        root = ET.fromstring(xml_with_url)
        self.assertEqual(root.tag, "toast")
        self.assertEqual(root.attrib["activationType"], "protocol")
        self.assertEqual(root.attrib["launch"], "http://127.0.0.1:8000/?a=1&b='2'")
        self.assertEqual(root.attrib["scenario"], "reminder")

        texts = [el.text for el in root.findall(".//text")]
        self.assertEqual(
            texts,
            ['Print & <Check> "PRO-300"', "It's been 7 days & counting <now>!"],
        )
        action = root.find(".//actions/action")
        self.assertIsNotNone(action)
        assert action is not None
        self.assertEqual(action.attrib["content"], 'Open "App" & Check')
        self.assertEqual(action.attrib["arguments"], "http://127.0.0.1:8000/?a=1&b='2'")

        xml_plain = build_toast_xml("Title", "Body", launch_url=None, scenario="default")
        plain_root = ET.fromstring(xml_plain)
        self.assertNotIn("activationType", plain_root.attrib)
        self.assertNotIn("launch", plain_root.attrib)
        self.assertNotIn("scenario", plain_root.attrib)
        self.assertIsNone(plain_root.find(".//actions"))

    def test_notify_user_preference_and_fallback(self) -> None:
        fallback = MagicMock(return_value=True)
        with patch("pro300_tracker.notifications.send_windows_toast", return_value=True) as mock_toast:
            ok, method = notify_user(
                "Title",
                "Message",
                launch_url="http://127.0.0.1:8000",
                tag=IDLE_REMINDER_TAG,
                fallback_tray_notify=fallback,
            )
        self.assertEqual((ok, method), (True, "windows_toast"))
        mock_toast.assert_called_once()
        fallback.assert_not_called()

        with patch("pro300_tracker.notifications.send_windows_toast", return_value=False):
            ok, method = notify_user("Title", "Message", fallback_tray_notify=fallback)
        self.assertEqual((ok, method), (True, "tray"))
        fallback.assert_called_once_with("Title", "Message")

        failing_fallback = MagicMock(side_effect=RuntimeError("tray unavailable"))
        with patch("pro300_tracker.notifications.send_windows_toast", return_value=False):
            ok, method = notify_user("Title", "Message", fallback_tray_notify=failing_fallback)
        self.assertEqual((ok, method), (False, "none"))

        with patch("pro300_tracker.notifications.send_windows_toast", return_value=False):
            ok, method = notify_user("Title", "Message", fallback_tray_notify=None)
        self.assertEqual((ok, method), (False, "none"))

    def test_ensure_notification_icon_creates_valid_ico(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            icon_path = ensure_notification_icon(data_dir=tmpdir)
            self.assertIsNotNone(icon_path)
            assert icon_path is not None
            self.assertTrue(icon_path.is_file())
            self.assertGreater(icon_path.stat().st_size, 0)
            with Image.open(icon_path) as img:
                self.assertEqual(img.format, "ICO")


class TestIdleReminderStateAndRetries(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_notifications.db"
        self.baseline_path = Path(self._tmp.name) / "missing_baseline.json"
        init_db(db_path=self.db_path, baseline_path=self.baseline_path)
        self.app = create_app(db_path=self.db_path)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_api_state_canonical_idle_reminder_flips(self) -> None:
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        self.client.put(
            "/api/settings",
            json={
                "tracking_started_at": ten_days_ago,
                "idle_reminder_enabled": False,
                "idle_reminder_days": 5,
            },
        )
        state0 = self.client.get("/api/state").json()
        ir0 = state0["idle_reminder"]
        self.assertFalse(ir0["enabled"])
        self.assertEqual(ir0["threshold_days"], 5)
        self.assertEqual(ir0["idle_days"], 10)
        self.assertIsNone(ir0["days_since_last_print"])
        self.assertFalse(ir0["has_prints"])
        self.assertFalse(ir0["is_due"])

        # Enable reminder -> becomes due via tracking_started_at fallback
        self.client.put("/api/settings", json={"idle_reminder_enabled": True})
        state1 = self.client.get("/api/state").json()
        self.assertTrue(state1["idle_reminder"]["is_due"])

        # Log a print today -> idle_days becomes 0 and is_due flips to False
        self.client.post(
            "/api/events/manual-print",
            json={"summary": "Fresh print", "sheets": 1, "date": date.today().isoformat()},
        )
        state2 = self.client.get("/api/state").json()
        ir2 = state2["idle_reminder"]
        self.assertTrue(ir2["has_prints"])
        self.assertEqual(ir2["days_since_last_print"], 0)
        self.assertEqual(ir2["idle_days"], 0)
        self.assertFalse(ir2["is_due"])

    def test_background_monitor_retry_on_failure_and_lockout_on_success(self) -> None:
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        log_manual_print("Old print", sheets=1, date_str=ten_days_ago, db_path=self.db_path)
        self.client.put(
            "/api/settings",
            json={"idle_reminder_enabled": True, "idle_reminder_days": 5},
        )

        outcomes: list[object] = [False, RuntimeError("toast failed"), True, True]
        calls: list[tuple[str, str]] = []

        def flaky_notify(title: str, msg: str) -> bool:
            calls.append((title, msg))
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return bool(outcome)

        monitor = BackgroundMonitor(db_path=self.db_path, on_notify=flaky_notify)

        # False return does not lock out retry
        self.assertFalse(monitor.check_idle_reminder())
        self.assertIsNone(monitor._last_reminder_date)

        # Exception does not lock out retry
        self.assertFalse(monitor.check_idle_reminder())
        self.assertIsNone(monitor._last_reminder_date)

        # True locks out further same-day reminders
        self.assertTrue(monitor.check_idle_reminder())
        self.assertEqual(monitor._last_reminder_date, date.today().isoformat())
        self.assertFalse(monitor.check_idle_reminder())
        self.assertEqual(len(calls), 3)

        # Returning None (legacy callback signature) also counts as delivered
        legacy_calls: list[tuple[str, str]] = []
        legacy_monitor = BackgroundMonitor(
            db_path=self.db_path,
            on_notify=lambda t, m: legacy_calls.append((t, m)),
        )
        self.assertTrue(legacy_monitor.check_idle_reminder())
        self.assertFalse(legacy_monitor.check_idle_reminder())
        self.assertEqual(len(legacy_calls), 1)

    def test_background_monitor_clears_idle_toast_on_print(self) -> None:
        cleared: list[str] = []
        monitor = BackgroundMonitor(
            db_path=self.db_path,
            on_clear_idle=lambda: cleared.append("cleared"),
        )
        with patch.object(
            monitor,
            "poll_now",
            return_value=({"id": 2}, [{"event_type": "print", "pages_delta": 1}]),
        ):
            monitor._poll_and_handle_events()
        self.assertEqual(cleared, ["cleared"])

    def test_background_monitor_clears_idle_toast_on_major_cleaning_and_swap(self) -> None:
        cleared: list[str] = []
        monitor = BackgroundMonitor(
            db_path=self.db_path,
            on_clear_idle=lambda: cleared.append("cleared"),
        )

        # Minor 1-channel -2% cleaning does NOT clear idle toast
        with patch.object(
            monitor,
            "poll_now",
            return_value=(
                {"id": 2},
                [
                    {
                        "event_type": "maintenance",
                        "ink_delta_pct": 2.0,
                        "details": {"channel_drops_pct": {"C": 2}},
                    }
                ],
            ),
        ):
            monitor._poll_and_handle_events()
        self.assertEqual(cleared, [])

        # Multi-channel cleaning (2+ channels) DOES clear idle toast
        with patch.object(
            monitor,
            "poll_now",
            return_value=(
                {"id": 3},
                [
                    {
                        "event_type": "maintenance",
                        "ink_delta_pct": 2.0,
                        "details": {"channel_drops_pct": {"C": 1, "Y": 1}},
                    }
                ],
            ),
        ):
            monitor._poll_and_handle_events()
        self.assertEqual(len(cleared), 1)

        # Single-channel >= 5% major cleaning DOES clear idle toast
        with patch.object(
            monitor,
            "poll_now",
            return_value=(
                {"id": 4},
                [
                    {
                        "event_type": "maintenance",
                        "ink_delta_pct": 5.0,
                        "details": {"channel_drops_pct": {"MBK": 5}},
                    }
                ],
            ),
        ):
            monitor._poll_and_handle_events()
        self.assertEqual(len(cleared), 2)

        # Cartridge swap DOES clear idle toast
        with patch.object(
            monitor,
            "poll_now",
            return_value=({"id": 5}, [{"event_type": "cartridge_change", "channel": "PBK"}]),
        ):
            monitor._poll_and_handle_events()
        self.assertEqual(len(cleared), 3)

    def test_nozzle_check_endpoint_and_idle_reset(self) -> None:
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        log_manual_print("Old print", sheets=1, date_str=ten_days_ago, db_path=self.db_path)
        self.client.put(
            "/api/settings",
            json={
                "tracking_started_at": ten_days_ago,
                "idle_reminder_enabled": True,
                "idle_reminder_days": 5,
            },
        )
        state_before = self.client.get("/api/state").json()
        self.assertTrue(state_before["idle_reminder"]["is_due"])
        self.assertEqual(state_before["idle_reminder"]["idle_days"], 10)
        self.assertEqual(state_before["totals"]["logged_prints"], 1)

        # Invalid date format returns 400
        bad_res = self.client.post("/api/events/nozzle-check", json={"date": "not-a-date"})
        self.assertEqual(bad_res.status_code, 400)

        # Valid nozzle check for today resets idle reminder without incrementing logged_prints
        res = self.client.post(
            "/api/events/nozzle-check",
            json={"notes": "All bars clean"},
        )
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        event = payload["event"]
        self.assertEqual(event["event_type"], "maintenance")
        self.assertEqual(event["summary"], "Nozzle Check")
        self.assertEqual(event["ink_cost"], 0.0)
        self.assertEqual(event["paper_cost"], 0.0)
        self.assertEqual(event["total_cost"], 0.0)
        self.assertEqual(event["notes"], "All bars clean")
        self.assertTrue(event["details"]["nozzle_check"])

        state_after = payload["state"]
        self.assertEqual(state_after["totals"]["logged_prints"], 1)
        self.assertIsNotNone(state_after["activity_summary"]["last_nozzle_check_at"])
        self.assertEqual(state_after["activity_summary"]["days_since_last_nozzle_check"], 0)
        self.assertIsNone(state_after["activity_summary"]["last_cleaning_at"])
        self.assertEqual(state_after["activity_summary"]["last_activity_type"], "nozzle_check")
        self.assertEqual(state_after["activity_summary"]["days_since_last_activity"], 0)

        ir = state_after["idle_reminder"]
        self.assertEqual(ir["idle_days"], 0)
        self.assertFalse(ir["is_due"])
        self.assertTrue(ir["has_activity"])
        self.assertEqual(ir["last_activity_type"], "nozzle_check")

        # Empty body also succeeds
        res_empty = self.client.post("/api/events/nozzle-check")
        self.assertEqual(res_empty.status_code, 200)

    def test_major_vs_minor_cleaning_idle_reset(self) -> None:
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        log_manual_print("Old print", sheets=1, date_str=ten_days_ago, db_path=self.db_path)
        self.client.put(
            "/api/settings",
            json={
                "tracking_started_at": ten_days_ago,
                "idle_reminder_enabled": True,
                "idle_reminder_days": 5,
            },
        )

        record_snapshot(
            {"page_count": 100, "absorber_level": 70, "levels": _make_levels(50)},
            db_path=self.db_path,
        )
        # Single-channel -2% maintenance must NOT reset idle_days
        _, minor_evs = record_snapshot(
            {"page_count": 100, "absorber_level": 69, "levels": _make_levels(50, C=48)},
            db_path=self.db_path,
        )
        self.assertEqual(len(minor_evs), 1)
        state_minor = self.client.get("/api/state").json()
        self.assertEqual(state_minor["activity_summary"]["days_since_last_cleaning"], 0)
        self.assertEqual(state_minor["idle_reminder"]["idle_days"], 10)
        self.assertTrue(state_minor["idle_reminder"]["is_due"])

        # Multi-channel cleaning (2+ channels) DOES reset idle_days to 0 and is_due to False
        _, major_evs = record_snapshot(
            {"page_count": 100, "absorber_level": 68, "levels": _make_levels(50, C=47, Y=49)},
            db_path=self.db_path,
        )
        self.assertEqual(len(major_evs), 1)
        state_major = self.client.get("/api/state").json()
        self.assertEqual(state_major["activity_summary"]["last_activity_type"], "cleaning")
        self.assertEqual(state_major["idle_reminder"]["idle_days"], 0)
        self.assertFalse(state_major["idle_reminder"]["is_due"])

    def test_single_channel_five_pct_cleaning_resets_idle(self) -> None:
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        log_manual_print("Old print", sheets=1, date_str=ten_days_ago, db_path=self.db_path)
        self.client.put(
            "/api/settings",
            json={
                "tracking_started_at": ten_days_ago,
                "idle_reminder_enabled": True,
                "idle_reminder_days": 5,
            },
        )
        record_snapshot(
            {"page_count": 100, "absorber_level": 70, "levels": _make_levels(50)},
            db_path=self.db_path,
        )
        record_snapshot(
            {"page_count": 100, "absorber_level": 68, "levels": _make_levels(50, MBK=45)},
            db_path=self.db_path,
        )
        state = self.client.get("/api/state").json()
        self.assertEqual(state["activity_summary"]["last_activity_type"], "cleaning")
        self.assertEqual(state["idle_reminder"]["idle_days"], 0)
        self.assertFalse(state["idle_reminder"]["is_due"])

    def test_non_baseline_cartridge_swap_resets_idle(self) -> None:
        db_path = Path(self._tmp.name) / "baseline_swap.db"
        baseline_path = Path(self._tmp.name) / "baseline.json"
        today_str = date.today().isoformat()
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        baseline_path.write_text(
            json.dumps({"cartridges": {"PBK": {"last_changed": today_str}}}),
            encoding="utf-8",
        )
        init_db(db_path=db_path, baseline_path=baseline_path)
        client = TestClient(create_app(db_path=db_path))

        client.put(
            "/api/settings",
            json={
                "tracking_started_at": ten_days_ago,
                "idle_reminder_enabled": True,
                "idle_reminder_days": 5,
            },
        )
        # Baseline cartridge change must NOT reset idle timer
        state0 = client.get("/api/state").json()
        self.assertIsNone(state0["activity_summary"]["last_activity_at"])
        self.assertEqual(state0["idle_reminder"]["idle_days"], 10)
        self.assertTrue(state0["idle_reminder"]["is_due"])

        # Non-baseline manual cartridge change today resets idle_days to 0
        res = client.post(
            "/api/events/cartridge-change",
            json={"channel": "PBK", "date": today_str, "note": "Fresh tank"},
        )
        self.assertEqual(res.status_code, 200)
        ir1 = res.json()["state"]["idle_reminder"]
        self.assertEqual(ir1["idle_days"], 0)
        self.assertFalse(ir1["is_due"])
        self.assertEqual(ir1["last_activity_type"], "cartridge_change")
        self.assertTrue(ir1["has_activity"])

    def test_activity_timestamp_tie_breaking(self) -> None:
        two_days_ago = (date.today() - timedelta(days=2)).isoformat()
        self.client.post(
            "/api/events/cartridge-change",
            json={"channel": "PBK", "date": two_days_ago},
        )
        self.client.post(
            "/api/events/nozzle-check",
            json={"date": two_days_ago},
        )
        state_nc = self.client.get("/api/state").json()
        self.assertEqual(state_nc["activity_summary"]["last_activity_type"], "nozzle_check")

        self.client.post(
            "/api/events/manual-print",
            json={"summary": "Print", "sheets": 1, "date": two_days_ago},
        )
        state_pr = self.client.get("/api/state").json()
        self.assertEqual(state_pr["activity_summary"]["last_activity_type"], "print")

    def test_api_notifications_test_endpoint(self) -> None:
        with patch(
            "pro300_tracker.api.notify_user",
            return_value=(True, "windows_toast"),
        ) as mock_notify:
            res = self.client.post("/api/notifications/test")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.json(),
            {"ok": True, "method": "windows_toast", "error": None},
        )
        mock_notify.assert_called_once()
        _, kwargs = mock_notify.call_args
        self.assertEqual(kwargs["tag"], "test-notification")
        self.assertEqual(kwargs["scenario"], "default")
        self.assertTrue(str(kwargs["launch_url"]).startswith("http://"))

        with patch(
            "pro300_tracker.api.notify_user",
            return_value=(False, "none"),
        ):
            res_fail = self.client.post("/api/notifications/test")
        self.assertEqual(res_fail.status_code, 200)
        self.assertFalse(res_fail.json()["ok"])
        self.assertEqual(res_fail.json()["method"], "none")
        self.assertIsNotNone(res_fail.json()["error"])


if __name__ == "__main__":
    unittest.main()
