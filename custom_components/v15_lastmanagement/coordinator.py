"""V15 monitor with opt-in prioritized shedding and conservative restoration.

No hardware action without explicit live control. Restoration is separately
opted into via the options flow and is possible only for confirmed loads that
V15 itself turned off during this integration runtime. The ownership record is
intentionally not restored across Home Assistant restarts or config reloads.
"""
from datetime import timedelta
import logging
import math

from homeassistant.core import callback
from homeassistant.const import STATE_ON, STATE_OFF
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    CONF_GRID, CONF_LIMIT, CONF_RESERVE, CONF_REVERSED, CONF_LOADS,
    CONF_STALE, DEFAULT_STALE, CONF_RESTORE, CONF_RESTORE_POWERS,
    CONF_RESTORE_STABLE, CONF_RESTORE_MARGIN,
    DEFAULT_RESTORE, DEFAULT_RESTORE_STABLE,
    DEFAULT_RESTORE_MARGIN,
    CONF_FORECAST_MODEL, FORECAST_CURRENT, FORECAST_TREND, TREND_SECONDS,
    CONF_DYNAMIC_LOADS, CONF_LOAD_POWER_SENSORS, CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W,
)
from .math_v15 import TrendAverage, quarter_start, calculate, completed_quarter, required_reduction
from .restore_logic import power_headroom_ok, periods_satisfied
from .load_power_logic import choose_switch, shedding_capacity
from .loads import load_settings, min_off_seconds, minimum_shed_watts, CONF_LOAD_DETAILS, CONF_SHED_W, CONF_MAX_OFF_MIN, CONF_DEVICE_FALLBACK, CONF_LIMIT_PRIORITY, CONF_RESTORE_ANY_MODE
from .load_learning import LoadLearner, effective_powers
from .load_limits import (
    BLOCK_GUARD, RESTART_GAP_S, LoadUsage, shed_block, forced_restore, remaining, shed_rate, local_day, update_account,
)
from .load_power_logic import measured_watts
from .evcc_control import V15EvccController
from .home_connect_support import V15HomeConnectController
from .pv_start import V15PvStartController
from .network_cost_support import V15NetworkCostMonitor
from .operating_modes import (
    MODE_ACTIVE, MODE_DEMO, MODE_OFF, MODE_TRIAL, OPERATING_MODES, current_mode,
)

_LOGGER = logging.getLogger(__name__)

# A successful service call is not proof that the physical switch changed
# state. Only record switches that report 'off' within this interval.
SHED_CONFIRMATION_SECONDS = 20
# After restoring one load, observe the total grid load before another restore.
RESTORE_SPACING_SECONDS = 60
# Avoid turning on a load right before the meter's quarter-hour reset.
RESTORE_MIN_REMAINING_SECONDS = 90
# Learned values are written at most this often (and at unload).
LEARNING_SAVE_DELAY_SECONDS = 600


def _round(value):
    return None if value is None else round(value)


class V15Monitor:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        # Loads come from config subentries; flat keys keep the logic unchanged.
        self.config = {**entry.data, **entry.options, **load_settings(entry)}
        self.grid_entity = self.config[CONF_GRID]
        self.load_entities = list(dict.fromkeys(self.config.get(CONF_LOADS, [])))
        self.dynamic_load_selection = bool(self.config.get(CONF_DYNAMIC_LOADS, False))
        configured_sensors = self.config.get(CONF_LOAD_POWER_SENSORS, {}) or {}
        self.load_power_sensors = {
            switch: sensor for switch, sensor in configured_sensors.items()
            if self.dynamic_load_selection and switch in self.load_entities
            and isinstance(sensor, str) and sensor.startswith("sensor.")
            and sensor != self.grid_entity
        }
        # Own minimum power for shedding; its sensor counts even without the
        # metered load selection for all loads.
        self.min_shed_w = minimum_shed_watts(self.config.get(CONF_LOAD_DETAILS))
        self.selection_sensors = {
            **{s: configured_sensors[s] for s in self.min_shed_w
               if s in configured_sensors and configured_sensors[s] != self.grid_entity},
            **self.load_power_sensors}
        self.listeners = []
        self.subscribers = []
        self.enabled = False  # No actuation on restart or reload.
        self.simulation = True
        self.demo_data = False  # Synthetic readings never operate hardware.
        self.demo_started = None
        self.last_time = None
        self.last_w = None
        self.slot = None
        self.energy_wh = 0.0
        self.coverage_s = 0.0
        self.last_completed_quarter = {}
        # Both forecasts always run so they can be compared; the option decides
        # which one sheds switch loads. evcc, Home Connect and PV start keep
        # the current-power forecast.
        self.forecast_model = self.config.get(CONF_FORECAST_MODEL, FORECAST_CURRENT)
        self.trend = TrendAverage(TREND_SECONDS)
        self._trend_demo = False
        self.first_warning = {}  # model -> seconds into this quarter-hour
        self.last_shed_time = None
        self.last_restore_time = None
        self.data = {}
        self.last_action = "Noch nichts abgeschaltet"
        self.control_busy = False
        self.action_pending = False
        self.last_candidate = None
        # A switch must be confirmed OFF after a V15 request before we own it.
        self.pending_off = {}  # switch -> timestamp of V15 off request
        self.pending_on = {}   # switch -> timestamp of unconfirmed ON request
        self.managed_off = {}  # switch -> timestamp of confirmed off state
        self.restore_candidate = None
        self.restore_since = None
        self.restore_status = "Wiedereinschaltung nicht geprüft"
        # 3b: learning from every load with a power sensor (also without
        # dynamic selection and in trial mode); never switches anything.
        self.all_load_sensors = {
            switch: sensor for switch, sensor in configured_sensors.items()
            if switch in self.load_entities and isinstance(sensor, str)
            and sensor.startswith("sensor.") and sensor != self.grid_entity
        }
        standby_w = float(self.config.get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W))
        self.learners = {switch: LoadLearner(sensor, standby_w)
                         for switch, sensor in self.all_load_sensors.items()}
        self.learning_storage = None
        # 3b step 3: today's usage per load (requests, off time, shed energy).
        self.usage = {switch: LoadUsage() for switch in self.load_entities}
        self.usage_storage = None
        self._usage_time = None
        self._usage_dirty = False
        self.shed_blocks = {}
        self.forced_status = None
        self.forced_pending = {}
        self.limit_waiting = {}  # own limit reached, waiting for reserve
        self._settled_seen = {}
        self._adopt = {}  # switch -> since when waiting for its first state after a restart
        self._off_rates = {}
        # 3b step 5: device-side fallback, switch -> TasmotaGuard.
        self.guards = {}
        self.guard_runner = None
        self._stop_listener = None
        self._learning_dirty = False
        self._learning_saved = None
        self.effective = {}
        self.evcc = V15EvccController(self)
        self.hc = V15HomeConnectController(self)
        self.pv = V15PvStartController(self)
        self.costs = V15NetworkCostMonitor(self)

    @property
    def operating_mode(self):
        """Return the single active load-shedding operating mode."""
        return current_mode(self)

    async def async_set_operating_mode(self, mode):
        """Change load-shedding mode without changing independent opt-ins."""
        if mode not in OPERATING_MODES:
            raise ValueError(f"Unknown V15 operating mode: {mode}")
        if mode == MODE_ACTIVE and not (self.load_entities or self.hc.loads):
            raise ValueError("No eligible load configured for active shedding")

        was_demo = self.demo_data
        entering_demo = mode == MODE_DEMO and not was_demo
        leaving_demo = was_demo and mode != MODE_DEMO
        if mode in (MODE_TRIAL, MODE_DEMO):
            self.evcc.deactivate("V15 Probelauf/Demo aktiviert")
            self.pv.deactivate("V15 Probelauf/Demo aktiviert")

        self.enabled = mode == MODE_ACTIVE
        self.simulation = mode in (MODE_TRIAL, MODE_DEMO)
        self.demo_data = mode == MODE_DEMO
        self.demo_started = dt_util.now() if entering_demo else (
            self.demo_started if self.demo_data else None
        )
        if entering_demo or leaving_demo:
            # Never mix synthetic and measured samples in one quarter.
            self.last_time = None
            self.last_w = None
            self.slot = None
            self.energy_wh = 0.0
            self.coverage_s = 0.0
        self.update()

    def calculate_current(self, now, watts):
        """Fresh quarter-hour budget for a late asynchronous evcc action."""
        if self.slot != quarter_start(now):
            return None
        elapsed = max(0.0, min(900.0, (now - self.slot).total_seconds()))
        return calculate(self.energy_wh, elapsed, max(0.0, watts),
                         float(self.config[CONF_LIMIT]), float(self.config[CONF_RESERVE]))

    @property
    def auto_restore_enabled(self):
        return bool(self.config.get(CONF_RESTORE, DEFAULT_RESTORE))

    def subscribe(self, callback_fn):
        self.subscribers.append(callback_fn)

        def unsubscribe():
            if callback_fn in self.subscribers:
                self.subscribers.remove(callback_fn)

        return unsubscribe

    @callback
    def notify(self):
        if self.pv.configured:
            self.pv.update_timing(dt_util.now())
        for fn in tuple(self.subscribers):
            fn()

    def read_power(self):
        state = self.hass.states.get(self.grid_entity)
        if state is None or state.state in ("unavailable", "unknown", "none", ""):
            return None
        age = (dt_util.utcnow() - state.last_updated).total_seconds()
        if age < -5 or age > int(self.config.get(CONF_STALE, DEFAULT_STALE)):
            return None
        try:
            raw = float(state.state)
            unit = str(state.attributes.get("unit_of_measurement", "")).strip().lower()
            if unit in ("w", "watt", "watts"):
                watts = raw
            elif unit in ("kw", "kilowatt"):
                watts = raw * 1000
            else:
                return None
            if self.config.get(CONF_REVERSED, False):
                watts = -watts
            return watts if math.isfinite(watts) else None
        except (ValueError, TypeError):
            return None

    def _sheddable_loads(self):
        """Loads in their learning phase or blocked by their own limits
        (minimum on time, requests, daily quota) are not shed."""
        return [s for s in self.load_entities
                if not self.effective.get(s, {}).get("learning") and not self.shed_blocks.get(s)]

    def _details(self, entity_id):
        return (self.config.get(CONF_LOAD_DETAILS) or {}).get(entity_id) or {}

    def _shed_rate(self, entity_id, now):
        """Energy rate a shed load lacks: power at switch-off, learned p95, entry (+10 %)."""
        before = None
        sensor = self.all_load_sensors.get(entity_id)
        learner = self.learners.get(entity_id)
        if learner is not None and learner.state() == "catching_up":
            # A storage that is recharging: its charging power is catch-up,
            # not consumption. The running level (pass-through) applies.
            before = learner.reference_power()
        elif sensor:
            before = measured_watts(self.hass.states.get(sensor), now,
                                    int(self.config.get(CONF_STALE, DEFAULT_STALE)))
        p95 = learner.result().get("p95_w") if learner else None
        entered = (self.config.get(CONF_RESTORE_POWERS) or {}).get(entity_id)
        return shed_rate(self._details(entity_id), before, p95, entered)

    def _account_usage(self, now):
        """Roll the day at local midnight, count off time of shed loads and
        find the reasons that block shedding."""
        day = local_day(dt_util.now())  # local time
        elapsed = 0.0
        if self._usage_time is not None:
            elapsed = max(0.0, min(60.0, (now - self._usage_time).total_seconds()))
        self._usage_time = now
        blocks = {}
        for switch in self.load_entities:
            usage = self.usage.setdefault(switch, LoadUsage())
            if usage.roll(day):
                self._usage_dirty = True
            if switch in self.managed_off and elapsed:
                usage.add_off_time(elapsed)
            state = self.hass.states.get(switch)
            switch_on = (None if state is None or state.state not in (STATE_ON, STATE_OFF)
                         else state.state == STATE_ON)
            on_for = usage.observe_switch(now, switch_on, getattr(state, "last_changed", None))
            if switch in self._adopt:
                self._take_over(switch, usage, switch_on, now)
            if switch_on:
                self._off_rates.pop(switch, None)
            if elapsed:
                self._account_energy(switch, usage, now, elapsed, switch_on, on_for)
            reason = shed_block(self._details(switch), usage, on_for,
                                usage.rate_w or self._shed_rate(switch, now))
            if reason is None and not self._guard_ready(switch):
                reason = BLOCK_GUARD
            if reason:
                blocks[switch] = reason
        self.shed_blocks = blocks

    def _guard(self, entity_id):
        """Device fallback of a load that shall use it, or None."""
        return self.guards.get(entity_id) if self._details(entity_id).get(CONF_DEVICE_FALLBACK) else None

    def _guard_ready(self, entity_id):
        """A load with the device fallback checked is only shed if it works."""
        if not self._details(entity_id).get(CONF_DEVICE_FALLBACK):
            return True
        guard = self.guards.get(entity_id)
        return guard is not None and guard.ready

    def _take_over(self, switch, usage, switch_on, now):
        """After a restart: keep managing a load V15 had shed, if still off."""
        if switch_on is None:
            if (now - self._adopt[switch]).total_seconds() > 120:
                self._adopt.pop(switch)
                usage.end_shed()  # no state within 2 min: let it go
            return
        self._adopt.pop(switch)
        if switch_on:
            usage.end_shed()  # switched on meanwhile: not ours anymore
            return
        if switch not in self.managed_off:
            self.managed_off[switch] = dt_util.now() - timedelta(seconds=usage.off_s)
            self.last_action = f"Nach Neustart weiter verwaltet: {switch}"
            _LOGGER.info("V15 keeps managing %s after restart (off %.0f s)", switch, usage.off_s)

    def _account_energy(self, switch, usage, now, elapsed, switch_on, on_for):
        """Step 4: energy account of a deferrable load with a power sensor."""
        learner = self.learners.get(switch)
        if learner is None or switch_on is None:
            return
        settled = learner.settled_count != self._settled_seen.get(switch, 0)
        self._settled_seen[switch] = learner.settled_count
        state = learner.state()
        full = settled or (state == "running" and on_for is not None and on_for >= 180
                           and usage.account_wh > 0)
        rate = None
        if not switch_on:
            rate = usage.rate_w if switch in self.managed_off and usage.rate_w else self._off_rate(switch, now)
        power = None
        if switch_on:
            power = measured_watts(self.hass.states.get(learner.sensor), now,
                                   int(self.config.get(CONF_STALE, DEFAULT_STALE)))
        if update_account(usage, self._details(switch), elapsed, switch_off=not switch_on,
                          rate_w=rate, catching_up=state == "catching_up", power_w=power,
                          base_w=learner.reference_power(), full=full):
            _LOGGER.info("V15 %s full again, measured charging losses %s %%",
                         switch, usage.measured_loss_pct)
            self._usage_dirty = True

    def _off_rate(self, switch, now):
        """Rate of a load switched off by someone else (cached per off time)."""
        cached = self._off_rates.get(switch)
        if cached is None:
            cached = self._off_rates[switch] = self._shed_rate(switch, now)
        return cached

    def _reserve_for(self, switch, now, watts, cal, trusted):
        """Does the quarter-hour have room for this load right now?"""
        if not trusted or watts is None or cal["at_risk"]:
            return False
        if 900 - (now - quarter_start(now)).total_seconds() < RESTORE_MIN_REMAINING_SECONDS:
            return False
        load_w = self._restore_power(switch)
        margin_w = float(self.config.get(CONF_RESTORE_MARGIN, DEFAULT_RESTORE_MARGIN))
        return load_w is not None and power_headroom_ok(watts, cal["budget_kw"], load_w, margin_w)

    def _may_end_off_time(self, entity_id):
        """Off and Trial never switch. Only exception: the owner allowed it for
        this load. Demo never does."""
        return not self.demo_data and (
            self.enabled or bool(self._details(entity_id).get(CONF_RESTORE_ANY_MODE)))

    def _forced_restore_candidate(self, now, watts, cal, trusted):
        """First V15-shed load whose own limit is reached (max off, quota,
        maximum usable energy). By default the quarter-hour limit has
        priority: it waits for enough reserve. Only a load with the priority
        unchecked is switched on regardless of the budget. Active mode only,
        see _may_end_off_time."""
        self.limit_waiting = {}
        for switch in tuple(self.managed_off):
            state = self.hass.states.get(switch)
            if (state is None or state.state != STATE_OFF or switch in self.pending_on
                    or not self._may_end_off_time(switch)):
                continue
            reason = forced_restore(self._details(switch), self.usage.setdefault(switch, LoadUsage()))
            if not reason:
                continue
            if (self._details(switch).get(CONF_LIMIT_PRIORITY) is False
                    or self._reserve_for(switch, now, watts, cal, trusted)):
                return switch, reason
            self.limit_waiting[switch] = reason
        return None, None

    def _first_on_switch(self):
        return choose_switch(
            self._sheddable_loads(), self.hass.states.get, self.selection_sensors,
            float(self.config.get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W)),
            dt_util.utcnow(), int(self.config.get(CONF_STALE, DEFAULT_STALE)),
            own_minimum=self.min_shed_w,
        )

    def _shedding_information(self, now, watts, elapsed, trusted):
        """Diagnostics only; never feed this snapshot into the controllers."""
        result = {
            "required_w": None, "reduction_status": "untrusted",
            "measured_w": None, "capacity_status": "unknown",
            "balance_w": None, "measured_switches_w": {},
            "unknown_switches": [], "configured_maxima_w": {},
            "standby_switches": [], "excluded_switches": [],
            "active_load_control": self.enabled and not self.simulation and not self.demo_data,
            "evcc_excluded": self.evcc.configured,
            "home_connect_excluded": bool(self.hc.loads),
        }
        if self.demo_data:
            result["reduction_status"] = result["capacity_status"] = "demo"
            return result
        if trusted:
            reduction = required_reduction(
                self.energy_wh, elapsed, watts, float(self.config[CONF_LIMIT]),
                float(self.config[CONF_RESERVE]),
            )
            result["required_w"] = reduction["required_w"]
            result["reduction_status"] = reduction["status"]
        capacity = shedding_capacity(
            self.load_entities, self.hass.states.get, self.selection_sensors,
            self.config.get(CONF_RESTORE_POWERS, {}) or {},
            float(self.config.get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W)),
            dt_util.utcnow(), int(self.config.get(CONF_STALE, DEFAULT_STALE)),
            excluded=(set(self.pending_off) | set(self.pending_on) | set(self.managed_off)
                      | {s for s in self.load_entities if s not in self._sheddable_loads()}),
            own_minimum=self.min_shed_w,
        )
        result.update(capacity)
        result["capacity_status"] = result.pop("status")
        if (result["required_w"] is not None and result["measured_w"] is not None
                and result["capacity_status"] == "measured"):
            result["balance_w"] = result["measured_w"] - result["required_w"]
        return result

    def _last_managed_off(self):
        """Restore in reverse shedding order (last shed, first restored)."""
        for entity_id in reversed(tuple(self.managed_off)):
            state = self.hass.states.get(entity_id)
            if state is not None and state.state == STATE_OFF:
                return entity_id
        return None

    def _mark_our_off(self, entity_id):
        self.pending_off.pop(entity_id, None)
        if entity_id not in self.managed_off:
            self.managed_off[entity_id] = dt_util.now()
            self.trend.switched(dt_util.utcnow().timestamp(), off=True)
            self.usage.setdefault(entity_id, LoadUsage()).start_shed(
                self._shed_rate(entity_id, dt_util.utcnow()))
            self._save_usage()
            _LOGGER.info("V15 confirmed managed switch off: %s", entity_id)
        self.last_action = f"Abgeschaltet: {entity_id}"
        self.notify()

    @callback
    def _on_load_change(self, event):
        entity_id = event.data.get("entity_id")
        new_state = event.data.get("new_state")
        if not entity_id or new_state is None:
            return
        if new_state.state == STATE_OFF and entity_id in self.pending_off:
            started = self.pending_off[entity_id]
            if 0 <= (dt_util.now() - started).total_seconds() <= SHED_CONFIRMATION_SECONDS:
                self._mark_our_off(entity_id)
        elif new_state.state == STATE_ON:
            ours = entity_id in self.pending_on
            if ours:
                self.pending_on.pop(entity_id, None)
                forced = self.forced_pending.pop(entity_id, None)
                self.last_action = (
                    f"Wiedereingeschaltet (eigene Grenze {forced}, bestätigt): {entity_id}"
                    if forced else f"Wiedereingeschaltet (bestätigt): {entity_id}")
            # Manual/external ON revokes our right to restore this load.
            self.pending_off.pop(entity_id, None)
            if entity_id in self.managed_off:
                self.managed_off.pop(entity_id, None)
                self.usage.setdefault(entity_id, LoadUsage()).end_shed()
                self._save_usage()
                self.restore_candidate = None
                self.restore_since = None
                _LOGGER.info("V15 released managed switch after ON: %s", entity_id)
                # In Off/Trial the device ends the off time itself: nothing to report.
                if (not ours and self.enabled and self.guard_runner is not None
                        and getattr(getattr(new_state, "context", None), "user_id", None) is None):
                    self.guard_runner.foreign_on(entity_id)
            guard = self.guards.get(entity_id)
            if guard is not None and guard.armed:
                self.hass.async_create_task(guard.async_disarm())
        self.update()

    def _cleanup_pending(self, now):
        for entity_id, requested in tuple(self.pending_off.items()):
            if (now - requested).total_seconds() > SHED_CONFIRMATION_SECONDS:
                self.pending_off.pop(entity_id, None)
                _LOGGER.warning("V15 did not confirm switch OFF: %s", entity_id)
        for entity_id, requested in tuple(self.pending_on.items()):
            if (now - requested).total_seconds() > SHED_CONFIRMATION_SECONDS:
                self.pending_on.pop(entity_id, None)
                self.last_action = f"Wiedereinschaltung nicht bestätigt: {entity_id}"
                _LOGGER.warning("V15 did not confirm switch ON: %s", entity_id)

    def _min_off_s(self, entity_id):
        """Per-load minimum off time (3b); the general value is Home Connect only."""
        return min_off_seconds((self.config.get(CONF_LOAD_DETAILS) or {}).get(entity_id))

    def _restore_power(self, entity_id):
        """Power checked before switching a load back on (3b: learned, entered,
        provisional; empty restore power = power when shedding)."""
        effective = self.effective.get(entity_id) or self._effective(entity_id)
        if effective["learning"]:
            return None
        return effective["restore_w"]

    def _effective(self, entity_id):
        details = (self.config.get(CONF_LOAD_DETAILS) or {}).get(entity_id, {})
        load = {**details,
                CONF_SHED_W: (self.config.get(CONF_RESTORE_POWERS) or {}).get(entity_id),
                "power_sensor": self.all_load_sensors.get(entity_id)}
        learner = self.learners.get(entity_id)
        return effective_powers(load, learner.result() if learner else None)

    def _learn(self, now):
        """Feed every learner; schedule a save when something was learned."""
        stale_s = int(self.config.get(CONF_STALE, DEFAULT_STALE))
        changed = False
        for switch, learner in self.learners.items():
            state = self.hass.states.get(switch)
            switch_on = (None if state is None or state.state not in (STATE_ON, STATE_OFF)
                         else state.state == STATE_ON)
            watts = None
            if switch_on:
                watts = measured_watts(self.hass.states.get(learner.sensor), now, stale_s,
                                       getattr(state, "last_changed", None))
            learner.observe(now, switch_on, watts, getattr(state, "last_changed", None))
            changed = changed or learner.changed
            learner.changed = False
        # Own throttle: Store.async_delay_save restarts its timer on every
        # call, so with new data every minute it would only write at shutdown.
        self._learning_dirty = self._learning_dirty or changed
        if (self._learning_dirty and self.learning_storage is not None and (
                self._learning_saved is None or
                (now - self._learning_saved).total_seconds() >= LEARNING_SAVE_DELAY_SECONDS)):
            self._learning_dirty = False
            self._learning_saved = now
            self.hass.async_create_task(
                self.learning_storage.async_save(self._learning_snapshot()))
            self._save_usage()
        self.effective = {s: self._effective(s) for s in self.load_entities}

    def _learning_snapshot(self):
        return {switch: learner.to_dict() for switch, learner in self.learners.items()}

    def load_overview(self):
        """Per-load diagnostics: effective values, sources, learning status."""
        overview = {}
        for switch in self.load_entities:
            effective = self.effective.get(switch) or self._effective(switch)
            learner = self.learners.get(switch)
            learned = learner.result() if learner else {}
            overview[switch] = {
                # learning = learning phase (neither shed nor restored);
                # collecting/learned = data state of the sensor; no_sensor.
                "status": ("learning" if effective["learning"] else
                           learned.get("status", "no_sensor")),
                "shed_w": _round(effective["shed_w"]), "shed_source": effective["shed_source"],
                "restore_w": _round(effective["restore_w"]),
                "restore_source": effective["restore_source"],
                "median_w": _round(learned.get("median_w")), "p95_w": _round(learned.get("p95_w")),
                "max_w": _round(learned.get("max_w")),
                "highest_w": _round(learned.get("highest_w")),
                "catch_up_w": _round(learned.get("catch_up_w")),
                "catch_up_events": learned.get("catch_up_events", 0),
                "device_guard": self.guards[switch].report() if switch in self.guards else None,
                "state": learner.state() if learner else None,
                "shed_block": self.shed_blocks.get(switch),
                "waiting_for_reserve": self.limit_waiting.get(switch),
                "minimum_shed_w": self.min_shed_w.get(switch),
                **remaining(self._details(switch), self.usage.get(switch) or LoadUsage()),
                "last_catch_up": learner.catch_ups[-1] if learner and learner.catch_ups else None,
                "running_minutes": learned.get("samples", 0),
            }
        return overview

    def _restore_eligible(self, now, watts, cal, trusted):
        """Return (candidate, reason) for conservative one-at-a-time restore."""
        if not self.auto_restore_enabled:
            return None, "Automatische Wiedereinschaltung in den Optionen deaktiviert"
        if not self.enabled or self.demo_data or self.simulation:
            left_off = [s for s in self.managed_off if not self.demo_data and not self._may_end_off_time(s)]
            if left_off:
                return None, ("Betriebsart schaltet nicht – noch ausgeschaltet: " + ", ".join(left_off))
            return None, "Aktive Laststeuerung nicht eingeschaltet"
        if not self.managed_off:
            return None, "Keine von V15 bestätigten Abschaltungen vorhanden"
        if not trusted or watts is None:
            return None, "Warte auf gültige Messwerte (mind. 60 s und 95 % Abdeckung)"
        if cal["at_risk"]:
            return None, "Viertelstundenprognose gefährdet die Leistungsgrenze"
        remaining_s = 900 - (now - quarter_start(now)).total_seconds()
        if remaining_s < RESTORE_MIN_REMAINING_SECONDS:
            return None, "Warte auf neue Viertelstunde (weniger als 90 s verbleiben)"
        if self.pending_off or self.pending_on:
            return None, "Warte auf Rückmeldung des zuletzt geschalteten Verbrauchers"
        if self.last_shed_time and (now - self.last_shed_time).total_seconds() < RESTORE_SPACING_SECONDS:
            return None, "Warte nach der letzten Abschaltung"
        if self.last_restore_time and (now - self.last_restore_time).total_seconds() < RESTORE_SPACING_SECONDS:
            return None, "Warte auf Stabilisierung nach Wiedereinschaltung"
        candidate = self._last_managed_off()
        if candidate is None:
            return None, "V15-Last ist derzeit nicht eindeutig ausgeschaltet"
        load_w = self._restore_power(candidate)
        if load_w is None:
            return None, f"Leistungsangabe für {candidate} fehlt oder ist ungültig"
        margin_w = float(self.config.get(CONF_RESTORE_MARGIN, DEFAULT_RESTORE_MARGIN))
        if not power_headroom_ok(watts, cal["budget_kw"], load_w, margin_w):
            return None, f"Nicht genug Restbudget für {candidate} ({load_w:g} W + {margin_w:g} W Puffer)"
        return candidate, "Ausreichendes Restbudget vorhanden"

    @callback
    def update(self, _event=None):
        now = dt_util.now()
        slot = quarter_start(now)
        self._cleanup_pending(now)
        self._learn(dt_util.utcnow())
        self._account_usage(dt_util.utcnow())
        if self.guard_runner is not None:
            self.guard_runner.tick(dt_util.utcnow())
        self.hc.reconcile(now)
        if self.demo_data:
            elapsed_demo = (now - self.demo_started).total_seconds() if self.demo_started else 0
            phase = elapsed_demo % 180
            watts = 2000.0 if phase < 70 else (8000.0 if phase < 140 else 2000.0)
        else:
            watts = self.read_power()

        if self.slot != slot:
            # Read-only snapshot before resetting the existing accumulator.
            self.last_completed_quarter = completed_quarter(
                self.slot, slot, self.energy_wh, self.coverage_s,
                demo=self.demo_data,
            )
            if self.last_completed_quarter["status"] == "observed":
                self.last_completed_quarter["first_warning_s"] = {
                    model: self.first_warning.get(model)
                    for model in (FORECAST_CURRENT, FORECAST_TREND)}
            self.first_warning = {}
            if self.slot is not None and slot == self.slot + timedelta(minutes=15):
                self.costs.complete_slot(
                    self.slot, slot, self.energy_wh,
                    self.coverage_s, demo=self.demo_data
                )
            # Every fixed quarter-hour starts with fresh coverage and energy.
            self.slot = slot
            self.energy_wh = 0.0
            self.coverage_s = 0.0
            self.last_time = None
            self.last_w = None
            self.restore_candidate = None
            self.restore_since = None
        if watts is None:
            self.last_time = None
            self.last_w = None
        else:
            if self.last_time is not None and self.last_w is not None:
                dt = (now - self.last_time).total_seconds()
                if 0 < dt <= 30:
                    self.energy_wh += max(0.0, self.last_w) * dt / 3600.0
                    self.coverage_s += dt
            self.last_time = now
            self.last_w = watts

        elapsed = max(0.0, min(900.0, (now - slot).total_seconds()))
        if self.demo_data != self._trend_demo:  # never mix real and demo readings
            self._trend_demo = self.demo_data
            self.trend = TrendAverage(TREND_SECONDS)
        self.trend.add(now.timestamp(), watts)
        limits = float(self.config[CONF_LIMIT]), float(self.config[CONF_RESERVE])
        cal_current = calculate(self.energy_wh, elapsed, max(0.0, watts or 0.0), *limits)
        cal_trend = calculate(self.energy_wh, elapsed, max(0.0, watts or 0.0), *limits,
                              forecast_w=self.trend.value())
        cal = cal_trend if self.forecast_model == FORECAST_TREND else cal_current
        coverage = self.coverage_s / elapsed if elapsed else 0
        trusted = watts is not None and elapsed >= 60 and coverage >= 0.95 and not self.demo_data
        candidate = self._first_on_switch()
        hc_candidate = self.hc.first_running() if candidate is None else None
        risky = watts is not None and cal["at_risk"]
        if trusted:
            for model, result in ((FORECAST_CURRENT, cal_current), (FORECAST_TREND, cal_trend)):
                if result["at_risk"]:
                    self.first_warning.setdefault(model, round(elapsed))

        restore_candidate, restore_status = self._restore_eligible(now, watts, cal, trusted)
        restore_ready = False
        if restore_candidate is None:
            self.restore_candidate = None
            self.restore_since = None
        else:
            if restore_candidate != self.restore_candidate:
                self.restore_candidate = restore_candidate
                self.restore_since = now
            off_at = self.managed_off[restore_candidate]
            min_off_s = self._min_off_s(restore_candidate)
            stable_s = int(self.config.get(CONF_RESTORE_STABLE, DEFAULT_RESTORE_STABLE))
            restore_ready = periods_satisfied(
                now, off_at, self.restore_since, min_off_s, stable_s
            )
            if not restore_ready:
                off_elapsed = max(0, round((now - off_at).total_seconds()))
                stable_elapsed = max(0, round((now - self.restore_since).total_seconds()))
                restore_status = (
                    f"Wartezeit {off_elapsed}/{min_off_s} s, "
                    f"stabile Reserve {stable_elapsed}/{stable_s} s für {restore_candidate}"
                )
            else:
                restore_status = f"Wiedereinschaltung möglich: {restore_candidate}"
        self.restore_status = restore_status

        if self.demo_data:
            reason = (f"DEMO: {candidate or 'kein Verbraucher'} wäre Kandidat; keine echte Steuerung"
                      if risky else "DEMO: innerhalb des Zielwerts; keine Hardwaresteuerung")
        elif watts is None:
            reason = "Messwert fehlt, ist veraltet oder Einheit nicht W/kW"
        elif not trusted:
            reason = "Messabdeckung noch unzureichend (mind. 60 s und 95 %)"
        elif risky and not (candidate or hc_candidate):
            reason = ("Grenzwert gefährdet, kein geeigneter Abschaltkandidat"
                      if self.dynamic_load_selection else
                      "Grenzwert gefährdet, kein eingetragener Verbraucher eingeschaltet")
        elif risky and self.enabled:
            reason = "Aktive Abschaltung freigegeben"
        elif risky and self.simulation:
            reason = f"SIMULATION: {candidate or hc_candidate} würde abgeschaltet/pausiert"
        elif risky:
            reason = "Aktive Abschaltung ausgeschaltet"
        else:
            reason = "Prognose innerhalb des Zielwerts"

        self.last_candidate = candidate
        self.data = {
            **cal,
            "projected_current_kw": cal_current["projected_kw"],
            "projected_trend_kw": cal_trend["projected_kw"],
            "forecast_model": self.forecast_model,
            "budget_kw": cal["budget_kw"] if trusted else None,
            "trusted_for_control": trusted,
            "shedding_information": self._shedding_information(now, watts, elapsed, trusted),
            "coverage_percent": round(100 * coverage, 1),
            "grid_kw": round(watts / 1000.0, 3) if watts is not None else None,
            "energy_kwh": round(self.energy_wh / 1000.0, 4),
            "elapsed_s": round(elapsed),
            "slot": slot.isoformat(),
            "valid": watts is not None,
            "demo_data": self.demo_data,
            "reason": reason,
            "next_switch": candidate,
            "next_home_connect_pause": hc_candidate,
            "managed_home_connect_pauses": len(self.hc.owned),
            "last_action": self.last_action,
            "managed_off_count": len(self.managed_off),
            "network_costs": self.costs.snapshot(now),
            "restore_candidate": restore_candidate,
            "restore_ready": restore_ready,
            "restore_status": restore_status,
            "last_forced_restore": self.forced_status,
            "shed_blocks": dict(self.shed_blocks),
        }
        if (self.enabled and trusted and risky and candidate) or (
            self.enabled and self.last_shed_time and
            (now - self.last_shed_time).total_seconds() < 30
        ):
            # A configured switch is shed first; do not adjust evcc and a
            # switch simultaneously based on the same pre-action grid reading.
            self.evcc._preview(trusted, cal_current, watts)
            if self.evcc.enabled:
                self.evcc.status = "Warte auf vorrangige Lastabschaltung"
        else:
            self.evcc.evaluate(now, trusted, cal_current, watts)
        self.hc.evaluate(now, watts, cal_current, trusted, switch_candidate=candidate, switch_restore=restore_candidate)
        self.pv.evaluate(now, watts, cal_current, trusted)
        self.notify()

        forced, forced_reason = (
            (None, None) if self.demo_data else self._forced_restore_candidate(now, watts, cal, trusted))
        if forced is not None and not self.control_busy and not self.action_pending:
            self.action_pending = True
            self.hass.async_create_task(self.async_force_restore(forced, forced_reason))
            return
        cooldown_ok = self.last_shed_time is None or (now - self.last_shed_time).total_seconds() >= 30
        if (self.enabled and not self.demo_data and trusted and risky and candidate and cooldown_ok
                and not self.control_busy and not self.action_pending):
            self.action_pending = True
            self.hass.async_create_task(self.async_shed())
        elif (restore_ready and not self.control_busy and not self.action_pending):
            self.action_pending = True
            self.hass.async_create_task(self.async_restore())

    async def async_shed(self):
        if not self.enabled or self.control_busy:
            self.action_pending = False
            return
        self.control_busy = True
        entity_id = None
        try:
            if (not self.enabled or self.demo_data or
                    not self.data.get("trusted_for_control") or
                    not self.data.get("at_risk")):
                return
            if self.read_power() is None:
                return
            entity_id = self._first_on_switch()
            if entity_id is None:
                return
            guard = self._guard(entity_id)
            if guard is not None:
                # The device must confirm its fallback before it is switched off.
                armed = await guard.async_arm()
                state = self.hass.states.get(entity_id)
                if not armed or not self.enabled or state is None or state.state != STATE_ON:
                    if armed:
                        await guard.async_disarm()
                    else:
                        self.last_action = f"Nicht abgeschaltet, Rückfallebene am Gerät nicht bestätigt: {entity_id}"
                        _LOGGER.warning("V15 did not shed %s: device fallback not confirmed", entity_id)
                    return
            requested_at = dt_util.now()
            self.pending_off[entity_id] = requested_at
            self.last_shed_time = requested_at
            await self.hass.services.async_call(
                "switch", "turn_off", {"entity_id": entity_id}, blocking=True
            )
            current = self.hass.states.get(entity_id)
            if current is not None and current.state == STATE_OFF:
                self._mark_our_off(entity_id)
            else:
                self.last_action = f"Abschaltung angefordert, Status noch nicht bestätigt: {entity_id}"
            _LOGGER.info("V15 requested discretionary switch OFF: %s", entity_id)
        except Exception:
            if entity_id is not None:
                self.pending_off.pop(entity_id, None)
            _LOGGER.exception("V15 failed to turn off discretionary load")
            self.last_action = "Fehler bei der Abschaltung (siehe Protokoll)"
        finally:
            self.control_busy = False
            self.action_pending = False
            self.notify()

    async def async_restore(self):
        if not self.enabled or self.control_busy:
            self.action_pending = False
            return
        self.control_busy = True
        try:
            if (not self.enabled or not self.auto_restore_enabled or
                    self.demo_data or self.simulation or
                    not self.data.get("trusted_for_control") or
                    not self.data.get("restore_ready")):
                return
            watts = self.read_power()
            if watts is None:
                return
            now = dt_util.now()
            cal = calculate(
                self.energy_wh,
                max(0.0, (now - self.slot).total_seconds()),
                max(0.0, watts),
                float(self.config[CONF_LIMIT]), float(self.config[CONF_RESERVE]),
            )
            entity_id, _reason = self._restore_eligible(now, watts, cal, True)
            if entity_id is None or entity_id != self.restore_candidate:
                return
            if not periods_satisfied(
                now, self.managed_off[entity_id], self.restore_since,
                self._min_off_s(entity_id),
                int(self.config.get(CONF_RESTORE_STABLE, DEFAULT_RESTORE_STABLE))
            ):
                return
            state = self.hass.states.get(entity_id)
            if state is None or state.state != STATE_OFF:
                return
            # The pending flag separates command delivery from device feedback.
            self.pending_on[entity_id] = now
            await self.hass.services.async_call(
                "switch", "turn_on", {"entity_id": entity_id}, blocking=True
            )
            self.last_restore_time = dt_util.now()
            self.trend.switched(dt_util.utcnow().timestamp(), off=False)
            # Never retry automatically for the same OFF incident. A device
            # that fails to report ON stays off for manual inspection.
            self.managed_off.pop(entity_id, None)
            self.usage.setdefault(entity_id, LoadUsage()).end_shed()
            self._save_usage()
            self.restore_candidate = None
            self.restore_since = None
            current = self.hass.states.get(entity_id)
            if current is not None and current.state == STATE_ON:
                self.pending_on.pop(entity_id, None)
                self.last_action = f"Wiedereingeschaltet (bestätigt): {entity_id}"
            else:
                self.last_action = f"Wiedereinschaltung angefordert, Rückmeldung offen: {entity_id}"
            _LOGGER.info("V15 restored managed switch: %s", entity_id)
        except Exception:
            if self.restore_candidate is not None:
                self.pending_on.pop(self.restore_candidate, None)
            _LOGGER.exception("V15 failed to restore discretionary load")
            self.last_action = "Fehler bei Wiedereinschaltung (siehe Protokoll)"
            self.last_restore_time = dt_util.now()  # avoid immediate retry loop
        finally:
            self.control_busy = False
            self.action_pending = False
            self.notify()

    async def async_force_restore(self, entity_id, reason):
        """Switch a V15-shed load on again because its own limit is reached."""
        if self.control_busy:
            self.action_pending = False
            return
        self.control_busy = True
        try:
            state = self.hass.states.get(entity_id)
            if (entity_id not in self.managed_off or state is None or state.state != STATE_OFF
                    or not self._may_end_off_time(entity_id)):  # mode changed meanwhile
                return
            now = dt_util.now()
            self.pending_on[entity_id] = now
            self.forced_pending[entity_id] = reason
            await self.hass.services.async_call(
                "switch", "turn_on", {"entity_id": entity_id}, blocking=True)
            self.last_restore_time = dt_util.now()
            self.trend.switched(dt_util.utcnow().timestamp(), off=False)
            self.managed_off.pop(entity_id, None)
            self.usage.setdefault(entity_id, LoadUsage()).end_shed()
            self._save_usage()
            if self.restore_candidate == entity_id:
                self.restore_candidate = None
                self.restore_since = None
            current = self.hass.states.get(entity_id)
            if current is not None and current.state == STATE_ON:
                self.pending_on.pop(entity_id, None)
            self.forced_status = f"{entity_id}: {reason} ({now:%H:%M:%S})"
            self.last_action = f"Wiedereingeschaltet (eigene Grenze {reason}): {entity_id}"
            _LOGGER.info("V15 restored %s: own limit %s reached", entity_id, reason)
        except Exception:
            self.pending_on.pop(entity_id, None)
            _LOGGER.exception("V15 failed to restore %s after its limit", entity_id)
            self.last_action = "Fehler bei Wiedereinschaltung (siehe Protokoll)"
        finally:
            self.control_busy = False
            self.action_pending = False
            self.notify()

    def _usage_snapshot(self):
        return {switch: usage.to_dict() for switch, usage in self.usage.items()}

    def _save_usage(self):
        if self.usage_storage is not None:
            self.hass.async_create_task(self.usage_storage.async_save(self._usage_snapshot()))

    async def async_start(self):
        await self.costs.async_load()
        await self._async_load_learning()
        if self.load_entities:
            from .guard_runner import GuardRunner
            self.guard_runner = GuardRunner(self)
        # HA does not unload integrations when it stops: save learning then.
        self._stop_listener = self.hass.bus.async_listen_once(
            "homeassistant_stop", self._async_save_learning_at_stop)  # EVENT_HOMEASSISTANT_STOP
        self.listeners.append(async_track_state_change_event(
            self.hass, [self.grid_entity], self.update
        ))
        if self.pv.observed_entities:
            self.listeners.append(async_track_state_change_event(
                self.hass, self.pv.observed_entities, self.update
            ))
        if self.hc.observed_entities:
            self.listeners.append(async_track_state_change_event(
                self.hass, self.hc.observed_entities, self.update
            ))
        if self.evcc.observed_entities:
            self.listeners.append(async_track_state_change_event(
                self.hass, self.evcc.observed_entities, self.update
            ))
        if self.selection_sensors:
            self.listeners.append(async_track_state_change_event(
                self.hass, list(set(self.selection_sensors.values())), self.update
            ))
        if self.load_entities:
            self.listeners.append(async_track_state_change_event(
                self.hass, self.load_entities, self._on_load_change
            ))
        self.listeners.append(async_track_time_interval(
            self.hass, self.update, timedelta(seconds=5)
        ))
        self.update()

    async def _async_load_learning(self):
        from homeassistant.helpers.storage import Store
        self.learning_storage = Store(
            self.hass, 1, f"v15_lastmanagement.{self.entry.entry_id}.learning")
        stored = await self.learning_storage.async_load() or {}
        standby_w = float(self.config.get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W))
        for switch, sensor in self.all_load_sensors.items():
            self.learners[switch] = LoadLearner.from_dict(stored.get(switch), sensor, standby_w)
        self.usage_storage = Store(
            self.hass, 1, f"v15_lastmanagement.{self.entry.entry_id}.usage")
        stored_usage = await self.usage_storage.async_load() or {}
        now = dt_util.utcnow()
        for switch in self.load_entities:
            usage = LoadUsage.from_dict(stored_usage.get(switch))
            gap = (now - usage.seen).total_seconds() if usage.seen else None
            if (usage.rate_w and self._details(switch).get(CONF_MAX_OFF_MIN)
                    and gap is not None and 0 <= gap <= RESTART_GAP_S):
                # 3b: a load with a maximum off time that V15 shed before a
                # restart/reload is taken over again if it is still off
                # (checked at the first reading), so its maximum off time
                # still applies. Other loads stay off for review (as before).
                usage.add_off_time(gap)  # the time away counts as off time
                self._adopt[switch] = now
            else:
                usage.end_shed()
            self.usage[switch] = usage

    async def _async_save_learning_at_stop(self, _event):
        self._stop_listener = None
        await self.learning_storage.async_save(self._learning_snapshot())
        if self.usage_storage is not None:
            await self.usage_storage.async_save(self._usage_snapshot())

    async def async_stop(self):
        if self._stop_listener is not None:
            self._stop_listener()
            self._stop_listener = None
        if self.learning_storage is not None:
            await self.learning_storage.async_save(self._learning_snapshot())
        if self.usage_storage is not None:
            await self.usage_storage.async_save(self._usage_snapshot())
        self.evcc.deactivate("HA-Neustart oder Konfigurationswechsel; keine automatische evcc-Freigabe")
        self.hc.deactivate()
        self.pv.deactivate("HA-Neustart oder Konfigurationswechsel")
        self.enabled = False
        self.demo_data = False
        for unsubscribe in self.listeners:
            unsubscribe()
        self.listeners.clear()
        if self.guard_runner is not None:
            self.guard_runner.stop()
        # Never restore loads at unload. They remain OFF for manual review.
        self.pending_off.clear()
        self.pending_on.clear()
        self.managed_off.clear()
        self.restore_candidate = None
        self.restore_since = None
