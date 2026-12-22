"""Learning the real power of shed loads from their power sensors (3b).

Pure logic without Home Assistant imports. Per load it learns

* the running power: per-minute averages while the switch is on and the
  load draws more than standby; median and p95 (95th percentile: the value
  the power stays below 95 % of the time),
* the catch-up power: after the switch was off for a while, the median of
  the active minutes until the load has caught up (at most 15 minutes),
  together with the off time, the power at switch-off and the extra energy
  above running level (for the energy account and the charging losses).

A catch-up phase ends when
* the power was above running level and is back there for 3 minutes
  (storage charged, "settled"),
* the load drops to standby for 2 minutes (cycling loads such as fridges:
  the compressor stopped, "cycle_end"; their catch-up power is about their
  running power, they just run longer),
* after the first 15 minutes the power is at running level for 3 minutes
  ("running_level"),
* 6 hours have passed ("max"), or without a learned running power after
  15 minutes.

A storage (powerstation, UPS) therefore stays in its phase while it
recharges, however long that takes: its charging minutes never count as
running power, and "settled" marks it as full again. The catch-up power
for the restore check comes from the first 15 minutes, the energy from
the whole phase. A phase cut short by switching off again is kept as
"interrupted".

Values follow the load over time: running power from the last 2880 running
minutes, catch-up power from the last 10 phases (median each).

Learning is passive: it never switches anything and also runs in trial
mode. It learns from every off/on transition, not only from V15's own.

Safety rules (see ``effective_powers``):
* a learned value is used only once enough plausible data exists,
* until the catch-up power is learned, the higher of the entered restore
  power and the highest plausible minute average seen so far (running or
  catching up) is used (conservative); an empty restore power means the
  entered shedding power here too (a dishwasher seen only at 60 W so far
  still comes back with 2 kW),
* a load with a minimum power for shedding was shed at that power or more
  and resumes there: a lower learned running power is not used, and it is
  never restored with less than its shedding power,
* without an entered or learned value a load that asks for measurement is
  in its learning phase and is neither shed nor restored.
"""
from collections import deque
from datetime import datetime, timedelta
import math

MAX_SAMPLES = 2880          # per-minute averages kept (2 days of running time)
MIN_SAMPLES = 30            # minutes of running data before a value counts as learned
MIN_REFERENCE_SAMPLES = 5   # enough to tell "running" from "catching up"
MIN_COVERAGE_S = 45         # a minute needs this much observed time to count
MAX_GAP_S = 60              # longer gaps between observations are not bridged
MIN_OFF_FOR_CATCH_UP_S = 60
CATCH_UP_MAX_MIN = 15       # catch-up power: first 15 minutes (one quarter-hour)
CATCH_UP_LIMIT_MIN = 360    # a phase (e.g. a storage recharging) lasts at most 6 h
CATCH_UP_SETTLE_MIN = 3     # minutes at running level that end a catch-up phase
CATCH_UP_SETTLE_FACTOR = 1.15
CATCH_UP_CYCLE_END_MIN = 2  # minutes at standby that end a catch-up (e.g. compressor stops)
MIN_CATCH_UP_EVENTS = 3
MAX_CATCH_UP_EVENTS = 10
MAX_PLAUSIBLE_W = 25000

STATUS_NO_SENSOR = "no_sensor"
STATUS_COLLECTING = "collecting"  # not enough data yet (load may still be used)
STATUS_LEARNED = "learned"

SOURCE_LEARNED = "learned"
SOURCE_PROVISIONAL = "provisional"
SOURCE_ENTERED = "entered"


def _median(values):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def _percentile(values, share):
    values = sorted(values)
    if not values:
        return None
    index = min(len(values) - 1, max(0, math.ceil(share * len(values)) - 1))
    return values[index]


def _plausible(watts):
    return (isinstance(watts, (int, float)) and math.isfinite(watts)
            and 0 <= watts <= MAX_PLAUSIBLE_W)


class LoadLearner:
    """Learns running and catch-up power of one load."""

    def __init__(self, sensor, standby_w):
        self.sensor = sensor
        self.standby_w = float(standby_w)
        self.samples = deque(maxlen=MAX_SAMPLES)
        self.max_running = None
        self.catch_ups = deque(maxlen=MAX_CATCH_UP_EVENTS)
        # Runtime state (not stored).
        self._minute = None
        self._minute_ws = 0.0
        self._minute_s = 0.0
        self._last_time = None
        self._last_w = None
        self._last_on = None
        self._before_w = None
        self._off_since = None
        self._phase = None
        self.changed = False
        self.settled_count = 0  # runtime: phases that ended at running level ("full")
        self._version = 0
        self._cached = None

    # --- persistence -------------------------------------------------------
    def to_dict(self):
        phase = None
        if self._phase is not None:  # a storage may recharge across a restart
            phase = {**self._phase, "start": self._phase["start"].isoformat(),
                     "minutes": [round(m, 1) for m in self._phase["minutes"]]}
        return {"sensor": self.sensor, "samples": [round(w, 1) for w in self.samples],
                "max_running": self.max_running, "catch_ups": list(self.catch_ups),
                "phase": phase,
                # an off time that spans a restart keeps the power at switch-off
                "off": ({"since": self._off_since.isoformat(), "before_w": self._before_w}
                        if self._last_on is False and self._off_since else None)}

    @classmethod
    def from_dict(cls, data, sensor, standby_w):
        learner = cls(sensor, standby_w)
        if not isinstance(data, dict) or data.get("sensor") != sensor:
            return learner  # other sensor: start again
        for value in data.get("samples") or []:
            if _plausible(value):
                learner.samples.append(float(value))
        if _plausible(data.get("max_running")):
            learner.max_running = float(data["max_running"])
        for event in data.get("catch_ups") or []:
            if isinstance(event, dict) and _plausible(event.get("median_w")):
                learner.catch_ups.append(event)
        phase = data.get("phase")
        try:
            if isinstance(phase, dict):
                learner._phase = {
                    "start": datetime.fromisoformat(phase["start"]),
                    "off_s": float(phase["off_s"]),
                    "minutes": [float(m) for m in phase.get("minutes") or [] if _plausible(m)],
                    "running": phase.get("running") if _plausible(phase.get("running")) else None,
                    "before_w": phase.get("before_w") if _plausible(phase.get("before_w")) else None,
                }
                # Only continued while the switch stays on (checked at first reading).
                learner._last_on = True
        except (KeyError, TypeError, ValueError):
            learner._phase = None
        off = data.get("off")
        try:
            if isinstance(off, dict) and learner._phase is None:
                learner._off_since = datetime.fromisoformat(off["since"])
                learner._before_w = off.get("before_w") if _plausible(off.get("before_w")) else None
                learner._last_on = False
        except (KeyError, TypeError, ValueError):
            learner._off_since = None
        return learner

    # --- observation -------------------------------------------------------
    def observe(self, now, switch_on, watts, since=None):
        """Feed one reading: switch state (True/False/None) and power in W
        (None if missing, stale or invalid). ``since``: when the switch last
        changed, so an off phase that began before a restart counts in full."""
        if switch_on is not None and switch_on != self._last_on:
            first = self._last_on is None and self._last_time is None
            self._on_transition(since if first and not switch_on and since else now, switch_on)
        if (self._phase is not None and
                (now - self._phase["start"]).total_seconds() > (CATCH_UP_LIMIT_MIN + 5) * 60):
            self._finish_phase("gap")  # readings missing: close with what exists
        self._last_on = switch_on
        if not _plausible(watts):
            watts = None
        # Time-weighted average per minute, zero-order hold of the last value.
        if self._last_time is not None and self._last_w is not None:
            start = self._last_time
            while start < now:
                minute = start.replace(second=0, microsecond=0)
                end = min(now, minute + timedelta(minutes=1))
                gap = (now - self._last_time).total_seconds()
                if gap <= MAX_GAP_S:
                    self._accumulate(minute, (end - start).total_seconds())
                start = end
        minute_now = now.replace(second=0, microsecond=0)
        if self._minute is not None and minute_now > self._minute:
            self._close_minute()
            self._minute = minute_now
        if self._minute is None:
            self._minute = minute_now
        self._last_time = now
        self._last_w = watts if switch_on else None

    def _accumulate(self, minute, seconds):
        if self._minute is not None and minute > self._minute:
            self._close_minute()
            self._minute = minute
        if self._minute is None:
            self._minute = minute
        self._minute_ws += self._last_w * seconds
        self._minute_s += seconds

    def _close_minute(self):
        seconds, energy = self._minute_s, self._minute_ws
        self._minute_ws = 0.0
        self._minute_s = 0.0
        if seconds < MIN_COVERAGE_S:
            return
        average = energy / seconds
        if not _plausible(average):
            return
        if self._phase is not None:
            self._phase_minute(average)
            return
        if average > self.standby_w:
            self.samples.append(average)
            if self.max_running is None or average > self.max_running:
                self.max_running = average
            self.changed = True
            self._version += 1

    # --- catch-up phases ---------------------------------------------------
    def _on_transition(self, now, switch_on):
        if not switch_on:
            # A running phase is kept: short off blips (e.g. Tasmota reports
            # unavailable -> off -> on when HA starts) must not end it.
            self._off_since = now
            self._before_w = self._last_w  # power at switch-off (None if unknown)
            return
        off_s = (now - self._off_since).total_seconds() if self._off_since else None
        self._off_since = None
        if off_s is not None and off_s >= MIN_OFF_FOR_CATCH_UP_S:
            if self._phase is not None:
                self._finish_phase("interrupted")
            self._phase = {"start": now, "off_s": off_s, "minutes": [],
                           "running": self.reference_power(), "before_w": self._before_w}

    def _phase_minute(self, average):
        phase = self._phase
        phase["minutes"].append(average)
        if phase["running"] is None:  # reference found later (few minutes yet)
            phase["running"] = self.reference_power()
        minutes = phase["minutes"]
        running = phase["running"]
        n = CATCH_UP_SETTLE_MIN
        settled = (running is not None and len(minutes) > n
                   and any(m > running * CATCH_UP_SETTLE_FACTOR for m in minutes[:-n])
                   and all(m <= running * CATCH_UP_SETTLE_FACTOR for m in minutes[-n:]))
        k = CATCH_UP_CYCLE_END_MIN
        cycle_end = (len(minutes) > k and any(m > self.standby_w for m in minutes[:-k])
                     and all(m <= self.standby_w for m in minutes[-k:]))
        level = (running is not None and len(minutes) >= CATCH_UP_MAX_MIN + n
                 and all(m <= running * CATCH_UP_SETTLE_FACTOR for m in minutes[-n:]))
        if settled:
            self._finish_phase("settled")
        elif cycle_end:
            self._finish_phase("cycle_end")
        elif level:
            self._finish_phase("running_level")
        elif len(minutes) >= (CATCH_UP_LIMIT_MIN if running is not None else CATCH_UP_MAX_MIN):
            self._finish_phase("max")

    def _finish_phase(self, reason):
        phase, self._phase = self._phase, None
        minutes = phase["minutes"]
        if reason in ("settled", "running_level"):
            minutes = minutes[:-CATCH_UP_SETTLE_MIN]
        active = [m for m in minutes if m > self.standby_w]
        if len(active) < 2:
            return
        window = [m for m in minutes[:CATCH_UP_MAX_MIN] if m > self.standby_w] or active
        running = phase["running"] or 0.0
        before = phase["before_w"]
        self.catch_ups.append({
            "start": phase["start"].isoformat(),
            "off_s": round(phase["off_s"]),
            "before_w": None if before is None else round(before, 1),
            "minutes": len(minutes),
            "active_minutes": len(active),
            "median_w": round(_median(window), 1),
            "max_w": round(max(active), 1),
            "extra_wh": round(sum(max(0.0, m - running) for m in minutes) / 60, 1),
            "reason": reason,
        })
        if reason == "settled":
            self.settled_count += 1
        self.changed = True
        self._version += 1

    # --- results -----------------------------------------------------------
    def state(self):
        """What the load does now: off, catching_up, running, standby, unknown."""
        if self._last_on is False:
            return "off"
        if self._phase is not None:
            return "catching_up"
        if self._last_on and self._last_w is not None:
            return "running" if self._last_w > self.standby_w else "standby"
        return "unknown"

    def reference_power(self):
        """Running level to compare a catch-up phase with: the median of the
        running minutes once there are a few, else the power at switch-off
        if the load was running then. Not yet a learned value."""
        if len(self.samples) >= MIN_REFERENCE_SAMPLES:
            return _median(self.samples)
        if self._before_w is not None and self._before_w > self.standby_w:
            return self._before_w
        return None

    def running_median(self):
        return _median(self.samples) if len(self.samples) >= MIN_SAMPLES else None

    def result(self):
        """Learned values; cached until new data arrives (called often)."""
        if self._cached is not None and self._cached[0] == self._version:
            return self._cached[1]
        result = self._compute()
        self._cached = (self._version, result)
        return result

    def _compute(self):
        learned = len(self.samples) >= MIN_SAMPLES
        catch_up = None
        if len(self.catch_ups) >= MIN_CATCH_UP_EVENTS:
            catch_up = _median([e["median_w"] for e in self.catch_ups])
        return {
            "samples": len(self.samples),
            "median_w": _median(self.samples) if learned else None,
            "p95_w": _percentile(self.samples, 0.95) if learned else None,
            "max_w": self.max_running if learned else None,
            "catch_up_w": catch_up,
            # highest plausible minute seen, running or catching up (any amount of data)
            "highest_w": max([w for w in [self.max_running] + [e.get("max_w") for e in self.catch_ups]
                              if _plausible(w)], default=None),
            "catch_up_events": len(self.catch_ups),
            "status": STATUS_LEARNED if learned else STATUS_COLLECTING,
        }


def effective_powers(load, learned):
    """Power values V15 uses for one load, with their source.

    ``load``: the load's settings (shed_watts, restore_watts, power_sensor,
    shed_from_measurement, restore_from_measurement); ``learned``: the
    learner result or None. Returns shed/restore watts and sources and
    whether the load is still learning (then it is neither shed nor
    restored).
    """
    def valid(value):
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) and 10 <= value <= MAX_PLAUSIBLE_W else None

    has_sensor = bool(load.get("power_sensor"))
    learned = learned or {}
    entered_shed = valid(load.get("shed_watts"))
    entered_restore = valid(load.get("restore_watts"))
    minimum = valid(load.get("minimum_shed_watts"))

    shed, shed_source = entered_shed, SOURCE_ENTERED if entered_shed else None
    if has_sensor and load.get("shed_from_measurement"):
        median = valid(learned.get("median_w"))
        if median is not None and median >= (minimum or 0):
            shed, shed_source = median, SOURCE_LEARNED

    restore, restore_source = None, None
    if has_sensor and load.get("restore_from_measurement"):
        catch_up = valid(learned.get("catch_up_w"))
        highest = valid(learned.get("highest_w"))
        if catch_up is not None:
            restore, restore_source = catch_up, SOURCE_LEARNED
        elif highest is not None and highest > (entered_restore or entered_shed or 0):
            # Not learned yet: the higher of entry and highest measurement.
            restore, restore_source = highest, SOURCE_PROVISIONAL
        elif (entered_restore or entered_shed) is not None:
            restore, restore_source = entered_restore or entered_shed, SOURCE_ENTERED
    if restore is None and entered_restore is not None:
        restore, restore_source = entered_restore, SOURCE_ENTERED
    if restore is None and shed is not None:
        # Empty restore power = power when shedding (as in 3a). A learned
        # shedding power is a median: for switching back on the p95 applies,
        # so the check does not get looser than the running power allows.
        restore, restore_source = shed, shed_source
        p95 = valid(learned.get("p95_w"))
        if shed_source == SOURCE_LEARNED and p95 is not None and p95 > shed:
            restore = p95

    if minimum is not None and shed is not None and restore is not None and restore < shed:
        restore, restore_source = shed, shed_source

    wants_measurement = has_sensor and (load.get("shed_from_measurement")
                                        or load.get("restore_from_measurement"))
    learning = bool(wants_measurement and (shed is None or restore is None))
    return {"shed_w": shed, "shed_source": shed_source,
            "restore_w": restore, "restore_source": restore_source,
            "learning": learning}
