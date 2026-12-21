"""Per-load times, requests and daily quotas (3b step 3), without Home Assistant."""
import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest

_root = Path(__file__).resolve().parents[1] / "custom_components/v15_lastmanagement"
_pkg = ModuleType("v15_limits_pkg")
_pkg.__path__ = [str(_root)]
sys.modules["v15_limits_pkg"] = _pkg
limits = importlib.import_module("v15_limits_pkg.load_limits")

FRIDGE = {"min_off_minutes": 5, "min_on_minutes": 15, "max_off_minutes": 30}
STATION = {"load_type": "deferrable", "min_off_minutes": 2, "min_on_minutes": 2,
           "max_off_minutes": 120, "max_requests_per_day": 3, "max_deficit_wh": 250,
           "daily_quota_wh": 1250}


class TestShedBlock(unittest.TestCase):
    def test_no_settings_never_block(self):
        self.assertIsNone(limits.shed_block({}, limits.LoadUsage(), 5, 100))
        self.assertIsNone(limits.shed_block(None, limits.LoadUsage(), None, None))

    def test_min_on(self):
        usage = limits.LoadUsage()
        self.assertEqual(limits.shed_block(FRIDGE, usage, 14 * 60, 66), "min_on")
        self.assertIsNone(limits.shed_block(FRIDGE, usage, 15 * 60, 66))

    def test_requests_per_day(self):
        usage = limits.LoadUsage(requests=3)
        self.assertEqual(limits.shed_block(STATION, usage, 3600, 110), "requests")
        self.assertIsNone(limits.shed_block({**STATION, "max_requests_per_day": 0}, usage, 3600, 110))

    def test_quota_hours_must_last_for_min_off(self):
        details = {**FRIDGE, "daily_quota_hours": 1}
        self.assertIsNone(limits.shed_block(details, limits.LoadUsage(shed_s=55 * 60), 3600, 66))
        self.assertEqual(limits.shed_block(details, limits.LoadUsage(shed_s=56 * 60), 3600, 66), "quota")

    def test_quota_wh_must_last_for_min_off(self):
        usage = limits.LoadUsage(shed_wh=1247)
        self.assertEqual(limits.shed_block(STATION, usage, 3600, 110), "quota")  # 1247 + 3.7 > 1250
        self.assertIsNone(limits.shed_block(STATION, limits.LoadUsage(shed_wh=1240), 3600, 110))

    def test_hours_quota_ignored_for_deferrable_and_wh_for_simple(self):
        self.assertIsNone(limits.shed_block({**STATION, "daily_quota_hours": 0.01},
                                            limits.LoadUsage(shed_s=3600), 3600, 110))
        self.assertIsNone(limits.shed_block({**FRIDGE, "daily_quota_wh": 1},
                                            limits.LoadUsage(shed_wh=50), 3600, 66))


class TestForcedRestore(unittest.TestCase):
    def shed(self, details, rate, seconds, usage=None):
        usage = usage or limits.LoadUsage(day="2026-12-21")
        usage.start_shed(rate)
        for _ in range(int(seconds // 5)):
            usage.add_off_time(5)
        return usage

    def test_max_off(self):
        self.assertIsNone(limits.forced_restore(FRIDGE, self.shed(FRIDGE, 66, 29 * 60)))
        self.assertEqual(limits.forced_restore(FRIDGE, self.shed(FRIDGE, 66, 30 * 60)), "max_off")

    def test_max_usable_energy(self):
        usage = self.shed(STATION, 110, 136 * 60)  # 110 W x 136 min = 249 Wh
        self.assertIsNone(limits.forced_restore({**STATION, "max_off_minutes": 0}, usage))
        usage.add_off_time(60)
        self.assertEqual(limits.forced_restore({**STATION, "max_off_minutes": 0}, usage), "max_energy")

    def test_quota_hours_during_off(self):
        details = {"daily_quota_hours": 0.5}
        usage = self.shed(details, 66, 29 * 60, limits.LoadUsage(day="d"))
        self.assertIsNone(limits.forced_restore(details, usage))
        usage.add_off_time(60)
        self.assertEqual(limits.forced_restore(details, usage), "quota")

    def test_counters(self):
        usage = self.shed(STATION, 110, 600)
        self.assertEqual(usage.requests, 1)
        self.assertAlmostEqual(usage.off_wh, 110 / 6, places=1)
        usage.end_shed()
        self.assertEqual((usage.off_s, usage.rate_w), (0, None))
        self.assertAlmostEqual(usage.shed_s, 600)

    def test_midnight_keeps_current_off_time(self):
        usage = self.shed(FRIDGE, 66, 20 * 60)
        self.assertTrue(usage.roll("2026-12-22"))
        self.assertEqual((usage.requests, usage.shed_s), (0, 0))
        self.assertAlmostEqual(usage.off_s, 20 * 60)
        self.assertFalse(usage.roll("2026-12-22"))

    def test_roundtrip(self):
        usage = self.shed(STATION, 110, 600)
        again = limits.LoadUsage.from_dict(usage.to_dict())
        self.assertEqual(again.to_dict(), usage.to_dict())
        self.assertEqual(limits.LoadUsage.from_dict("junk").requests, 0)


class TestRate(unittest.TestCase):
    def test_highest_plus_margin(self):
        self.assertEqual(limits.shed_rate({}, 93.0, 88.0, 100), 110.0)
        self.assertEqual(limits.shed_rate({}, None, None, None), None)
        self.assertEqual(limits.shed_rate({}, 0.0, 74.0, None), 81.4)  # idle at switch-off

    def test_remaining(self):
        usage = limits.LoadUsage(requests=1, shed_wh=100)
        result = limits.remaining(STATION, usage)
        self.assertEqual((result["requests_left"], result["quota_wh_left"]), (2, 1150))
        result = limits.remaining({"daily_quota_hours": 1}, limits.LoadUsage(shed_s=600))
        self.assertEqual(result["quota_minutes_left"], 50)


class TestOnSince(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timedelta, timezone
        self.t0 = datetime(2026, 12, 21, 21, 0, tzinfo=timezone.utc)
        self.td = timedelta

    def test_survives_restart_and_blip(self):
        usage = limits.LoadUsage()
        self.assertEqual(usage.observe_switch(self.t0, True, self.t0 - self.td(hours=2)), 7200)
        stored = usage.to_dict()
        # HA restart 3 min later: switch reported as just changed, blip off before.
        again = limits.LoadUsage.from_dict(stored)
        t = self.t0 + self.td(minutes=3)
        self.assertIsNone(again.observe_switch(t, False, t))
        on_for = again.observe_switch(t + self.td(seconds=2), True, t + self.td(seconds=2))
        self.assertAlmostEqual(on_for, 7200 + 182)

    def test_real_off_and_long_gap_reset(self):
        usage = limits.LoadUsage()
        usage.observe_switch(self.t0, True, self.t0 - self.td(hours=2))
        usage.observe_switch(self.t0 + self.td(seconds=10), False, None)
        usage.observe_switch(self.t0 + self.td(seconds=80), False, None)
        t = self.t0 + self.td(seconds=90)
        self.assertEqual(usage.observe_switch(t, True, t), 0)
        later = self.t0 + self.td(minutes=30)
        again = limits.LoadUsage.from_dict(usage.to_dict())
        self.assertEqual(again.observe_switch(later, True, later), 0)
