# V15 fallback watchdog for Tasmota (ESP32, Berry) - independent of Home Assistant
#
# Purpose: a socket that feeds a critical load (refrigerator, freezer) must never
# stay off longer than MAX_OFF_MIN, whatever the reason: shed by V15, manual
# switching, lost command, Home Assistant or network down, device reboot.
#
# Behaviour
# - Checks the relay every CHECK_S seconds (polling, not event driven).
# - Relay off for MAX_OFF_MIN plus a random extra window (0..JITTER_MIN) -> switch on.
#   The random window keeps several fallback layers from acting at the same moment.
# - Not switched on after the command -> retried at every check, logged as error.
# - Runs from boot (autoexec.be); after a reboot counting starts again.
# - Uptime based (tasmota.millis + time_reached): no NTP, no Wi-Fi needed,
#   safe against the millis() wrap-around.
# - Intentional off (defrosting, cleaning): command `V15WatchdogPause <minutes>`
#   (max. 1440). The pause expires by itself and is lost on reboot (safe side).
#   `V15WatchdogPause 0` ends the pause.
# - Maximum off time: command `V15WatchdogMaxOff <minutes>` (0 = watchdog off,
#   max. 1440). Stored on the device; V15 can set it in the form of the load.
#   MAX_OFF_MIN below only applies until a value has been stored.
# - Status: command `V15WatchdogStatus`.
#
# Installation: copy into the Tasmota file system as /autoexec.be (or load it
# from there with `load("v15_watchdog.be")`), then restart. Recommended in
# addition: `PowerOnState 1` (relay on after a power failure).
#
# Staggering with other fallback layers (example, all in minutes):
#   V15 maximum off time 30 -> this watchdog 40 (+0..5) -> HA blueprint 50 (+0..5)
#   -> external watchdog 60 (+0..5). The inner layer acts first; an outer one
#   only acts if the inner ones failed.

import math
import persist

var MAX_OFF_MIN = 40      # default maximum off time in minutes (0 = off)
var JITTER_MIN  = 5       # random extra window 0..JITTER_MIN minutes
var CHECK_S     = 30      # check interval in seconds
var RELAY       = 0       # relay index (0 = Power1)

class V15Watchdog
  var max_off         # maximum off time in minutes, 0 = watchdog off
  var deadline        # millis deadline while the relay is off, nil while on
  var pause_until     # millis deadline of an intentional pause, nil if none
  var attempts        # switch-on attempts for the current off period

  def init()
    self.max_off = persist.find("v15wd_max_off", MAX_OFF_MIN)
    self.deadline = nil
    self.pause_until = nil
    self.attempts = 0
    tasmota.add_cmd("V15WatchdogPause", / cmd, idx, payload, payload_json -> self.cmd_pause(payload))
    tasmota.add_cmd("V15WatchdogMaxOff", / cmd, idx, payload, payload_json -> self.cmd_max_off(payload))
    tasmota.add_cmd("V15WatchdogStatus", / cmd, idx, payload, payload_json -> self.cmd_status())
    tasmota.set_timer(CHECK_S * 1000, / -> self.check(), "v15_watchdog")
    tasmota.log(format("V15WD: started, max off %i min + 0..%i min", self.max_off, JITTER_MIN), 2)
  end

  def new_deadline()
    var extra_s = math.rand() % (JITTER_MIN * 60 + 1)
    return tasmota.millis((self.max_off * 60 + extra_s) * 1000)
  end

  def check()
    tasmota.set_timer(CHECK_S * 1000, / -> self.check(), "v15_watchdog")
    if self.max_off <= 0
      self.deadline = nil
      self.attempts = 0
      return
    end
    if self.pause_until != nil
      if !tasmota.time_reached(self.pause_until)
        return
      end
      self.pause_until = nil
      self.deadline = nil
      tasmota.log("V15WD: pause expired, monitoring again", 2)
    end
    var on = tasmota.get_power()[RELAY]
    if on
      if self.attempts > 0
        tasmota.log(format("V15WD: relay on again after %i attempt(s)", self.attempts), 2)
      end
      self.deadline = nil
      self.attempts = 0
    elif self.deadline == nil
      self.deadline = self.new_deadline()
      tasmota.log("V15WD: relay off, deadline armed", 3)
    elif tasmota.time_reached(self.deadline)
      self.attempts += 1
      tasmota.log(format("V15WD: relay off too long, switching on (attempt %i)", self.attempts),
                  self.attempts > 1 ? 1 : 2)
      tasmota.set_power(RELAY, true)
    end
  end

  def cmd_pause(payload)
    var minutes = int(payload)
    if minutes <= 0
      self.pause_until = nil
      self.deadline = nil
      tasmota.resp_cmnd_str("pause ended")
      return
    end
    if minutes > 1440  minutes = 1440  end
    self.pause_until = tasmota.millis(minutes * 60000)
    tasmota.resp_cmnd_str(format("paused for %i min", minutes))
  end

  def cmd_max_off(payload)
    import re
    # A typing error must not switch the watchdog off: digits only.
    if re.match("^[0-9]+$", payload) == nil || int(payload) > 1440
      tasmota.resp_cmnd_str("minutes 0..1440 expected")
      return
    end
    self.max_off = int(payload)
    self.deadline = nil       # a running off time starts again with the new value
    persist.v15wd_max_off = self.max_off
    persist.save()
    tasmota.resp_cmnd_str(format("max off %i min", self.max_off))
  end

  def cmd_status()
    var now = tasmota.millis()
    var result = {"relay_on": tasmota.get_power()[RELAY],
                  "version": 2, "max_off_min": self.max_off, "jitter_min": JITTER_MIN,
                  "attempts": self.attempts}
    if self.deadline != nil  result["switch_on_in_s"] = (self.deadline - now) / 1000  end
    if self.pause_until != nil  result["pause_left_s"] = (self.pause_until - now) / 1000  end
    import json
    tasmota.resp_cmnd(json.dump({"V15Watchdog": result}))
  end
end

v15_watchdog = V15Watchdog()
