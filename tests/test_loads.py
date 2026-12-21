"""Load subentry helpers without a Home Assistant runtime."""
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest

# Bare package (no __init__ execution, which needs Home Assistant).
_pkg = ModuleType("v15_loads_pkg")
_pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/v15_lastmanagement")]
sys.modules["v15_loads_pkg"] = _pkg
loads = importlib.import_module("v15_loads_pkg.loads")


def sub(data, kind="load"):
    return SimpleNamespace(subentry_type=kind, data=data)


class TestLegacyMigration(unittest.TestCase):
    def test_options_win_and_other_keys_survive(self):
        data = {"load_switches": ["switch.old"], "restore_load_watts": {"switch.old": 1500},
                "load_power_sensors": {}, "limit_kw": 5.0, "future": 1}
        options = {"load_switches": ["switch.b", "switch.a"],
                   "restore_load_watts": {"switch.a": 60, "switch.b": 350},
                   "load_power_sensors": {"switch.a": "sensor.a"}, "limit_kw": 4.0}
        new_data, new_options, result = loads.migrate_legacy(data, options)
        self.assertEqual(new_data, {"limit_kw": 5.0, "future": 1})
        self.assertEqual(new_options, {"limit_kw": 4.0})
        self.assertEqual(result, [
            {"switch_entity": "switch.b", "priority": 1, "min_off_minutes": 3,
             "shed_watts": 350.0},
            {"switch_entity": "switch.a", "priority": 2, "min_off_minutes": 3,
             "shed_watts": 60.0, "power_sensor": "sensor.a"},
        ])

    def test_data_only_entry(self):
        _, _, result = loads.migrate_legacy({"load_switches": ["switch.a"]}, {})
        self.assertEqual(result, [{"switch_entity": "switch.a", "priority": 1,
                                   "min_off_minutes": 3}])

    def test_general_min_off_becomes_per_load_minutes(self):
        _, options, result = loads.migrate_legacy(
            {}, {"load_switches": ["switch.a"], "restore_min_off_seconds": 90})
        self.assertEqual(result[0]["min_off_minutes"], 2)  # rounded up
        # The general value stays (Home Connect minimum pause).
        self.assertEqual(options["restore_min_off_seconds"], 90)
        self.assertEqual(loads.migrated_min_off_minutes(180), 3)
        self.assertEqual(loads.migrated_min_off_minutes("x"), 5)
        self.assertEqual(loads.min_off_seconds({"min_off_minutes": 3}), 180)
        self.assertEqual(loads.min_off_seconds({"min_off_minutes": 0}), 0)
        self.assertEqual(loads.min_off_seconds({}), 300)
        self.assertEqual(loads.min_off_seconds(None), 300)

    def test_invalid_watts_are_not_carried_over(self):
        _, _, result = loads.migrate_legacy(
            {}, {"load_switches": ["switch.a", "switch.b"],
                 "restore_load_watts": {"switch.a": 5, "switch.b": "x"}})
        self.assertTrue(all("shed_watts" not in load for load in result))


class TestFlatSettings(unittest.TestCase):
    def test_priority_order_and_stable_ties(self):
        entry = SimpleNamespace(data={}, options={}, subentries={
            "1": sub({"switch_entity": "switch.c", "priority": 2}),
            "2": sub({"switch_entity": "switch.a", "priority": 1, "shed_watts": 100}),
            "3": sub({"switch_entity": "switch.b", "priority": 2, "power_sensor": "sensor.b"}),
            "4": sub({"other": True}, kind="something_else"),
        })
        self.assertEqual(loads.load_settings(entry), {
            "load_switches": ["switch.a", "switch.c", "switch.b"],
            "restore_load_watts": {"switch.a": 100.0},
            "load_power_sensors": {"switch.b": "sensor.b"},
            "load_details": {},
        })

    def test_equal_priority_alphabetical_like_the_list(self):
        def named(title, data):
            return SimpleNamespace(subentry_type="load", data=data, title=title)
        entry = SimpleNamespace(data={}, options={}, subentries={
            "1": named("2 · Zebra", {"switch_entity": "switch.z", "priority": 2}),
            "2": named("2 · apple 10", {"switch_entity": "switch.a10", "priority": 2}),
            "3": named("2 · Apple 9", {"switch_entity": "switch.a9", "priority": 2}),
            "4": named("1 · Last", {"switch_entity": "switch.l", "priority": 1}),
        })
        self.assertEqual(loads.load_settings(entry)["load_switches"],
                         ["switch.l", "switch.a9", "switch.a10", "switch.z"])

    def test_unmigrated_entry_keeps_legacy_values(self):
        entry = SimpleNamespace(data={"load_switches": ["switch.x"]}, options={}, subentries={})
        self.assertEqual(loads.load_settings(entry)["load_switches"], ["switch.x"])

    def test_entry_without_subentries_attribute(self):
        entry = SimpleNamespace(data={}, options={"load_switches": ["switch.y"]})
        self.assertEqual(loads.load_settings(entry)["load_switches"], ["switch.y"])

    def test_next_priority(self):
        self.assertEqual(loads.next_priority([]), 1)
        self.assertEqual(loads.next_priority([{"priority": 3}, {"priority": "x"}]), 4)


class TestTitles(unittest.TestCase):
    def test_title_parts(self):
        load = {"priority": 2, "shed_watts": 60.0, "power_sensor": "sensor.k"}
        self.assertEqual(loads.load_title("Kühlschrank KG 1", load), "2 · Kühlschrank KG 1 · 60 W · 📈")
        self.assertEqual(loads.load_title("Lamp", {"priority": 1}), "1 · Lamp")

    def test_base_name_round_trip_and_rename(self):
        for title, name in [("2 · Kühlschrank KG 1 · 60 W · 📈", "Kühlschrank KG 1"),
                            ("1 · Lamp", "Lamp"), ("1 · A · B · 7.5 W", "A · B"),
                            ("Renamed by user", "Renamed by user"), ("", "")]:
            self.assertEqual(loads.base_name(title), name)


if __name__ == "__main__":
    unittest.main()


class TestLoadDetails3b(unittest.TestCase):
    def test_flatten_drops_3a_defaults(self):
        data = loads.flatten_sections({
            "switch_entity": "switch.a", "priority": 2, "load_type": "simple",
            "shed_from_measurement": True, "restore_from_measurement": False,
            "times": {"max_off_minutes": 40.0, "max_requests_per_day": 0},
            "energy_account": {"charge_loss_percent": 25},
            "fallback": {"device_fallback": False, "non_critical": False}})
        # No sensor: measurement flags vanish; simple: no energy account; 0 requests = unlimited;
        # an unchecked device fallback is kept as False (the form shows it checked otherwise).
        self.assertEqual(data, {"switch_entity": "switch.a", "priority": 2, "max_off_minutes": 40,
                                "device_fallback": False})
        self.assertIsInstance(data["max_off_minutes"], int)

    def test_flatten_keeps_deferrable_account(self):
        data = loads.flatten_sections({
            "switch_entity": "switch.ps", "priority": 1, "load_type": "deferrable",
            "power_sensor": "sensor.ps", "shed_from_measurement": True,
            "energy_account": {"max_deficit_wh": 250, "charge_loss_percent": 25}})
        self.assertEqual(data["load_type"], "deferrable")
        self.assertEqual(data["max_deficit_wh"], 250)
        self.assertTrue(data["shed_from_measurement"])

    def test_section_values_roundtrip(self):
        flat = {"switch_entity": "switch.ps", "priority": 1, "load_type": "deferrable",
                "power_sensor": "sensor.ps", "max_off_minutes": 150,
                "max_deficit_wh": 250, "non_critical": True}
        values = loads.section_values(flat)
        self.assertEqual(values["times"], {"max_off_minutes": 150})
        self.assertEqual(values["energy_account"], {"max_deficit_wh": 250})
        self.assertEqual(values["fallback"], {"non_critical": True})
        self.assertEqual(loads.flatten_sections(values), flat)

    def test_detail_errors(self):
        err = loads.detail_error
        none = loads.FALLBACK_NONE
        self.assertEqual(err({"load_type": "deferrable"}, none), "deferrable_needs_sensor")
        self.assertEqual(err({"load_type": "deferrable", "power_sensor": "s"}, none),
                         "deferrable_needs_limit")
        self.assertIsNone(err({"load_type": "deferrable", "power_sensor": "s",
                               "max_off_minutes": 150}, none))
        self.assertEqual(err({"restore_watts": 240}, none), "restore_without_shed_power")
        self.assertIsNone(err({"restore_watts": 240, "shed_from_measurement": True}, none))
        self.assertEqual(err({"min_off_minutes": 30, "max_off_minutes": 10}, none),
                         "min_off_above_max_off")
        self.assertEqual(err({"device_fallback": True, "max_off_minutes": 40}, none),
                         "fallback_not_supported")
        self.assertEqual(err({"device_fallback": True}, "tasmota"), "fallback_needs_max_off")

    def test_non_critical_confirmation(self):
        need = loads.needs_non_critical
        self.assertTrue(need({}, "tasmota"))
        self.assertFalse(need({"device_fallback": True}, "tasmota"))
        self.assertTrue(need({"device_fallback": True}, loads.FALLBACK_NONE))
        self.assertFalse(need({"non_critical": True}, loads.FALLBACK_NONE))

    def test_fallback_capability(self):
        cap = loads.fallback_capability
        self.assertEqual(cap("shelly", 2), "shelly")
        self.assertEqual(cap("shelly", 1), "none")
        self.assertEqual(cap("shelly", None), "none")
        self.assertEqual(cap("tasmota"), "tasmota")
        self.assertEqual(cap("zha"), "none")

    def test_title_with_deferrable_mark(self):
        load = {"priority": 1, "shed_watts": 100, "load_type": "deferrable",
                "power_sensor": "sensor.ps"}
        title = loads.load_title("Powerstation", load)
        self.assertEqual(title, "1 · Powerstation · 100 W · 🔋 · 📈")
        self.assertEqual(loads.base_name(title), "Powerstation")

    def test_details_reach_flat_settings(self):
        entry = SimpleNamespace(data={}, options={}, subentries={
            "1": sub({"switch_entity": "switch.ps", "priority": 1, "load_type": "deferrable",
                      "max_deficit_wh": 250}),
            "2": sub({"switch_entity": "switch.old", "priority": 2})})
        details = loads.load_settings(entry)["load_details"]
        self.assertEqual(details, {"switch.ps": {"load_type": "deferrable", "max_deficit_wh": 250}})


class TestTitleParsing(unittest.TestCase):
    def test_each_decoration_on_its_own(self):
        parse = loads.parse_title
        self.assertEqual(parse("2 · Kühlschrank KG 1 · 60 W · 📈"), ("Kühlschrank KG 1", 2, 60.0))
        self.assertEqual(parse("Kühlschrank KG 1 · 60 W · 📈"), ("Kühlschrank KG 1", None, 60.0))
        self.assertEqual(parse("4 · Kühlschrank KG 1"), ("Kühlschrank KG 1", 4, None))
        self.assertEqual(parse("2 · Kühl · Gefrier · 80,5 W · 🔋 · 📈"), ("Kühl · Gefrier", 2, 80.5))
        self.assertEqual(parse("0 · K · 5 W"), ("K", None, None))
        self.assertEqual(parse("12"), ("12", None, None))

    def test_title_changes(self):
        load = {"priority": 2, "shed_watts": 60}
        self.assertEqual(loads.title_changes("2 · A · 60 W · 📈", load), ("A", {}))
        self.assertEqual(loads.title_changes("A", load), ("A", {}))
        self.assertEqual(loads.title_changes("5 · A · 75 W", load),
                         ("A", {"priority": 5, "shed_watts": 75.0}))
