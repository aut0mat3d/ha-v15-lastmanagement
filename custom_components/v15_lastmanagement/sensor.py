"""Measurement and explanation entities."""
from homeassistant.components.sensor import SensorEntity, SensorStateClass, SensorDeviceClass
from homeassistant.const import UnitOfPower, UnitOfEnergy
from homeassistant.util import dt as dt_util
from .const import DOMAIN
from .device import v15_device_info

FIELDS = {
    "grid_kw": ("V15 Netzleistung", "kW", "power"),
    "measured_kw": ("V15 Durchschnitt bisher", "kW", "power"),
    "projected_kw": ("V15 Prognose", "kW", "power"),
    "projected_current_kw": ("V15 Prognose aktuelle Leistung", "kW", "power"),
    "projected_trend_kw": ("V15 Prognose Trend", "kW", "power"),
    "budget_kw": ("V15 Restbudget", "kW", "power"),
    "energy_kwh": ("V15 Netzbezug Viertelstunde", "kWh", "energy"),
    "coverage_percent": ("V15 Messabdeckung", "%", None),
    "managed_off_count": ("V15 Verwaltete Abschaltungen", None, None),
    "managed_home_connect_pauses": ("V15 Verwaltete Home-Connect-Pausen", None, None),
}

async def async_setup_entry(hass, entry, async_add_entities):
    m = hass.data[DOMAIN][entry.entry_id]
    entities = [V15Sensor(m, key, *metadata) for key, metadata in FIELDS.items()]
    entities.extend([V15Explanation(m), V15LastCompletedQuarterSensor(m), V15LoadsSensor(m)])
    entities.extend(V15SheddingInformationSensor(m, key) for key in (
        "required", "measured", "balance",
    ))
    if m.pv.configured:
        entities.extend(V15ProgramTimingSensor(m, key) for key in ("start", "end", "status"))
    if m.evcc.configured:
        entities.append(V15EvccTargetSensor(m))
    if m.costs.enabled:
        entities.extend([
            V15NetworkCostSensor(m, "peak"),
            V15NetworkCostSensor(m, "charge"),
            V15NetworkCostSensor(m, "potential"),
        ])
    async_add_entities(entities)


class V15Sensor(SensorEntity):
    _attr_has_entity_name = False

    def __init__(self, monitor, key, label, unit, device_class):
        self.monitor = monitor
        self.key = key
        self._attr_name = label
        self._attr_unique_id = f"{monitor.entry.entry_id}_{key}"
        self._attr_device_info = v15_device_info(monitor)
        self._attr_native_unit_of_measurement = unit
        if device_class:
            self._attr_device_class = device_class
        # The quarter-hour energy resets every 15 minutes and must NOT be
        # presented as a monotonic lifetime energy counter.
        if key not in ("energy_kwh",):
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        if self.key not in ("coverage_percent", "managed_off_count", "managed_home_connect_pauses") and not self.monitor.data.get("valid"):
            return None
        return self.monitor.data.get(self.key)

    @property
    def extra_state_attributes(self):
        return {"slot_start": self.monitor.data.get("slot"),
                "estimate_only": True}

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15SheddingInformationSensor(SensorEntity):
    """Informational comparison, limited to measured switch loads."""

    _attr_has_entity_name = False
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    METADATA = {
        "required": ("V15 Benötigte Leistungsreduktion", "required_w"),
        "measured": ("V15 Abwurfleistung Schalter (gemessen)", "measured_w"),
        "balance": ("V15 Abwurfreserve Schalter", "balance_w"),
    }

    def __init__(self, monitor, key):
        self.monitor = monitor
        self.key = key
        self._attr_name, self.value_key = self.METADATA[key]
        self._attr_unique_id = f"{monitor.entry.entry_id}_shedding_{key}_kw"
        self._attr_device_info = v15_device_info(monitor)

    @property
    def native_value(self):
        value = self.monitor.data.get("shedding_information", {}).get(self.value_key)
        return None if value is None else round(value / 1000, 3)

    @property
    def extra_state_attributes(self):
        info = self.monitor.data.get("shedding_information", {})
        result = {
            "estimate_only": True,
            "slot_start": self.monitor.data.get("slot"),
            "scope": "grid_import" if self.key == "required" else "configured_switches_only",
            "reduction_status": info.get("reduction_status"),
            "capacity_status": info.get("capacity_status"),
            "active_load_control": info.get("active_load_control", False),
        }
        if self.key != "required":
            result.update({
                "measured_switches_w": info.get("measured_switches_w", {}),
                "unknown_switches": info.get("unknown_switches", []),
                "configured_maxima_w": info.get("configured_maxima_w", {}),
                "standby_switches": info.get("standby_switches", []),
                "excluded_switches": info.get("excluded_switches", []),
                "evcc_excluded": info.get("evcc_excluded", False),
                "home_connect_excluded": info.get("home_connect_excluded", False),
            })
        return result

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15LastCompletedQuarterSensor(SensorEntity):
    """Locally observed grid import of the immediately previous quarter."""

    _attr_name = "V15 Letzte abgeschlossene Viertelstunde"
    _attr_has_entity_name = False
    _attr_icon = "mdi:clock-check-outline"
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, monitor):
        self.monitor = monitor
        self._attr_unique_id = f"{monitor.entry.entry_id}_last_completed_quarter_kw"
        self._attr_device_info = v15_device_info(monitor)

    @property
    def native_value(self):
        return self.monitor.last_completed_quarter.get("kw")

    @property
    def extra_state_attributes(self):
        snapshot = self.monitor.last_completed_quarter
        return {
            "slot_start": snapshot.get("slot_start"),
            "slot_end": snapshot.get("slot_end"),
            "measurement_coverage_percent": snapshot.get("measurement_coverage_percent"),
            "energy_kwh": snapshot.get("energy_kwh"),
            "status": snapshot.get("status", "missing_period"),
            # Seconds until each forecast first warned; None = no warning.
            "first_warning_s": snapshot.get("first_warning_s"),
            "estimate_only": True,
        }

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15Explanation(SensorEntity):
    _attr_name = "V15 Diagnose"
    _attr_icon = "mdi:information-outline"
    _attr_has_entity_name = False

    def __init__(self, monitor):
        self.monitor = monitor
        self._attr_unique_id = f"{monitor.entry.entry_id}_diagnosis"
        self._attr_device_info = v15_device_info(monitor)

    @property
    def native_value(self):
        return self.monitor.data.get("reason", "Warte auf Messwerte")

    @property
    def extra_state_attributes(self):
        return {"next_switch": self.monitor.data.get("next_switch"),
                "last_action": self.monitor.last_action,
                "slot_start": self.monitor.data.get("slot"),
                "measurement_coverage_percent": self.monitor.data.get("coverage_percent"),
                "live_control_enabled": self.monitor.enabled,
                "simulation_enabled": self.monitor.simulation,
                "synthetic_demo_active": self.monitor.demo_data,
                "automatic_restore_configured": self.monitor.auto_restore_enabled,
                "managed_off_switches": list(self.monitor.managed_off),
                "home_connect_status": self.monitor.hc.status,
                "managed_home_connect_pauses": list(self.monitor.hc.owned),
                "next_home_connect_pause": self.monitor.data.get("next_home_connect_pause"),
                "restore_candidate": self.monitor.data.get("restore_candidate"),
                "restore_ready": self.monitor.data.get("restore_ready", False),
                "restore_status": self.monitor.data.get("restore_status"),
                "last_forced_restore": self.monitor.data.get("last_forced_restore"),
                "shed_blocks": self.monitor.data.get("shed_blocks"),
                "pending_restore_confirmation": list(self.monitor.pending_on),
                "pv_start_configured": self.monitor.pv.configured,
                "pv_start_live": self.monitor.pv.enabled,
                "pv_start_status": self.monitor.pv.last_reason,
                "pv_start_planned_time": self.monitor.pv.planned_start,
                "pv_start_planned_wh": self.monitor.pv.planned_wh,
                "pv_start_last_attempt": self.monitor.pv.last_attempt,
                "network_costs": self.monitor.costs.snapshot(dt_util.now()) if self.monitor.costs.enabled else None,
                "evcc_configured": self.monitor.evcc.configured,
                "evcc_live_control": self.monitor.evcc.enabled,
                "evcc_status": self.monitor.evcc.status,
                "evcc_last_action": self.monitor.evcc.last_action,
                "evcc_paused_by_v15": self.monitor.evcc.owned_pause,
                "evcc_target_current_a": self.monitor.evcc.target,
                "evcc_available_charge_w": self.monitor.evcc.available_w,
                "evcc_base_load_w": self.monitor.evcc.base_w}

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15ProgramTimingSensor(SensorEntity):
    """Read-only dishwasher timing; unknown timestamps when not meaningful."""

    _attr_has_entity_name = False
    LABELS = {
        "start": "V15 PV-Programmstart geplant",
        "end": "V15 PV-Programmende erwartet",
        "status": "V15 PV-Programmstatus",
    }
    OPTIONS = [
        "idle",
        "disabled",
        "simulation",
        "fresh_arm_required",
        "not_ready",
        "waiting_pv",
        "waiting_conditions",
        "waiting_tomorrow",
        "starting",
        "running",
        "paused",
        "finished",
        "error",
        "action_required",
        "aborting",
        "delayed_start",
    ]

    def __init__(self, monitor, key):
        self.monitor = monitor
        self.key = key
        self._attr_name = self.LABELS[key]
        self._attr_unique_id = f"{monitor.entry.entry_id}_pv_program_{key}"
        self._attr_device_info = v15_device_info(monitor)
        if key == "status":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = self.OPTIONS
            self._attr_translation_key = "pv_program_status"
            self._attr_icon = "mdi:dishwasher"
        else:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
            self._attr_icon = "mdi:clock-outline"

    @property
    def native_value(self):
        return self.monitor.pv.timing.get(self.key)

    @property
    def extra_state_attributes(self):
        timing = self.monitor.pv.timing
        result = {
            "source": timing["source"],
            "estimate_only": True,
        }
        if self.key == "status":
            result["reason"] = self.monitor.pv.last_reason
        return result

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15EvccTargetSensor(SensorEntity):
    """Recommendation in amperes, without implying physical current has changed."""
    _attr_name = "V15 evcc Zielstrom"
    _attr_has_entity_name = False
    _attr_icon = "mdi:current-ac"
    _attr_native_unit_of_measurement = "A"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, monitor):
        self.monitor = monitor
        self._attr_unique_id = f"{monitor.entry.entry_id}_evcc_target_current"
        self._attr_device_info = v15_device_info(monitor)

    @property
    def native_value(self):
        return self.monitor.evcc.target

    @property
    def extra_state_attributes(self):
        return {
            "status": self.monitor.evcc.status,
            "available_charge_w": self.monitor.evcc.available_w,
            "base_load_w": self.monitor.evcc.base_w,
            "last_action": self.monitor.evcc.last_action,
        }

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15NetworkCostSensor(SensorEntity):
    """Estimate for NE7; never claim it equals the billed network tariff."""
    _attr_has_entity_name = False
    _attr_icon = "mdi:currency-eur"

    METADATA = {
        "peak": ("V15 Monatsspitze (lokal beobachtet)", "kW"),
        "charge": ("V15 Leistungsentgelt (Modell, netto)", "EUR"),
        "potential": ("V15 Leistungsentgelt bei Zielspitze (Differenz, Modell)", "EUR"),
    }

    def __init__(self, monitor, key):
        self.monitor = monitor
        self.key = key
        self._attr_name, self._attr_native_unit_of_measurement = self.METADATA[key]
        self._attr_device_class = (
            SensorDeviceClass.POWER if key == "peak"
            else SensorDeviceClass.MONETARY
        )
        # Home Assistant allows only no state class or "total" for monetary
        # values. A monthly model estimate is neither a measurement nor a
        # running total, so only the peak power keeps "measurement".
        self._attr_state_class = (
            SensorStateClass.MEASUREMENT if key == "peak" else None
        )
        self._attr_unique_id = f"{monitor.entry.entry_id}_network_{key}"
        self._attr_device_info = v15_device_info(monitor)

    @property
    def native_value(self):
        from homeassistant.util import dt as dt_util
        snapshot = self.monitor.costs.snapshot(dt_util.now())
        return snapshot[{
            "peak": "peak_kw",
            "charge": "estimated_eur",
            "potential": "hypothetical_reduction_eur",
        }[self.key]]

    @property
    def extra_state_attributes(self):
        from homeassistant.util import dt as dt_util
        return {
            **self.monitor.costs.snapshot(dt_util.now()),
            **self.monitor.costs.metadata(),
            "status": self.monitor.costs.last_status,
            "estimate_only": True,
            "not_an_invoice": True,
        }

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))


class V15LoadsSensor(SensorEntity):
    """3b: loads still learning (state) and per-load values in use (attributes).

    The per-load attribute is not written to the recorder: it is a live view
    and would otherwise store a large blob every few seconds.
    """

    _attr_has_entity_name = False
    _attr_name = "V15 Verbraucher in Lernphase"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"loads"})

    def __init__(self, monitor):
        self.monitor = monitor
        self._attr_unique_id = f"{monitor.entry.entry_id}_loads_learning"
        self._attr_device_info = v15_device_info(monitor)

    @property
    def native_value(self):
        return sum(1 for load in self.monitor.load_overview().values()
                   if load["status"] == "learning")

    @property
    def extra_state_attributes(self):
        return {"loads": self.monitor.load_overview(),
                "sources": "learned = gelernt, entered = Eingabe, provisional = vorläufig (höchste Messung)",
                "status": "learning = Lernphase (wird nicht abgeworfen), collecting = sammelt Daten, learned = gelernt, no_sensor = ohne Sensor"}

    async def async_added_to_hass(self):
        self.async_on_remove(self.monitor.subscribe(self.async_write_ha_state))
