"""Device-side fallback for Tasmota switches: MQTT part (logic: device_guard)."""
import asyncio
import json
import logging

from homeassistant.components import mqtt
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from . import device_guard as logic

_LOGGER = logging.getLogger(__name__)

REPLY_TIMEOUT_S = 4
CONTACT_ATTEMPTS = 3      # HA subscribes with a delay: the first reply may get lost
DISCOVERY_TIMEOUT_S = 5
# Only reads the file on the device: does the start script switch relays?
SCRIPT_CHECK = ('import string;var f=open("/autoexec.be");var s=f.read();f.close();'
                'return string.find(s,"set_power")>=0||string.find(string.tolower(s),"power")>=0')


class TasmotaGuard:
    """Fallback rule, watchdog setting and checks of one Tasmota relay."""

    def __init__(self, hass, switch, *, use_rule, max_off_min, watchdog_min, hard_limit=True):
        self.hass = hass
        self.switch = switch
        self.use_rule = use_rule
        self.max_off_min = max_off_min
        self.hard_limit = hard_limit          # maximum off time also enforced by the device
        self.watchdog_min = watchdog_min      # None = leave as it is on the device
        self.status = logic.STATUS_PENDING
        self.plan = None
        self.watchdog = None
        self.findings = []
        self.checked = None
        self.failures = 0
        self.armed = False
        self.renewed = None
        self.url = None
        self.device_id = None
        self._mac = self._relay = None
        self._command_topic = self._reply_topic = None
        self._unsubscribe = None
        self._waiting = None                  # (keys, future, collected)
        self._lock = asyncio.Lock()
        self._check_lock = asyncio.Lock()

    @property
    def ready(self):
        return self.status == logic.STATUS_OK

    def report(self):
        return {"status": self.status if self.use_rule else "off",
                "slot": self.plan["slot"] if self.plan else None,
                "armed": self.armed,
                "watchdog_minutes": self.watchdog.get("max_off_min") if self.watchdog else None,
                "findings": [f"{kind}: {detail}" for kind, detail in self.findings],
                "checked": self.checked.isoformat() if self.checked else None}

    # --- connection -----------------------------------------------------
    async def _connect(self):
        entity = er.async_get(self.hass).async_get(self.switch)
        parsed = logic.parse_unique_id(entity.unique_id) if entity else None
        if parsed is None:
            self.status = logic.STATUS_UNSUPPORTED
            return False
        self._mac, self._relay = parsed
        self.device_id = entity.device_id
        device = dr.async_get(self.hass).async_get(entity.device_id) if entity.device_id else None
        self.url = (device.configuration_url or None) if device else None
        if self._unsubscribe is not None:
            return True
        if not await mqtt.async_wait_for_mqtt_client(self.hass):
            return False
        config_entry = (self.hass.config_entries.async_get_entry(entity.config_entry_id)
                        if entity.config_entry_id else None)
        prefix = (config_entry.data.get("discovery_prefix") if config_entry else None
                  ) or "tasmota/discovery"
        found = self.hass.loop.create_future()

        @callback
        def discovered(message):
            if not found.done():
                found.set_result(message.payload)
        stop = await mqtt.async_subscribe(self.hass, f"{prefix}/{self._mac}/config", discovered)
        try:
            payload = await asyncio.wait_for(found, DISCOVERY_TIMEOUT_S)
            result = logic.topics(json.loads(payload))
        except (TimeoutError, ValueError):
            result = None
        finally:
            stop()
        if result is None:
            return False
        self._command_topic, self._reply_topic = result
        self._unsubscribe = await mqtt.async_subscribe(
            self.hass, f"{self._reply_topic}+", self._on_reply)
        return True

    @callback
    def _on_reply(self, message):
        if self._waiting is None:
            return
        try:
            data = json.loads(message.payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        key, future, accept = self._waiting
        if future.done():
            return
        if logic.get_ci(data, key) is not None:
            if accept is not None and not accept(logic.get_ci(data, key)):
                _LOGGER.debug("V15 ignored an outdated reply of %s: %s", self.switch, data)
                return
            future.set_result(data)
        elif str(data.get("Command", "")).lower() in ("unknown", "error"):
            future.set_result({})             # the device does not know this command

    async def _command(self, command, payload="", key=None, accept=None):
        """Send one command; its reply, {} if unknown, None without an answer.

        accept: only take a reply with this value. Right after switching, Tasmota
        may answer twice; the second copy then arrives while the next command
        waits and still holds the old value of that timer.
        """
        async with self._lock:
            if self._command_topic is None:
                return None
            future = self.hass.loop.create_future()
            self._waiting = (key or command, future, accept)
            try:
                await mqtt.async_publish(self.hass, self._command_topic + command, payload, 1, False)
                return await asyncio.wait_for(future, REPLY_TIMEOUT_S)
            except TimeoutError:
                return None
            finally:
                self._waiting = None

    # --- check and set up -------------------------------------------------
    async def async_check(self):
        """Read the device, set up V15's rule and the watchdog time."""
        async with self._check_lock:
            try:
                status = await self._check()
            except Exception:  # noqa: BLE001 - a check must never stop V15
                _LOGGER.exception("V15 could not check %s", self.switch)
                status = logic.STATUS_FAILED
            self.status = status
            self.checked = dt_util.utcnow()
            self.failures = self.failures + 1 if status == logic.STATUS_UNREACHABLE else 0

    async def _check(self):
        if not await self._connect():
            return (self.status if self.status == logic.STATUS_UNSUPPORTED
                    else logic.STATUS_UNREACHABLE)
        for _ in range(CONTACT_ATTEMPTS):
            if await self._command("Rule1") is not None:
                break
        else:
            return logic.STATUS_UNREACHABLE
        rules = await self._read_rules()
        if rules is None:
            return logic.STATUS_UNREACHABLE
        status = logic.STATUS_OK
        if self.use_rule:
            status = await self._set_up_rule(rules)
        await self._check_watchdog()
        script = {}
        if self.watchdog is None:
            script = await self._command("Br", SCRIPT_CHECK) or {}
        pulsetime = await self._command(f"PulseTime{self._relay}") or {}
        power_on = await self._command("PowerOnState") or {}
        self.findings = logic.findings(
            self._relay, rules, timers=await self._command("Timers"),
            pulsetime=logic.get_ci(pulsetime, f"PulseTime{self._relay}"),
            power_on_state=logic.get_ci(power_on, "PowerOnState"),
            script_switches=str(script.get("Br", "")).lower() == "true",
            watchdog=self.watchdog, max_off_min=self.max_off_min)
        return status

    async def _read_rules(self):
        rules = {}
        for slot in logic.RULE_SLOTS:
            rule = logic.parse_rule(await self._command(f"Rule{slot}"), slot)
            if rule is None:
                return None
            rules[slot] = rule
        return rules

    async def _set_up_rule(self, rules):
        plan = logic.plan_rule(rules, self._relay)
        if plan is None:
            self.plan = None
            return logic.STATUS_NO_SLOT
        if plan["write"]:
            slot = f"Rule{plan['slot']}"
            text = logic.rule_text(self._relay, plan["lease"], plan["limit"])
            await self._command(slot, text)
            await self._command(slot, "1")
            rule = logic.parse_rule(await self._command(slot), plan["slot"])
            if (rule is None or not rule["enabled"]
                    or logic.own_rule(rule["text"], self._relay) != (plan["lease"], plan["limit"])):
                self.plan = None
                return logic.STATUS_FAILED
            _LOGGER.info("V15 set up its fallback rule on %s (%s)", self.switch, slot)
        self.plan = plan
        return logic.STATUS_OK

    async def _check_watchdog(self):
        """V15 watchdog script on the device: read and set its time."""
        status = await self._command("V15WatchdogStatus", key="V15Watchdog")
        found = logic.get_ci(status, "V15Watchdog")
        if not isinstance(found, dict):
            self.watchdog = None
            return
        self.watchdog = {"max_off_min": found.get("max_off_min"), "outdated": False}
        if self.watchdog_min is None or found.get("max_off_min") == self.watchdog_min:
            return
        reply = await self._command("V15WatchdogMaxOff", str(self.watchdog_min))
        if reply:
            status = await self._command("V15WatchdogStatus", key="V15Watchdog")
            found = logic.get_ci(status, "V15Watchdog") or found
            self.watchdog["max_off_min"] = found.get("max_off_min")
        self.watchdog["outdated"] = self.watchdog["max_off_min"] != self.watchdog_min
        if not self.watchdog["outdated"]:
            _LOGGER.info("V15 set the watchdog of %s to %s min", self.switch, self.watchdog_min)

    # --- while shed -------------------------------------------------------
    async def _set_timers(self, lease_s, limit_s=None):
        """Set the timers and read them back; True if the device confirms."""
        if self.plan is None:
            return False
        commands = [f"RuleTimer{self.plan['lease']} {lease_s}"]
        if limit_s is not None:
            commands.append(f"RuleTimer{self.plan['limit']} {limit_s}")
        for command in commands:
            name, value = command.split()
            wanted = int(value)
            if not await self._command(
                    name, value, key=f"T{name[-1]}",
                    accept=lambda left, wanted=wanted: (
                        isinstance(left, int) and wanted - 10 <= left <= wanted)):
                return False
        return True

    async def async_arm(self):
        """Before switching off: start both timers. Not confirmed -> False,
        the load must stay on."""
        if not self.ready or not await self._set_timers(
                logic.LEASE_S, logic.limit_seconds(self.max_off_min) if self.hard_limit else 0):
            if self.ready:
                self.status = logic.STATUS_UNREACHABLE
                self.failures = 1
            return False
        self.armed = True
        self.renewed = dt_util.utcnow()
        return True

    async def async_renew(self):
        """While shed: extend the permission (also after a restart of HA)."""
        self.renewed = dt_util.utcnow()
        if await self._set_timers(logic.LEASE_S):
            self.armed = True
        else:
            _LOGGER.warning("V15 could not renew the permission of %s; without a renewal "
                            "the device switches on by itself", self.switch)

    async def async_disarm(self):
        """On again: a later switch-off by hand must stay off."""
        self.armed = False
        self.renewed = None
        if not await self._set_timers(0, 0):
            _LOGGER.warning("V15 could not stop the fallback timers of %s", self.switch)

    def stop(self):
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
