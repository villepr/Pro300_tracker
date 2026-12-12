"""Core unit and FastAPI integration tests for Canon PRO-300 Tracker."""

from datetime import date, timedelta
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from pro300_tracker.api import create_app
from pro300_tracker.background import BackgroundMonitor
from pro300_tracker.database import (
    get_full_state,
    init_db,
    list_events,
    log_manual_print,
    record_snapshot,
)


def make_levels(base=50, **overrides):
    levels = {
        "MBK": base, "PBK": base, "GY": base, "C": base, "PC": base,
        "Y": base, "PM": base, "R": base, "CO": base, "M": base,
    }
    levels.update(overrides)
    return levels


class TestPRO300Tracker(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_tracker.db"
        self.baseline_path = Path(self._tmp.name) / "baseline_cartridge_changes.json"
        self.baseline_path.write_text(
            json.dumps(
                {
                    "cartridges": {
                        "GY": {"last_changed": "2025-03-11"},
                        "C": {"last_changed": "2025-03-11"},
                        "PM": {"last_changed": "2025-03-11"},
                        "M": {"last_changed": "2025-03-11"},
                        "MBK": {"last_changed": "2026-02-22"},
                        "PBK": {"last_changed": "2026-02-22"},
                        "PC": {"last_changed": "2026-02-22"},
                        "Y": {"last_changed": "2026-02-22"},
                        "R": {"last_changed": "2026-02-22"},
                        "CO": {"last_changed": "2026-02-22"},
                    }
                }
            ),
            encoding="utf-8",
        )
        init_db(db_path=self.db_path, baseline_path=self.baseline_path)
        self.app = create_app(db_path=self.db_path)
        self.client = TestClient(self.app)

    def tearDown(self):
        self._tmp.cleanup()

    def test_baseline_seeding_and_defaults(self):
        state = get_full_state(db_path=self.db_path)
        self.assertEqual(len(state["cartridges"]), 10)
        by_ch = {c["channel"]: c for c in state["cartridges"]}
        for ch in ("GY", "C", "PM", "M"):
            self.assertEqual(by_ch[ch]["last_changed"], "2025-03-11")
        for ch in ("MBK", "PBK", "PC", "Y", "R", "CO"):
            self.assertEqual(by_ch[ch]["last_changed"], "2026-02-22")
        self.assertGreaterEqual(len(state["papers"]), 10)

    def test_snapshot_deltas_print_maintenance_and_swap(self):
        # 1. Initial baseline snapshot (no prior snapshot -> no delta events)
        _, ev0 = record_snapshot(
            {"page_count": 85, "absorber_level": 71, "levels": make_levels(50, PBK=15)},
            db_path=self.db_path,
        )
        self.assertEqual(ev0, [])

        # 2. Active print: page count increases 85 -> 87, MBK drops 50 -> 45 (5% of €20 = €1.00)
        _, ev1 = record_snapshot(
            {"page_count": 87, "absorber_level": 71, "levels": make_levels(50, PBK=15, MBK=45)},
            db_path=self.db_path,
        )
        self.assertEqual(len(ev1), 1)
        self.assertEqual(ev1[0]["event_type"], "print")
        self.assertEqual(ev1[0]["pages_delta"], 2)
        self.assertAlmostEqual(ev1[0]["ink_cost"], 1.0, places=2)

        # 3. Idle maintenance: page count flat at 87, C and Y drop 2% each (4% of €20 = €0.80)
        _, ev2 = record_snapshot(
            {"page_count": 87, "absorber_level": 70, "levels": make_levels(50, PBK=15, MBK=45, C=48, Y=48)},
            db_path=self.db_path,
        )
        self.assertEqual(len(ev2), 1)
        self.assertEqual(ev2[0]["event_type"], "maintenance")
        self.assertAlmostEqual(ev2[0]["ink_cost"], 0.80, places=2)

        # 4. Cartridge swap: PBK jumps 15 -> 100
        _, ev3 = record_snapshot(
            {"page_count": 87, "absorber_level": 70, "levels": make_levels(50, PBK=100, MBK=45, C=48, Y=48)},
            db_path=self.db_path,
        )
        swaps = [e for e in ev3 if e["event_type"] == "cartridge_change"]
        self.assertEqual(len(swaps), 1)
        self.assertEqual(swaps[0]["channel"], "PBK")
        self.assertAlmostEqual(swaps[0]["ink_cost"], 20.0, places=2)

    def test_per_tank_price_immutability_and_api_flows(self):
        # Static UI served
        r_index = self.client.get("/")
        self.assertEqual(r_index.status_code, 200)
        self.assertIn("PRO-300", r_index.text)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

        # Log first PBK swap at €18.50 (multipack)
        r1 = self.client.post(
            "/api/events/cartridge-change",
            json={"channel": "PBK", "date": "2026-12-01", "unit_price": 18.50, "note": "10-pack @ €185"},
        )
        self.assertEqual(r1.status_code, 200)
        first_swap_id = r1.json()["event"]["id"]

        # Log second PBK swap later at €22.00 — must NOT change first swap's €18.50
        r2 = self.client.post(
            "/api/events/cartridge-change",
            json={"channel": "PBK", "date": "2026-12-12", "unit_price": 22.00, "note": "Single tank"},
        )
        self.assertEqual(r2.status_code, 200)
        second_swap_id = r2.json()["event"]["id"]

        # Edit second swap inline via PATCH -> €19.25 (updates active PBK tank price too)
        r_patch = self.client.patch(
            f"/api/events/{second_swap_id}",
            json={"ink_cost": 19.25, "update_active_tank_price": True},
        )
        self.assertEqual(r_patch.status_code, 200)

        events = {e["id"]: e for e in list_events(db_path=self.db_path)}
        self.assertAlmostEqual(events[first_swap_id]["ink_cost"], 18.50, places=2)
        self.assertAlmostEqual(events[second_swap_id]["ink_cost"], 19.25, places=2)

        state = self.client.get("/api/state").json()
        pbk = next(c for c in state["cartridges"] if c["channel"] == "PBK")
        self.assertAlmostEqual(pbk["unit_price"], 19.25, places=2)

        # Manual print + paper cost (Custom Paper A3 @ €5.00 x 2 = €10.00)
        custom_a3 = next(
            p for p in state["papers"] if "Custom Paper" in p["paper_type"] and p["paper_size"] == "A3"
        )
        self.assertAlmostEqual(custom_a3["price_per_sheet"], 5.00, places=2)
        rp = self.client.post(
            "/api/events/manual-print",
            json={"summary": "Athens Landscape A3", "paper_id": custom_a3["id"], "sheets": 2},
        )
        self.assertEqual(rp.status_code, 200)
        self.assertAlmostEqual(rp.json()["event"]["paper_cost"], 10.00, places=2)

        # Mocked /api/poll with blank IP -> auto-discovers via mDNS, saves IP, and polls
        with (
            patch(
                "pro300_tracker.api.discover_pro300",
                return_value={"ip": "192.0.2.10", "model": "Canon PRO-300 series"},
            ) as mock_disc,
            patch(
                "pro300_tracker.api.poll_pro300",
                return_value={
                    "ip": "192.0.2.10",
                    "model": "Canon PRO-300 series /P",
                    "page_count": 85,
                    "absorber_level": 71,
                    "levels": make_levels(30),
                },
            ),
        ):
            r_poll = self.client.post("/api/poll")
            self.assertEqual(r_poll.status_code, 200)
            self.assertTrue(r_poll.json()["ok"])
            mock_disc.assert_called_once()
            self.assertEqual(r_poll.json()["state"]["settings"]["printer_ip"], "192.0.2.10")
            self.assertEqual(r_poll.json()["snapshot"]["page_count"], 85)

        # CSV export
        r_csv = self.client.get("/api/export/events.csv")
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("Athens Landscape A3", r_csv.text)

    def test_idle_reminder_and_activity_summary(self):
        # Defaults: idle reminder OFF, 7 days, no prints/cleanings yet
        state0 = self.client.get("/api/state").json()
        self.assertFalse(state0["settings"]["idle_reminder_enabled"])
        self.assertEqual(state0["settings"]["idle_reminder_days"], 7)
        self.assertIsNone(state0["activity_summary"]["last_print_at"])
        self.assertIsNone(state0["activity_summary"]["days_since_last_print"])
        self.assertIsNone(state0["activity_summary"]["last_cleaning_at"])
        self.assertIsNone(state0["activity_summary"]["days_since_last_cleaning"])

        # Log a print 10 days ago and a maintenance event 3 days ago
        ten_days_ago = (date.today() - timedelta(days=10)).isoformat()
        three_days_ago = (date.today() - timedelta(days=3)).isoformat()
        log_manual_print("Old print", sheets=1, date_str=ten_days_ago, db_path=self.db_path)

        # Record two snapshots then backdate the maintenance event to 3 days ago
        record_snapshot(
            {"page_count": 100, "absorber_level": 70, "levels": make_levels(50)},
            db_path=self.db_path,
        )
        _, maint_evs = record_snapshot(
            {"page_count": 100, "absorber_level": 69, "levels": make_levels(50, C=48)},
            db_path=self.db_path,
        )
        self.assertEqual(len(maint_evs), 1)
        r_patch = self.client.patch(
            f"/api/events/{maint_evs[0]['id']}",
            json={"date": three_days_ago},
        )
        self.assertEqual(r_patch.status_code, 200)

        state1 = self.client.get("/api/state").json()
        self.assertEqual(state1["activity_summary"]["days_since_last_print"], 10)
        self.assertEqual(state1["activity_summary"]["days_since_last_cleaning"], 3)

        # Monitor stays silent when disabled
        notifications = []
        monitor = BackgroundMonitor(
            db_path=self.db_path,
            on_notify=lambda title, msg: notifications.append((title, msg)),
        )
        self.assertFalse(monitor.check_idle_reminder())
        self.assertEqual(notifications, [])

        # Enable via PUT /api/settings with threshold 5 days -> fires once, then suppresses same day
        r_set = self.client.put(
            "/api/settings",
            json={"idle_reminder_enabled": True, "idle_reminder_days": 5},
        )
        self.assertEqual(r_set.status_code, 200)
        self.assertTrue(r_set.json()["settings"]["idle_reminder_enabled"])
        self.assertEqual(r_set.json()["settings"]["idle_reminder_days"], 5)

        self.assertTrue(monitor.check_idle_reminder())
        self.assertEqual(len(notifications), 1)
        self.assertIn("10 days", notifications[0][1])

        # Second call same day does not re-fire
        self.assertFalse(monitor.check_idle_reminder())
        self.assertEqual(len(notifications), 1)


if __name__ == "__main__":
    unittest.main()
