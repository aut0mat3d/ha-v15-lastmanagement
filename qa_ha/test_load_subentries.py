"""Loads as config subentries: migration 1.1 -> 1.2 and the load forms.

The migration must keep every existing setting, assignment and priority;
the coordinator must see exactly the same flat load configuration as before.
"""

import pytest

from homeassistant.config_entries import SOURCE_USER, SOURCE_RECONFIGURE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.v15_lastmanagement.const import (
    DOMAIN, CONF_GRID, CONF_LIMIT, CONF_RESERVE, CONF_REVERSED, CONF_LOADS,
    CONF_STALE, CONF_RESTORE, CONF_RESTORE_POWERS, CONF_DYNAMIC_LOADS,
    CONF_LOAD_POWER_SENSORS, CONF_LOAD_MIN_W, CONF_RESTORE_STABLE,
    CONF_RESTORE_MIN_OFF, CONF_RESTORE_MARGIN, CONF_EVCC_CONFIGURED,
    CONF_PV_ENABLED, CONF_RESTART_LIVE, CONF_RESTART_PV, CONF_COST_CONFIGURED,
    CONF_HC_PAUSE,
)

GRID = "sensor.v15_lab_grid"
SW = [f"switch.lab_load_{n}" for n in range(1, 6)]
PW = [f"sensor.lab_load_{n}_power" for n in range(1, 6)]

BASE = {
    CONF_GRID: GRID, CONF_LIMIT: 5.0, CONF_RESERVE: 0.5,
    CONF_REVERSED: False, CONF_STALE: 120,
}
# Shape of a real 0.4.2 entry: stale values in data, current values in options.
LEGACY_DATA = {
    **BASE, CONF_LOADS: ["switch.old_lab_load"], CONF_RESTORE: True,
    CONF_RESTORE_POWERS: {"switch.old_lab_load": 1500.0},
    CONF_LOAD_POWER_SENSORS: {}, CONF_DYNAMIC_LOADS: False,
    "unknown_future_key": 300,
}
LEGACY_OPTIONS = {
    **BASE, CONF_LOADS: SW, CONF_RESTORE: True, CONF_DYNAMIC_LOADS: True,
    CONF_LOAD_MIN_W: 10.0,
    CONF_RESTORE_POWERS: {s: 100.0 * (n + 1) for n, s in enumerate(SW)},
    CONF_LOAD_POWER_SENSORS: dict(zip(SW, PW)),
    CONF_RESTORE_STABLE: 90, CONF_RESTORE_MIN_OFF: 180, CONF_RESTORE_MARGIN: 200.0,
    CONF_EVCC_CONFIGURED: False, CONF_PV_ENABLED: False, CONF_RESTART_LIVE: False,
    CONF_RESTART_PV: False, CONF_COST_CONFIGURED: False, CONF_HC_PAUSE: [],
}


FIRST_PAGE = ("switch_entity", "priority", "load_type", "power_sensor")


async def submit(hass, result, values):
    """Fill the two-page load form from one dict; stops at the first error."""
    configure = hass.config_entries.subentries.async_configure
    if result["step_id"] == "reconfigure":  # editing is one page
        return await configure(result["flow_id"], values)
    if result["step_id"] != "details":
        first = {k: v for k, v in values.items() if k in FIRST_PAGE}
        result = await configure(result["flow_id"], first)
        if result["type"] is not FlowResultType.FORM or result["step_id"] != "details":
            return result
    return await configure(
        result["flow_id"], {k: v for k, v in values.items() if k not in FIRST_PAGE})


def set_states(hass):
    hass.states.async_set(GRID, "1100", {"unit_of_measurement": "W"})
    for n, (switch, sensor) in enumerate(zip(SW, PW), start=1):
        hass.states.async_set(switch, "on", {"friendly_name": f"Lab load {n}"})
        hass.states.async_set(sensor, "50", {"unit_of_measurement": "W"})


async def setup_legacy(hass, data=LEGACY_DATA, options=LEGACY_OPTIONS):
    set_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, title="V15 Lab", unique_id="v15_main",
        data=data, options=options, version=1, minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def loads_of(entry):
    subs = [s for s in entry.subentries.values() if s.subentry_type == "load"]
    return sorted(subs, key=lambda s: s.data["priority"])


async def test_migration_keeps_order_watts_and_sensors(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    assert entry.minor_version == 3
    subs = loads_of(entry)
    assert [s.data["switch_entity"] for s in subs] == SW
    assert [s.data["priority"] for s in subs] == [1, 2, 3, 4, 5]
    assert [s.data["shed_watts"] for s in subs] == [100.0, 200.0, 300.0, 400.0, 500.0]
    assert [s.data["power_sensor"] for s in subs] == PW
    assert [s.unique_id for s in subs] == SW
    assert subs[0].title == "1 · Lab load 1 · 100 W · 📈"
    # Options won over the stale data; the old switch is not migrated.
    assert all(s.data["switch_entity"] != "switch.old_lab_load" for s in subs)
    # Only the three load keys are gone; everything else is unchanged.
    for key in (CONF_LOADS, CONF_RESTORE_POWERS, CONF_LOAD_POWER_SENSORS):
        assert key not in entry.data and key not in entry.options
    assert entry.data["unknown_future_key"] == 300
    assert entry.options[CONF_LOAD_MIN_W] == 10.0
    assert entry.options[CONF_DYNAMIC_LOADS] is True
    # The control logic sees exactly the former flat configuration.
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor.load_entities == SW
    assert monitor.load_power_sensors == dict(zip(SW, PW))
    assert monitor.config[CONF_RESTORE_POWERS] == LEGACY_OPTIONS[CONF_RESTORE_POWERS]
    assert not monitor.enabled


async def test_migration_runs_once_and_survives_reload(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    ids = set(entry.subentries)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert set(entry.subentries) == ids
    assert hass.data[DOMAIN][entry.entry_id].load_entities == SW


async def test_migration_without_loads(hass: HomeAssistant):
    entry = await setup_legacy(hass, data={**BASE, CONF_LOADS: []}, options={})
    assert entry.minor_version == 3
    assert not entry.subentries
    assert hass.data[DOMAIN][entry.entry_id].load_entities == []


async def test_migration_drops_duplicates_and_orphans(hass: HomeAssistant):
    options = {
        **LEGACY_OPTIONS, CONF_LOADS: [SW[1], SW[0], SW[1]],
        CONF_RESTORE_POWERS: {SW[0]: 100.0, SW[4]: 900.0},
        CONF_LOAD_POWER_SENSORS: {SW[1]: PW[1], SW[3]: PW[3]},
    }
    entry = await setup_legacy(hass, options=options)
    subs = loads_of(entry)
    assert [s.data["switch_entity"] for s in subs] == [SW[1], SW[0]]
    assert "shed_watts" not in subs[0].data
    assert subs[1].data["shed_watts"] == 100.0
    assert subs[0].data["power_sensor"] == PW[1]
    assert "power_sensor" not in subs[1].data


async def test_priority_change_reorders_after_reload(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(
        entry, first, data={**first.data, "priority": 9})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor.load_entities == SW[1:] + SW[:1]


async def test_add_load_form(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    new = "switch.lab_load_new"
    hass.states.async_set(new, "on", {"friendly_name": "New lab load"})
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"), context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    # Default priority: after the last configured load.
    schema = result["data_schema"].schema
    default = next(k for k in schema if k == "priority").default()
    assert default == 6
    # Same switch twice and the grid sensor are rejected.
    result = await submit(hass, result, {"switch_entity": SW[0], "priority": 6})
    assert result["errors"]["base"] == "load_already_configured"
    result = await submit(hass, result, {"switch_entity": new, "priority": 6, "power_sensor": GRID})
    assert result["errors"]["base"] == "load_power_sensor_conflict"
    result = await submit(hass, result, {"switch_entity": new, "priority": 6, "power_sensor": PW[0]})
    assert result["errors"]["base"] == "load_power_sensor_conflict"
    # 3b: a new load without device fallback must be confirmed as non-critical.
    result = await submit(hass, result, {"switch_entity": new, "priority": 6, "shed_watts": 800})
    assert result["errors"]["base"] == "non_critical_required"
    result = await submit(hass, result, {"switch_entity": new, "priority": 6, "shed_watts": 800,
                            "fallback": {"non_critical": True}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert result["title"] == "6 · New lab load · 800 W"
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor.load_entities == SW + [new]
    assert monitor.config[CONF_RESTORE_POWERS][new] == 800


async def test_edit_load_form(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    sub = loads_of(entry)[2]
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": sub.subentry_id})
    assert result["type"] is FlowResultType.FORM
    # Keeping its own switch and sensor is no conflict; clearing the sensor removes it.
    result = await submit(hass, result, {"switch_entity": SW[2], "priority": 3, "shed_watts": 333,
                                         "fallback": {"non_critical": True}})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].data == {
        "switch_entity": SW[2], "priority": 3, "shed_watts": 333, "non_critical": True}
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert SW[2] not in monitor.load_power_sensors
    assert monitor.load_entities == SW


async def test_options_form_without_load_list(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"})
    assert result["type"] is FlowResultType.FORM
    fields = {str(k) for k in result["data_schema"].schema}
    assert CONF_LOADS not in fields and CONF_LOAD_MIN_W in fields
    user = {k: entry.options[k] for k in fields if k in entry.options}
    result = await hass.config_entries.options.async_configure(result["flow_id"], user)
    # Restoration on: the familiar watt page lists the load switches.
    assert result["step_id"] == "restore"
    watts = {s: 111.0 for s in SW}
    result = await hass.config_entries.options.async_configure(result["flow_id"], watts)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert CONF_LOADS not in entry.options
    assert [s.data["shed_watts"] for s in loads_of(entry)] == [111.0] * 5
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor.load_entities == SW
    assert monitor.config[CONF_RESTORE_POWERS] == watts


async def test_new_setup_creates_load_subentries(hass: HomeAssistant):
    set_states(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**BASE, CONF_LOADS: SW[:2], CONF_RESTORE: True})
    assert result["step_id"] == "restore"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {SW[0]: 700, SW[1]: 900})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.minor_version == 3
    assert CONF_LOADS not in entry.data and CONF_RESTORE_POWERS not in entry.data
    subs = loads_of(entry)
    assert [(s.data["switch_entity"], s.data["priority"], s.data["shed_watts"])
            for s in subs] == [(SW[0], 1, 700.0), (SW[1], 2, 900.0)]
    assert hass.data[DOMAIN][entry.entry_id].load_entities == SW[:2]


async def test_priorities_page_reorders_and_retitles(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "priorities"})
    assert result["step_id"] == "priorities"
    labels = [str(k) for k in result["data_schema"].schema]
    assert labels == [f"Lab load {n}" for n in range(1, 6)]
    assert "| 1 | Lab load 1 | 100 | 📈 |" in result["description_placeholders"]["overview"]
    new = {label: prio for label, prio in zip(labels, [5, 4, 3, 2, 1])}
    result = await hass.config_entries.options.async_configure(result["flow_id"], new)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][entry.entry_id].load_entities == SW[::-1]
    assert loads_of(entry)[0].title == "1 · Lab load 5 · 500 W · 📈"
    assert CONF_DYNAMIC_LOADS in entry.options  # options untouched


async def test_rename_in_ha_keeps_name_and_rebuilds_prefix(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    sub = loads_of(entry)[1]
    hass.config_entries.async_update_subentry(entry, sub, title="Fridge")
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].title == "2 · Fridge · 200 W · 📈"
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": sub.subentry_id})
    result = await submit(hass, result, {"switch_entity": SW[1], "priority": 7, "shed_watts": 90,
                                         "fallback": {"non_critical": True}})
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].title == "7 · Fridge · 90 W"


# --- 3b: load types, times, energy account, device fallback -----------------

async def _start(hass, entry):
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"), context={"source": SOURCE_USER})


async def _add(hass, entry, user_input):
    return await submit(hass, await _start(hass, entry), user_input)


def _keys(result, section=None):
    schema = result["data_schema"].schema
    if section is None:
        return {str(k) for k in schema}
    key = next(k for k in schema if str(k) == section)
    return {str(k) for k in schema[key].schema.schema}


def _field(result, name, section=None):
    schema = result["data_schema"].schema
    if section is not None:
        key = next(k for k in schema if str(k) == section)
        schema = schema[key].schema.schema
    return next(k for k in schema if k == name)


async def test_page_two_depends_on_type_and_device(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    registry = er.async_get(hass)
    zha = registry.async_get_or_create("switch", "zha", "plug-1", suggested_object_id="zigbee_plug")
    tas = registry.async_get_or_create("switch", "tasmota", "plug-2", suggested_object_id="ts_plug")
    for entity_id in (zha.entity_id, tas.entity_id):
        hass.states.async_set(entity_id, "on", {"friendly_name": entity_id})
    configure = hass.config_entries.subentries.async_configure
    start = await _start(hass, entry)
    assert start["last_step"] is False  # button "Next", not "Submit"
    # Simple load on a Zigbee plug: no energy account, no device fallback switch.
    result = await configure(start["flow_id"], {"switch_entity": zha.entity_id, "priority": 6})
    assert result["step_id"] == "details"
    assert "energy_account" not in _keys(result)
    assert _keys(result, "fallback") == {"non_critical"}
    assert _field(result, "non_critical", "fallback").default() is False  # the owner has to confirm it
    assert result["description_placeholders"]["fallback"] == "–"
    # Deferrable load on a Tasmota plug: both appear.
    result = await configure((await _start(hass, entry))["flow_id"], {
        "switch_entity": tas.entity_id, "priority": 6, "load_type": "deferrable",
        "power_sensor": "sensor.ts_power"})
    assert "energy_account" in _keys(result)
    assert _keys(result, "fallback") == {"device_fallback", "non_critical"}
    assert _field(result, "non_critical", "fallback").default() is False
    assert result["description_placeholders"]["fallback"] == "Tasmota (RuleTimer)"
    assert _field(result, "charge_loss_percent", "energy_account").default() == 25
    assert _field(result, "device_fallback", "fallback").default() is True


async def test_new_load_with_sensor_defaults_to_measurement(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    hass.states.async_set("switch.ps", "on", {"friendly_name": "Powerstation"})
    result = await hass.config_entries.subentries.async_configure(
        (await _start(hass, entry))["flow_id"], {"switch_entity": "switch.ps", "priority": 6})
    assert _field(result, "shed_from_measurement").default() is True
    assert _field(result, "restore_from_measurement").default() is True
    # Without a sensor the checked default is dropped silently.
    result = await submit(hass, result, {
        "shed_watts": 100, "shed_from_measurement": True, "restore_from_measurement": True,
        "fallback": {"non_critical": True}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"switch_entity": "switch.ps", "priority": 6,
                              "shed_watts": 100, "non_critical": True}


async def test_deferrable_load(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    hass.states.async_set("switch.ps", "on", {"friendly_name": "Powerstation"})
    base = {"switch_entity": "switch.ps", "priority": 6, "load_type": "deferrable",
            "shed_watts": 100, "restore_watts": 240,
            "fallback": {"non_critical": True}}
    result = await _add(hass, entry, base)
    assert result["step_id"] == "user"
    assert result["errors"]["base"] == "deferrable_needs_sensor"
    with_sensor = {**base, "power_sensor": "sensor.ps_power"}
    result = await _add(hass, entry, with_sensor)
    assert result["errors"]["base"] == "deferrable_needs_limit"
    result = await _add(hass, entry, {
        **with_sensor, "shed_from_measurement": True, "restore_from_measurement": True,
        "times": {"max_off_minutes": 150, "max_requests_per_day": 10, "min_on_minutes": 0},
        "energy_account": {"max_deficit_wh": 250, "daily_quota_wh": 1000,
                           "charge_loss_percent": 25}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "6 · Powerstation · 100 W · 🔋 · 📈"
    assert result["data"] == {
        "switch_entity": "switch.ps", "priority": 6, "load_type": "deferrable",
        "power_sensor": "sensor.ps_power", "shed_watts": 100, "restore_watts": 240,
        "shed_from_measurement": True, "restore_from_measurement": True,
        "max_off_minutes": 150, "max_requests_per_day": 10, "min_on_minutes": 0,
        "max_deficit_wh": 250, "daily_quota_wh": 1000, "charge_loss_percent": 25,
        "non_critical": True}
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    details = monitor.config["load_details"]["switch.ps"]
    assert details["load_type"] == "deferrable" and details["max_deficit_wh"] == 250
    # Migrated loads carry only the former general minimum off time (180 s).
    assert all(monitor.config["load_details"][s] == {"min_off_minutes": 3} for s in SW)


async def test_simple_load_times(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    hass.states.async_set("switch.heater", "on", {"friendly_name": "Heater"})
    result = await _add(hass, entry, {
        "switch_entity": "switch.heater", "priority": 6, "shed_watts": 2000,
        "times": {"min_off_minutes": 30, "max_off_minutes": 10},
        "fallback": {"non_critical": True}})
    assert result["errors"]["base"] == "min_off_above_max_off"
    result = await submit(hass, result, {
        "shed_watts": 2000, "times": {"daily_quota_hours": 4.5, "max_requests_per_day": 0},
        "fallback": {"non_critical": True}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"switch_entity": "switch.heater", "priority": 6,
                              "shed_watts": 2000, "daily_quota_hours": 4.5,
                              "non_critical": True}


async def test_device_fallback_on_tasmota(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    tas = er.async_get(hass).async_get_or_create(
        "switch", "tasmota", "plug-2", suggested_object_id="ts_plug")
    hass.states.async_set(tas.entity_id, "on", {"friendly_name": "TS plug"})
    result = await _add(hass, entry, {
        "switch_entity": tas.entity_id, "priority": 6, "shed_watts": 50,
        "fallback": {"device_fallback": True}})
    assert result["errors"]["base"] == "fallback_needs_max_off"
    result = await submit(hass, result, {
        "shed_watts": 50, "times": {"max_off_minutes": 40},
        "fallback": {"device_fallback": True}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "non_critical" not in result["data"]
    # Unchecking is remembered (the form shows it checked otherwise).
    sub = next(s for s in entry.subentries.values() if s.data["switch_entity"] == tas.entity_id)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": sub.subentry_id})
    assert _field(result, "device_fallback", "fallback").default() is True  # stored True
    result = await submit(hass, result, {
        "switch_entity": tas.entity_id, "priority": 6, "shed_watts": 50,
        "fallback": {"device_fallback": False, "non_critical": True}})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries[sub.subentry_id].data["device_fallback"] is False
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": sub.subentry_id})
    assert _field(result, "device_fallback", "fallback").default() is False


async def test_switching_type_back_to_simple_drops_account(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    hass.states.async_set("switch.ps", "on", {"friendly_name": "Powerstation"})
    await _add(hass, entry, {
        "switch_entity": "switch.ps", "priority": 6, "load_type": "deferrable",
        "power_sensor": "sensor.ps_power", "shed_watts": 100,
        "energy_account": {"max_deficit_wh": 250}, "fallback": {"non_critical": True}})
    await hass.async_block_till_done()
    sub = next(s for s in entry.subentries.values() if s.data.get("switch_entity") == "switch.ps")
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": sub.subentry_id})
    assert "energy_account" in _keys(result)
    simple = {"switch_entity": "switch.ps", "priority": 6, "load_type": "simple",
              "power_sensor": "sensor.ps_power", "shed_watts": 100,
              "energy_account": {"max_deficit_wh": 250}, "fallback": {"non_critical": True}}
    # Other fields apply now: the page is shown again without the energy account.
    result = await submit(hass, result, simple)
    assert result["errors"]["base"] == "fields_changed"
    assert "energy_account" not in _keys(result)
    simple.pop("energy_account")
    result = await submit(hass, result, simple)
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    data = entry.subentries[sub.subentry_id].data
    assert "load_type" not in data and "max_deficit_wh" not in data


async def test_edit_migrated_load(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    sub = loads_of(entry)[0]
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "load"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": sub.subentry_id})
    # One page: first-page fields and details together.
    assert {"switch_entity", "load_type", "shed_watts", "times", "fallback"} <= _keys(result)
    # The form shows what applies: not stored = off for an existing load.
    assert _field(result, "shed_from_measurement").default() is False
    assert _field(result, "restore_from_measurement").default() is False
    assert _field(result, "shed_watts").description == {"suggested_value": 100.0}
    assert _field(result, "min_off_minutes", "times").description == {"suggested_value": 3}
    values = {"switch_entity": SW[0], "priority": 1, "power_sensor": PW[0],
              "shed_watts": 100, "times": {"min_off_minutes": 3, "max_off_minutes": 40}}
    # Migrated loads carry a 3b value: decide once (fallback or non-critical).
    result = await submit(hass, result, values)
    assert result["errors"]["base"] == "non_critical_required"
    result = await submit(hass, result, {**values, "fallback": {"non_critical": True}})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    data = entry.subentries[sub.subentry_id].data
    assert data["max_off_minutes"] == 40 and data["min_off_minutes"] == 3


async def test_per_load_min_off_used_by_coordinator(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor._min_off_s(SW[0]) == 180  # migrated from the general 180 s
    assert monitor._min_off_s("switch.unknown") == 300  # default 5 min


async def test_migration_1_2_to_1_3_moves_min_off_into_loads(hass: HomeAssistant):
    """A 3a entry (1.2): the general minimum off time goes into every load
    without its own value; the general value stays for Home Connect."""
    set_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, title="V15 Lab", unique_id="v15_main", version=1, minor_version=2,
        data=BASE, options={**BASE, CONF_RESTORE: True, CONF_RESTORE_MIN_OFF: 240},
        subentries_data=[
            {"subentry_type": "load", "unique_id": SW[0], "title": "1 · A",
             "data": {"switch_entity": SW[0], "priority": 1, "shed_watts": 100}},
            {"subentry_type": "load", "unique_id": SW[1], "title": "2 · B",
             "data": {"switch_entity": SW[1], "priority": 2, "min_off_minutes": 10}},
        ])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 3
    subs = loads_of(entry)
    assert subs[0].data == {"switch_entity": SW[0], "priority": 1, "shed_watts": 100,
                            "min_off_minutes": 4}
    assert subs[1].data["min_off_minutes"] == 10  # own value kept
    assert entry.options[CONF_RESTORE_MIN_OFF] == 240  # Home Connect minimum pause
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor._min_off_s(SW[0]) == 240


async def test_rename_dialog_edits_priority_and_power(hass: HomeAssistant):
    """HA's rename dialog offers the whole title: edited numbers are taken over,
    removed decorations are rebuilt, invalid values keep the stored ones."""
    entry = await setup_legacy(hass)
    sub = loads_of(entry)[1]

    async def rename(title):
        hass.config_entries.async_update_subentry(entry, entry.subentries[sub.subentry_id], title=title)
        await hass.async_block_till_done()
        return entry.subentries[sub.subentry_id]

    renamed = await rename("Fridge · 200 W · 📈")  # number removed: no doubled suffix
    assert renamed.title == "2 · Fridge · 200 W · 📈"
    renamed = await rename("7 · Fridge · 90 W · 📈")
    assert renamed.data["priority"] == 7 and renamed.data["shed_watts"] == 90
    assert renamed.title == "7 · Fridge · 90 W · 📈"
    assert hass.data[DOMAIN][entry.entry_id].load_entities[-1] == SW[1]
    renamed = await rename("0 · Fridge · 5 W")  # invalid: stored values stay
    assert renamed.data["priority"] == 7 and renamed.data["shed_watts"] == 90
    assert renamed.title == "7 · Fridge · 90 W · 📈"


async def test_learning_phase_load_is_not_shed(hass: HomeAssistant):
    """A load that asks for measurement but has neither an entered nor a
    learned value is in its learning phase: never a shedding candidate."""
    entry = await setup_legacy(hass)
    hass.states.async_set("switch.ps", "on", {"friendly_name": "Powerstation"})
    hass.states.async_set("sensor.ps_power", "100", {"unit_of_measurement": "W"})
    result = await _add(hass, entry, {
        "switch_entity": "switch.ps", "priority": 1, "power_sensor": "sensor.ps_power",
        "shed_from_measurement": True, "restore_from_measurement": True,
        "fallback": {"non_critical": True}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    monitor.update()
    assert monitor.effective["switch.ps"]["learning"] is True
    assert "switch.ps" not in monitor._sheddable_loads()
    assert monitor._restore_power("switch.ps") is None
    overview = monitor.load_overview()
    assert overview["switch.ps"]["status"] == "learning"
    # Legacy loads keep their entered values (their sensors only collect data).
    assert overview[SW[0]]["status"] == "collecting"
    assert overview[SW[0]]["restore_w"] == 100 and overview[SW[0]]["restore_source"] == "entered"
    ids = [s.entity_id for s in hass.states.async_all("sensor") if "lernphase" in s.entity_id]
    assert ids, [s.entity_id for s in hass.states.async_all("sensor")]
    assert hass.states.get(ids[0]).state == "1"
    # Learned data is written at unload.
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_learning_is_saved_regularly(hass: HomeAssistant, hass_storage):
    entry = await setup_legacy(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    learner = monitor.learners[SW[0]]
    learner.changed = True
    monitor._learning_saved = None
    monitor.update()
    await hass.async_block_till_done()
    key = f"v15_lastmanagement.{entry.entry_id}.learning"
    assert SW[0] in hass_storage[key]["data"]
    assert hass_storage[key]["data"][SW[0]]["sensor"] == PW[0]


async def test_learning_is_saved_when_ha_stops(hass: HomeAssistant, hass_storage):
    entry = await setup_legacy(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    monitor.learners[SW[0]].samples.append(123.0)
    hass.bus.async_fire("homeassistant_stop")
    await hass.async_block_till_done()
    key = f"v15_lastmanagement.{entry.entry_id}.learning"
    assert 123.0 in hass_storage[key]["data"][SW[0]]["samples"]
    assert await hass.config_entries.async_unload(entry.entry_id)


def lab_switch_services(hass):
    """Virtual switches: turn_on/turn_off set the state and the power reading."""
    async def handle(call):
        entities = call.data["entity_id"]
        for entity in [entities] if isinstance(entities, str) else entities:
            on = call.service == "turn_on"
            hass.states.async_set(entity, "on" if on else "off")
            if entity in SW:
                hass.states.async_set(PW[SW.index(entity)], "50" if on else "0",
                                      {"unit_of_measurement": "W"})
    hass.services.async_register("switch", "turn_on", handle)
    hass.services.async_register("switch", "turn_off", handle)


async def drive(hass, freezer, start, seconds, grid="9000", step=5):
    from datetime import timedelta
    for second in range(0, seconds, step):
        freezer.move_to(start + timedelta(seconds=second))
        hass.states.async_set(GRID, grid, {"unit_of_measurement": "W"}, force_update=True)
        for switch, sensor in zip(SW, PW):
            state = hass.states.get(switch).state
            hass.states.async_set(sensor, "50" if state == "on" else "0",
                                  {"unit_of_measurement": "W"}, force_update=True)
        await hass.async_block_till_done()
    return start + timedelta(seconds=seconds)


async def test_step3_max_off_min_on_and_requests(hass: HomeAssistant, freezer):
    """Real shedding under a lasting peak: the first load comes back after its
    maximum off time although the budget is exhausted, then its minimum on
    time and its requests per day keep it from being shed again."""
    from datetime import datetime, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "min_off_minutes": 2, "min_on_minutes": 1, "max_off_minutes": 4, "limit_priority": False,
        "max_requests_per_day": 1})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    # After setup: the switch platform registers HA's own switch services.
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, start, 90)
    assert hass.states.get(SW[0]).state == "off"
    assert monitor.usage[SW[0]].requests == 1
    t = await drive(hass, freezer, t, 4 * 60 - 30)
    assert hass.states.get(SW[0]).state == "off"  # budget exhausted, below max off
    t = await drive(hass, freezer, t, 60)
    assert hass.states.get(SW[0]).state == "on"
    assert "max_off" in monitor.data["last_forced_restore"]
    assert monitor.shed_blocks[SW[0]] == "min_on"
    t = await drive(hass, freezer, t, 4 * 60)
    assert hass.states.get(SW[0]).state == "on"
    assert monitor.shed_blocks[SW[0]] == "requests"
    overview = monitor.load_overview()[SW[0]]
    assert overview["requests_left"] == 0 and overview["shed_block"] == "requests"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_step3_quota_hours_and_midnight(hass: HomeAssistant, freezer):
    from datetime import datetime, timezone
    start = datetime(2026, 12, 21, 22, 45, 2, tzinfo=timezone.utc)  # 23:45 local (Vienna)
    freezer.move_to(start)
    await hass.config.async_update(time_zone="Europe/Vienna")
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "min_off_minutes": 1, "daily_quota_hours": 0.05, "limit_priority": False})  # 3 minutes
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    # After setup: the switch platform registers HA's own switch services.
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, start, 90)
    assert hass.states.get(SW[0]).state == "off"
    t = await drive(hass, freezer, t, 3 * 60)
    assert hass.states.get(SW[0]).state == "on"
    assert "quota" in monitor.data["last_forced_restore"]
    assert monitor.shed_blocks[SW[0]] == "quota"
    t = await drive(hass, freezer, t, 11 * 60)  # past midnight: new day
    assert monitor.usage[SW[0]].day == "2026-12-22"
    assert monitor.usage[SW[0]].shed_s < 3 * 60
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_step3_requests_survive_reload(hass: HomeAssistant, freezer):
    from datetime import datetime, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    await drive(hass, freezer, start, 90)
    assert monitor.usage[SW[0]].requests == 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert monitor.usage[SW[0]].requests == 1
    assert monitor.usage[SW[0]].rate_w is None  # without max off: not kept across a reload
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_step3_rate_of_recharging_storage_is_its_running_level(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    learner = monitor.learners[SW[0]]
    learner.samples.extend([100.0] * 40)
    from homeassistant.util import dt as dt_util
    learner._phase = {"start": dt_util.utcnow(), "off_s": 3600, "minutes": [], "running": 100.0,
                      "before_w": 100.0}
    learner._last_on = True
    hass.states.async_set(PW[0], "390", {"unit_of_measurement": "W"})
    from homeassistant.util import dt as dt_util
    rate = monitor._shed_rate(SW[0], dt_util.utcnow())
    assert rate == 110.0  # 100 W x 1.1, not 390 W
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_step4_energy_account_cycle(hass: HomeAssistant, freezer):
    """A storage switched off by hand lacks energy, recharges, is full again
    and its charging losses are measured."""
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "load_type": "deferrable", "max_deficit_wh": 250,
        "charge_loss_percent": 25})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    monitor.learners[SW[0]].samples.extend([100.0] * 40)
    lab_switch_services(hass)

    async def run(t, minutes, on, watts):
        for second in range(0, minutes * 60, 5):
            freezer.move_to(t + timedelta(seconds=second))
            hass.states.async_set(SW[0], "on" if on else "off")
            hass.states.async_set(PW[0], str(watts if on else 0),
                                  {"unit_of_measurement": "W"}, force_update=True)
            hass.states.async_set(GRID, "1100", {"unit_of_measurement": "W"}, force_update=True)
            await hass.async_block_till_done()
        return t + timedelta(minutes=minutes)

    t = await run(start, 2, True, 100)
    t = await run(t, 20, False, 0)
    usage = monitor.usage[SW[0]]
    assert 33 < usage.account_wh < 38          # 110 W x 20 min
    t = await run(t, 20, True, 250)
    assert monitor.learners[SW[0]].state() == "catching_up"
    assert usage.account_wh == 0               # 150 W x 0.75 x 20 min >= lack
    t = await run(t, 5, True, 100)
    assert monitor.learners[SW[0]].catch_ups[-1]["reason"] == "settled"
    assert usage.account_wh == 0
    assert 25 < usage.measured_loss_pct < 40   # 1 - 33.3 (100 W x 20 min) / 50
    overview = monitor.load_overview()[SW[0]]
    assert overview["usable_wh_left"] == 250
    assert overview["loss_source"] == "learned"   # replaces the entered 25 %
    assert overview["loss_pct"] == usage.measured_loss_pct
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_shed_load_is_kept_across_reload(hass: HomeAssistant, freezer):
    """3b loads V15 shed stay managed after a reload (max off still applies);
    loads without 3b settings behave as before (forgotten, left off)."""
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "min_off_minutes": 1, "max_off_minutes": 5, "limit_priority": False})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, start, 130)
    assert hass.states.get(SW[0]).state == "off"
    assert hass.states.get(SW[1]).state == "off"  # legacy load, shed 30 s later
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    t = await drive(hass, freezer, t, 20)
    assert SW[0] in monitor.managed_off
    assert SW[1] not in monitor.managed_off
    assert monitor.operating_mode == "trial"      # reload never keeps active mode
    t = await drive(hass, freezer, t, 4 * 60)
    assert hass.states.get(SW[0]).state == "off"  # max off 5 min is over, but trial never switches
    assert SW[0] in monitor.data["restore_status"]
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, t, 10)
    assert hass.states.get(SW[0]).state == "on"
    assert hass.states.get(SW[1]).state == "off"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_limit_has_priority_over_maximum_off_time(hass: HomeAssistant, freezer):
    """Default: after the maximum off time V15 waits for enough reserve."""
    from datetime import datetime, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "min_off_minutes": 1, "max_off_minutes": 3})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, start, 90)
    assert hass.states.get(SW[0]).state == "off"
    t = await drive(hass, freezer, t, 5 * 60)             # still far above the limit
    assert hass.states.get(SW[0]).state == "off"
    assert monitor.load_overview()[SW[0]]["waiting_for_reserve"] == "max_off"
    switched = []
    hass.bus.async_listen("state_changed", lambda event: switched.append(
        event.data["new_state"].state) if event.data["entity_id"] == SW[0] else None)
    monitor._reserve_for = lambda *args: True             # reserve is there
    await drive(hass, freezer, t, 20)
    # The grid still reads 9 kW, so V15 sheds it again right afterwards.
    assert switched == ["on", "off"]
    assert "max_off" in monitor.data["last_forced_restore"]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("mode", ["off", "trial", "demo"])
@pytest.mark.parametrize("allowed", [False, True])
async def test_only_active_mode_switches(hass: HomeAssistant, freezer, mode, allowed):
    """Off/Trial: no switching, unless allowed for this load. Demo: never."""
    from datetime import datetime, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "min_off_minutes": 1, "max_off_minutes": 3, "limit_priority": False,
        **({"restore_in_any_mode": True} if allowed else {})})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    t = await drive(hass, freezer, start, 90)
    assert hass.states.get(SW[0]).state == "off"
    await monitor.async_set_operating_mode(mode)
    before = {s: hass.states.get(s).state for s in SW}
    t = await drive(hass, freezer, t, 5 * 60)
    switched_on = allowed and mode != "demo"
    assert {s: hass.states.get(s).state for s in SW} == {**before, SW[0]: "on" if switched_on else "off"}
    if not switched_on:
        # A task that was already waiting when the mode changed must not switch either.
        await monitor.async_force_restore(SW[0], "max_off")
        assert hass.states.get(SW[0]).state == "off"
        assert not monitor.control_busy
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_restore_in_any_mode_form(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    hass.states.async_set("switch.heater", "on", {"friendly_name": "Heater"})
    page = {"switch_entity": "switch.heater", "priority": 6}
    form = await hass.config_entries.subentries.async_configure((await _start(hass, entry))["flow_id"], page)
    assert _field(form, "restore_in_any_mode", "times").default() is False
    values = {"shed_watts": 2000, "fallback": {"non_critical": True}}
    result = await submit(hass, form, {**values, "times": {"restore_in_any_mode": True}})
    assert result["errors"]["base"] == "any_mode_needs_limit"
    result = await submit(hass, result, {**values, "times": {
        "restore_in_any_mode": True, "max_off_minutes": 20}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["restore_in_any_mode"] is True


def test_reserve_check():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from custom_components.v15_lastmanagement.coordinator import V15Monitor
    monitor = SimpleNamespace(_restore_power=lambda s: 100.0, config={CONF_RESTORE_MARGIN: 200})
    now = datetime(2026, 12, 21, 21, 5, tzinfo=timezone.utc)
    ok = {"at_risk": False, "budget_kw": 1.0}
    check = lambda *a: V15Monitor._reserve_for(monitor, "x", *a)  # noqa: E731
    assert check(now, 700.0, ok, True)
    assert not check(now, 701.0, ok, True)                # 100 W load + 200 W margin
    assert not check(now, 100.0, ok, False)               # not trusted
    assert not check(now, None, ok, True)
    assert not check(now, 100.0, {**ok, "at_risk": True}, True)
    assert not check(now.replace(minute=14), 100.0, ok, True)  # just before the reset


@pytest.mark.parametrize(("dynamic", "watts", "shed"), [
    (False, "60", False), (False, "2000", True), (True, "60", False), (True, "2000", True)])
async def test_minimum_shed_power(hass: HomeAssistant, freezer, dynamic, watts, shed):
    """A dishwasher at 60 W is skipped, the next load is shed instead."""
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "dynamic_load_selection": dynamic})
    first = loads_of(entry)[0]
    hass.config_entries.async_update_subentry(entry, first, data={
        **first.data, "power_sensor": PW[0], "minimum_shed_watts": 300})
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    for second in range(0, 75, 5):
        freezer.move_to(start + timedelta(seconds=second))
        hass.states.async_set(GRID, "9000", {"unit_of_measurement": "W"}, force_update=True)
        hass.states.async_set(PW[0], watts, {"unit_of_measurement": "W"}, force_update=True)
        for sensor in PW[1:]:
            hass.states.async_set(sensor, "50", {"unit_of_measurement": "W"}, force_update=True)
        await hass.async_block_till_done()
    assert monitor.load_overview()[SW[0]]["minimum_shed_w"] == 300
    off = [s for s in SW if hass.states.get(s).state == "off"]
    assert (SW[0] in off) is shed
    assert off                                            # otherwise the next one is shed
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_minimum_shed_power_form_errors(hass: HomeAssistant):
    entry = await setup_legacy(hass)
    from homeassistant.helpers import entity_registry as er
    plug = er.async_get(hass).async_get_or_create(
        "switch", "zha", "dish", suggested_object_id="dish").entity_id
    hass.states.async_set(plug, "on", {"friendly_name": "Dish"})
    base = {"switch_entity": plug, "priority": 7, "shed_watts": 2000,
            "fallback": {"non_critical": True}}
    result = await _add(hass, entry, {**base, "minimum_shed_watts": 300})
    assert result["errors"]["base"] == "min_shed_needs_sensor"
    result = await submit(hass, await _start(hass, entry), {
        **base, "power_sensor": PW[0].replace("lab", "dish"), "minimum_shed_watts": 2500})
    assert result["errors"]["base"] == "min_shed_above_shed_power"
    result = await submit(hass, result, {
        "shed_watts": 2000, "minimum_shed_watts": 300, "fallback": {"non_critical": True}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["minimum_shed_watts"] == 300


async def setup_forecast(hass, freezer, model):
    from datetime import datetime, timezone
    start = datetime(2026, 12, 21, 21, 0, 2, tzinfo=timezone.utc)
    freezer.move_to(start)
    entry = await setup_legacy(hass)
    if model is not None:
        hass.config_entries.async_update_entry(entry, options={**entry.options, "forecast_model": model})
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    lab_switch_services(hass)
    await monitor.async_set_operating_mode("active")
    return entry, monitor, start


@pytest.mark.parametrize(("model", "expected"), [(None, "off"), ("current", "off"), ("trend", "on")])
async def test_forecast_model_short_peak(hass: HomeAssistant, freezer, model, expected):
    """A one-minute peak sheds with the current-power model (default) only.
    Both forecasts are recorded for the finished quarter-hour."""
    entry, monitor, start = await setup_forecast(hass, freezer, model)
    assert monitor.forecast_model == (model or "current")
    t = await drive(hass, freezer, start, 120, grid="1000")
    t = await drive(hass, freezer, t, 60, grid="9000")
    assert hass.states.get(SW[0]).state == expected
    assert monitor.data["projected_current_kw"] > 7
    if model == "trend":
        assert monitor.data["projected_trend_kw"] < 4.5
        assert monitor.data["projected_kw"] == monitor.data["projected_trend_kw"]
    await drive(hass, freezer, t, 730, grid="1000")
    warnings = monitor.last_completed_quarter["first_warning_s"]
    assert 115 <= warnings["current"] <= 130
    if model == "trend":
        assert warnings["trend"] is None
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_trend_does_not_shed_a_second_load_for_the_first(hass: HomeAssistant, freezer):
    """After shedding, the average must not still contain the shed load."""
    entry, monitor, t = await setup_forecast(hass, freezer, "trend")
    for _ in range(20):
        t = await drive(hass, freezer, t, 5, grid="9000")
        if hass.states.get(SW[0]).state == "off":
            break
    assert hass.states.get(SW[0]).state == "off"
    await drive(hass, freezer, t, 120, grid="3000")
    assert hass.states.get(SW[1]).state == "on"
    assert monitor.usage[SW[1]].requests == 0
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
