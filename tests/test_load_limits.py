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
        details = {**STATION, "max_off_minutes": 0}
        usage = limits.LoadUsage()
        limits.update_account(usage, details, 136 * 60, switch_off=True, rate_w=110,
                              catching_up=False, power_w=None, base_w=100, full=False)
        self.assertIsNone(limits.forced_restore(details, usage))  # 249 Wh
        limits.update_account(usage, details, 60, switch_off=True, rate_w=110,
                              catching_up=False, power_w=None, base_w=100, full=False)
        self.assertEqual(limits.forced_restore(details, usage), "max_energy")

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
        # Shed by V15 and on again after 25 s: not a blip.
        usage = type(usage)()
        usage.observe_switch(self.t0, True, self.t0 - self.td(hours=2))
        usage.start_shed(100)
        usage.observe_switch(self.t0 + self.td(seconds=1), False, None)
        t = self.t0 + self.td(seconds=26)
        self.assertEqual(usage.observe_switch(t, True, t), 0)
        usage = type(usage)()
        usage.observe_switch(self.t0, True, self.t0 - self.td(hours=2))
        usage.observe_switch(self.t0 + self.td(seconds=10), False, None)
        usage.observe_switch(self.t0 + self.td(seconds=80), False, None)
        t = self.t0 + self.td(seconds=90)
        self.assertEqual(usage.observe_switch(t, True, t), 0)
        later = self.t0 + self.td(minutes=30)
        again = limits.LoadUsage.from_dict(usage.to_dict())
        self.assertEqual(again.observe_switch(later, True, later), 0)


class TestEnergyAccount(unittest.TestCase):
    """Powerstation 2026-12-21: 100 W pass-through, recharges with ~390 W, ~22 % losses."""

    def account(self, usage, seconds, **kw):
        args = dict(switch_off=False, rate_w=None, catching_up=False, power_w=None,
                    base_w=100.0, full=False)
        args.update(kw)
        step = 60
        result = False
        for _ in range(int(seconds // step)):
            result = limits.update_account(usage, STATION, step, **args) or result
        return result

    def test_cycle_and_measured_losses(self):
        usage = limits.LoadUsage()
        self.account(usage, 60 * 60, switch_off=True, rate_w=110)            # 110 Wh lack
        self.assertAlmostEqual(usage.account_wh, 110, places=3)
        self.account(usage, 30 * 60, catching_up=True, power_w=380.0)        # 140 Wh charged
        self.assertAlmostEqual(usage.account_wh, max(0, 110 - 140 * 0.75), places=3)
        self.assertTrue(self.account(usage, 60, full=True))
        self.assertEqual(usage.account_wh, 0)
        # neutral lack: 100 W running level x 60 min = 100 Wh
        self.assertAlmostEqual(usage.measured_loss_pct, round((1 - 100 / 140) * 100, 1))

    def test_shed_again_while_recharging_keeps_the_rest(self):
        usage = limits.LoadUsage()
        self.account(usage, 60 * 60, switch_off=True, rate_w=110)
        self.account(usage, 8 * 60, catching_up=True, power_w=390.0)        # ~29 Wh back
        rest = usage.account_wh
        self.assertGreater(rest, 75)
        # 250 Wh usable: shedding with 2 min minimum off is still possible ...
        self.assertIsNone(limits.shed_block(STATION, usage, 3600, 110))
        self.account(usage, 95 * 60, switch_off=True, rate_w=110)  # 81 + 174 Wh
        self.assertEqual(limits.forced_restore({**STATION, "max_off_minutes": 0}, usage), "max_energy")
        # ... and not while it lacks too much
        self.assertEqual(limits.shed_block(STATION, usage, 3600, 110), "energy")
        # after reaching the limit it need not be full: room for the minimum
        # off time (at least 5 % = 12.5 Wh) is enough - the dead band
        self.account(usage, 60, catching_up=True, power_w=390.0)   # ~3.6 Wh back
        self.assertEqual(limits.shed_block(STATION, usage, 3600, 110), "energy")
        self.account(usage, 4 * 60, catching_up=True, power_w=390.0)
        self.assertLess(usage.account_wh, 250 - 12.5)
        self.assertIsNone(limits.shed_block(STATION, usage, 3600, 110))

    def test_simple_loads_have_no_account(self):
        usage = limits.LoadUsage()
        self.assertFalse(limits.update_account(usage, FRIDGE, 600, switch_off=True, rate_w=66,
                                               catching_up=False, power_w=None, base_w=None,
                                               full=False))
        self.assertEqual(usage.account_wh, 0)

    def test_account_survives_restart_and_midnight(self):
        usage = limits.LoadUsage(day="2026-12-21")
        self.account(usage, 30 * 60, switch_off=True, rate_w=110)
        again = limits.LoadUsage.from_dict(usage.to_dict())
        again.roll("2026-12-22")
        self.assertAlmostEqual(again.account_wh, 55, places=1)


class TestNearTheLimit(unittest.TestCase):
    def test_room_for_the_minimum_off_time(self):
        usage = limits.LoadUsage()
        long_off = {**STATION, "min_off_minutes": 15}
        usage.account_wh = 225.0                     # 117 W x 15 min = 29 Wh needed
        self.assertEqual(limits.shed_block(long_off, usage, 180, 117), "energy")
        usage.account_wh = 220.0
        self.assertIsNone(limits.shed_block(long_off, usage, 180, 117))

    def test_without_minimum_off_time_five_percent_room(self):
        usage = limits.LoadUsage()
        no_min_off = {**STATION, "min_off_minutes": 0}
        usage.account_wh = 240.0                     # Berry switched it on at 240 Wh
        self.assertEqual(limits.shed_block(no_min_off, usage, 180, 117), "energy")
        usage.account_wh = 237.4
        self.assertIsNone(limits.shed_block(no_min_off, usage, 180, 117))

    def test_no_hovering_after_forced_restore(self):
        """Forced on at the limit: shed again only after room for min. off."""
        usage = limits.LoadUsage()
        usage.account_wh = 250.0
        self.assertEqual(limits.forced_restore({**STATION, "max_off_minutes": 0}, usage), "max_energy")
        for _ in range(3):                           # 3 min recharging at 390 W
            limits.update_account(usage, STATION, 60, switch_off=False, rate_w=None,
                                  catching_up=True, power_w=390, base_w=100, full=False)
        self.assertEqual(limits.shed_block(STATION, usage, 180, 117), "energy")


class TestLearnedLosses(unittest.TestCase):
    def cycle(self, usage, lack_min, charged_wh):
        for _ in range(lack_min):
            limits.update_account(usage, STATION, 60, switch_off=True, rate_w=110,
                                  catching_up=False, power_w=None, base_w=100, full=False)
        usage.cycle_charged_wh = charged_wh
        return limits.update_account(usage, STATION, 60, switch_off=False, rate_w=None,
                                     catching_up=False, power_w=100, base_w=100, full=True)

    def test_entered_until_measured_then_mean_of_last_three(self):
        usage = limits.LoadUsage()
        self.assertEqual(limits.loss_share(STATION, usage), 0.25)
        self.assertEqual(limits.remaining(STATION, usage)["loss_source"], "entered")
        self.assertTrue(self.cycle(usage, 60, 125))       # 100 / 125 -> 20 %
        self.assertAlmostEqual(limits.loss_share(STATION, usage), 0.20)
        self.assertEqual(limits.remaining(STATION, usage)["loss_source"], "learned")
        self.cycle(usage, 60, 160)                        # 37.5 %
        self.cycle(usage, 60, 125)                        # 20 %
        self.cycle(usage, 60, 160)                        # 37.5 % (first one drops out)
        self.assertEqual(usage.loss_history, [37.5, 20.0, 37.5])
        self.assertAlmostEqual(usage.measured_loss_pct, 31.7)
        self.assertEqual(limits.remaining(STATION, usage)["loss_pct"], 31.7)

    def test_learned_losses_shrink_the_account_slower(self):
        usage = limits.LoadUsage()
        usage.loss_history = [40.0]
        usage.account_wh = 100.0
        limits.update_account(usage, STATION, 3600, switch_off=False, rate_w=None,
                              catching_up=True, power_w=200, base_w=100, full=False)
        self.assertAlmostEqual(usage.account_wh, 40.0)    # 100 Wh charged x 0.6

    def test_first_version_value_is_taken_over(self):
        usage = limits.LoadUsage.from_dict({"measured_loss_pct": 38.0, "wait_full": True})
        self.assertEqual(usage.loss_history, [38.0])
        self.assertNotIn("wait_full", usage.to_dict())
        self.assertEqual(limits.LoadUsage.from_dict({"loss_history": [10, "x", 99, 30]}).loss_history,
                         [10.0, 30.0])
