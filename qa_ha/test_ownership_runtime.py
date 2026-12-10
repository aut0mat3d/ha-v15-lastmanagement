"""Load ownership across reloads/restarts against an in-process Home Assistant.

Uses the real HA storage helper (mocked file storage of the test fixtures) and
a recorded switch service. No real devices.
"""
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_mock_service

from custom_components.v15_lastmanagement.const import (
    DOMAIN, CONF_GRID, CONF_LIMIT, CONF_RESERVE, CONF_REVERSED, CONF_LOADS,
    CONF_STALE, CONF_PERSIST_OWNERSHIP, CONF_MAX_OFF, CONF_MIN_ON,
    CONF_RESTART_GRACE,
)
from custom_components.v15_lastmanagement.coordinator import OWNERSHIP_STORE_KEY
from custom_components.v15_lastmanagement.ownership_logic import serialize

GRID = "sensor.v15_lab_grid"
FREEZER = "switch.v15_lab_freezer"
ENTRY_ID = "v15_ownership_lab"

DATA = {
    CONF_GRID: GRID, CONF_LIMIT: 5.0, CONF_RESERVE: 0.5,
    CONF_REVERSED: False, CONF_LOADS: [FREEZER], CONF_STALE: 120,
}
OPTIONS = {
    CONF_PERSIST_OWNERSHIP: True, CONF_MAX_OFF: 1800, CONF_MIN_ON: 900,
    CONF_RESTART_GRACE: 300,
}


async def setup_entry(hass: HomeAssistant, options=OPTIONS):
    hass.states.async_set(GRID, "800", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(
        domain=DOMAIN, title="V15 Ownership Lab", unique_id="v15_main",
        entry_id=ENTRY_ID, data=DATA, options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def store_key():
    return OWNERSHIP_STORE_KEY.format(ENTRY_ID)


async def test_reload_keeps_ownership_without_switching(hass: HomeAssistant, hass_storage):
    calls = async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set(FREEZER, "off")
    entry = await setup_entry(hass)
    monitor = hass.data[DOMAIN][entry.entry_id]
    monitor.managed_off[FREEZER] = dt_util.now() - timedelta(seconds=400)
    monitor._save_ownership()

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    monitor = hass.data[DOMAIN][entry.entry_id]
    assert FREEZER in monitor.managed_off
    assert FREEZER not in monitor.force_restore
    assert calls == []
    assert hass_storage[store_key()]["data"]["loads"][0]["entity_id"] == FREEZER
    await hass.config_entries.async_unload(entry.entry_id)


async def test_long_interruption_switches_load_on(hass: HomeAssistant, hass_storage):
    calls = async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set(FREEZER, "off")
    now = dt_util.now()
    hass_storage[store_key()] = {
        "version": 1, "minor_version": 1, "key": store_key(),
        "data": serialize(now - timedelta(seconds=900),
                          {FREEZER: now - timedelta(seconds=1000)}),
    }
    entry = await setup_entry(hass)
    await hass.async_block_till_done()
    assert [call.data["entity_id"] for call in calls] == [FREEZER]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_option_off_removes_stored_ownership(hass: HomeAssistant, hass_storage):
    calls = async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set(FREEZER, "off")
    now = dt_util.now()
    hass_storage[store_key()] = {
        "version": 1, "minor_version": 1, "key": store_key(),
        "data": serialize(now, {FREEZER: now - timedelta(seconds=100)}),
    }
    entry = await setup_entry(hass, options={})
    assert store_key() not in hass_storage
    assert calls == []
    assert not hass.data[DOMAIN][entry.entry_id].managed_off
    await hass.config_entries.async_unload(entry.entry_id)


async def test_options_flow_requires_max_off_and_min_on(hass: HomeAssistant):
    entry = await setup_entry(hass, options={})
    base = {**DATA, CONF_PERSIST_OWNERSHIP: True, CONF_MAX_OFF: 0, CONF_MIN_ON: 0}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], base)
    assert result["errors"] == {"base": "persist_requires_max_off"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, CONF_MAX_OFF: 1800})
    assert result["errors"] == {"base": "max_off_requires_min_on"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, CONF_MAX_OFF: 60, CONF_MIN_ON: 900})
    assert result["errors"] == {"base": "max_off_below_min_off"}
    await hass.config_entries.async_unload(entry.entry_id)
