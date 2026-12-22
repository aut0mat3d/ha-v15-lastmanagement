"""Pure, conservative selection of explicitly approved metered loads.

Minimum power for shedding (per load, optional)
-----------------------------------------------
Cutting the supply of a running appliance is not free. Depending on design
and firmware every hard switch-off costs lifetime: some write their state to
flash memory when the voltage drops, motors, pumps and their bearings start
under load again, relays switch the full current. Newer appliances, and those
designed for load management, are more likely to cope with it; V15 cannot know.
So a load should only be interrupted if that really helps.

Example dishwasher (field test 2026-12-22): entered with 2 kW, but it draws
that only while heating (wash and drying); for most of the programme only the
circulation pump runs with about 60 W. Without a minimum V15 would interrupt
the programme for 60 W. With 300 W it is left alone then and shed only while
heating. A common value for all loads does not work: fridges and freezers are
worth shedding at 60-100 W.

The *present* measurement counts, not the entered or learned power. With a
minimum an unknown or stale measurement means "do not shed" (without one the
former behaviour stays: shed by priority), because it is unknown whether the
interruption would help at all.
"""
import math


def measured_watts(state, now, stale_seconds, not_before=None):
    """Return nonnegative W from a fresh report, or None if not trustworthy."""
    if state is None:
        return None
    try:
        reported = getattr(state, "last_reported", None) or state.last_updated
        age = (now - reported).total_seconds()
        if age < -5 or age > stale_seconds:
            return None
        if not_before is not None and reported < not_before:
            return None
        unit = str(state.attributes.get("unit_of_measurement", "")).strip().lower()
        value = float(state.state)
        if unit in ("kw", "kilowatt", "kilowatts"):
            value *= 1000
        elif unit not in ("w", "watt", "watts"):
            return None
        return value if math.isfinite(value) and value >= 0 else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def choose_switch(ordered_switches, get_state, sensor_map, minimum_watts, now, stale_seconds,
                  own_minimum=None):
    """First ON switch, except those with a fresh reading at/below threshold.

    ``own_minimum``: switch -> minimum power for shedding (see module text);
    it replaces the common threshold and needs a fresh reading of at least
    this power.

    Unmapped, unavailable, stale or invalid measurements keep the existing
    static priority behavior. This never authorizes additional switches.
    """
    for entity_id in ordered_switches:
        switch = get_state(entity_id)
        if switch is None or switch.state != "on":
            continue
        sensor_id = sensor_map.get(entity_id)
        needed = (own_minimum or {}).get(entity_id)
        if needed:
            watts = measured_watts(
                get_state(sensor_id), now, stale_seconds,
                getattr(switch, "last_changed", None),
            ) if sensor_id else None
            if watts is None or watts < needed:
                continue
            return entity_id
        if sensor_id:
            watts = measured_watts(
                get_state(sensor_id), now, stale_seconds,
                getattr(switch, "last_changed", None),
            )
            if watts is not None and watts <= minimum_watts:
                continue
        return entity_id
    return None


def shedding_capacity(ordered_switches, get_state, sensor_map, maximum_watts,
                      minimum_watts, now, stale_seconds, excluded=(),
                      own_minimum=None):
    """Read-only potential of configured switches, never a switching decision.

    Unknown and stale measurements are not zero and are not replaced with
    configured maximum restoration power. Those maxima are disclosed only
    as separate, unverified values. Duplicate sensor mappings are rejected.
    """
    sensor_counts = {}
    for sensor in sensor_map.values():
        sensor_counts[sensor] = sensor_counts.get(sensor, 0) + 1
    measured = {}
    unknown = []
    maxima = {}
    standby = []
    excluded_switches = []
    for entity_id in dict.fromkeys(ordered_switches):
        if entity_id in excluded:
            excluded_switches.append(entity_id)
            continue
        switch = get_state(entity_id)
        if switch is None or switch.state not in ("on", "off"):
            unknown.append(entity_id)
            continue
        if switch.state == "off":
            continue
        sensor = sensor_map.get(entity_id)
        watts = None
        if sensor and sensor_counts[sensor] == 1:
            watts = measured_watts(
                get_state(sensor), now, stale_seconds,
                getattr(switch, "last_changed", None),
            )
        if watts is None:
            unknown.append(entity_id)
            try:
                maximum = float(maximum_watts.get(entity_id, 0))
            except (TypeError, ValueError, OverflowError):
                maximum = 0
            if math.isfinite(maximum) and 10 <= maximum <= 25000:
                maxima[entity_id] = maximum
            continue
        needed = (own_minimum or {}).get(entity_id)
        if (watts < needed) if needed else (watts <= minimum_watts):
            standby.append(entity_id)
            watts = 0.0
        measured[entity_id] = watts

    total = sum(measured.values())
    if not math.isfinite(total):
        total = None
    if unknown and not measured:
        total = None
    status = ("unknown" if total is None else
              "partial" if unknown else "measured")
    return {
        "measured_w": total,
        "status": status,
        "measured_switches_w": measured,
        "unknown_switches": unknown,
        "configured_maxima_w": maxima,
        "standby_switches": standby,
        "excluded_switches": excluded_switches,
    }
