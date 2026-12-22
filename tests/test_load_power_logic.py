"""Metered load selection without a Home Assistant runtime."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest

spec = importlib.util.spec_from_file_location(
    "load_power_logic", Path(__file__).resolve().parents[1]
    / "custom_components/v15_lastmanagement/load_power_logic.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class TestLoadSelection(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
        self.states = {}
        for switch in ("switch.a", "switch.b", "switch.c"):
            self.states[switch] = SimpleNamespace(
                state="on", last_changed=self.now - timedelta(seconds=30)
            )
        self.mapping = {"switch.a": "sensor.a", "switch.b": "sensor.b"}
        self.set_power("sensor.a", 3)
        self.set_power("sensor.b", 800)

    def set_power(self, entity, value, unit="W", age=0):
        self.states[entity] = SimpleNamespace(
            state=str(value), attributes={"unit_of_measurement": unit},
            last_updated=self.now - timedelta(seconds=age),
        )

    def choose(self, mapping=None, minimum=10):
        return mod.choose_switch(
            ["switch.a", "switch.b", "switch.c"], self.states.get,
            self.mapping if mapping is None else mapping, minimum, self.now, 120,
        )

    def choose_own(self, own):
        return mod.choose_switch(
            ["switch.a", "switch.b", "switch.c"], self.states.get,
            self.mapping, 10, self.now, 120, own_minimum=own)

    def test_own_minimum_power(self):
        """Dishwasher: 60 W circulating is left alone, heating may be shed."""
        own = {"switch.a": 300}
        self.set_power("sensor.a", 60)
        self.assertEqual(self.choose_own(own), "switch.b")
        self.assertEqual(self.choose_own({}), "switch.a")      # common threshold as before
        for watts, expected in ((299, "switch.b"), (300, "switch.a"), (2000, "switch.a")):
            self.set_power("sensor.a", watts)
            self.assertEqual(self.choose_own(own), expected)

    def test_own_minimum_needs_a_current_measurement(self):
        own = {"switch.a": 300}
        self.set_power("sensor.a", 2000, age=121)              # stale
        self.assertEqual(self.choose_own(own), "switch.b")
        self.set_power("sensor.a", "unavailable")
        self.assertEqual(self.choose_own(own), "switch.b")
        self.assertEqual(self.choose_own({"switch.b": 900}), "switch.a")
        self.assertIsNone(mod.choose_switch(
            ["switch.c"], self.states.get, {}, 10, self.now, 120, own_minimum={"switch.c": 50}))

    def test_own_minimum_below_common_threshold_and_capacity(self):
        self.set_power("sensor.a", 60)
        result = mod.shedding_capacity(
            ["switch.a", "switch.b"], self.states.get, self.mapping, {}, 10, self.now, 120,
            own_minimum={"switch.a": 300})
        self.assertEqual((result["measured_w"], result["standby_switches"]), (800, ["switch.a"]))

    def test_priority_and_standby(self):
        self.assertEqual(self.choose(), "switch.b")
        self.set_power("sensor.a", 40)
        self.assertEqual(self.choose(), "switch.a")
        self.set_power("sensor.a", 10)
        self.assertEqual(self.choose(), "switch.b")

    def test_static_unmapped_and_off(self):
        self.assertEqual(self.choose({}), "switch.a")
        self.set_power("sensor.b", 0)
        self.assertEqual(self.choose(), "switch.c")
        self.states["switch.c"].state = "off"
        self.assertIsNone(self.choose())
        self.states["switch.a"].state = "off"
        self.set_power("sensor.a", 800)
        self.assertIsNone(self.choose())

    def test_invalid_and_stale_fall_back_to_priority(self):
        for value, unit, age in (
            ("unknown", "W", 0), ("unavailable", "W", 0), (0, "kWh", 0),
            ("nan", "W", 0), ("inf", "W", 0), (-5, "W", 0),
            (0, "W", 121), (0, "W", -10), (0, "W", 31),
        ):
            with self.subTest(value=value, unit=unit, age=age):
                self.set_power("sensor.a", value, unit, age)
                self.assertEqual(self.choose(), "switch.a")
        del self.states["sensor.a"]
        self.assertEqual(self.choose(), "switch.a")

    def test_kw_and_fresh_repeated_measurement(self):
        self.set_power("sensor.a", 0.005, "kW")
        self.assertEqual(self.choose(), "switch.b")
        self.set_power("sensor.a", 0.015, "kW")
        self.assertEqual(self.choose(), "switch.a")
        self.set_power("sensor.a", 0, age=300)
        self.states["sensor.a"].last_reported = self.now
        self.assertEqual(self.choose(), "switch.b")


class TestSheddingCapacity(TestLoadSelection):
    def capacity(self, mapping=None, excluded=()):
        return mod.shedding_capacity(
            ["switch.a", "switch.b", "switch.c", "switch.b"],
            self.states.get, self.mapping if mapping is None else mapping,
            {"switch.c": 600, "switch.b": 1500}, 10, self.now, 120,
            excluded=excluded,
        )

    def test_measured_subtotal_and_unverified_maximum(self):
        result = self.capacity()
        self.assertEqual(result["measured_w"], 800)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["standby_switches"], ["switch.a"])
        self.assertEqual(result["unknown_switches"], ["switch.c"])
        self.assertEqual(result["configured_maxima_w"], {"switch.c": 600})

    def test_off_and_pending_not_counted(self):
        self.states["switch.c"].state = "off"
        self.assertEqual(self.capacity()["status"], "measured")
        self.assertEqual(self.capacity()["measured_w"], 800)
        result = self.capacity(excluded={"switch.b"})
        self.assertEqual(result["measured_w"], 0)
        self.assertEqual(result["excluded_switches"], ["switch.b"])

    def test_unknown_not_reported_as_zero(self):
        self.states["switch.a"].state = "off"
        self.states["switch.c"].state = "off"
        self.set_power("sensor.b", 800, age=121)
        result = self.capacity()
        self.assertIsNone(result["measured_w"])
        self.assertEqual(result["configured_maxima_w"], {"switch.b": 1500})
        self.assertEqual(result["status"], "unknown")

    def test_duplicate_sensor_never_double_counted(self):
        result = self.capacity(mapping={
            "switch.a": "sensor.b", "switch.b": "sensor.b",
        })
        self.assertIsNone(result["measured_w"])
        self.assertEqual(len(result["unknown_switches"]), 3)

    def test_unavailable_switch_and_kw(self):
        self.states["switch.c"].state = "unavailable"
        self.set_power("sensor.b", 2.4, "kW")
        result = self.capacity()
        self.assertEqual(result["measured_w"], 2400)
        self.assertEqual(result["unknown_switches"], ["switch.c"])
        self.assertEqual(result["configured_maxima_w"], {})

    def test_no_switches_is_zero_for_switch_scope(self):
        result = mod.shedding_capacity(
            [], self.states.get, {}, {}, 10, self.now, 120,
        )
        self.assertEqual(result["measured_w"], 0)
        self.assertEqual(result["status"], "measured")


if __name__ == "__main__":
    unittest.main()
