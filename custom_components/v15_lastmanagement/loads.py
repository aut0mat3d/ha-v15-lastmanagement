"""Shed loads as config subentries: pure helpers without Home Assistant imports.

Each shed load is one config subentry of type ``load``. The coordinator still
consumes the classic flat keys (ordered switch list, restoration watts, power
sensors); ``load_settings`` derives them from the subentries so the control
logic is unchanged. ``migrate_legacy`` converts a version 1.1 entry, where the
loads lived in ``load_switches``/``restore_load_watts``/``load_power_sensors``.
"""
import math
import re

from .const import (
    CONF_LOADS, CONF_RESTORE_POWERS, CONF_LOAD_POWER_SENSORS, CONF_RESTORE_MIN_OFF,
    DEFAULT_RESTORE_MIN_OFF,
)

SUBENTRY_LOAD = "load"
CONF_SWITCH = "switch_entity"
CONF_PRIORITY = "priority"
CONF_SHED_W = "shed_watts"  # running power (no startup peak), also used for restoration
CONF_POWER_SENSOR = "power_sensor"

# 3b: per-load details. Every key is optional; an absent key means the
# behaviour of 3a (simple load, entered values only, global times).
CONF_LOAD_TYPE = "load_type"
LOAD_SIMPLE = "simple"          # shedding means doing without
LOAD_DEFERRABLE = "deferrable"  # shedding means postponing (storage-like)
LOAD_TYPES = (LOAD_SIMPLE, LOAD_DEFERRABLE)
CONF_SHED_MEASURED = "shed_from_measurement"
# Shed only while it draws at least this much right now (why: load_power_logic.py).
CONF_MIN_SHED_W = "minimum_shed_watts"  # empty = common threshold
CONF_RESTORE_W = "restore_watts"  # empty = shed_watts
CONF_RESTORE_MEASURED = "restore_from_measurement"
CONF_MIN_OFF_MIN = "min_off_minutes"
CONF_MIN_ON_MIN = "min_on_minutes"
CONF_MAX_OFF_MIN = "max_off_minutes"
CONF_MAX_REQUESTS = "max_requests_per_day"  # empty/0 = unlimited
CONF_QUOTA_H = "daily_quota_hours"
# The quarter-hour limit wins over the load's own limits (default; only False is stored).
CONF_LIMIT_PRIORITY = "limit_priority"
# Exception per load: V15 may end the load's off time in Off and Trial, too.
CONF_RESTORE_ANY_MODE = "restore_in_any_mode"
CONF_MAX_DEFICIT_WH = "max_deficit_wh"
CONF_QUOTA_WH = "daily_quota_wh"
CONF_LOSS_PCT = "charge_loss_percent"
DEFAULT_LOSS_PCT = 25
DEFAULT_MIN_OFF_MIN = 5  # minimum off time of a load without its own value
CONF_DEVICE_FALLBACK = "device_fallback"
CONF_NON_CRITICAL = "non_critical"
CONF_WATCHDOG_MIN = "watchdog_minutes"  # own script on the device; empty = leave, 0 = off

SECTION_TIMES = "times"
SECTION_ACCOUNT = "energy_account"
SECTION_FALLBACK = "fallback"
SECTIONS = {
    SECTION_TIMES: (CONF_MIN_OFF_MIN, CONF_MIN_ON_MIN, CONF_MAX_OFF_MIN,
                    CONF_MAX_REQUESTS, CONF_QUOTA_H, CONF_LIMIT_PRIORITY, CONF_RESTORE_ANY_MODE),
    SECTION_ACCOUNT: (CONF_MAX_DEFICIT_WH, CONF_QUOTA_WH, CONF_LOSS_PCT),
    SECTION_FALLBACK: (CONF_DEVICE_FALLBACK, CONF_WATCHDOG_MIN, CONF_NON_CRITICAL),
}
ACCOUNT_KEYS = SECTIONS[SECTION_ACCOUNT]
BOOL_KEYS = (CONF_SHED_MEASURED, CONF_RESTORE_MEASURED, CONF_DEVICE_FALLBACK, CONF_NON_CRITICAL,
             CONF_RESTORE_ANY_MODE)
# Shown checked in the form unless stored as False; absent means off at runtime.
DEFAULT_ON_KEYS = (CONF_SHED_MEASURED, CONF_DEVICE_FALLBACK)
DETAIL_KEYS = (CONF_LOAD_TYPE, CONF_SHED_MEASURED, CONF_MIN_SHED_W, CONF_RESTORE_W, CONF_RESTORE_MEASURED,
               *SECTIONS[SECTION_TIMES], *ACCOUNT_KEYS, CONF_DEVICE_FALLBACK, CONF_WATCHDOG_MIN, CONF_NON_CRITICAL)

# Device-side fallback ("lease"): the device switches itself on again unless
# V15 renews the permission in time.
FALLBACK_TASMOTA = "tasmota"  # standard rule with RuleTimer, set up by V15
FALLBACK_NONE = "none"
DEFERRABLE_MARK = "🔋"
# Language-neutral mark for "power sensor configured" (titles are not translated).
SENSOR_MARK = "📈"

LEGACY_KEYS = (CONF_LOADS, CONF_RESTORE_POWERS, CONF_LOAD_POWER_SENSORS)
CONF_LOAD_DETAILS = "load_details"  # flat key for the coordinator: switch -> details


def migrated_min_off_minutes(seconds):
    """Former general minimum off time (s) as per-load minutes, rounded up
    (the cautious direction), at least 1 minute."""
    try:
        seconds = float(seconds)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_MIN_OFF_MIN
    if not math.isfinite(seconds) or seconds <= 0:
        return DEFAULT_MIN_OFF_MIN
    return max(1, math.ceil(seconds / 60))


def min_off_seconds(details):
    """Minimum off time of one load in seconds (empty = default)."""
    value = (details or {}).get(CONF_MIN_OFF_MIN)
    try:
        minutes = float(value)
    except (TypeError, ValueError, OverflowError):
        minutes = DEFAULT_MIN_OFF_MIN
    if not math.isfinite(minutes) or minutes < 0:
        minutes = DEFAULT_MIN_OFF_MIN
    return int(minutes * 60)


def minimum_shed_watts(details):
    """Switch -> own minimum power for shedding, from the loads' details."""
    result = {}
    for switch, values in (details or {}).items():
        watts = _valid_watts((values or {}).get(CONF_MIN_SHED_W))
        if watts is not None:
            result[switch] = watts
    return result


def fallback_capability(platform):
    """Device-side fallback a switch platform offers (pure, no HA access).

    Shelly (Gen2+, toggle_after) is planned but not built yet, so it is not
    offered: a checked box without effect would be a false promise.
    """
    if platform == "tasmota":
        return FALLBACK_TASMOTA
    return FALLBACK_NONE


def flatten_sections(user_input):
    """Form input (with sections) -> flat subentry data without empty values.

    Keys equal to the 3a behaviour are dropped, so a load saved without new
    settings stores exactly what 3a stored.
    """
    flat = {}
    for key, value in (user_input or {}).items():
        if key in SECTIONS and isinstance(value, dict):
            flat.update(value)
        else:
            flat[key] = value
    data = {k: v for k, v in flat.items() if v not in (None, "")}
    if not data.get(CONF_POWER_SENSOR):
        # "Replace by measurement" needs a sensor; checked by default for new loads.
        data.pop(CONF_SHED_MEASURED, None)
        data.pop(CONF_RESTORE_MEASURED, None)
    for key in BOOL_KEYS:
        # Checked-by-default fields keep an explicit False ("user unchecked it").
        if data.get(key) is False and key not in DEFAULT_ON_KEYS:
            data.pop(key)
    if data.get(CONF_LIMIT_PRIORITY) is not False:
        data.pop(CONF_LIMIT_PRIORITY, None)
    if data.get(CONF_LOAD_TYPE, LOAD_SIMPLE) == LOAD_SIMPLE:
        data.pop(CONF_LOAD_TYPE, None)
        for key in ACCOUNT_KEYS:
            data.pop(key, None)
    if data.get(CONF_MAX_REQUESTS) in (0, 0.0):
        data.pop(CONF_MAX_REQUESTS)
    for key in (CONF_MIN_OFF_MIN, CONF_MIN_ON_MIN, CONF_MAX_OFF_MIN, CONF_MAX_REQUESTS,
                CONF_WATCHDOG_MIN):
        if key in data:
            data[key] = int(data[key])
    return data


def section_values(data):
    """Flat subentry data -> form values with sections (for suggested values)."""
    values = {k: v for k, v in data.items()
              if not any(k in keys for keys in SECTIONS.values())}
    for section, keys in SECTIONS.items():
        values[section] = {k: data[k] for k in keys if k in data}
    return values


def detail_error(data, capability):
    """Plausibility of the 3b settings; None if fine, else an error key."""
    deferrable = data.get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE
    if deferrable and not data.get(CONF_POWER_SENSOR):
        return "deferrable_needs_sensor"
    if deferrable and not data.get(CONF_MAX_DEFICIT_WH) and not data.get(CONF_MAX_OFF_MIN):
        return "deferrable_needs_limit"
    min_shed = data.get(CONF_MIN_SHED_W)
    if min_shed and not data.get(CONF_POWER_SENSOR):
        return "min_shed_needs_sensor"
    if min_shed and data.get(CONF_SHED_W) and min_shed > data[CONF_SHED_W]:
        return "min_shed_above_shed_power"
    if (not data.get(CONF_SHED_W) and not data.get(CONF_SHED_MEASURED)
            and (data.get(CONF_RESTORE_W) or data.get(CONF_RESTORE_MEASURED))):
        return "restore_without_shed_power"
    min_off, max_off = data.get(CONF_MIN_OFF_MIN), data.get(CONF_MAX_OFF_MIN)
    if min_off and max_off and min_off > max_off:
        return "min_off_above_max_off"
    if data.get(CONF_RESTORE_ANY_MODE) and not any(
            data.get(key) for key in (CONF_MAX_OFF_MIN, CONF_QUOTA_H, CONF_MAX_DEFICIT_WH, CONF_QUOTA_WH)):
        return "any_mode_needs_limit"  # without a limit the box would do nothing
    if data.get(CONF_DEVICE_FALLBACK):
        if capability == FALLBACK_NONE:
            return "fallback_not_supported"
        if not max_off:
            return "fallback_needs_max_off"
    if data.get(CONF_WATCHDOG_MIN) and max_off and data[CONF_WATCHDOG_MIN] <= max_off:
        return "watchdog_below_max_off"
    return None


def needs_non_critical(data, capability):
    """A load without working device fallback must be confirmed as non-critical."""
    protected = data.get(CONF_DEVICE_FALLBACK) and capability != FALLBACK_NONE
    return not protected and not data.get(CONF_NON_CRITICAL)


def _valid_watts(value):
    try:
        watts = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return watts if math.isfinite(watts) and 10 <= watts <= 25000 else None


def legacy_loads(config, with_min_off=True):
    """Load dicts in priority order from a flat (data + options) config.

    Existing entries carry the former general minimum off time into each
    load; a new setup leaves it empty (default).
    """
    switches = list(dict.fromkeys(
        s for s in (config.get(CONF_LOADS) or []) if isinstance(s, str)))
    powers = config.get(CONF_RESTORE_POWERS) or {}
    sensors = config.get(CONF_LOAD_POWER_SENSORS) or {}
    # The former general minimum off time becomes each load's own value.
    min_off = migrated_min_off_minutes(config.get(CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF))
    result = []
    for index, switch in enumerate(switches, start=1):
        load = {CONF_SWITCH: switch, CONF_PRIORITY: index}
        if with_min_off:
            load[CONF_MIN_OFF_MIN] = min_off
        watts = _valid_watts(powers.get(switch))
        if watts is not None:
            load[CONF_SHED_W] = watts
        sensor = sensors.get(switch)
        if isinstance(sensor, str) and sensor:
            load[CONF_POWER_SENSOR] = sensor
        result.append(load)
    return result


def migrate_legacy(data, options):
    """Return (data, options, loads) for the 1.1 -> 1.2 migration.

    Options take precedence over data, exactly like the runtime merge
    ``{**entry.data, **entry.options}``. Only the three load keys are
    removed; every other key, known or unknown, is kept unchanged.
    """
    loads = legacy_loads({**data, **options})
    new_data = {k: v for k, v in data.items() if k not in LEGACY_KEYS}
    new_options = {k: v for k, v in options.items() if k not in LEGACY_KEYS}
    return new_data, new_options, loads


CONF_NAME = "_name"  # transient: subentry name for tie-breaking, never stored


def _natural(text):
    """Case-insensitive, numbers by value (like the HA frontend list)."""
    return [int(part) if part.isdigit() else part.casefold()
            for part in re.split(r"(\d+)", text or "")]


def ordered_loads(loads):
    """Sort by priority (1 = shed first); equal priorities alphabetically by
    name, as the HA frontend lists the subentries; then insertion order."""
    def key(item):
        index, load = item
        try:
            prio = int(load.get(CONF_PRIORITY))
        except (TypeError, ValueError):
            prio = 10**6
        return (prio, _natural(load.get(CONF_NAME)), index)
    return [load for _, load in sorted(enumerate(loads), key=key)]


def flat_settings(loads):
    """Classic flat keys as consumed by the coordinator."""
    switches, powers, sensors, details = [], {}, {}, {}
    for load in ordered_loads(loads):
        switch = load.get(CONF_SWITCH)
        if not isinstance(switch, str) or switch in switches:
            continue
        switches.append(switch)
        watts = _valid_watts(load.get(CONF_SHED_W))
        if watts is not None:
            powers[switch] = watts
        sensor = load.get(CONF_POWER_SENSOR)
        if isinstance(sensor, str) and sensor:
            sensors[switch] = sensor
        detail = {k: load[k] for k in DETAIL_KEYS if k in load}
        if detail:
            details[switch] = detail
    return {CONF_LOADS: switches, CONF_RESTORE_POWERS: powers,
            CONF_LOAD_POWER_SENSORS: sensors, CONF_LOAD_DETAILS: details}


def load_settings(entry):
    """Flat load keys from the entry's load subentries.

    An entry without load subentries but with legacy keys (not yet migrated)
    keeps its legacy values, so the result never silently drops loads.
    """
    subentries = getattr(entry, "subentries", None) or {}
    loads = [{**sub.data, CONF_NAME: base_name(getattr(sub, "title", ""))}
             for sub in subentries.values()
             if getattr(sub, "subentry_type", None) == SUBENTRY_LOAD]
    if not loads:
        loads = legacy_loads({**entry.data, **entry.options})
    return flat_settings(loads)


def next_priority(loads):
    prios = []
    for load in loads:
        try:
            prios.append(int(load.get(CONF_PRIORITY)))
        except (TypeError, ValueError):
            continue
    return max(prios, default=0) + 1


# Subentry title: "<priority> · <name> · <W> W · 🔋 · 📈". HA shows only the
# title per subentry, so the key facts go there. The name part is kept when
# the user renames the subentry in HA; only prefix and suffix are rebuilt.
_WATTS_PART = re.compile(r"^(\d+(?:[.,]\d+)?)\s*W$")
_MARKS = (DEFERRABLE_MARK, SENSOR_MARK)


def parse_title(title):
    """Split a (possibly user-edited) title into (name, priority, watts).

    Every decoration is recognised on its own, whichever parts the user
    kept: a leading number, a trailing "<n> W" and the marks. Priority and
    watts are None when absent or invalid; the name is never empty.
    """
    parts = [part.strip() for part in (title or "").split("·")]
    parts = [part for part in parts if part]
    priority = watts = None
    while len(parts) > 1 and parts[-1] in _MARKS:
        parts.pop()
    if len(parts) > 1:
        match = _WATTS_PART.match(parts[-1])
        if match:
            watts = _valid_watts(match.group(1).replace(",", "."))
            parts.pop()
    while len(parts) > 1 and parts[-1] in _MARKS:
        parts.pop()
    if len(parts) > 1 and parts[0].isdigit():
        value = int(parts.pop(0))
        priority = value if 1 <= value <= 999 else None
    return " · ".join(parts) or (title or ""), priority, watts


def base_name(title):
    return parse_title(title)[0]


def title_changes(title, load):
    """(name, changed data) after an HA rename: an edited priority or power in
    the title is taken over, invalid or removed values keep the stored ones."""
    name, priority, watts = parse_title(title)
    changes = {}
    if priority is not None and priority != load.get(CONF_PRIORITY):
        changes[CONF_PRIORITY] = priority
    if watts is not None and watts != _valid_watts(load.get(CONF_SHED_W)):
        changes[CONF_SHED_W] = watts
    return name, changes


def load_title(name, load):
    parts = [str(load.get(CONF_PRIORITY, "?")), name]
    watts = _valid_watts(load.get(CONF_SHED_W))
    if watts is not None:
        parts.append(f"{watts:g} W")
    if load.get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE:
        parts.append(DEFERRABLE_MARK)
    if load.get(CONF_POWER_SENSOR):
        parts.append(SENSOR_MARK)
    return " · ".join(parts)
