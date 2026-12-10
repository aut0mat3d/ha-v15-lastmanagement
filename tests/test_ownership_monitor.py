"""Ownership across restarts, max-off and min-on with minimal HA stubs.

NOT a full HA integration test (see qa_ha/test_ownership_runtime.py).
"""
import asyncio
from datetime import datetime, timedelta, timezone
import importlib
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "v15_lastmanagement"


def module(name, **attributes):
    result = types.ModuleType(name)
    result.__dict__.update(attributes)
    sys.modules[name] = result
    return result


module("homeassistant")
module("homeassistant.const", STATE_ON="on", STATE_OFF="off")
module("homeassistant.core", callback=lambda func: func)
module("homeassistant.helpers")
module("homeassistant.helpers.event",
       async_track_state_change_event=lambda *args: lambda: None,
       async_track_time_interval=lambda *args: lambda: None)
module("homeassistant.util")
clock = types.SimpleNamespace(now=datetime(2026, 12, 10, 14, 7, 30, tzinfo=timezone.utc))
module("homeassistant.util.dt", now=lambda: clock.now, utcnow=lambda: clock.now)
package = module("v15_ownership_test_package")
package.__path__ = [str(ROOT)]
coordinator = importlib.import_module("v15_ownership_test_package.coordinator")
const = importlib.import_module("v15_ownership_test_package.const")
ownership = importlib.import_module("v15_ownership_test_package.ownership_logic")

LOAD = "switch.freezer"
OTHER = "switch.fridge"


def ago(seconds):
    return clock.now - timedelta(seconds=seconds)


class FakeState:
    def __init__(self, value, attrs=None, age=0, changed=None):
        self.state = value
        self.attributes = attrs or {}
        self.last_updated = clock.now - timedelta(seconds=age)
        self.last_changed = changed if changed is not None else self.last_updated


class FakeServices:
    def __init__(self, hass):
        self.hass = hass
        self.calls = []
        self.device_responds = True

    async def async_call(self, domain, action, data, blocking=False):
        self.calls.append((domain, action, data["entity_id"]))
        if self.device_responds:
            entity_id = data["entity_id"]
            self.hass.states[entity_id] = FakeState("off" if action == "turn_off" else "on")
            if self.hass.monitor:
                self.hass.monitor._on_load_change(types.SimpleNamespace(data={
                    "entity_id": entity_id, "new_state": self.hass.states[entity_id],
                }))


class FakeHass:
    def __init__(self):
        self.states = {
            "sensor.grid": FakeState("450", {"unit_of_measurement": "W"}),
            LOAD: FakeState("on", changed=ago(3600)),
            OTHER: FakeState("on", changed=ago(3600)),
        }
        self.services = FakeServices(self)
        self.monitor = None
        self.tasks = []

    def async_create_task(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task


class FakeStore:
    """Shared between monitor instances like the file in .storage."""

    def __init__(self):
        self.data = None
        self.removed = False

    async def async_load(self):
        return self.data

    async def async_save(self, data):
        self.data = data

    def async_delay_save(self, data_func, delay=0):
        self.data = data_func()

    async def async_remove(self):
        self.data = None
        self.removed = True


class FakeEntry:
    entry_id = "ownership_entry"

    def __init__(self, **options):
        self.data = {const.CONF_GRID: "sensor.grid", const.CONF_LIMIT: 1.0,
                     const.CONF_RESERVE: 0.2, const.CONF_REVERSED: False,
                     const.CONF_LOADS: [LOAD, OTHER]}
        self.options = {
            const.CONF_RESTORE: True,
            const.CONF_RESTORE_POWERS: {LOAD: 200, OTHER: 200},
            const.CONF_RESTORE_MARGIN: 100,
            const.CONF_RESTORE_MIN_OFF: 180,
            const.CONF_RESTORE_STABLE: 90,
            const.CONF_PERSIST_OWNERSHIP: True,
            const.CONF_MAX_OFF: 1800,
            const.CONF_MIN_ON: 900,
            const.CONF_RESTART_GRACE: 300,
            **options,
        }


def make_monitor(hass, store, **options):
    monitor = coordinator.V15Monitor(hass, FakeEntry(**options))
    monitor._create_ownership_store = lambda: store
    hass.monitor = monitor
    return monitor


async def drain(hass):
    while hass.tasks:
        await hass.tasks.pop(0)


class TestOwnershipMonitor(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clock.now = datetime(2026, 12, 10, 14, 7, 30, tzinfo=timezone.utc)
        self.hass = FakeHass()
        self.store = FakeStore()

    async def start(self, **options):
        monitor = make_monitor(self.hass, self.store, **options)
        await monitor.async_start()
        await drain(self.hass)
        return monitor

    def own(self, monitor, entity_id, off_seconds):
        self.hass.states[entity_id] = FakeState("off", changed=ago(off_seconds))
        monitor.managed_off[entity_id] = ago(off_seconds)
        monitor._save_ownership()

    async def test_option_off_removes_old_store_and_forgets(self):
        self.store.data = ownership.serialize(ago(10), {LOAD: ago(100)})
        monitor = await self.start(**{const.CONF_PERSIST_OWNERSHIP: False,
                                      const.CONF_MAX_OFF: 0, const.CONF_MIN_ON: 0})
        self.assertTrue(self.store.removed)
        self.assertFalse(monitor.restart_pending)
        self.assertFalse(monitor.managed_off)

    async def test_shed_is_persisted(self):
        monitor = await self.start()
        monitor.enabled, monitor.simulation = True, False
        monitor.data = {"trusted_for_control": True, "at_risk": True}
        await monitor.async_shed()
        _heartbeat, owned = ownership.deserialize(self.store.data)
        self.assertEqual(list(owned), [LOAD])

    async def test_short_restart_adopts_without_switching(self):
        first = await self.start()
        self.own(first, LOAD, 400)
        await first.async_stop()
        clock.now += timedelta(seconds=60)
        monitor = await self.start()
        self.assertIn(LOAD, monitor.managed_off)
        self.assertNotIn(LOAD, monitor.force_restore)
        self.assertEqual(monitor.managed_off[LOAD], ago(460))
        self.assertEqual(self.hass.services.calls, [])

    async def test_long_restart_switches_on_even_without_live_control(self):
        first = await self.start()
        self.own(first, LOAD, 400)
        await first.async_stop()
        clock.now += timedelta(seconds=301)
        monitor = await self.start()
        self.assertFalse(monitor.enabled)
        self.assertEqual(self.hass.services.calls, [("switch", "turn_on", LOAD)])
        self.assertNotIn(LOAD, monitor.managed_off)
        self.assertIn("nach Neustart", monitor.last_action)
        _heartbeat, owned = ownership.deserialize(self.store.data)
        self.assertEqual(owned, {})

    async def test_restart_waits_for_unavailable_switch(self):
        first = await self.start()
        self.own(first, LOAD, 400)
        await first.async_stop()
        clock.now += timedelta(seconds=600)
        self.hass.states[LOAD] = FakeState("unavailable")
        monitor = await self.start()
        self.assertIn(LOAD, monitor.restart_pending)
        self.assertEqual(self.hass.services.calls, [])
        # Still persisted while waiting.
        _heartbeat, owned = ownership.deserialize(self.store.data)
        self.assertIn(LOAD, owned)
        self.hass.states[LOAD] = FakeState("off")
        monitor.update()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls, [("switch", "turn_on", LOAD)])

    async def test_restart_switch_already_on_releases(self):
        first = await self.start()
        self.own(first, LOAD, 400)
        await first.async_stop()
        clock.now += timedelta(seconds=600)
        self.hass.states[LOAD] = FakeState("on")
        monitor = await self.start()
        self.assertFalse(monitor.restart_pending)
        self.assertFalse(monitor.managed_off)
        self.assertEqual(self.hass.services.calls, [])

    async def test_removed_from_config_is_switched_on(self):
        first = await self.start()
        self.own(first, LOAD, 400)
        await first.async_stop()
        clock.now += timedelta(seconds=30)
        monitor = make_monitor(self.hass, self.store)
        monitor.load_entities = [OTHER]
        await monitor.async_start()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls, [("switch", "turn_on", LOAD)])

    async def test_max_off_forces_restore_over_budget_and_live_off(self):
        monitor = await self.start()
        self.own(monitor, LOAD, 1799)
        self.hass.states["sensor.grid"] = FakeState("5000", {"unit_of_measurement": "W"})
        monitor.update()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls, [])
        clock.now += timedelta(seconds=1)
        monitor.update()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls, [("switch", "turn_on", LOAD)])
        self.assertIn("Sperrzeit", monitor.last_action)

    async def test_late_confirmation_keeps_forced_reason(self):
        # Real devices (MQTT, Zigbee) confirm after the blocking call returns.
        monitor = await self.start()
        self.own(monitor, LOAD, 1800)
        self.hass.services.device_responds = False
        monitor.update()
        await drain(self.hass)
        self.assertIn("Rückmeldung offen", monitor.last_action)
        self.hass.states[LOAD] = FakeState("on")
        monitor._on_load_change(types.SimpleNamespace(data={
            "entity_id": LOAD, "new_state": self.hass.states[LOAD]}))
        self.assertIn("Sperrzeit abgelaufen, bestätigt", monitor.last_action)
        self.assertFalse(monitor.forced_labels)

    async def test_forced_restore_respects_min_off(self):
        # Long interruption (301 s), load off for only 451 s, minimum off 600 s.
        self.hass.states[LOAD] = FakeState("off")
        self.store.data = ownership.serialize(ago(301), {LOAD: ago(451)})
        monitor = await self.start(**{const.CONF_RESTORE_MIN_OFF: 600})
        self.assertIn(LOAD, monitor.force_restore)
        self.assertEqual(self.hass.services.calls, [])
        clock.now += timedelta(seconds=150)
        monitor.update()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls, [("switch", "turn_on", LOAD)])

    async def test_unconfirmed_forced_restore_is_retried(self):
        monitor = await self.start()
        self.own(monitor, LOAD, 1800)
        self.hass.services.device_responds = False
        monitor.update()
        await drain(self.hass)
        self.assertEqual(len(self.hass.services.calls), 1)
        self.assertIn(LOAD, monitor.managed_off)
        clock.now += timedelta(seconds=30)
        monitor.update()
        await drain(self.hass)
        self.assertEqual(len(self.hass.services.calls), 1)
        clock.now += timedelta(seconds=31)
        monitor.update()
        await drain(self.hass)
        self.assertEqual(len(self.hass.services.calls), 2)
        self.hass.services.device_responds = True
        clock.now += timedelta(seconds=61)
        monitor.update()
        await drain(self.hass)
        self.assertNotIn(LOAD, monitor.managed_off)

    async def test_forced_restores_are_staggered(self):
        monitor = await self.start()
        self.own(monitor, LOAD, 2000)
        self.own(monitor, OTHER, 1900)
        monitor.update()
        await drain(self.hass)
        monitor.update()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls, [("switch", "turn_on", LOAD)])
        clock.now += timedelta(seconds=10)
        monitor.update()
        await drain(self.hass)
        self.assertEqual(self.hass.services.calls[-1], ("switch", "turn_on", OTHER))

    async def test_min_on_protects_recently_restored_load(self):
        monitor = await self.start()
        self.hass.states[LOAD] = FakeState("on", changed=ago(100))
        self.hass.states[OTHER] = FakeState("on", changed=ago(1000))
        self.assertEqual(monitor._first_on_switch(), OTHER)
        self.hass.states[OTHER] = FakeState("on", changed=ago(10))
        self.assertIsNone(monitor._first_on_switch())
        clock.now += timedelta(seconds=800)
        self.assertEqual(monitor._first_on_switch(), LOAD)

    async def test_manual_on_releases_and_persists(self):
        monitor = await self.start()
        self.own(monitor, LOAD, 400)
        self.hass.states[LOAD] = FakeState("on")
        monitor._on_load_change(types.SimpleNamespace(data={
            "entity_id": LOAD, "new_state": self.hass.states[LOAD]}))
        _heartbeat, owned = ownership.deserialize(self.store.data)
        self.assertEqual(owned, {})

    async def test_diagnostics_snapshot(self):
        monitor = await self.start()
        self.own(monitor, LOAD, 100)
        snap = monitor.ownership_snapshot(clock.now)
        self.assertTrue(snap["persistent"])
        self.assertEqual(snap["owned"][LOAD]["forced_restore_due"],
                         (ago(100) + timedelta(seconds=1800)).isoformat())


if __name__ == "__main__":
    unittest.main()
