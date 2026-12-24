"""Runs the device-side fallback (3b step 5): checks, renewals, repair notices."""
from datetime import timedelta
import logging

from homeassistant.helpers import entity_registry as er, issue_registry as ir

from . import device_guard as logic
from .const import DOMAIN
from .loads import (
    CONF_DEVICE_FALLBACK, CONF_LIMIT_PRIORITY, CONF_MAX_OFF_MIN, CONF_WATCHDOG_MIN, FALLBACK_TASMOTA,
    SUBENTRY_LOAD, CONF_SWITCH, base_name, fallback_capability,
)

_LOGGER = logging.getLogger(__name__)

CHECK_INTERVAL = timedelta(hours=24)
RETRY_INTERVAL = timedelta(minutes=5)   # while the fallback does not work
# No answer, e.g. MQTT or the plug is just starting: ask often at first and
# report only after these checks (5 min).
START_INTERVAL = timedelta(seconds=30)
UNREACHABLE_CHECKS = 10
FOREIGN_ON_COUNT = 2                    # within 24 h
STATUS_ISSUES = (logic.STATUS_NO_SLOT, logic.STATUS_FAILED, logic.STATUS_UNREACHABLE)


class GuardRunner:
    def __init__(self, monitor):
        self.monitor = monitor
        self.hass = monitor.hass
        self._busy = set()
        self._foreign = {}              # switch -> times someone else switched it on
        registry = er.async_get(self.hass)
        for switch in monitor.load_entities:
            entity = registry.async_get(switch)
            if entity is None or fallback_capability(entity.platform) != FALLBACK_TASMOTA:
                continue
            from .tasmota_guard import TasmotaGuard  # needs mqtt
            details = monitor._details(switch)
            monitor.guards[switch] = TasmotaGuard(
                self.hass, switch, use_rule=bool(details.get(CONF_DEVICE_FALLBACK)),
                max_off_min=details.get(CONF_MAX_OFF_MIN),
                # With limit priority V15 may keep the load off longer.
                hard_limit=details.get(CONF_LIMIT_PRIORITY) is False,
                watchdog_min=details.get(CONF_WATCHDOG_MIN))
        # Notices about loads that were removed meanwhile.
        for domain, issue_id in list(ir.async_get(self.hass).issues):
            if (domain == DOMAIN and issue_id.startswith("guard_")
                    and not any(f"_{s}_" in issue_id for s in monitor.load_entities)):
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def tick(self, now):
        """Every update: renew permissions, check devices when due."""
        for switch, guard in self.monitor.guards.items():
            if switch in self._busy:
                continue
            if switch in self.monitor.managed_off and guard.use_rule and guard.ready:
                # Off/Trial/Demo: no renewal, the device switches on by itself.
                if self.monitor.enabled and (guard.renewed is None
                        or (now - guard.renewed).total_seconds() >= logic.RENEW_S):
                    self._start(switch, guard.async_renew())
                continue
            if guard.ready or guard.status == logic.STATUS_UNSUPPORTED:
                pause = CHECK_INTERVAL
            elif 0 < guard.failures < UNREACHABLE_CHECKS:
                pause = START_INTERVAL
            else:
                pause = RETRY_INTERVAL
            if guard.checked is None or now - guard.checked >= pause:
                self._start(switch, self._check(switch, guard))

    def _start(self, switch, coroutine):
        self._busy.add(switch)

        async def run():
            try:
                await coroutine
            except Exception:  # noqa: BLE001
                _LOGGER.exception("V15 device fallback of %s failed", switch)
            finally:
                self._busy.discard(switch)
        self.monitor.entry.async_create_background_task(
            self.hass, run(), f"v15 device fallback {switch}")

    async def _check(self, switch, guard):
        await guard.async_check()
        self.update_issues(switch)

    def foreign_on(self, switch):
        """A shed load was switched on, neither by V15 nor by a HA user."""
        from homeassistant.util import dt as dt_util
        now = dt_util.utcnow()
        times = [t for t in self._foreign.get(switch, []) if now - t < timedelta(hours=24)] + [now]
        self._foreign[switch] = times
        if len(times) >= FOREIGN_ON_COUNT:
            self._create(switch, logic.finding_id(switch, "foreign_on"), "foreign_on",
                         str(len(times)), ir.IssueSeverity.WARNING)

    def update_issues(self, switch):
        guard = self.monitor.guards[switch]
        wanted = {}
        if guard.use_rule and guard.status in STATUS_ISSUES and (
                guard.status != logic.STATUS_UNREACHABLE or guard.failures >= UNREACHABLE_CHECKS):
            wanted[logic.finding_id(switch, guard.status)] = (guard.status, "", ir.IssueSeverity.ERROR)
        if guard.status != logic.STATUS_UNREACHABLE:
            for kind, detail in guard.findings:
                wanted[logic.finding_id(switch, kind, detail)] = (kind, detail, ir.IssueSeverity.WARNING)
        keep = {*wanted, logic.finding_id(switch, "foreign_on")}
        for domain, issue_id in list(ir.async_get(self.hass).issues):
            if (domain == DOMAIN and issue_id.startswith("guard_") and f"_{switch}_" in issue_id
                    and issue_id not in keep):
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        for issue_id, (kind, detail, severity) in wanted.items():
            self._create(switch, issue_id, kind, detail, severity)

    def _create(self, switch, issue_id, kind, detail, severity):
        name = next((base_name(sub.title) for sub in self.monitor.entry.subentries.values()
                     if sub.subentry_type == SUBENTRY_LOAD and sub.data.get(CONF_SWITCH) == switch), switch)
        guard = self.monitor.guards.get(switch)
        entity = er.async_get(self.hass).async_get(switch)
        device_id = entity.device_id if entity else None
        links = []
        if guard is not None and guard.url:
            links += [f"[Web]({guard.url})", f"[Console]({guard.url.rstrip('/')}/cs)"]
        if device_id:
            links.append(f"[Home Assistant](/config/devices/device/{device_id})")
        ir.async_create_issue(
            self.hass, DOMAIN, issue_id, is_fixable=False, severity=severity,
            translation_key=f"guard_{kind}",
            translation_placeholders={"name": name, "detail": detail.replace("|", "/") or "–",
                                      "links": " · ".join(links) or switch})

    def stop(self):
        for guard in self.monitor.guards.values():
            guard.stop()
