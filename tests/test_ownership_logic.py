"""Standalone tests for ownership across restarts, max-off and min-on."""
import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

module_path = (Path(__file__).resolve().parents[1] / "custom_components"
               / "v15_lastmanagement" / "ownership_logic.py")
spec = importlib.util.spec_from_file_location("v15_ownership", module_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

NOW = datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)


def ago(seconds):
    return NOW - timedelta(seconds=seconds)


class TestRestartDecision(unittest.TestCase):
    def test_short_interruption_adopts(self):
        self.assertEqual(mod.restart_decision(NOW, ago(60), ago(400), 300, 1800), mod.ADOPT)

    def test_long_interruption_restores(self):
        self.assertEqual(mod.restart_decision(NOW, ago(301), ago(400), 300, 1800), mod.RESTORE)

    def test_max_off_elapsed_during_restart_restores(self):
        self.assertEqual(mod.restart_decision(NOW, ago(60), ago(1800), 300, 1800), mod.RESTORE)

    def test_unknown_heartbeat_restores(self):
        self.assertEqual(mod.restart_decision(NOW, None, ago(100), 300, 1800), mod.RESTORE)
        self.assertEqual(mod.restart_decision(NOW, ago(10), None, 300, 1800), mod.RESTORE)

    def test_clock_backwards_restores(self):
        future = NOW + timedelta(seconds=30)
        self.assertEqual(mod.restart_decision(NOW, future, ago(100), 300, 1800), mod.RESTORE)
        self.assertEqual(mod.restart_decision(NOW, ago(10), future, 300, 1800), mod.RESTORE)

    def test_off_after_heartbeat_is_implausible(self):
        self.assertEqual(mod.restart_decision(NOW, ago(100), ago(50), 300, 1800), mod.RESTORE)

    def test_no_max_off_still_bounded_by_grace(self):
        self.assertEqual(mod.restart_decision(NOW, ago(60), ago(99999), 300, 0), mod.ADOPT)
        self.assertEqual(mod.restart_decision(NOW, ago(400), ago(500), 300, 0), mod.RESTORE)


class TestTimers(unittest.TestCase):
    def test_max_off_due(self):
        self.assertFalse(mod.max_off_due(NOW, ago(1799), 1800))
        self.assertTrue(mod.max_off_due(NOW, ago(1800), 1800))
        self.assertFalse(mod.max_off_due(NOW, ago(99999), 0))

    def test_min_off_elapsed(self):
        self.assertFalse(mod.min_off_elapsed(NOW, ago(179), 180))
        self.assertTrue(mod.min_off_elapsed(NOW, ago(180), 180))

    def test_min_on(self):
        self.assertFalse(mod.min_on_satisfied(NOW, ago(899), 900))
        self.assertTrue(mod.min_on_satisfied(NOW, ago(900), 900))
        self.assertTrue(mod.min_on_satisfied(NOW, ago(1), 0))
        self.assertTrue(mod.min_on_satisfied(NOW, None, 900))


class TestStoreFormat(unittest.TestCase):
    def test_roundtrip_keeps_order(self):
        owned = {"switch.b": ago(300), "switch.a": ago(200)}
        heartbeat, loaded = mod.deserialize(mod.serialize(ago(10), owned))
        self.assertEqual(heartbeat, ago(10))
        self.assertEqual(list(loaded), ["switch.b", "switch.a"])
        self.assertEqual(loaded["switch.a"], ago(200))

    def test_invalid_data_is_dropped(self):
        self.assertEqual(mod.deserialize(None), (None, {}))
        self.assertEqual(mod.deserialize({"version": 99}), (None, {}))
        data = {
            "version": mod.STORE_VERSION,
            "heartbeat": "garbage",
            "loads": [
                {"entity_id": "switch.ok", "off_at": ago(100).isoformat()},
                {"entity_id": "light.no", "off_at": ago(100).isoformat()},
                {"entity_id": "switch.naive", "off_at": "2026-12-10T13:00:00"},
                {"entity_id": "switch.ok", "off_at": ago(50).isoformat()},
                "nonsense",
            ],
        }
        heartbeat, owned = mod.deserialize(data)
        self.assertIsNone(heartbeat)
        self.assertEqual(owned, {"switch.ok": ago(100)})


if __name__ == "__main__":
    unittest.main()
