"""V15 Lastmanagement custom integration."""
import logging

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import Platform
from homeassistant.loader import async_get_integration
from .const import DOMAIN, CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF
from .coordinator import V15Monitor
from .config_flow import switch_title
from .loads import (
    SUBENTRY_LOAD, CONF_SWITCH, CONF_MIN_OFF_MIN, migrate_legacy, migrated_min_off_minutes,
    base_name, load_title, title_changes,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.SELECT]


def _normalize_load_titles(hass, entry):
    """Rebuild "<prio> · <name> · <W> W · 🔋 · 📈" (e.g. after an HA rename).

    The rename dialog offers the whole title: an edited priority or power is
    taken over, everything else is rebuilt from the stored values. Runs
    before the update listener is registered, so it does not reload.
    """
    # Titles V15 built in this HA runtime. Only a title that differs from the
    # one V15 built is a user rename; otherwise the stored data wins (a rename
    # reloads the entry at once, so no record is lost to a restart).
    built = hass.data.setdefault(f"{DOMAIN}_titles", {})
    for sub in entry.get_subentries_of_type(SUBENTRY_LOAD):
        renamed = sub.subentry_id in built and built[sub.subentry_id] != sub.title
        name, changes = title_changes(sub.title, sub.data)
        if not renamed:
            changes = {}
        data = {**sub.data, **changes}
        title = load_title(name, data)
        if changes:
            hass.config_entries.async_update_subentry(entry, sub, data=data, title=title)
            _LOGGER.info("V15: %s changed via rename: %s", name, changes)
        elif title != sub.title:
            hass.config_entries.async_update_subentry(entry, sub, title=title)
        built[sub.subentry_id] = title


async def async_setup_entry(hass, entry):
    _normalize_load_titles(hass, entry)
    monitor = V15Monitor(hass, entry)
    monitor.integration_version = str((await async_get_integration(hass, DOMAIN)).version)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = monitor
    await monitor.async_start()
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await monitor.async_stop()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    return True


async def async_migrate_entry(hass, entry):
    """1.1 -> 1.2: one config subentry per shed load, settings unchanged.
    1.2 -> 1.3: the general minimum off time becomes each load's own value
    (same behaviour); the general value remains for Home Connect only."""
    if entry.version > 1:
        return False  # Downgrade from a future major version.
    if entry.version == 1 and entry.minor_version < 2:
        data, options, loads = migrate_legacy(dict(entry.data), dict(entry.options))
        existing = {sub.unique_id for sub in entry.subentries.values()}
        for load in loads:
            switch = load[CONF_SWITCH]
            if switch in existing:
                continue
            hass.config_entries.async_add_subentry(entry, ConfigSubentry(
                data=load, subentry_type=SUBENTRY_LOAD,
                title=load_title(switch_title(hass, switch), load), unique_id=switch,
            ))
            existing.add(switch)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=2)
        _LOGGER.info("V15: migrated %d shed loads to config subentries", len(loads))
    if entry.version == 1 and entry.minor_version < 3:
        seconds = {**entry.data, **entry.options}.get(CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF)
        minutes = migrated_min_off_minutes(seconds)
        count = 0
        for sub in list(entry.subentries.values()):
            if sub.subentry_type != SUBENTRY_LOAD or CONF_MIN_OFF_MIN in sub.data:
                continue
            hass.config_entries.async_update_subentry(
                entry, sub, data={**sub.data, CONF_MIN_OFF_MIN: minutes})
            count += 1
        hass.config_entries.async_update_entry(entry, minor_version=3)
        _LOGGER.info("V15: minimum off time %s s moved to %d loads (%d min each)",
                     seconds, count, minutes)
    return True


async def async_update_options(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await hass.data[DOMAIN][entry.entry_id].async_stop()
    hass.data[DOMAIN].pop(entry.entry_id, None)
    return True
