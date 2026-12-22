"""Device-side fallback for Tasmota switches (3b step 5): pure logic.

No Home Assistant imports. Before V15 switches a load off, it starts two rule
timers on the device; a small rule switches the relay on when one expires:
* lease timer (10 min): renewed by V15 while it manages the load. Home
  Assistant, V15 or the network gone -> the device switches on by itself.
* limit timer: the load's maximum off time plus a short slack, not renewed.
  Not used if the quarter-hour limit has priority over the maximum off time.
A load switched off by anyone else has no running timer and stays off.

V15 only uses a free rule slot and timers no other rule mentions; rules of
the owner are never changed. ``findings`` looks for settings on the device
that may switch the relay on their own. It recognises that something is
there, not what it is meant to do: rules by keywords, Berry not at all.
"""
import hashlib
import re

LEASE_S = 600             # permission to stay off, renewed by V15
RENEW_S = 150             # four attempts per lease
LIMIT_SLACK_S = 120       # V15 restores first, the device only if V15 failed
RULE_TIMER_MAX_S = 65535
RULE_SLOTS = (1, 2, 3)

STATUS_PENDING = "pending"            # not checked yet
STATUS_OK = "ok"
STATUS_NO_SLOT = "no_slot"            # no free rule slot or rule timers
STATUS_UNREACHABLE = "unreachable"
STATUS_FAILED = "failed"              # the device did not take the rule
STATUS_UNSUPPORTED = "unsupported"

FIND_RULE = "rule_conflict"
FIND_TIMER = "timer_conflict"
FIND_PULSETIME = "pulsetime"
FIND_POWER_ON = "power_on_state"
FIND_SCRIPT = "script"
FIND_WATCHDOG_OLD = "watchdog_outdated"
FIND_WATCHDOG_SHORT = "watchdog_short"

_OURS = re.compile(
    r"^on rules#timer=(\d) do power(\d+) on endon on rules#timer=(\d) do power\2 on endon"
    r"(?: on power\2#state=1 do backlog ruletimer\1 0; ?ruletimer\3 0 endon)?$", re.I)
_BLOCK = re.compile(r"\bon\s+(\S+)\s+do\s+(.*?)\s*(?:\bendon\b|\bbreak\b|$)", re.I | re.S)
_TIMERS = re.compile(r"(?:ruletimer|rules#timer=)\s*(\d)", re.I)
_POWER = re.compile(r"\b(?:power|pulsetime)(\d*)\b", re.I)
_RELAY_ID = re.compile(r"^([0-9A-F]{12})_switch_relay_(\d+)$", re.I)


def parse_unique_id(unique_id):
    """HA Tasmota switch id -> (MAC, relay number from 1), or None."""
    match = _RELAY_ID.match(unique_id or "")
    return (match.group(1).upper(), int(match.group(2)) + 1) if match else None


def topics(discovery):
    """Tasmota discovery config -> (command prefix, reply prefix), or None."""
    try:
        full, topic = discovery["ft"], discovery["t"]
        command, reply = discovery["tp"][0], discovery["tp"][1]
    except (KeyError, IndexError, TypeError):
        return None
    if not all(isinstance(v, str) and v for v in (full, topic, command, reply)):
        return None

    def build(prefix):
        built = full.replace("%prefix%", prefix).replace("%topic%", topic)
        return built if built.endswith("/") else built + "/"
    return build(command), build(reply)


def get_ci(message, key):
    """Value of a reply key; Tasmota's spelling varies between versions."""
    for name, value in (message or {}).items():
        if name.lower() == key.lower():
            return value
    return None


def parse_rule(message, slot):
    """Reply to "Rule<n>" -> {"enabled", "text"} (old and new reply format)."""
    value = get_ci(message, f"Rule{slot}")
    if isinstance(value, dict):
        state, text = get_ci(value, "State"), get_ci(value, "Rules")
    else:
        state, text = value, get_ci(message, "Rules")
    if state is None or not isinstance(text, str):
        return None
    return {"enabled": str(state).upper() == "ON", "text": " ".join(text.split())}


def rule_text(relay, lease, limit):
    """The last part stops both timers whenever the relay goes on, also
    without V15: a later switch-off by hand must not be undone."""
    return (f"ON Rules#Timer={lease} DO Power{relay} ON ENDON "
            f"ON Rules#Timer={limit} DO Power{relay} ON ENDON "
            f"ON Power{relay}#State=1 DO Backlog RuleTimer{lease} 0; RuleTimer{limit} 0 ENDON")


def own_rule(text, relay):
    """(lease timer, limit timer) if this is V15's rule for the relay."""
    match = _OURS.match(text or "")
    if match and int(match.group(2)) == relay:
        return int(match.group(1)), int(match.group(3))
    return None


def plan_rule(rules, relay):
    """Where V15's rule is or goes: {"slot", "lease", "limit", "write"}, or
    None if there is no free slot or fewer than two unused rule timers."""
    used = set()
    for rule in rules.values():
        if own_rule(rule["text"], relay) is None:
            used |= {int(n) for n in _TIMERS.findall(rule["text"])}
    for slot, rule in sorted(rules.items()):
        timers = own_rule(rule["text"], relay)
        if timers and timers[0] != timers[1] and not used & set(timers):
            return {"slot": slot, "lease": timers[0], "limit": timers[1],
                    "write": (not rule["enabled"]
                              or rule["text"].lower() != rule_text(relay, *timers).lower())}
    free = [n for n in range(8, 0, -1) if n not in used]
    # An own rule whose timers are now used by someone else is replaced.
    slots = [s for s, r in sorted(rules.items()) if not r["text"] or own_rule(r["text"], relay)]
    if len(free) < 2 or not slots:
        return None
    return {"slot": slots[0], "lease": free[1], "limit": free[0], "write": True}


def limit_seconds(max_off_min):
    """Limit timer, or 0 (not used) if the device cannot count that long."""
    seconds = int(max_off_min or 0) * 60 + LIMIT_SLACK_S
    return seconds if max_off_min and seconds <= RULE_TIMER_MAX_S else 0


def _switches(command, relay):
    """Does this rule command act on the relay (0 or no number = all / first)?"""
    for part in command.split(";"):
        part = re.sub(r"^\s*backlog\d?\s+", "", part, flags=re.I)
        if part.strip().lower().startswith("publish"):
            continue                          # a message to others, not our relay
        if any((int(number) if number else 1) in (0, relay) for number in _POWER.findall(part)):
            return True
    return False


def rule_conflicts(text, relay):
    """Rule blocks that switch the relay without someone at the device.

    Buttons and wall switches are operation on purpose, so they are fine.
    """
    if own_rule(text, relay):
        return []
    return [f"ON {trigger} DO {command} ENDON"
            for trigger, command in _BLOCK.findall(text or "")
            if not trigger.lower().startswith(("button", "switch")) and _switches(command, relay)]


def findings(relay, rules, timers=None, pulsetime=None, power_on_state=None,
             script_switches=False, watchdog=None, max_off_min=None):
    """Device settings the owner should look at: [(kind, detail)]."""
    result = []
    for slot, rule in sorted(rules.items()):
        if rule["enabled"]:
            conflicts = rule_conflicts(rule["text"], relay)
            if conflicts:
                result.append((FIND_RULE, f"Rule{slot}: " + " ".join(conflicts)))
    if str(get_ci(timers, "Timers") or "").upper() in ("ON", "1"):
        for number in range(1, 17):
            timer = get_ci(timers, f"Timer{number}")
            if (isinstance(timer, dict) and get_ci(timer, "Enable")
                    and get_ci(timer, "Output") == relay):
                result.append((FIND_TIMER, f"Timer{number} {get_ci(timer, 'Time') or ''}".strip()))
    if isinstance(pulsetime, dict) and get_ci(pulsetime, "Set"):
        result.append((FIND_PULSETIME, f"PulseTime{relay} {get_ci(pulsetime, 'Set')}"))
    if isinstance(power_on_state, int) and power_on_state != 1:
        result.append((FIND_POWER_ON, f"PowerOnState {power_on_state}"))
    if watchdog:
        minutes = watchdog.get("max_off_min")
        if watchdog.get("outdated"):
            result.append((FIND_WATCHDOG_OLD, f"{minutes} min"))
        elif minutes and max_off_min and minutes <= max_off_min:
            result.append((FIND_WATCHDOG_SHORT, f"{minutes} min ≤ {max_off_min} min"))
    elif script_switches:
        result.append((FIND_SCRIPT, "autoexec.be"))
    return result


def finding_id(switch, kind, detail=""):
    """Stable while the detail is the same: an ignored notice stays ignored
    until the setting on the device changes."""
    digest = hashlib.sha1(detail.encode()).hexdigest()[:8]
    return f"guard_{kind}_{switch}_{digest}"
