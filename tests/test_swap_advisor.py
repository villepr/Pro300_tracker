"""Unit and API tests for Swap Advisor calibration, bundling, and Ink Tanks UI."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from pro300_tracker.api import create_app
from pro300_tracker.database import (
    get_full_state,
    get_swap_advisor,
    init_db,
    record_snapshot,
    update_settings,
)
from pro300_tracker.swap_advisor import build_swap_advisor


def _levels(base: int = 80, **overrides: int) -> dict[str, int]:
    lvls = {
        "MBK": base,
        "PBK": base,
        "GY": base,
        "C": base,
        "PC": base,
        "Y": base,
        "PM": base,
        "R": base,
        "CO": base,
        "M": base,
    }
    lvls.update(overrides)
    return lvls


class TestSwapAdvisor(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "swap_test.db"
        self.baseline_path = Path(self._tmp.name) / "baseline.json"
        self.baseline_path.write_text(json.dumps({"cartridges": {}}), encoding="utf-8")
        init_db(db_path=self.db_path, baseline_path=self.baseline_path)
        update_settings(
            default_ink_price=17.50,
            apply_default_to_all=True,
            db_path=self.db_path,
        )
        self.app = create_app(db_path=self.db_path)
        self.client = TestClient(self.app)

    def tearDown(self):
        self._tmp.cleanup()

    def test_five_tank_swap_calibration_telemetry_and_planning_ahead(self):
        # Snapshot 1: pre-swap baseline matching real PRO-300 data
        record_snapshot(
            {
                "page_count": 88,
                "absorber_level": 70,
                "levels": {
                    "MBK": 16,
                    "PBK": 0,
                    "GY": 0,
                    "C": 20,
                    "PC": 16,
                    "Y": 0,
                    "PM": 22,
                    "R": 6,
                    "CO": 8,
                    "M": 30,
                },
            },
            db_path=self.db_path,
        )

        # Snapshot 2: 5-tank swap with 0 pages printed
        _, events = record_snapshot(
            {
                "page_count": 88,
                "absorber_level": 70,
                "levels": {
                    "MBK": 11,
                    "PBK": 95,
                    "GY": 96,
                    "C": 15,
                    "PC": 10,
                    "Y": 95,
                    "PM": 17,
                    "R": 95,
                    "CO": 95,
                    "M": 25,
                },
            },
            db_path=self.db_path,
        )

        maint_events = [e for e in events if e["event_type"] == "maintenance"]
        self.assertEqual(len(maint_events), 1)
        maint_details = maint_events[0]["details"]
        self.assertEqual(maint_details["trigger"], "cartridge_swap")
        self.assertEqual(maint_details["new_tank_prime_drop_pct"], 24)
        self.assertEqual(maint_details["total_flush_pct"], 50)
        self.assertEqual(maint_details["abandoned_ink_pct"], 14)

        advisor = get_swap_advisor(db_path=self.db_path)
        self.assertTrue(advisor["available"])
        self.assertEqual(advisor["mode"], "planning_ahead")
        self.assertEqual(advisor["drain_until_trigger"], 10)
        self.assertEqual(advisor["trigger_channels"], ["PC"])

        cal = advisor["calibration"]
        self.assertEqual(cal["source"], "measured")
        self.assertEqual(cal["sample_count"], 1)
        self.assertFalse(cal["has_single_tank_sample"])
        self.assertAlmostEqual(cal["flush_drop_pct_per_channel"], 5.0, places=1)
        self.assertAlmostEqual(cal["fixed_flush_cost"], 8.75, places=2)

        # History records the 5-tank swap accurately
        self.assertEqual(len(advisor["history"]), 1)
        h0 = advisor["history"][0]
        self.assertTrue(h0["is_clean"])
        self.assertEqual(h0["tanks_swapped_count"], 5)
        self.assertEqual(h0["unchanged_drop_pct"], 26)
        self.assertEqual(h0["new_prime_drop_pct"], 24)
        self.assertEqual(h0["total_flush_pct"], 50)
        self.assertAlmostEqual(h0["total_flush_cost"], 8.75, places=2)
        self.assertEqual(h0["abandoned_pct"], 14)
        self.assertAlmostEqual(h0["abandoned_cost"], 2.45, places=2)
        self.assertAlmostEqual(h0["est_saved"], 6.30, places=2)

        # Recommended next bundle includes all 5 low tanks (preventing M from stranding)
        rec = advisor["recommended"]
        self.assertEqual(set(rec["selected"]), {"PC", "MBK", "C", "PM", "M"})
        self.assertAlmostEqual(rec["switch_cost"], 87.50, places=2)
        self.assertEqual(rec["forfeited_pct"], 28)
        self.assertAlmostEqual(rec["forfeited_cost"], 4.90, places=2)
        self.assertAlmostEqual(rec["net_savings"], 4.90, places=2)
        self.assertEqual(rec["absorber_flushes_saved"], 1)
        self.assertIn("PM", rec["baseline_label"])
        self.assertIn("M", rec["baseline_label"])

    def test_swap_now_mode_and_isolated_single_tank_swap(self):
        # Case 1: PC at 0%, all other 9 tanks healthy (60%) -> recommend ONLY PC
        record_snapshot(
            {"page_count": 90, "absorber_level": 70, "levels": _levels(60, PC=0)},
            db_path=self.db_path,
        )
        advisor = get_swap_advisor(db_path=self.db_path)
        self.assertEqual(advisor["mode"], "swap_now")
        self.assertEqual(advisor["recommended"]["selected"], ["PC"])
        self.assertAlmostEqual(advisor["recommended"]["net_savings"], 0.0, places=2)

        # Case 2: Swap happens with a print in the same poll -> excluded from calibration
        record_snapshot(
            {"page_count": 92, "absorber_level": 69, "levels": _levels(55, PC=95)},
            db_path=self.db_path,
        )
        advisor_after = get_swap_advisor(db_path=self.db_path)
        self.assertEqual(len(advisor_after["history"]), 1)
        self.assertFalse(advisor_after["history"][0]["is_clean"])
        self.assertEqual(advisor_after["calibration"]["sample_count"], 0)
        self.assertEqual(advisor_after["calibration"]["source"], "default_estimate")

    def test_multi_size_swap_scaling_regression(self):
        carts = [
            {"channel": ch, "unit_price": 17.50, "level": lvl}
            for ch, lvl in _levels(50, PC=0).items()
        ]
        snapshots = [
            {"id": 1, "timestamp": "2026-12-01T10:00:00", "page_count": 10, "absorber_level": 80, "levels": _levels(50, PBK=0, GY=0, Y=0, R=5, CO=6)},
            # 5-tank swap: total flush = 50% (5% each)
            {"id": 2, "timestamp": "2026-12-01T10:10:00", "page_count": 10, "absorber_level": 80, "levels": _levels(45, PBK=95, GY=95, Y=95, R=95, CO=95)},
            # 1-tank swap later: suppose 1-tank swap uses 3% unchanged (9*3=27) + 3% new (3) = 30% total
            {"id": 3, "timestamp": "2026-12-10T10:00:00", "page_count": 15, "absorber_level": 79, "levels": _levels(40, PC=0)},
            {"id": 4, "timestamp": "2026-12-10T10:05:00", "page_count": 15, "absorber_level": 79, "levels": _levels(37, PC=97)},
        ]
        advisor = build_swap_advisor(snapshots=snapshots, cartridges=carts)
        cal = advisor["calibration"]
        self.assertEqual(cal["sample_count"], 2)
        self.assertTrue(cal["has_single_tank_sample"])
        # Linear fit between (k=1, y=30) and (k=5, y=50): slope = 5.0, intercept = 25.0
        self.assertAlmostEqual(cal["per_tank_prime_pct"], 5.0, places=2)
        self.assertAlmostEqual(cal["fixed_flush_pct"], 25.0, places=1)
        self.assertAlmostEqual(cal["fixed_flush_cost"], 4.38, places=2)

    def test_api_endpoints_and_ink_tanks_ui_markup(self):
        record_snapshot(
            {"page_count": 88, "absorber_level": 70, "levels": _levels(60, PC=10, MBK=11)},
            db_path=self.db_path,
        )

        r_advisor = self.client.get("/api/swap-advisor")
        self.assertEqual(r_advisor.status_code, 200)
        body = r_advisor.json()
        self.assertTrue(body["available"])
        self.assertIn("recommended", body)
        self.assertIn("calibration", body)

        r_state = self.client.get("/api/state")
        self.assertEqual(r_state.status_code, 200)
        self.assertIn("swap_advisor", r_state.json())

        # UI check: renamed to "Ink Tanks", swap plan present, no top-right flush pill
        r_html = self.client.get("/")
        self.assertEqual(r_html.status_code, 200)
        self.assertIn("Ink Tanks", r_html.text)
        self.assertNotIn("Ink Levels", r_html.text)
        self.assertIn('id="swap-plan-card"', r_html.text)
        self.assertNotIn("Est. flush:", r_html.text)


if __name__ == "__main__":
    unittest.main()
