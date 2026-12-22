"""Tests for standalone arithmetic; no Home Assistant imports needed."""
import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

module_path = Path(__file__).resolve().parents[1] / 'custom_components' / 'v15_lastmanagement' / 'math_v15.py'
spec = importlib.util.spec_from_file_location('v15_math', module_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class TestV15Math(unittest.TestCase):
    def test_quarter_alignment(self):
        for minute, expected in [(0, 0), (14, 0), (15, 15), (29, 15), (30, 30), (44, 30), (45, 45), (59, 45)]:
            t = datetime(2026, 11, 4, 13, minute, 31, tzinfo=timezone.utc)
            self.assertEqual(module.quarter_start(t).minute, expected)
            self.assertEqual(module.quarter_start(t).second, 0)

    def test_uniform_five_kw(self):
        d = module.calculate(625, 450, 5000, 5, .5)
        self.assertAlmostEqual(d['measured_kw'], 5)
        self.assertAlmostEqual(d['projected_kw'], 5)
        self.assertTrue(d['at_risk'])
        self.assertLessEqual(d['budget_kw'], 4.5)

    def test_capped_budget(self):
        d = module.calculate(10, 899, 720, 5, .5)
        self.assertLessEqual(d['budget_kw'], 4.5)
        self.assertGreaterEqual(d['budget_kw'], 0)

    def test_no_budget_if_energy_exhausted(self):
        d = module.calculate(1500, 700, 500, 5, .5)
        self.assertEqual(d['budget_kw'], 0)
        self.assertTrue(d['at_risk'])

    def test_negative_import_clamped(self):
        d = module.calculate(0, 300, -1000, 5, .5)
        self.assertEqual(d['projected_kw'], 0)

    def test_invalid_reserve(self):
        with self.assertRaises(ValueError):
            module.calculate(0, 300, 1000, 5, 5)

class TestCompletedQuarter(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 11, 6, 0, tzinfo=timezone.utc)
        self.end = self.start + timedelta(minutes=15)

    def test_observed_power_and_energy(self):
        d = module.completed_quarter(self.start, self.end, 1250, 900)
        self.assertEqual(d["kw"], 5.0)
        self.assertEqual(d["energy_kwh"], 1.25)
        self.assertEqual(d["measurement_coverage_percent"], 100)
        self.assertEqual(d["slot_start"], self.start.isoformat())
        self.assertEqual(d["slot_end"], self.end.isoformat())
        self.assertEqual(d["status"], "observed")

    def test_threshold_and_no_extrapolation(self):
        self.assertEqual(module.completed_quarter(
            self.start, self.end, 950, 855)["kw"], 3.8)
        d = module.completed_quarter(self.start, self.end, 950, 854)
        self.assertIsNone(d["kw"])
        self.assertEqual(d["status"], "insufficient_coverage")

    def test_measured_zero_is_not_missing(self):
        self.assertEqual(module.completed_quarter(
            self.start, self.end, 0, 900)["kw"], 0)

    def test_missing_and_skipped_periods(self):
        for start in (None, self.start - timedelta(minutes=15)):
            d = module.completed_quarter(start, self.end, 1250, 900)
            self.assertIsNone(d["kw"])
            self.assertEqual(d["slot_start"], self.start.isoformat())
            self.assertEqual(d["status"], "missing_period")

    def test_demo_and_invalid_data(self):
        d = module.completed_quarter(self.start, self.end, 1250, 900, demo=True)
        self.assertIsNone(d["kw"])
        self.assertEqual(d["status"], "demo")
        for energy, coverage in ((float("nan"), 900), (-1, 900), (1, 901)):
            self.assertIsNone(module.completed_quarter(
                self.start, self.end, energy, coverage)["kw"])

    def test_midnight_boundary(self):
        end = self.start.replace(hour=0)
        start = end - timedelta(minutes=15)
        d = module.completed_quarter(start, end, 1000, 900)
        self.assertEqual(d["kw"], 4)
        self.assertEqual(d["slot_start"], start.isoformat())


class TestRequiredReduction(unittest.TestCase):
    def test_remaining_period_not_quarter_average_difference(self):
        result = module.required_reduction(500, 450, 6800, 5, 0.5)
        self.assertAlmostEqual(result["required_w"], 1800)
        self.assertEqual(result["status"], "calculated")

    def test_not_using_capped_instantaneous_budget(self):
        self.assertEqual(module.required_reduction(
            0, 450, 7000, 5, 0.5)["required_w"], 0)

    def test_export_and_zero_import(self):
        for watts in (-500, 0):
            self.assertEqual(module.required_reduction(
                500, 450, watts, 5, 0.5)["required_w"], 0)

    def test_exhausted_and_exceeded_budget(self):
        self.assertEqual(module.required_reduction(
            1125, 450, 1000, 5, 0.5)["required_w"], 1000)
        result = module.required_reduction(1126, 450, 1000, 5, 0.5)
        self.assertIsNone(result["required_w"])
        self.assertEqual(result["status"], "budget_exhausted")

    def test_invalid_or_finished_period(self):
        for elapsed in (900, -1, float("nan")):
            self.assertIsNone(module.required_reduction(
                500, elapsed, 6800, 5, 0.5)["required_w"])


class TestTrendAverage(unittest.TestCase):
    def feed(self, trend, start, seconds, watts, step=5):
        for t in range(start, start + seconds, step):
            trend.add(t, watts)
        return start + seconds

    def test_first_reading_and_constant_power(self):
        trend = module.TrendAverage(180)
        self.assertIsNone(trend.value())
        trend.add(0, 1500)
        self.assertEqual(trend.value(), 1500)
        self.feed(trend, 5, 600, 1500)
        self.assertAlmostEqual(trend.value(), 1500)

    def test_rise_is_followed_after_the_window(self):
        trend = module.TrendAverage(180)
        t = self.feed(trend, 0, 300, 1000)
        t = self.feed(trend, t, 90, 4000)
        self.assertTrue(2300 < trend.value() < 2600)
        self.feed(trend, t, 100, 4000)
        self.assertAlmostEqual(trend.value(), 4000)

    def test_gap_missing_value_and_export(self):
        trend = module.TrendAverage(180)
        t = self.feed(trend, 0, 100, 4000)
        trend.add(t + 60, 500)
        self.assertEqual(trend.value(), 500)
        trend.add(t + 65, None)
        self.assertIsNone(trend.value())
        self.feed(trend, t + 70, 60, -3000)
        self.assertEqual(trend.value(), 0)

    def test_own_switching_drops_old_readings(self):
        trend = module.TrendAverage(180)
        t = self.feed(trend, 0, 200, 9000)
        trend.switched(t, off=True)
        trend.add(t, 9000)          # meter not updated yet
        self.assertEqual(trend.value(), 9000)
        trend.add(t + 5, 3000)
        self.assertEqual(trend.value(), 3000)

    def test_forecast_changes_only_the_projection(self):
        now = module.calculate(100, 300, 9000, 5, .5)
        trend = module.calculate(100, 300, 9000, 5, .5, forecast_w=3000)
        self.assertTrue(now["at_risk"])
        self.assertFalse(trend["at_risk"])
        self.assertEqual(now["budget_kw"], trend["budget_kw"])
        self.assertEqual(now["measured_kw"], trend["measured_kw"])


if __name__ == '__main__':
    unittest.main()
