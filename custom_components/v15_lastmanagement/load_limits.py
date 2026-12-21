"""Per-load times, requests and daily quotas (3b step 3).

Pure logic without Home Assistant imports. Every limit is optional; a load
without these settings behaves as in 3a.

When shedding (``shed_block``), a load is skipped while
* it has been on for less than its minimum on time,
* its requests for today are used up (V15 sheds counted, empty/0 = no limit),
* the rest of its daily quota would not last for its minimum off time:
  hours for simple loads, shed energy (Wh) for deferrable loads.

While shed (``forced_restore``), a load is switched on again regardless of
the budget once
* its maximum off time is reached,
* its daily quota is used up,
* the energy it lacks reaches the maximum usable energy (deferrable loads).
These are the load's own safety limits ("what the owner allows"); a load
whose quota is used up is not shed again before midnight.

Shed energy is estimated while the load is off: ``rate_w`` x off time, with
``rate_w`` = the highest of the power at switch-off, the learned p95 and the
entered shedding power, plus 10 %. (Step 4 refines this with the measured
catch-up.)
"""
import math

from .loads import (
    CONF_LOAD_TYPE, LOAD_DEFERRABLE, CONF_MIN_ON_MIN, CONF_MAX_OFF_MIN, CONF_MAX_REQUESTS,
    CONF_QUOTA_H, CONF_QUOTA_WH, CONF_MAX_DEFICIT_WH, min_off_seconds,
)

RATE_MARGIN = 1.10

BLOCK_MIN_ON = "min_on"
BLOCK_REQUESTS = "requests"
BLOCK_QUOTA = "quota"

RESTORE_MAX_OFF = "max_off"
RESTORE_QUOTA = "quota"
RESTORE_MAX_ENERGY = "max_energy"


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def is_deferrable(details):
    return (details or {}).get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE


def shed_rate(details, before_w=None, p95_w=None, shed_w=None):
    """Energy per hour a shed load lacks (W): highest known running power + 10 %."""
    values = [v for v in (_number(before_w), _number(p95_w), _number(shed_w)) if v]
    return round(max(values) * RATE_MARGIN, 1) if values else None


class LoadUsage:
    """Today's usage of one load; restarts at local midnight."""

    def __init__(self, day=None, requests=0, shed_s=0.0, shed_wh=0.0,
                 off_s=0.0, off_wh=0.0, rate_w=None):
        self.day = day
        self.requests = int(requests or 0)
        self.shed_s = float(shed_s or 0.0)     # today, all V15 off times
        self.shed_wh = float(shed_wh or 0.0)
        self.off_s = float(off_s or 0.0)       # current V15 off time (spans midnight)
        self.off_wh = float(off_wh or 0.0)
        self.rate_w = rate_w                   # while shed

    def to_dict(self):
        return {"day": self.day, "requests": self.requests, "shed_s": round(self.shed_s),
                "shed_wh": round(self.shed_wh, 1), "off_s": round(self.off_s),
                "off_wh": round(self.off_wh, 1), "rate_w": self.rate_w}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            return cls()
        try:
            return cls(data.get("day"), data.get("requests"), data.get("shed_s"),
                       data.get("shed_wh"), data.get("off_s"), data.get("off_wh"),
                       _number(data.get("rate_w")))
        except (TypeError, ValueError):
            return cls()

    def roll(self, day):
        """New day: today's counters start again (the current off time goes on)."""
        if self.day != day:
            self.day = day
            self.requests = 0
            self.shed_s = 0.0
            self.shed_wh = 0.0
            return True
        return False

    def start_shed(self, rate_w):
        self.requests += 1
        self.off_s = 0.0
        self.off_wh = 0.0
        self.rate_w = rate_w

    def add_off_time(self, seconds):
        if seconds <= 0:
            return
        self.shed_s += seconds
        self.off_s += seconds
        if self.rate_w:
            energy = self.rate_w * seconds / 3600
            self.shed_wh += energy
            self.off_wh += energy

    def end_shed(self):
        self.off_s = 0.0
        self.off_wh = 0.0
        self.rate_w = None


def shed_block(details, usage, on_for_s, rate_w):
    """Reason why the load may not be shed now, or None."""
    details = details or {}
    min_on = _number(details.get(CONF_MIN_ON_MIN))
    if min_on and on_for_s is not None and on_for_s < min_on * 60:
        return BLOCK_MIN_ON
    max_requests = _number(details.get(CONF_MAX_REQUESTS))
    if max_requests and usage.requests >= max_requests:
        return BLOCK_REQUESTS
    min_off_s = min_off_seconds(details)
    if is_deferrable(details):
        quota_wh = _number(details.get(CONF_QUOTA_WH))
        if quota_wh is not None:
            needed = (rate_w or 0) * min_off_s / 3600
            if usage.shed_wh + needed > quota_wh or usage.shed_wh >= quota_wh:
                return BLOCK_QUOTA
    else:
        quota_h = _number(details.get(CONF_QUOTA_H))
        if quota_h is not None and usage.shed_s + min_off_s > quota_h * 3600:
            return BLOCK_QUOTA
    return None


def forced_restore(details, usage):
    """Reason why a shed load must be switched on again now, or None."""
    details = details or {}
    max_off = _number(details.get(CONF_MAX_OFF_MIN))
    if max_off and usage.off_s >= max_off * 60:
        return RESTORE_MAX_OFF
    if is_deferrable(details):
        max_energy = _number(details.get(CONF_MAX_DEFICIT_WH))
        if max_energy and usage.off_wh >= max_energy:
            return RESTORE_MAX_ENERGY
        quota_wh = _number(details.get(CONF_QUOTA_WH))
        if quota_wh and usage.shed_wh >= quota_wh:
            return RESTORE_QUOTA
    else:
        quota_h = _number(details.get(CONF_QUOTA_H))
        if quota_h and usage.shed_s >= quota_h * 3600:
            return RESTORE_QUOTA
    return None


def remaining(details, usage):
    """Diagnostics: what is left today and of the current off time."""
    details = details or {}
    result = {"requests_today": usage.requests, "shed_minutes_today": round(usage.shed_s / 60, 1)}
    max_requests = _number(details.get(CONF_MAX_REQUESTS))
    if max_requests:
        result["requests_left"] = max(0, int(max_requests) - usage.requests)
    if is_deferrable(details):
        result["shed_wh_today"] = round(usage.shed_wh, 1)
        quota_wh = _number(details.get(CONF_QUOTA_WH))
        if quota_wh:
            result["quota_wh_left"] = round(max(0.0, quota_wh - usage.shed_wh), 1)
    else:
        quota_h = _number(details.get(CONF_QUOTA_H))
        if quota_h:
            result["quota_minutes_left"] = round(max(0.0, quota_h * 3600 - usage.shed_s) / 60, 1)
    if usage.rate_w:
        result["off_minutes"] = round(usage.off_s / 60, 1)
        result["off_wh"] = round(usage.off_wh, 1)
        result["rate_w"] = usage.rate_w
    return result


def local_day(now):
    """Day key of a local (timezone-aware) time."""
    return now.date().isoformat()

