"""3b step 5: device-side fallback against a simulated Tasmota plug."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.v15_lastmanagement import device_guard, tasmota_guard
from custom_components.v15_lastmanagement.const import DOMAIN
from test_load_subentries import (
    GRID, SW, PW, drive, loads_of, setup_legacy, lab_switch_services)

MAC = "AABBCCDDEEFF"
BUTTON = "ON button1#state=10 DO power1 2 ENDON"


class FakePlug:
    """Broker and plug in one; stands in for homeassistant.components.mqtt."""

    def __init__(self):
        self.online = True
        self.lost_replies = 0
        self.repeat_replies = False
        self.last_reply = None
        self.rules = {1: [True, BUTTON], 2: [False, ""], 3: [False, ""]}
        self.timers = {n: 0 for n in range(1, 9)}
        self.watchdog = 40          # None = no script
        self.watchdog_settable = True
        self.power_on_state = 1
        self.log = []
        self.subscribers = []

    async def async_wait_for_mqtt_client(self, hass):
        return True

    async def async_subscribe(self, hass, topic, callback):
        item = (topic, callback)
        self.subscribers.append(item)
        if topic == f"tasmota/discovery/{MAC}/config":
            callback(SimpleNamespace(payload=json.dumps(
                {"t": "plug", "ft": "%prefix%/%topic%/", "tp": ["cmnd", "stat", "tele"]})))
        return lambda: self.subscribers.remove(item)

    async def async_publish(self, hass, topic, payload, qos, retain):
        assert topic.startswith("cmnd/plug/") and not retain
        command = topic.removeprefix("cmnd/plug/")
        self.log.append((command, payload))
        if not self.online:
            raise TimeoutError      # the frozen clock would never let wait_for expire
        if self.lost_replies:
            self.lost_replies -= 1
            raise TimeoutError
        reply = json.dumps(self.answer(command, payload))
        copies = [self.last_reply] if self.repeat_replies and self.last_reply else []
        self.last_reply = reply
        for wanted, callback in list(self.subscribers):
            if wanted == "stat/plug/+":
                for payload in (*copies, reply):
                    callback(SimpleNamespace(payload=payload))

    def answer(self, command, payload):
        if command.startswith("RuleTimer"):
            self.timers[int(command[-1])] = int(payload)
            return {f"T{n}": v for n, v in self.timers.items()}
        if command.startswith("Rule"):
            rule = self.rules[int(command[-1])]
            if payload == "1":
                rule[0] = True
            elif payload:
                rule[1] = payload
            return {command: {"State": "ON" if rule[0] else "OFF", "Rules": rule[1]}}
        if command == "V15WatchdogStatus" and self.watchdog is not None:
            return {"V15Watchdog": {"max_off_min": self.watchdog}}
        if command == "V15WatchdogMaxOff" and self.watchdog is not None and self.watchdog_settable:
            self.watchdog = int(payload)
            return {command: "ok"}
        if command == "PulseTime1":
            return {command: {"Set": 0, "Remaining": 0}}
        if command == "PowerOnState":
            return {command: self.power_on_state}
        if command == "Timers":
            return {"Timers": "OFF"}
        return {"Command": "Unknown"}


@pytest.fixture
def plug(monkeypatch):
    fake = FakePlug()
    monkeypatch.setattr(tasmota_guard, "mqtt", fake)
    monkeypatch.setattr(tasmota_guard, "REPLY_TIMEOUT_S", 0.05)
    return fake


async def start(hass, freezer, plug, **details):
    begin = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(begin)
    er.async_get(hass).async_get_or_create(
        "switch", "tasmota", f"{MAC}_switch_relay_0", suggested_object_id=SW[0].split(".")[1])
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "min_off_minutes": 1, "max_off_minutes": 30, "device_fallback": True,
        "limit_priority": False, **details})
    await hass.async_block_till_done(wait_background_tasks=True)
    lab_switch_services(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    return entry, monitor, begin


def issues(hass):
    return {i.translation_key: i for (d, _), i in ir.async_get(hass).issues.items() if d == DOMAIN}


async def test_rule_is_set_up_and_timers_run_only_while_shed(hass, freezer, plug):
    entry, monitor, t = await start(hass, freezer, plug)
    guard = monitor.guards[SW[0]]
    assert guard.ready and issues(hass) == {}
    assert plug.rules[1] == [True, BUTTON]                      # owner's rule untouched
    assert plug.rules[2] == [True, device_guard.rule_text(1, 7, 8)]
    assert plug.timers[7] == plug.timers[8] == 0
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, t, 90)
    assert hass.states.get(SW[0]).state == "off"
    assert (plug.timers[7], plug.timers[8]) == (600, 1920)
    plug.log.clear()
    t = await drive(hass, freezer, t, 320)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert plug.log.count(("RuleTimer7", "600")) == 2           # renewed every 150 s
    assert not any(command == "RuleTimer8" for command, _ in plug.log)  # hard limit is not
    hass.states.async_set(SW[0], "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert plug.timers[7] == plug.timers[8] == 0                # off by hand now stays off
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert plug.subscribers == []


@pytest.mark.parametrize("mode", ["off", "trial"])
async def test_no_renewal_unless_active(hass, freezer, plug, mode):
    """Off/Trial: the permission runs out and the plug switches on by itself."""
    entry, monitor, t = await start(hass, freezer, plug)
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, t, 90)
    assert hass.states.get(SW[0]).state == "off"
    await monitor.async_set_operating_mode(mode)
    plug.log.clear()
    t = await drive(hass, freezer, t, 320)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not any(command.startswith("RuleTimer") for command, _ in plug.log)
    await monitor.async_set_operating_mode("active")            # back in time: renewed at once
    t = await drive(hass, freezer, t, 10)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ("RuleTimer7", "600") in plug.log
    await monitor.async_set_operating_mode(mode)
    for _ in range(3):                                          # the plug itself, not a stranger
        hass.states.async_set(SW[0], "on")
        await hass.async_block_till_done(wait_background_tasks=True)
        monitor.managed_off[SW[0]] = t
        hass.states.async_set(SW[0], "off")
        await hass.async_block_till_done(wait_background_tasks=True)
    assert "guard_foreign_on" not in issues(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_outdated_copy_of_a_reply_is_ignored(hass, freezer, plug, caplog):
    """Tasmota answers twice right after switching; the copy comes too late."""
    entry, monitor, t = await start(hass, freezer, plug)
    await monitor.async_set_operating_mode("active")
    await drive(hass, freezer, t, 90)
    assert plug.timers[7] == 600 and plug.timers[8] == 1920
    plug.repeat_replies = True
    hass.states.async_set(SW[0], "on")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert plug.timers[7] == plug.timers[8] == 0
    assert "could not stop the fallback timers" not in caplog.text


async def test_not_shed_if_the_plug_does_not_confirm(hass, freezer, plug):
    entry, monitor, t = await start(hass, freezer, plug)
    await monitor.async_set_operating_mode("active")
    plug.online = False
    await drive(hass, freezer, t, 90)
    assert hass.states.get(SW[0]).state == "on"
    assert monitor.shed_blocks[SW[0]] == "guard"
    assert hass.states.get(SW[1]).state == "off"                # the next load takes over
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_no_free_slot_blocks_and_reports(hass, freezer, plug):
    for slot in (2, 3):
        plug.rules[slot] = [True, "ON Time#Minute=60 DO Power1 1 ENDON"]
    entry, monitor, t = await start(hass, freezer, plug)
    assert monitor.guards[SW[0]].status == "no_slot"
    found = issues(hass)
    assert found["guard_no_slot"].severity == ir.IssueSeverity.ERROR
    assert "Time#Minute=60" in found["guard_rule_conflict"].translation_placeholders["detail"]
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, t, 90)
    assert hass.states.get(SW[0]).state == "on"
    plug.rules[2] = [False, ""]                                 # owner clears a slot
    plug.rules[3] = [False, ""]
    await drive(hass, freezer, t, 310)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert monitor.guards[SW[0]].ready and issues(hass) == {}
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_watchdog_time_is_set_and_shown(hass, freezer, plug):
    entry, monitor, _ = await start(hass, freezer, plug)
    assert plug.watchdog == 40                                  # empty: never touched
    first = loads_of(entry)[0]
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"), context={"source": SOURCE_RECONFIGURE, "subentry_id": first.subentry_id})
    fallback = next(v for k, v in result["data_schema"].schema.items() if k == "fallback").schema.schema
    field = next(k for k in fallback if k == "watchdog_minutes")
    assert field.description["suggested_value"] == 40
    hass.config_entries.async_update_subentry(entry, first, data={**first.data, "watchdog_minutes": 0})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert plug.watchdog == 0
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor.load_overview()[SW[0]]["device_guard"]["watchdog_minutes"] == 0
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_notices_old_watchdog_and_power_on_state(hass, freezer, plug):
    plug.watchdog_settable = False
    plug.power_on_state = 3
    entry, monitor, _ = await start(hass, freezer, plug, watchdog_minutes=60)
    assert set(issues(hass)) == {"guard_watchdog_outdated", "guard_power_on_state"}
    assert monitor.guards[SW[0]].ready                          # notices do not block
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_switched_on_by_someone_else_twice(hass, freezer, plug):
    entry, monitor, t = await start(hass, freezer, plug)
    from homeassistant.util import dt as dt_util
    await monitor.async_set_operating_mode("active")
    for expected in (False, True):
        monitor.managed_off[SW[0]] = dt_util.now()
        hass.states.async_set(SW[0], "off")
        await hass.async_block_till_done()
        hass.states.async_set(SW[0], "on")
        await hass.async_block_till_done(wait_background_tasks=True)
        assert ("guard_foreign_on" in issues(hass)) is expected
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_plug_that_answers_late_and_one_that_never_does(hass, freezer, plug):
    plug.online = False
    entry, monitor, t = await start(hass, freezer, plug)
    guard = monitor.guards[SW[0]]
    assert guard.status == "unreachable" and issues(hass) == {}   # MQTT may just be starting
    t = await drive(hass, freezer, t, 340)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert set(issues(hass)) == {"guard_unreachable"}
    plug.online = True
    await drive(hass, freezer, t, 310)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert guard.ready and issues(hass) == {}
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_first_replies_lost_after_reload(hass, freezer, plug):
    plug.lost_replies = 2
    entry, monitor, _ = await start(hass, freezer, plug)
    assert monitor.guards[SW[0]].ready
    assert await hass.config_entries.async_unload(entry.entry_id)
