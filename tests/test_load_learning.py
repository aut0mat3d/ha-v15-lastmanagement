"""Learning running and catch-up power (3b), without Home Assistant."""
from datetime import datetime, timedelta, timezone
import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest

_pkg = ModuleType("v15_learning_pkg")
_pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/v15_lastmanagement")]
sys.modules["v15_learning_pkg"] = _pkg
learning = importlib.import_module("v15_learning_pkg.load_learning")

T0 = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)


def run(learner, start, minutes, watts, on=True, step_s=5):
    """Feed constant readings; returns the time after the last reading."""
    now = start
    end = start + timedelta(minutes=minutes)
    while now < end:
        learner.observe(now, on, watts if on else None)
        now += timedelta(seconds=step_s)
    return now


class TestRunningPower(unittest.TestCase):
    def test_learns_median_and_p95_after_enough_minutes(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        t = run(learner, T0, 20, 100.0)
        self.assertEqual(learner.result()["status"], "collecting")
        self.assertIsNone(learner.result()["median_w"])
        t = run(learner, t, 12, 130.0)
        result = learner.result()
        self.assertEqual(result["status"], "learned")
        self.assertAlmostEqual(result["median_w"], 100.0, delta=0.5)
        self.assertAlmostEqual(result["p95_w"], 130.0, delta=0.5)
        self.assertAlmostEqual(result["max_w"], 130.0, delta=0.5)

    def test_standby_and_off_minutes_are_not_running_power(self):
        learner = learning.LoadLearner("sensor.fridge", standby_w=10)
        t = run(learner, T0, 10, 2.0)          # compressor idle
        t = run(learner, t, 10, 0.0, on=False)  # switched off
        self.assertEqual(learner.result()["samples"], 0)

    def test_gaps_are_not_bridged(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        learner.observe(T0, True, 100.0)
        learner.observe(T0 + timedelta(minutes=10), True, 100.0)
        learner.observe(T0 + timedelta(minutes=11, seconds=5), True, 100.0)
        self.assertEqual(learner.result()["samples"], 0)

    def test_implausible_readings_are_ignored(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        run(learner, T0, 5, float("nan"))
        run(learner, T0 + timedelta(minutes=5), 5, 99999.0)
        self.assertEqual(learner.result()["samples"], 0)


class TestCatchUp(unittest.TestCase):
    def shed_cycle(self, learner, t, off_min=5, catch_min=8, catch_w=240.0):
        t = run(learner, t, off_min, 0.0, on=False)
        t = run(learner, t, catch_min, catch_w)
        return run(learner, t, 5, 100.0)

    def test_catch_up_power_after_three_events(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        for n in range(3):
            self.assertEqual(learner.result()["catch_up_events"], n)
            self.assertIsNone(learner.result()["catch_up_w"])
            t = self.shed_cycle(learner, t)
        result = learner.result()
        self.assertEqual(result["catch_up_events"], 3)
        self.assertAlmostEqual(result["catch_up_w"], 240.0, delta=1)
        event = learner.catch_ups[-1]
        self.assertEqual(event["reason"], "settled")
        self.assertAlmostEqual(event["before_w"], 100.0)
        self.assertEqual(event["off_s"], 300)
        self.assertAlmostEqual(event["extra_wh"], 140 * 8 / 60, delta=3)
        # Catch-up minutes do not inflate the running power.
        self.assertAlmostEqual(result["p95_w"], 100.0, delta=0.5)

    def test_short_off_is_no_catch_up(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        t = run(learner, t, 0.5, 0.0, on=False)
        run(learner, t, 10, 240.0)
        self.assertEqual(learner.result()["catch_up_events"], 0)

    def test_without_running_power_catch_up_ends_after_15_minutes(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        t = run(learner, T0, 30, 0.0, on=False)  # nothing known about the load
        run(learner, t, 20, 240.0)
        event = learner.catch_ups[-1]
        self.assertEqual(event["reason"], "max")
        self.assertEqual(event["minutes"], 15)


class TestCyclingLoads(unittest.TestCase):
    """Fridges: catch-up power is about the running power, they run longer."""

    def test_compressor_stop_ends_catch_up(self):
        learner = learning.LoadLearner("sensor.fridge", standby_w=10)
        t = T0
        for _ in range(5):  # learn running power: 7 min on, 30 min idle
            t = run(learner, t, 7, 50.0)
            t = run(learner, t, 30, 1.0)
        self.assertEqual(learner.result()["status"], "learned")
        t = run(learner, t, 40, 0.0, on=False)
        t = run(learner, t, 12, 52.0)      # runs longer than usual, same power
        t = run(learner, t, 5, 1.0)        # compressor stops
        event = learner.catch_ups[-1]
        self.assertEqual(event["reason"], "cycle_end")
        self.assertAlmostEqual(event["median_w"], 52.0, delta=0.5)
        self.assertEqual(event["active_minutes"], 12)
        self.assertEqual(event["before_w"], 1.0)  # was idle when switched off

    def test_off_since_before_restart_counts(self):
        learner = learning.LoadLearner("sensor.fridge", standby_w=10)
        since = T0 - timedelta(minutes=30)
        learner.observe(T0, False, None, since)
        t = run(learner, T0 + timedelta(seconds=5), 5, 0.0, on=False)
        run(learner, t, 20, 60.0)
        self.assertEqual(learner.catch_ups[-1]["off_s"], 35 * 60 + 5)


class TestStorage(unittest.TestCase):
    """UPS/powerstation: full (pass-through) vs. recharging."""

    def test_long_recharge_stays_out_of_running_power(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 40, 100.0)                 # full: pass-through
        t = run(learner, t, 60, 0.0, on=False)          # shed 1 h
        t = run(learner, t, 50, 240.0)                  # recharging 50 min
        self.assertEqual(learner.state(), "catching_up")
        t = run(learner, t, 5, 100.0)                   # full again
        self.assertEqual(learner.state(), "running")
        event = learner.catch_ups[-1]
        self.assertEqual(event["reason"], "settled")
        self.assertEqual(event["minutes"], 50)
        self.assertAlmostEqual(event["median_w"], 240.0, delta=0.5)
        self.assertAlmostEqual(event["extra_wh"], 140 * 50 / 60, delta=3)
        self.assertAlmostEqual(learner.result()["highest_w"], 240.0, delta=0.5)
        self.assertAlmostEqual(learner.result()["p95_w"], 100.0, delta=0.5)

    def test_recharge_survives_restart(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        t = run(learner, t, 60, 0.0, on=False)
        t = run(learner, t, 20, 240.0)
        again = learning.LoadLearner.from_dict(learner.to_dict(), "sensor.ups", 10)
        self.assertEqual(again.state(), "catching_up")
        t = run(again, t + timedelta(minutes=2), 20, 240.0)
        t = run(again, t, 5, 100.0)
        event = again.catch_ups[-1]
        self.assertEqual(event["reason"], "settled")
        self.assertEqual(event["off_s"], 3600)
        self.assertAlmostEqual(again.result()["p95_w"], 100.0, delta=0.5)

    def test_restart_while_off_drops_stored_phase(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        t = run(learner, t, 60, 0.0, on=False)
        t = run(learner, t, 20, 240.0)
        again = learning.LoadLearner.from_dict(learner.to_dict(), "sensor.ups", 10)
        again.observe(t, False, None, t)
        self.assertEqual(again.state(), "off")

    def test_power_at_switch_off_survives_restart(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        t = run(learner, t, 10, 0.0, on=False)
        again = learning.LoadLearner.from_dict(learner.to_dict(), "sensor.ups", 10)
        t = run(again, t + timedelta(minutes=5), 5, 0.0, on=False)
        t = run(again, t, 20, 240.0)
        run(again, t, 5, 100.0)
        event = again.catch_ups[-1]
        self.assertEqual(event["before_w"], 100.0)
        self.assertEqual(event["off_s"], 20 * 60)

    def test_recharge_before_running_power_is_learned(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 21, 100.0)                 # 20 minutes: not learned yet
        t = run(learner, t, 60, 0.0, on=False)
        t = run(learner, t, 30, 385.0)
        self.assertEqual(learner.state(), "catching_up")
        run(learner, t, 5, 100.0)
        self.assertEqual(learner.catch_ups[-1]["reason"], "settled")
        self.assertEqual(learner.catch_ups[-1]["minutes"], 30)
        self.assertLess(learner.max_running, 101)

    def test_off_blip_at_ha_start_keeps_the_phase(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        t = run(learner, t, 60, 0.0, on=False)
        t = run(learner, t, 10, 385.0)
        learner.observe(t, None, None)                       # unavailable
        learner.observe(t + timedelta(seconds=1), False, None)  # restored off
        t = run(learner, t + timedelta(seconds=2), 20, 385.0)
        self.assertEqual(learner.state(), "catching_up")
        run(learner, t, 5, 100.0)
        event = learner.catch_ups[-1]
        self.assertEqual(event["reason"], "settled")
        self.assertEqual(event["off_s"], 3600)
        self.assertLess(learner.max_running, 101)

    def test_shed_again_while_recharging(self):
        learner = learning.LoadLearner("sensor.ups", standby_w=10)
        t = run(learner, T0, 40, 100.0)
        t = run(learner, t, 30, 0.0, on=False)
        t = run(learner, t, 10, 240.0)
        t = run(learner, t, 5, 0.0, on=False)
        self.assertEqual(learner.state(), "off")
        run(learner, t, 3, 385.0)  # the next phase begins, the first is kept
        self.assertEqual(learner.catch_ups[-1]["reason"], "interrupted")
        self.assertEqual(learner.state(), "catching_up")


class TestPersistence(unittest.TestCase):
    def test_roundtrip_and_sensor_change(self):
        learner = learning.LoadLearner("sensor.ps", standby_w=10)
        run(learner, T0, 35, 100.0)
        data = learner.to_dict()
        again = learning.LoadLearner.from_dict(data, "sensor.ps", 10)
        self.assertEqual(again.result()["status"], "learned")
        other = learning.LoadLearner.from_dict(data, "sensor.other", 10)
        self.assertEqual(other.result()["samples"], 0)
        self.assertEqual(learning.LoadLearner.from_dict(None, "sensor.ps", 10).result()["samples"], 0)


class TestEffectivePowers(unittest.TestCase):
    LEARNED = {"median_w": 100.0, "p95_w": 130.0, "max_w": 144.0, "catch_up_w": 240.0}

    def test_legacy_load_behaves_as_3a(self):
        eff = learning.effective_powers({"shed_watts": 60, "power_sensor": "sensor.f"}, self.LEARNED)
        self.assertEqual((eff["shed_w"], eff["restore_w"], eff["learning"]), (60, 60, False))
        self.assertEqual(eff["restore_source"], "entered")

    def test_learning_phase_without_values(self):
        load = {"power_sensor": "sensor.ps", "shed_from_measurement": True,
                "restore_from_measurement": True}
        eff = learning.effective_powers(load, {"median_w": None, "max_w": None})
        self.assertTrue(eff["learning"])
        self.assertIsNone(eff["restore_w"])

    def test_learned_values_win(self):
        load = {"power_sensor": "sensor.ps", "shed_watts": 90, "restore_watts": 200,
                "shed_from_measurement": True, "restore_from_measurement": True}
        eff = learning.effective_powers(load, self.LEARNED)
        self.assertEqual((eff["shed_w"], eff["shed_source"]), (100.0, "learned"))
        self.assertEqual((eff["restore_w"], eff["restore_source"]), (240.0, "learned"))

    def test_restore_before_learned_entered_then_provisional(self):
        load = {"power_sensor": "sensor.ps", "shed_watts": 90, "restore_watts": 200,
                "restore_from_measurement": True}
        partial = {**self.LEARNED, "catch_up_w": None, "highest_w": 144.0}
        eff = learning.effective_powers(load, partial)
        self.assertEqual((eff["restore_w"], eff["restore_source"]), (200, "entered"))
        load.pop("restore_watts")
        eff = learning.effective_powers(load, partial)
        self.assertEqual((eff["restore_w"], eff["restore_source"]), (144.0, "provisional"))

    def test_empty_restore_power_means_entered_shed_power(self):
        """Dishwasher 2026-12-22: 2 kW entered, only 60 W measured so far."""
        load = {"power_sensor": "sensor.d", "shed_watts": 2000,
                "shed_from_measurement": True, "restore_from_measurement": True}
        eff = learning.effective_powers(load, {"highest_w": 60.0})
        self.assertEqual((eff["restore_w"], eff["restore_source"]), (2000, "entered"))
        # Also while the running power is learned but the catch-up power is not.
        eff = learning.effective_powers(load, {"median_w": 60.0, "p95_w": 80.0, "highest_w": 90.0})
        self.assertEqual((eff["shed_w"], eff["restore_w"]), (60.0, 2000))

    def test_minimum_shed_power_bounds_learned_values(self):
        load = {"power_sensor": "sensor.d", "shed_watts": 2000, "minimum_shed_watts": 200,
                "shed_from_measurement": True, "restore_from_measurement": True}
        low = {"median_w": 60.0, "p95_w": 90.0, "highest_w": 90.0, "catch_up_w": 60.0}
        eff = learning.effective_powers(load, low)
        self.assertEqual((eff["shed_w"], eff["restore_w"]), (2000, 2000))
        eff = learning.effective_powers(load, {**low, "median_w": 1950.0, "catch_up_w": 2100.0})
        self.assertEqual((eff["shed_w"], eff["restore_w"]), (1950.0, 2100.0))

    def test_measured_catch_up_above_entry_wins_before_learned(self):
        # Powerstation 2026-12-21: entered 240 W, one recharge measured 393 W.
        load = {"power_sensor": "sensor.ps", "shed_watts": 100, "restore_watts": 240,
                "restore_from_measurement": True}
        eff = learning.effective_powers(load, {"catch_up_w": None, "highest_w": 393.2})
        self.assertEqual((eff["restore_w"], eff["restore_source"]), (393.2, "provisional"))

    def test_restore_falls_back_to_p95_of_learned_shed_power(self):
        load = {"power_sensor": "sensor.f", "shed_watts": 100, "shed_from_measurement": True}
        eff = learning.effective_powers(load, self.LEARNED)
        self.assertEqual((eff["shed_w"], eff["restore_w"], eff["restore_source"]),
                         (100.0, 130.0, "learned"))

    def test_without_sensor_flags_have_no_effect(self):
        load = {"shed_watts": 90, "shed_from_measurement": True, "restore_from_measurement": True}
        eff = learning.effective_powers(load, self.LEARNED)
        self.assertEqual((eff["shed_w"], eff["restore_w"], eff["learning"]), (90, 90, False))

    def test_entered_value_is_fallback_while_learning(self):
        load = {"power_sensor": "sensor.ps", "shed_watts": 90, "shed_from_measurement": True}
        eff = learning.effective_powers(load, {"median_w": None})
        self.assertEqual((eff["shed_w"], eff["shed_source"], eff["learning"]),
                         (90, "entered", False))
