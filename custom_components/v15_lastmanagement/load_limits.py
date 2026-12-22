"""Per-load times, requests and daily quotas (3b step 3).

Pure logic without Home Assistant imports. Every limit is optional; a load
without these settings behaves as in 3a.

When shedding (``shed_block``), a load is skipped while
* it has been on for less than its minimum on time,
* its requests for today are used up (V15 sheds counted, empty/0 = no limit),
* the rest of its daily quota would not last for its minimum off time:
  hours for simple loads, shed energy (Wh) for deferrable loads.

While shed (``forced_restore``), a load is due to be switched on again (by
default as soon as the quarter-hour has enough reserve; regardless of the
budget only if the owner unchecked the priority of load shedding) once
* its maximum off time is reached,
* its daily quota is used up,
* the energy it lacks reaches the maximum usable energy (deferrable loads).
These are the load's own safety limits ("what the owner allows"); a load
whose quota is used up is not shed again before midnight.

Shed energy is estimated while the load is off: ``rate_w`` x off time, with
``rate_w`` = the highest of the power at switch-off (the running level if it
was recharging), the learned p95 and the entered shedding power, plus 10 %.

Energy account (step 4, deferrable loads): the energy a storage lacks.
* While its switch is off (by anyone), it grows by ``rate_w`` x time: the
  storage supplies its load from the battery.
* While it recharges, it shrinks by the measured charging power above the
  running level x (1 - charging losses).
* When the storage is back at running level ("full"), the account is 0, and
  the losses of that cycle are measured: 1 - lack / charged, the lack taken
  at running level without the margin. Once measured, the mean of the last
  three measurements replaces the entered charging losses.
* The storage need not be full to be shed again: it may be shed while the
  account leaves room for its minimum off time (at least 5 % of the maximum
  usable energy). This room is also the dead band after a forced restore at
  the limit, so it cannot hover there.
The maximum usable energy is checked against the account, so a storage shed
again while still recharging keeps its remaining lack. The account and the
maximum usable energy are energy at the socket; losses inside the storage
are the user's reserve.
"""
from datetime import datetime
import math

from .loads import (
    CONF_LOAD_TYPE, LOAD_DEFERRABLE, CONF_MIN_ON_MIN, CONF_MAX_OFF_MIN, CONF_MAX_REQUESTS,
    CONF_QUOTA_H, CONF_QUOTA_WH, CONF_MAX_DEFICIT_WH, CONF_LOSS_PCT, DEFAULT_LOSS_PCT,
    min_off_seconds,
)

RATE_MARGIN = 1.10
OFF_BLIP_S = 60          # shorter off times (e.g. Tasmota at HA start) keep "on since"
RESTART_GAP_S = 15 * 60  # "on since" survives a restart of at most this long

BLOCK_MIN_ON = "min_on"
BLOCK_REQUESTS = "requests"
BLOCK_QUOTA = "quota"
BLOCK_ENERGY = "energy"  # storage still lacks too much energy
BLOCK_GUARD = "guard"    # device fallback wanted but not working

RESTORE_MAX_OFF = "max_off"
RESTORE_QUOTA = "quota"
RESTORE_MAX_ENERGY = "max_energy"

LOSS_HISTORY = 3          # measured charging losses averaged
MIN_ROOM_SHARE = 0.05     # room needed to shed a storage: at least 5 % of its usable energy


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
                 off_s=0.0, off_wh=0.0, rate_w=None, on_since=None, seen=None):
        self.day = day
        self.requests = int(requests or 0)
        self.shed_s = float(shed_s or 0.0)     # today, all V15 off times
        self.shed_wh = float(shed_wh or 0.0)
        self.off_s = float(off_s or 0.0)       # current V15 off time (spans midnight)
        self.off_wh = float(off_wh or 0.0)
        self.rate_w = rate_w                   # while shed
        self.on_since = on_since               # switch on since (own record, survives restarts)
        self.seen = seen                       # last time V15 saw the switch
        self.account_wh = 0.0                  # energy a storage lacks (not reset at midnight)
        self.cycle_lack_wh = 0.0               # since the last "full", for the measured losses
        self.cycle_charged_wh = 0.0
        self.loss_history = []                 # measured charging losses (%), newest last
        self._off_at = None

    def to_dict(self):
        return {"day": self.day, "requests": self.requests, "shed_s": round(self.shed_s),
                "shed_wh": round(self.shed_wh, 1), "off_s": round(self.off_s),
                "off_wh": round(self.off_wh, 1), "rate_w": self.rate_w,
                "account_wh": round(self.account_wh, 1),
                "cycle_lack_wh": round(self.cycle_lack_wh, 1),
                "cycle_charged_wh": round(self.cycle_charged_wh, 1),
                "loss_history": list(self.loss_history),
                "on_since": self.on_since.isoformat() if self.on_since else None,
                "seen": self.seen.isoformat() if self.seen else None}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            return cls()
        try:
            usage = cls(data.get("day"), data.get("requests"), data.get("shed_s"),
                        data.get("shed_wh"), data.get("off_s"), data.get("off_wh"),
                        _number(data.get("rate_w")))
        except (TypeError, ValueError):
            return cls()
        for key in ("account_wh", "cycle_lack_wh", "cycle_charged_wh"):
            value = _number(data.get(key))
            setattr(usage, key, value or 0.0)
        history = data.get("loss_history")
        if not isinstance(history, list):  # 1st version kept only the last value
            history = [data.get("measured_loss_pct")]
        usage.loss_history = [float(v) for v in history
                              if isinstance(v, (int, float)) and 0 <= v <= 60][-LOSS_HISTORY:]
        try:
            if data.get("seen"):
                usage.seen = datetime.fromisoformat(data["seen"])
                if data.get("on_since"):
                    usage.on_since = datetime.fromisoformat(data["on_since"])
        except (TypeError, ValueError):
            usage.on_since = usage.seen = None
        return usage

    @property
    def measured_loss_pct(self):
        """Mean of the last measured charging losses (%), or None."""
        if not self.loss_history:
            return None
        return round(sum(self.loss_history) / len(self.loss_history), 1)

    def observe_switch(self, now, switch_on, last_changed):
        """Keep "on since" across short off blips and HA restarts.

        After a restart HA reports every switch as just changed. A stored
        "on since" is kept if V15 saw the switch shortly before (restart gap
        at most 15 min) and it is on now; an off time shorter than 60 s
        (Tasmota reports unavailable -> off -> on when HA starts) does not
        reset it. Returns the seconds the switch has been on, or None.
        """
        if self.seen is not None and (now - self.seen).total_seconds() > RESTART_GAP_S:
            self.on_since = None
        self.seen = now
        if switch_on is None:
            return None
        if not switch_on:
            if self._off_at is None:
                self._off_at = now
            if (now - self._off_at).total_seconds() >= OFF_BLIP_S:
                self.on_since = None
            return None
        self._off_at = None
        if self.on_since is None:
            self.on_since = last_changed or now
        return max(0.0, (now - self.on_since).total_seconds())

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
        self.on_since = None                   # a real off time, however short: minimum on restarts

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


def loss_share(details, usage=None):
    """Charging losses as a share: measured if known, else the entered value."""
    if usage is not None and usage.measured_loss_pct is not None:
        return min(0.6, max(0.0, usage.measured_loss_pct / 100))
    value = (details or {}).get(CONF_LOSS_PCT, DEFAULT_LOSS_PCT)
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        value = DEFAULT_LOSS_PCT
    return min(0.9, max(0.0, value / 100)) if math.isfinite(value) else DEFAULT_LOSS_PCT / 100


def update_account(usage, details, seconds, *, switch_off, rate_w, catching_up,
                   power_w, base_w, full):
    """Energy account of a deferrable load (see module doc). Returns True if
    a cycle ended ("full") and the losses were measured."""
    if not is_deferrable(details) or seconds <= 0:
        return False
    if switch_off:
        if rate_w:
            # The account is conservative (rate with margin); the losses are
            # measured against the neutral lack (running level, no margin).
            usage.account_wh += rate_w * seconds / 3600
            usage.cycle_lack_wh += (base_w or rate_w / RATE_MARGIN) * seconds / 3600
        return False
    if full:
        measured = False
        if usage.cycle_lack_wh >= 20 and usage.cycle_charged_wh > usage.cycle_lack_wh * 0.5:
            loss = 1 - usage.cycle_lack_wh / usage.cycle_charged_wh
            if 0 <= loss <= 0.6:
                usage.loss_history = (usage.loss_history + [round(loss * 100, 1)])[-LOSS_HISTORY:]
                measured = True
        usage.account_wh = usage.cycle_lack_wh = usage.cycle_charged_wh = 0.0
        return measured
    if catching_up and power_w is not None and base_w is not None and power_w > base_w:
        charged = (power_w - base_w) * seconds / 3600
        usage.cycle_charged_wh += charged
        usage.account_wh = max(0.0, usage.account_wh - charged * (1 - loss_share(details, usage)))
    return False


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
        max_energy = _number(details.get(CONF_MAX_DEFICIT_WH))
        if max_energy is not None:
            room = max((rate_w or 0) * min_off_s / 3600, max_energy * MIN_ROOM_SHARE)
            if usage.account_wh + room > max_energy:
                return BLOCK_ENERGY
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
        if max_energy and usage.account_wh >= max_energy:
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
        result["account_wh"] = round(usage.account_wh, 1)
        result["measured_loss_pct"] = usage.measured_loss_pct
        result["loss_pct"] = round(loss_share(details, usage) * 100, 1)
        result["loss_source"] = "learned" if usage.measured_loss_pct is not None else "entered"
        max_energy = _number(details.get(CONF_MAX_DEFICIT_WH))
        if max_energy:
            result["usable_wh_left"] = round(max(0.0, max_energy - usage.account_wh), 1)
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

