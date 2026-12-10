"""Pure decisions for shed-load ownership across restarts, max-off and min-on.

Without these options V15 forgets every shed load at a restart or reload and
the load stays OFF until someone switches it on manually. For appliances such as
refrigerators or freezers that is not acceptable. These helpers decide, based on
persisted timestamps only, whether V15 may take ownership again after a restart
or must switch the load back on.

No Home Assistant imports: the functions are tested in ordinary CI Python.
"""
from datetime import datetime

ADOPT = "adopt"
RESTORE = "restore"

STORE_VERSION = 1


def _elapsed(now: datetime, since: datetime) -> float:
    return (now - since).total_seconds()


def restart_decision(now: datetime, heartbeat: datetime | None,
                     off_at: datetime | None, grace_s: float,
                     max_off_s: float) -> str:
    """Decide what to do with a load that V15 had shed before a restart.

    ADOPT: the interruption was short (at most ``grace_s`` since the last
    persisted heartbeat) and the maximum off duration has not elapsed. V15
    continues to manage the load as if no restart had happened.

    RESTORE: anything else. The interruption was long or of unknown length,
    timestamps are implausible (clock went backwards) or the maximum off
    duration has already elapsed. The load must be switched on again.
    """
    if heartbeat is None or off_at is None:
        return RESTORE
    downtime = _elapsed(now, heartbeat)
    if downtime < 0 or _elapsed(now, off_at) < 0 or off_at > heartbeat:
        return RESTORE
    if downtime > grace_s:
        return RESTORE
    if max_off_due(now, off_at, max_off_s):
        return RESTORE
    return ADOPT


def max_off_due(now: datetime, off_at: datetime, max_off_s: float) -> bool:
    """True when a shed load has reached its maximum off duration."""
    return max_off_s > 0 and _elapsed(now, off_at) >= max_off_s


def min_off_elapsed(now: datetime, off_at: datetime, min_off_s: float) -> bool:
    """Even a forced restore waits for the minimum off duration.

    Compressors (refrigerators, freezers, air conditioners, heat pumps) need a
    few minutes of pressure equalisation before they may start again.
    """
    return _elapsed(now, off_at) >= min_off_s


def min_on_satisfied(now: datetime, on_since: datetime | None,
                     min_on_s: float) -> bool:
    """A load may only be shed after it has been on for ``min_on_s``.

    ``on_since`` is the time of the last state change to ON. Unknown means the
    rule cannot be checked; the load is then treated as eligible, which equals
    the behavior without this option.
    """
    if min_on_s <= 0 or on_since is None:
        return True
    return _elapsed(now, on_since) >= min_on_s


def serialize(heartbeat: datetime, owned: dict) -> dict:
    """Store format: ISO timestamps, insertion order = shedding order."""
    return {
        "version": STORE_VERSION,
        "heartbeat": heartbeat.isoformat(),
        "loads": [
            {"entity_id": entity_id, "off_at": off_at.isoformat()}
            for entity_id, off_at in owned.items()
        ],
    }


def _parse(value):
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def deserialize(data) -> tuple:
    """Return (heartbeat or None, {entity_id: off_at}); drop invalid entries."""
    if not isinstance(data, dict) or data.get("version") != STORE_VERSION:
        return None, {}
    heartbeat = _parse(data.get("heartbeat"))
    owned = {}
    for item in data.get("loads") or []:
        if not isinstance(item, dict):
            continue
        entity_id = item.get("entity_id")
        off_at = _parse(item.get("off_at"))
        if (isinstance(entity_id, str) and entity_id.startswith("switch.")
                and off_at is not None and entity_id not in owned):
            owned[entity_id] = off_at
    return heartbeat, owned
