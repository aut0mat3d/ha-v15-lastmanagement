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
    CONF_RESTORE_STABLE, CONF_RESTORE_MIN_OFF, CONF_RESTORE_MARGIN,
    DEFAULT_RESTORE, DEFAULT_RESTORE_STABLE, DEFAULT_RESTORE_MIN_OFF,
    DEFAULT_RESTORE_MARGIN,
    CONF_DYNAMIC_LOADS, CONF_LOAD_POWER_SENSORS, CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W,
    CONF_PERSIST_OWNERSHIP, CONF_MAX_OFF, CONF_RESTART_GRACE, CONF_MIN_ON,
    DEFAULT_PERSIST_OWNERSHIP, DEFAULT_MAX_OFF, DEFAULT_RESTART_GRACE, DEFAULT_MIN_ON,
)
from .math_v15 import quarter_start, calculate
from .ownership_logic import (
    RESTORE, restart_decision, max_off_due, min_off_elapsed,
    min_on_satisfied, serialize, deserialize,
)
from .restore_logic import power_headroom_ok, periods_satisfied
from .load_power_logic import choose_switch
from .evcc_control import V15EvccController
from .home_connect_support import V15HomeConnectController
from .pv_start import V15PvStartController
from .network_cost_support import V15NetworkCostMonitor

_LOGGER = logging.getLogger(__name__)

# A successful service call is not proof that the physical switch changed
# state. Only record switches that report 'off' within this interval.
SHED_CONFIRMATION_SECONDS = 20
# After restoring one load, observe the total grid load before another restore.
RESTORE_SPACING_SECONDS = 60
# Avoid turning on a load right before the meter's quarter-hour reset.
RESTORE_MIN_REMAINING_SECONDS = 90
# Forced restores (maximum off duration, long restart) are staggered so that
# several compressors do not start at the same moment.
FORCED_RESTORE_SPACING_SECONDS = 10
# An unconfirmed forced restore is repeated; the load must not stay off.
FORCED_RESTORE_RETRY_SECONDS = 60
# While V15 owns shed loads, the persisted heartbeat is refreshed this often.
OWNERSHIP_HEARTBEAT_SECONDS = 60
OWNERSHIP_STORE_KEY = "v15_lastmanagement_load_ownership_{}"
UNKNOWN_STATES = ("unavailable", "unknown")


class V15Monitor:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.config = {**entry.data, **entry.options}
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
        self.last_shed_time = None
        self.last_restore_time = None
        self.data = {}
        self.last_action = "Noch keine Schalthandlung"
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
        # Optional ownership across restarts and maximum off duration.
        self.persist_ownership = bool(self.config.get(
            CONF_PERSIST_OWNERSHIP, DEFAULT_PERSIST_OWNERSHIP))
        self.max_off_s = int(self.config.get(CONF_MAX_OFF, DEFAULT_MAX_OFF) or 0)
        self.restart_grace_s = int(self.config.get(
            CONF_RESTART_GRACE, DEFAULT_RESTART_GRACE))
        self.min_on_s = int(self.config.get(CONF_MIN_ON, DEFAULT_MIN_ON) or 0)
        self.ownership_store = None
        self.restart_pending = {}  # switch -> (decision, off_at), state not yet known
        self.restart_downtime_s = None
        self.force_restore = set()  # switches to be switched on regardless of budget
        self.forced_attempts = {}  # switch -> (time of last forced ON request, count)
        self.forced_labels = {}  # switch -> reason of a pending forced restore
        self.last_forced_restore_time = None
        self.evcc = V15EvccController(self)
        self.hc = V15HomeConnectController(self)
        self.pv = V15PvStartController(self)
        self.costs = V15NetworkCostMonitor(self)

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

    def _sheddable_switches(self):
        """Configured priority order without loads protected by minimum on time."""
        if self.min_on_s <= 0:
            return self.load_entities
        now = dt_util.utcnow()
        result = []
        for entity_id in self.load_entities:
            state = self.hass.states.get(entity_id)
            on_since = getattr(state, "last_changed", None) if state is not None else None
            if min_on_satisfied(now, on_since, self.min_on_s):
                result.append(entity_id)
        return result

    def _first_on_switch(self):
        return choose_switch(
            self._sheddable_switches(), self.hass.states.get, self.load_power_sensors,
            float(self.config.get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W)),
            dt_util.utcnow(), int(self.config.get(CONF_STALE, DEFAULT_STALE)),
        )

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
            _LOGGER.info("V15 confirmed managed switch off: %s", entity_id)
        self.last_action = f"Abgeschaltet: {entity_id}"
        self._save_ownership()
        self.notify()

    def _release(self, entity_id):
        """Forget a load (it is ON again); persist the change."""
        self.managed_off.pop(entity_id, None)
        self.force_restore.discard(entity_id)
        self.forced_attempts.pop(entity_id, None)
        self.forced_labels.pop(entity_id, None)
        self.restart_pending.pop(entity_id, None)
        self._save_ownership()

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
            if entity_id in self.pending_on:
                self.pending_on.pop(entity_id, None)
                label = self.forced_labels.get(entity_id)
                self.last_action = (
                    f"Wiedereingeschaltet ({label}, bestätigt): {entity_id}" if label
                    else f"Wiedereingeschaltet (bestätigt): {entity_id}"
                )
            # Manual/external ON revokes our right to restore this load.
            self.pending_off.pop(entity_id, None)
            if entity_id in self.managed_off or entity_id in self.restart_pending:
                self._release(entity_id)
                self.restore_candidate = None
                self.restore_since = None
                _LOGGER.info("V15 released managed switch after ON: %s", entity_id)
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

    def _restore_power(self, entity_id):
        try:
            power = float(self.config.get(CONF_RESTORE_POWERS, {}).get(entity_id, 0))
        except (ValueError, TypeError):
            return None
        return power if math.isfinite(power) and 10 <= power <= 25000 else None

    def _restore_eligible(self, now, watts, cal, trusted):
        """Return (candidate, reason) for conservative one-at-a-time restore."""
        if not self.auto_restore_enabled:
            return None, "Automatische Wiedereinschaltung in den Optionen deaktiviert"
        if not self.enabled or self.demo_data or self.simulation:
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
            return None, "Warte auf Rückmeldung der letzten Schalthandlung"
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
        self._resolve_restart_pending(now)
        self.hc.reconcile(now)
        if self.demo_data:
            elapsed_demo = (now - self.demo_started).total_seconds() if self.demo_started else 0
            phase = elapsed_demo % 180
            watts = 2000.0 if phase < 70 else (8000.0 if phase < 140 else 2000.0)
        else:
            watts = self.read_power()

        if self.slot != slot:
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
        cal = calculate(self.energy_wh, elapsed, max(0.0, watts or 0.0),
                        float(self.config[CONF_LIMIT]), float(self.config[CONF_RESERVE]))
        coverage = self.coverage_s / elapsed if elapsed else 0
        trusted = watts is not None and elapsed >= 60 and coverage >= 0.95 and not self.demo_data
        candidate = self._first_on_switch()
        hc_candidate = self.hc.first_running() if candidate is None else None
        risky = watts is not None and cal["at_risk"]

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
            min_off_s = int(self.config.get(CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF))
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
            reason = (f"DEMO: {candidate or 'kein Schalter'} wäre Kandidat; keine echte Steuerung"
                      if risky else "DEMO: innerhalb des Zielwerts; keine Hardwaresteuerung")
        elif watts is None:
            reason = "Messwert fehlt, ist veraltet oder Einheit nicht W/kW"
        elif not trusted:
            reason = "Messabdeckung noch unzureichend (mind. 60 s und 95 %)"
        elif risky and not (candidate or hc_candidate):
            reason = ("Grenzwert gefährdet, kein geeigneter Abschaltkandidat"
                      if self.dynamic_load_selection else
                      "Grenzwert gefährdet, kein konfigurierter Schalter eingeschaltet")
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
            "budget_kw": cal["budget_kw"] if trusted else None,
            "trusted_for_control": trusted,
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
            "ownership": self.ownership_snapshot(now),
        }
        if (self.enabled and trusted and risky and candidate) or (
            self.enabled and self.last_shed_time and
            (now - self.last_shed_time).total_seconds() < 30
        ):
            # A configured switch is shed first; do not adjust evcc and a
            # switch simultaneously based on the same pre-action grid reading.
            self.evcc._preview(trusted, cal, watts)
            if self.evcc.enabled:
                self.evcc.status = "Warte auf vorrangige Lastabschaltung"
        else:
            self.evcc.evaluate(now, trusted, cal, watts)
        self.hc.evaluate(now, watts, cal, trusted, switch_candidate=candidate, switch_restore=restore_candidate)
        self.pv.evaluate(now, watts, cal, trusted)
        self.notify()

        forced = self._forced_restore_candidate(now)
        if forced is not None and not self.control_busy and not self.action_pending:
            # Restoring an owned load has priority over shedding another one.
            self.action_pending = True
            self.hass.async_create_task(self.async_force_restore(forced))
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
                int(self.config.get(CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF)),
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
            # Never retry automatically for the same OFF incident. A device
            # that fails to report ON stays off for manual inspection.
            self._release(entity_id)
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

    # ----- Load ownership across restarts, maximum off duration ------------

    def _create_ownership_store(self):
        from homeassistant.helpers.storage import Store
        return Store(self.hass, 1, OWNERSHIP_STORE_KEY.format(self.entry.entry_id))

    def _ownership_data(self):
        """Owned loads incl. unconfirmed OFF requests and unresolved restarts."""
        owned = dict(self.managed_off)
        for entity_id, requested in self.pending_off.items():
            owned.setdefault(entity_id, requested)
        for entity_id, (_decision, off_at) in self.restart_pending.items():
            owned.setdefault(entity_id, off_at)
        return serialize(dt_util.now(), owned)

    def _save_ownership(self):
        if self.ownership_store is not None:
            self.ownership_store.async_delay_save(self._ownership_data, 1.0)

    @callback
    def _heartbeat(self, _now=None):
        # The heartbeat tells the next start how long Home Assistant was down.
        if self.managed_off or self.pending_off or self.restart_pending:
            self._save_ownership()

    async def _async_load_ownership(self):
        store = self._create_ownership_store()
        if not self.persist_ownership:
            # Option off: never act later on ownership recorded earlier.
            await store.async_remove()
            return
        self.ownership_store = store
        heartbeat, owned = deserialize(await store.async_load())
        if not owned:
            return
        now = dt_util.now()
        self.restart_downtime_s = (
            round((now - heartbeat).total_seconds()) if heartbeat is not None else None
        )
        for entity_id, off_at in owned.items():
            decision = restart_decision(
                now, heartbeat, off_at, self.restart_grace_s, self.max_off_s
            )
            self.restart_pending[entity_id] = (decision, off_at)
            _LOGGER.info(
                "V15 restart: %s shed at %s, downtime %s s -> %s",
                entity_id, off_at.isoformat(), self.restart_downtime_s, decision,
            )
        restore = sum(d == RESTORE for d, _ in self.restart_pending.values())
        self.last_action = (
            f"Nach Neustart: {len(owned) - restore} abgeworfene Last(en) weiter verwaltet, "
            f"{restore} zur Wiedereinschaltung vorgemerkt"
        )

    def _resolve_restart_pending(self, now):
        """Apply restart decisions as soon as each switch reports its state."""
        for entity_id, (decision, off_at) in tuple(self.restart_pending.items()):
            state = self.hass.states.get(entity_id)
            if state is None or state.state in UNKNOWN_STATES:
                continue  # device not yet reported after the restart
            del self.restart_pending[entity_id]
            if state.state != STATE_OFF:
                _LOGGER.info("V15 restart: %s is already on, ownership released", entity_id)
                self._save_ownership()
                continue
            if entity_id not in self.load_entities:
                # Removed from the configuration while shed: switch it on again.
                decision = RESTORE
            self.managed_off[entity_id] = off_at
            if decision == RESTORE:
                self.force_restore.add(entity_id)
            self._save_ownership()

    def _forced_restore_candidate(self, now):
        """Oldest owned load that must be switched on regardless of the budget."""
        if self.pending_off:
            return None
        if (self.last_forced_restore_time is not None and
                (now - self.last_forced_restore_time).total_seconds()
                < FORCED_RESTORE_SPACING_SECONDS):
            return None
        min_off_s = int(self.config.get(CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF))
        for entity_id, off_at in self.managed_off.items():
            if entity_id in self.pending_on:
                continue
            if not (entity_id in self.force_restore or max_off_due(now, off_at, self.max_off_s)):
                continue
            if not min_off_elapsed(now, off_at, min_off_s):
                continue
            last = self.forced_attempts.get(entity_id)
            if last is not None and (now - last[0]).total_seconds() < FORCED_RESTORE_RETRY_SECONDS:
                continue
            state = self.hass.states.get(entity_id)
            if state is None or state.state != STATE_OFF:
                continue
            return entity_id
        return None

    def _notify_forced_failure(self, entity_id, attempts):
        try:
            from homeassistant.components import persistent_notification
        except ImportError:
            return
        persistent_notification.async_create(
            self.hass,
            f"V15 konnte `{entity_id}` nach {attempts} Versuchen nicht bestätigt "
            "wieder einschalten. Bitte das Gerät prüfen. / V15 could not confirm "
            f"switching `{entity_id}` back on after {attempts} attempts.",
            title="V15 Lastmanagement",
            notification_id=f"v15_forced_restore_{entity_id}",
        )

    async def async_force_restore(self, entity_id):
        """Switch an owned load on: maximum off duration or long restart.

        Independent of live control, simulation and the quarter-hour budget:
        switching on a load that V15 itself switched off is the safe direction.
        Repeated until the switch reports ON or someone takes over manually.
        """
        if self.control_busy:
            self.action_pending = False
            return
        self.control_busy = True
        label = "nach Neustart" if entity_id in self.force_restore else "Sperrzeit abgelaufen"
        try:
            state = self.hass.states.get(entity_id)
            if (entity_id not in self.managed_off or state is None
                    or state.state != STATE_OFF):
                return
            now = dt_util.now()
            attempts = self.forced_attempts.get(entity_id, (None, 0))[1] + 1
            self.forced_attempts[entity_id] = (now, attempts)
            self.last_forced_restore_time = now
            if attempts == 3:
                self._notify_forced_failure(entity_id, attempts - 1)
            self.pending_on[entity_id] = now
            self.forced_labels[entity_id] = label
            await self.hass.services.async_call(
                "switch", "turn_on", {"entity_id": entity_id}, blocking=True
            )
            current = self.hass.states.get(entity_id)
            if current is not None and current.state == STATE_ON:
                self.pending_on.pop(entity_id, None)
                self._release(entity_id)
                self.last_action = f"Wiedereingeschaltet ({label}, bestätigt): {entity_id}"
            else:
                self.last_action = (
                    f"Wiedereinschaltung ({label}) angefordert, Rückmeldung offen: {entity_id}"
                )
            _LOGGER.info("V15 forced restore (%s), attempt %s: %s", label, attempts, entity_id)
        except Exception:
            self.pending_on.pop(entity_id, None)
            _LOGGER.exception("V15 failed to force restore %s", entity_id)
            self.last_action = f"Fehler bei Wiedereinschaltung ({label}): {entity_id}"
        finally:
            self.control_busy = False
            self.action_pending = False
            self.notify()

    def ownership_snapshot(self, now):
        owned = {}
        for entity_id, off_at in self.managed_off.items():
            owned[entity_id] = {
                "off_since": off_at.isoformat(),
                "forced_restore_due": (
                    (off_at + timedelta(seconds=self.max_off_s)).isoformat()
                    if self.max_off_s > 0 else None
                ),
                "restore_after_restart": entity_id in self.force_restore,
                "forced_attempts": self.forced_attempts.get(entity_id, (None, 0))[1],
            }
        return {
            "persistent": self.ownership_store is not None,
            "max_off_seconds": self.max_off_s,
            "min_on_seconds": self.min_on_s,
            "restart_grace_seconds": self.restart_grace_s,
            "restart_downtime_seconds": self.restart_downtime_s,
            "owned": owned,
            "restart_pending": {
                entity_id: decision
                for entity_id, (decision, _off_at) in self.restart_pending.items()
            },
        }

    async def async_start(self):
        await self.costs.async_load()
        await self._async_load_ownership()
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
        if self.load_power_sensors:
            self.listeners.append(async_track_state_change_event(
                self.hass, list(set(self.load_power_sensors.values())), self.update
            ))
        observed_loads = list(dict.fromkeys(self.load_entities + list(self.restart_pending)))
        if observed_loads:
            self.listeners.append(async_track_state_change_event(
                self.hass, observed_loads, self._on_load_change
            ))
        self.listeners.append(async_track_time_interval(
            self.hass, self.update, timedelta(seconds=5)
        ))
        if self.ownership_store is not None:
            self.listeners.append(async_track_time_interval(
                self.hass, self._heartbeat, timedelta(seconds=OWNERSHIP_HEARTBEAT_SECONDS)
            ))
        self.update()

    async def async_stop(self):
        self.evcc.deactivate("HA-Neustart oder Konfigurationswechsel; keine automatische evcc-Freigabe")
        self.hc.deactivate()
        self.pv.deactivate("HA-Neustart oder Konfigurationswechsel")
        self.enabled = False
        self.demo_data = False
        for unsubscribe in self.listeners:
            unsubscribe()
        self.listeners.clear()
        # Never restore loads at unload. Without persisted ownership they remain
        # OFF for manual review; with it, the next start decides (adopt/restore).
        if self.ownership_store is not None:
            await self.ownership_store.async_save(self._ownership_data())
        self.pending_off.clear()
        self.pending_on.clear()
        self.managed_off.clear()
        self.restore_candidate = None
        self.restore_since = None
