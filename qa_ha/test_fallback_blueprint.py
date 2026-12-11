"""Fallback watchdog blueprint in an in-process Home Assistant with time travel."""
from datetime import timedelta
from pathlib import Path
import shutil

import pytest

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

BLUEPRINT = Path(__file__).resolve().parents[1] / "contrib" / "blueprints" / "v15_fallback_watchdog.yaml"
FRIDGE = "switch.v15_lab_fridge"

# The blueprint's time pattern trigger keeps a timer scheduled after each test.
pytestmark = pytest.mark.parametrize("expected_lingering_timers", [True])


async def setup_watchdog(hass: HomeAssistant, confirm: bool):
    target = Path(hass.config.path("blueprints/automation/v15/v15_fallback_watchdog.yaml"))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(BLUEPRINT, target)
    calls = []

    async def turn_on(call: ServiceCall):
        entity_ids = call.data["entity_id"]
        calls.extend(entity_ids if isinstance(entity_ids, list) else [entity_ids])
        if confirm:
            hass.states.async_set(FRIDGE, "on")

    hass.services.async_register("switch", "turn_on", turn_on)
    hass.states.async_set(FRIDGE, "on")
    assert await async_setup_component(hass, "persistent_notification", {})
    assert await async_setup_component(hass, "automation", {"automation": [{
        "alias": "fridge watchdog",
        "use_blueprint": {
            "path": "v15/v15_fallback_watchdog.yaml",
            "input": {"target_switch": FRIDGE, "max_off_minutes": 30,
                      "jitter_minutes": 0, "notify_on_failure": True},
        },
    }]})
    await hass.async_block_till_done()
    return calls


async def advance(hass, freezer, minutes):
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_switches_on_after_maximum_off_time(hass: HomeAssistant, freezer):
    calls = await setup_watchdog(hass, confirm=True)
    hass.states.async_set(FRIDGE, "off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 29)
    assert calls == []
    await advance(hass, freezer, 2)
    assert calls[-1] == FRIDGE
    assert hass.states.get(FRIDGE).state == "on"


async def test_short_off_period_is_left_alone(hass: HomeAssistant, freezer):
    calls = await setup_watchdog(hass, confirm=True)
    hass.states.async_set(FRIDGE, "off")
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    hass.states.async_set(FRIDGE, "on")
    await hass.async_block_till_done()
    await advance(hass, freezer, 60)
    assert calls == []


async def test_unconfirmed_switch_on_is_retried_and_notified(hass: HomeAssistant, freezer):
    import asyncio
    from homeassistant.components import persistent_notification
    calls = await setup_watchdog(hass, confirm=False)
    hass.states.async_set(FRIDGE, "off")
    await hass.async_block_till_done()
    # The run now waits up to 60 s for confirmation; do not block on it.
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass, dt_util.utcnow())
    for _ in range(20):
        await asyncio.sleep(0)
    assert calls == [FRIDGE]
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass, dt_util.utcnow(), fire_all=True)
    await hass.async_block_till_done()
    notes = persistent_notification._async_get_or_create_notifications(hass)
    assert any(FRIDGE in note["message"] for note in notes.values())
    # Retry by the time pattern trigger; again do not block on the waiting run.
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass, dt_util.utcnow())
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(calls) == 2
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass, dt_util.utcnow(), fire_all=True)
    await hass.async_block_till_done()
