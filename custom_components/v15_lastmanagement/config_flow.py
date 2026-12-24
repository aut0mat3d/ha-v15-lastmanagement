"""UI setup and Options for V15, optional load restoration and evcc controls."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector, EntitySelector, EntitySelectorConfig, NumberSelector, NumberSelectorConfig,
    NumberSelectorMode, SelectSelector, SelectSelectorConfig, SelectSelectorMode,
)

from .const import (
    DOMAIN, CONF_GRID, CONF_LIMIT, CONF_RESERVE, CONF_REVERSED, CONF_LOADS,
    CONF_STALE, DEFAULT_LIMIT, DEFAULT_RESERVE, DEFAULT_STALE,
    CONF_RESTORE, CONF_RESTORE_POWERS, CONF_RESTORE_STABLE,
    CONF_RESTORE_MIN_OFF, CONF_RESTORE_MARGIN,
    DEFAULT_RESTORE, DEFAULT_RESTORE_STABLE,
    DEFAULT_RESTORE_MIN_OFF, DEFAULT_RESTORE_MARGIN,
    CONF_EVCC_CONFIGURED, CONF_EVCC_CURRENT, CONF_EVCC_MODE, CONF_EVCC_POWER,
    CONF_EVCC_PHASES, CONF_EVCC_FIXED_PHASES, CONF_EVCC_MIN_A,
    CONF_EVCC_MAX_A, CONF_EVCC_VOLTAGE, CONF_EVCC_MARGIN_W,
    CONF_EVCC_STABLE_S, CONF_EVCC_STEP_S, CONF_EVCC_ALLOW_PAUSE,
    DEFAULT_EVCC_PHASES, DEFAULT_EVCC_MIN_A, DEFAULT_EVCC_MAX_A,
    DEFAULT_EVCC_VOLTAGE, DEFAULT_EVCC_MARGIN_W, DEFAULT_EVCC_STABLE_S,
    DEFAULT_EVCC_STEP_S,
    CONF_HC_PAUSE, CONF_HC_POWERS,
    CONF_PV_ENABLED, CONF_PV_SELECTED, CONF_PV_ARM, CONF_PV_FORECAST,
    CONF_PV_FORECAST_TOMORROW,
    CONF_PV_EARLIEST, CONF_PV_DEADLINE, CONF_PV_DURATION,
    CONF_PV_MIN_WH, CONF_PV_WATTS, CONF_PV_MARGIN, CONF_PV_STABLE,
    CONF_RESTART_LIVE, CONF_RESTART_PV,
    CONF_COST_CONFIGURED, CONF_COST_MODE, CONF_COST_REGION,
    CONF_COST_FIRST, CONF_COST_HIGHER, CONF_COST_MINIMUM,
    CONF_FORECAST_MODEL, FORECAST_CURRENT, FORECAST_MODELS,
    CONF_DYNAMIC_LOADS, CONF_LOAD_POWER_SENSORS, CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W,
)
from .home_connect_support import selectable_pause_buttons, validate_pause_buttons
from .pv_start_logic import parse_clock
from .network_costs import DRAFT_2027_NE7
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import device_registry as dr
from .loads import (
    SUBENTRY_LOAD, CONF_SWITCH, CONF_PRIORITY, CONF_SHED_W, CONF_POWER_SENSOR,
    LEGACY_KEYS, legacy_loads, next_priority, ordered_loads, base_name, load_title, CONF_NAME,
    CONF_LOAD_TYPE, LOAD_TYPES, LOAD_SIMPLE, LOAD_DEFERRABLE, CONF_SHED_MEASURED, CONF_RESTORE_W,
    CONF_RESTORE_MEASURED, CONF_MIN_OFF_MIN, CONF_MIN_ON_MIN, CONF_MAX_OFF_MIN, CONF_MAX_REQUESTS,
    CONF_QUOTA_H, CONF_MAX_DEFICIT_WH, CONF_QUOTA_WH, CONF_LOSS_PCT, DEFAULT_LOSS_PCT,
    CONF_DEVICE_FALLBACK, CONF_NON_CRITICAL, CONF_WATCHDOG_MIN, CONF_LIMIT_PRIORITY, CONF_RESTORE_ANY_MODE, CONF_MIN_SHED_W, SECTION_TIMES, SECTION_ACCOUNT, SECTION_FALLBACK,
    SECTIONS, DETAIL_KEYS, FALLBACK_NONE, DEFERRABLE_MARK, DEFAULT_MIN_OFF_MIN, fallback_capability, flatten_sections,
    section_values, detail_error, needs_non_critical,
)

EVCC_OPTION_KEYS = (
    CONF_EVCC_CURRENT, CONF_EVCC_MODE, CONF_EVCC_POWER, CONF_EVCC_PHASES,
    CONF_EVCC_FIXED_PHASES, CONF_EVCC_MIN_A, CONF_EVCC_MAX_A,
    CONF_EVCC_VOLTAGE, CONF_EVCC_MARGIN_W, CONF_EVCC_STABLE_S,
    CONF_EVCC_STEP_S, CONF_EVCC_ALLOW_PAUSE,
)


def schema(values=None, hass=None, include_loads=True):
    """Keep existing config field IDs and opt-in defaults.

    The initial setup still offers the switch list (simple first setup). In
    the options, loads are managed as config subentries instead.
    """
    values = values or {}
    grid = EntitySelector(EntitySelectorConfig(domain="sensor"))
    loads = EntitySelector(EntitySelectorConfig(domain="switch", multiple=True))
    hc_buttons = selectable_pause_buttons(hass) if hass is not None else []
    hc = EntitySelector(EntitySelectorConfig(domain="button", multiple=True, include_entities=hc_buttons))
    return vol.Schema({
        vol.Required(CONF_GRID, default=values.get(CONF_GRID, vol.UNDEFINED)): grid,
        vol.Required(CONF_LIMIT, default=values.get(CONF_LIMIT, DEFAULT_LIMIT)):
            vol.All(vol.Coerce(float), vol.Range(min=0.2, max=100)),
        vol.Required(CONF_RESERVE, default=values.get(CONF_RESERVE, DEFAULT_RESERVE)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=20)),
        **({} if include_loads else {
            vol.Required(CONF_FORECAST_MODEL,
                         default=values.get(CONF_FORECAST_MODEL, FORECAST_CURRENT)):
                SelectSelector(SelectSelectorConfig(
                    options=list(FORECAST_MODELS), mode=SelectSelectorMode.LIST,
                    translation_key=CONF_FORECAST_MODEL))}),
        vol.Required(CONF_REVERSED, default=values.get(CONF_REVERSED, False)): bool,
        vol.Required(CONF_STALE, default=values.get(CONF_STALE, DEFAULT_STALE)):
            vol.All(vol.Coerce(int), vol.Range(min=15, max=3600)),
        vol.Required(CONF_RESTART_LIVE,
                      default=values.get(CONF_RESTART_LIVE, False)): bool,
        **({vol.Optional(CONF_LOADS, default=values.get(CONF_LOADS, [])): loads}
           if include_loads else {}),
        vol.Required(CONF_DYNAMIC_LOADS, default=values.get(CONF_DYNAMIC_LOADS, False)): bool,
        **({} if include_loads else {
            vol.Required(CONF_LOAD_MIN_W,
                         default=values.get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=5000))}),
        vol.Optional(CONF_HC_PAUSE, default=values.get(CONF_HC_PAUSE, [])): hc,
        # Since 3b only the minimum pause of Home Connect appliances; shed
        # loads have their own minimum off time.
        vol.Required(CONF_RESTORE_MIN_OFF,
                     default=values.get(CONF_RESTORE_MIN_OFF, DEFAULT_RESTORE_MIN_OFF)):
            vol.All(vol.Coerce(int), vol.Range(min=60, max=7200)),
        vol.Required(CONF_RESTORE, default=values.get(CONF_RESTORE, DEFAULT_RESTORE)): bool,
        vol.Required(CONF_RESTORE_STABLE,
                     default=values.get(CONF_RESTORE_STABLE, DEFAULT_RESTORE_STABLE)):
            vol.All(vol.Coerce(int), vol.Range(min=30, max=1800)),
        vol.Required(CONF_RESTORE_MARGIN,
                     default=values.get(CONF_RESTORE_MARGIN, DEFAULT_RESTORE_MARGIN)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=5000)),
        vol.Required(CONF_EVCC_CONFIGURED,
                     default=values.get(CONF_EVCC_CONFIGURED, False)): bool,
        vol.Required(CONF_PV_ENABLED,
                     default=values.get(CONF_PV_ENABLED, False)): bool,
        vol.Required(CONF_RESTART_PV,
                     default=values.get(CONF_RESTART_PV, False)): bool,
        vol.Required(CONF_COST_CONFIGURED,
                     default=values.get(CONF_COST_CONFIGURED, False)): bool,
    })


def restore_schema(loads, previous=None):
    previous = previous or {}
    return vol.Schema({
        vol.Required(entity_id, default=previous.get(entity_id, vol.UNDEFINED)):
            vol.All(vol.Coerce(float), vol.Range(min=10, max=25000))
        for entity_id in loads
    })


def restore_description_placeholders(loads):
    return {"switches": "\n".join(f"- `{entity_id}`" for entity_id in loads)}


def suggest_load_power_sensors(hass, loads, grid):
    """Suggest only unambiguous same-device pairs; user must confirm."""
    registry = er.async_get(hass)
    entities = tuple(registry.entities.values())
    result = {}
    for switch in loads:
        entry = registry.async_get(switch)
        if entry is None or not entry.device_id:
            continue
        siblings = [e for e in entities if e.device_id == entry.device_id]
        # Avoid aggregate or wrong-channel suggestions on multi-relay devices.
        if sum(e.entity_id.startswith("switch.") for e in siblings) != 1:
            continue
        candidates = []
        for sensor in siblings:
            if (not sensor.entity_id.startswith("sensor.") or sensor.disabled_by is not None
                    or sensor.entity_id == grid):
                continue
            state = hass.states.get(sensor.entity_id)
            device_class = (
                getattr(sensor, "device_class", None)
                or getattr(sensor, "original_device_class", None)
                or (state.attributes.get("device_class") if state else None)
            )
            if device_class == "power":
                candidates.append(sensor.entity_id)
        if len(candidates) == 1:
            result[switch] = candidates[0]
    return result


def load_power_schema(loads, selected, threshold):
    fields = {
        vol.Required(CONF_LOAD_MIN_W, default=threshold):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=5000)),
    }
    for switch in loads:
        fields[vol.Optional(switch, description=(
            {"suggested_value": selected[switch]} if selected.get(switch) else None
        ))] = EntitySelector(EntitySelectorConfig(domain="sensor"))
    return vol.Schema(fields)


def load_power_mapping(data, pending):
    """Never use grid power or one sensor for multiple independent switches."""
    mapping = {switch: data[switch] for switch in pending.get(CONF_LOADS, [])
               if data.get(switch)}
    sensors = list(mapping.values())
    if (pending[CONF_GRID] in sensors or len(sensors) != len(set(sensors))
            or any(not sensor.startswith("sensor.") for sensor in sensors)):
        return None
    return mapping


def evcc_schema(previous=None):
    """evcc is optional; entity IDs are selected rather than hard-coded."""
    v = previous or {}
    return vol.Schema({
        vol.Required(CONF_EVCC_CURRENT,
                     default=v.get(CONF_EVCC_CURRENT, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain=["select", "number"])),
        vol.Required(CONF_EVCC_MODE,
                     default=v.get(CONF_EVCC_MODE, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="select")),
        vol.Required(CONF_EVCC_POWER,
                     default=v.get(CONF_EVCC_POWER, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="sensor")),
        vol.Optional(CONF_EVCC_PHASES,
                     default=v.get(CONF_EVCC_PHASES, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="sensor")),
        vol.Required(CONF_EVCC_FIXED_PHASES,
                     default=v.get(CONF_EVCC_FIXED_PHASES, DEFAULT_EVCC_PHASES)):
            vol.In([1, 3]),
        vol.Required(CONF_EVCC_MIN_A,
                     default=v.get(CONF_EVCC_MIN_A, DEFAULT_EVCC_MIN_A)):
            vol.All(vol.Coerce(int), vol.Range(min=6, max=32)),
        vol.Required(CONF_EVCC_MAX_A,
                     default=v.get(CONF_EVCC_MAX_A, DEFAULT_EVCC_MAX_A)):
            vol.All(vol.Coerce(int), vol.Range(min=6, max=32)),
        vol.Required(CONF_EVCC_VOLTAGE,
                     default=v.get(CONF_EVCC_VOLTAGE, DEFAULT_EVCC_VOLTAGE)):
            vol.All(vol.Coerce(int), vol.Range(min=200, max=250)),
        vol.Required(CONF_EVCC_MARGIN_W,
                     default=v.get(CONF_EVCC_MARGIN_W, DEFAULT_EVCC_MARGIN_W)):
            vol.All(vol.Coerce(int), vol.Range(min=0, max=3000)),
        vol.Required(CONF_EVCC_STABLE_S,
                     default=v.get(CONF_EVCC_STABLE_S, DEFAULT_EVCC_STABLE_S)):
            vol.All(vol.Coerce(int), vol.Range(min=30, max=900)),
        vol.Required(CONF_EVCC_STEP_S,
                     default=v.get(CONF_EVCC_STEP_S, DEFAULT_EVCC_STEP_S)):
            vol.All(vol.Coerce(int), vol.Range(min=30, max=300)),
        vol.Required(CONF_EVCC_ALLOW_PAUSE,
                     default=v.get(CONF_EVCC_ALLOW_PAUSE, False)): bool,
    })



def pv_start_schema(previous=None, hass=None):
    """Optional dishwasher-only solar start setup."""
    v = previous or {}
    available = []
    if hass is not None:
        registry = er.async_get(hass)
        available = sorted(
            e.entity_id for e in registry.entities.values()
            if e.platform == "home_connect" and e.disabled_by is None
            and e.entity_id.startswith("select.")
            and e.unique_id.endswith("-BSH.Common.Root.SelectedProgram")
        )
    return vol.Schema({
        vol.Required(CONF_PV_SELECTED, default=v.get(CONF_PV_SELECTED, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="select", include_entities=available)),
        vol.Required(CONF_PV_ARM, default=v.get(CONF_PV_ARM, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="input_boolean")),
        vol.Required(CONF_PV_FORECAST, default=v.get(CONF_PV_FORECAST, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="sensor")),
        vol.Optional(CONF_PV_FORECAST_TOMORROW, description={
            "suggested_value": v[CONF_PV_FORECAST_TOMORROW]
        } if v.get(CONF_PV_FORECAST_TOMORROW) else None):
            EntitySelector(EntitySelectorConfig(domain="sensor")),
        vol.Required(CONF_PV_EARLIEST, default=v.get(CONF_PV_EARLIEST, "09:00")): str,
        vol.Required(CONF_PV_DEADLINE, default=v.get(CONF_PV_DEADLINE, "15:00")): str,
        vol.Required(CONF_PV_DURATION, default=v.get(CONF_PV_DURATION, 240)):
            vol.All(vol.Coerce(int), vol.Range(min=15, max=720)),
        vol.Required(CONF_PV_MIN_WH, default=v.get(CONF_PV_MIN_WH, 1500)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=100000)),
        vol.Required(CONF_PV_WATTS, default=v.get(CONF_PV_WATTS, 2500)):
            vol.All(vol.Coerce(float), vol.Range(min=10, max=25000)),
        vol.Required(CONF_PV_MARGIN, default=v.get(CONF_PV_MARGIN, 300)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=5000)),
        vol.Required(CONF_PV_STABLE, default=v.get(CONF_PV_STABLE, 90)):
            vol.All(vol.Coerce(int), vol.Range(min=30, max=900)),
    })


def network_cost_schema(previous=None):
    """Purely informational fees, on a separate optional setup page."""
    v = previous or {}
    return vol.Schema({
        vol.Required(CONF_COST_MODE, default=v.get(CONF_COST_MODE, "draft2027")):
            SelectSelector(SelectSelectorConfig(
                options=["draft2027", "manual"], mode=SelectSelectorMode.LIST,
                translation_key=CONF_COST_MODE)),
        vol.Required(CONF_COST_REGION,
                     default=v.get(CONF_COST_REGION, "Burgenland")):
            vol.In(sorted(DRAFT_2027_NE7)),
        vol.Required(CONF_COST_FIRST,
                     default=v.get(CONF_COST_FIRST, 0)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=100000)),
        vol.Required(CONF_COST_HIGHER,
                     default=v.get(CONF_COST_HIGHER, 0)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=100000)),
        vol.Required(CONF_COST_MINIMUM,
                     default=v.get(CONF_COST_MINIMUM, 2)):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
    })


def network_cost_error(data):
    if data[CONF_COST_MODE] == "manual" and (
        not data[CONF_COST_FIRST] or not data[CONF_COST_HIGHER]
    ):
        return "network_cost_missing_rates"
    return None


def pv_start_error(data, hass):
    try:
        start = parse_clock(data[CONF_PV_EARLIEST])
        deadline = parse_clock(data[CONF_PV_DEADLINE])
    except ValueError:
        return "pv_time_invalid"
    if start >= deadline:
        return "pv_time_order"
    if data[CONF_PV_DURATION] % 15:
        return "pv_duration_invalid"
    registry = er.async_get(hass)
    selected = registry.async_get(data[CONF_PV_SELECTED])
    if (selected is None or selected.platform != "home_connect"
            or selected.disabled_by is not None
            or not selected.unique_id.endswith("-BSH.Common.Root.SelectedProgram")):
        return "pv_selected_invalid"
    options = hass.states.get(data[CONF_PV_SELECTED])
    if options is None or not any(
        str(value).startswith("dishcare_dishwasher_program_")
        for value in options.attributes.get("options", [])
    ):
        return "pv_dishwasher_only"
    return None


def validation_error(data, hass=None, load_count=None):
    """load_count: number of load subentries (options); None = use the list."""
    has_loads = bool(data.get(CONF_LOADS)) if load_count is None else load_count > 0
    if data[CONF_RESERVE] >= data[CONF_LIMIT]:
        return "reserve_too_high"
    if data.get(CONF_DYNAMIC_LOADS) and not has_loads:
        return "dynamic_loads_require_switches"
    if data.get(CONF_RESTORE, False) and not (has_loads or data.get(CONF_HC_PAUSE)):
        return "restore_requires_loads"
    if data.get(CONF_HC_PAUSE) and not data.get(CONF_RESTORE, False):
        return "home_connect_requires_restore"
    if hass is not None and data.get(CONF_HC_PAUSE) and not validate_pause_buttons(hass, data[CONF_HC_PAUSE]):
        return "home_connect_entity_invalid"
    return None


def evcc_error(data):
    if data[CONF_EVCC_MIN_A] > data[CONF_EVCC_MAX_A]:
        return "evcc_current_limits"
    if data[CONF_EVCC_CURRENT] == data[CONF_EVCC_MODE]:
        return "evcc_separate_entities"
    return None


def switch_title(hass, entity_id):
    """Readable subentry title: state name, registry name, device name, ID."""
    state = hass.states.get(entity_id)
    if state is not None and state.attributes.get("friendly_name"):
        return str(state.attributes["friendly_name"])
    entry = er.async_get(hass).async_get(entity_id)
    if entry is not None:
        if entry.name:
            return entry.name
        device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
        device_name = device and (device.name_by_user or device.name)
        if device_name:
            return f"{device_name} {entry.original_name}" if entry.original_name else device_name
        if entry.original_name:
            return entry.original_name
    return entity_id


def load_subentries(hass, pending):
    """Initial setup: one subentry per selected switch, in list order."""
    return [
        {"subentry_type": SUBENTRY_LOAD, "data": load, "unique_id": load[CONF_SWITCH],
         "title": load_title(switch_title(hass, load[CONF_SWITCH]), load)}
        for load in legacy_loads(pending, with_min_off=False)
    ]


class V15ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    # 1.2: shed loads are config subentries (migrated from load_switches).
    MINOR_VERSION = 3

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry):
        return {SUBENTRY_LOAD: V15LoadSubentryFlow}

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = validation_error(user_input, self.hass)
            if error is None:
                self._pending_data = dict(user_input)
                if user_input.get(CONF_RESTORE):
                    return await self.async_step_restore()
                return await self._continue_setup()
            errors["base"] = error
        return self.async_show_form(step_id="user", data_schema=schema(user_input, self.hass), errors=errors)

    async def _continue_setup(self):
        if (self._pending_data.get(CONF_DYNAMIC_LOADS)
                and CONF_LOAD_POWER_SENSORS not in self._pending_data):
            return await self.async_step_load_power()
        self._pending_data.setdefault(CONF_LOAD_POWER_SENSORS, {})
        if self._pending_data.get(CONF_EVCC_CONFIGURED):
            return await self.async_step_evcc()
        return await self._finish_setup()

    async def _finish_setup(self):
        if self._pending_data.get(CONF_PV_ENABLED):
            return await self.async_step_pv_start()
        return await self._finish_cost_setup()

    async def _finish_cost_setup(self):
        if self._pending_data.get(CONF_COST_CONFIGURED):
            return await self.async_step_network_costs()
        return await self._create_setup_entry()

    async def _create_setup_entry(self):
        await self.async_set_unique_id("v15_main")
        self._abort_if_unique_id_configured()
        subentries = load_subentries(self.hass, self._pending_data)
        data = {k: v for k, v in self._pending_data.items() if k not in LEGACY_KEYS}
        return self.async_create_entry(
            title="V15 Lastmanagement", data=data, subentries=subentries)

    async def async_step_restore(self, user_input=None):
        if user_input is not None:
            self._pending_data[CONF_RESTORE_POWERS] = {
                entity_id: float(user_input[entity_id])
                for entity_id in self._pending_data.get(CONF_LOADS, [])
            }
            self._pending_data[CONF_HC_POWERS] = {
                entity_id: float(user_input[entity_id])
                for entity_id in self._pending_data.get(CONF_HC_PAUSE, [])
            }
            return await self._continue_setup()
        return self.async_show_form(
            step_id="restore", data_schema=restore_schema(
                self._pending_data.get(CONF_LOADS, []) + self._pending_data.get(CONF_HC_PAUSE, [])),
            description_placeholders=restore_description_placeholders(
                self._pending_data.get(CONF_LOADS, []) + self._pending_data.get(CONF_HC_PAUSE, [])),
        )

    async def async_step_load_power(self, user_input=None):
        errors = {}
        loads = list(dict.fromkeys(self._pending_data.get(CONF_LOADS, [])))
        previous = {}
        if user_input is not None:
            mapping = load_power_mapping(user_input, self._pending_data)
            if mapping is not None:
                self._pending_data[CONF_LOAD_POWER_SENSORS] = mapping
                self._pending_data[CONF_LOAD_MIN_W] = user_input[CONF_LOAD_MIN_W]
                return await self._continue_setup()
            errors["base"] = "load_power_sensor_conflict"
        if user_input is not None:
            selected = user_input
        else:
            selected = suggest_load_power_sensors(self.hass, loads, self._pending_data[CONF_GRID])
            if previous.get(CONF_DYNAMIC_LOADS):
                # Respect explicit previous choices, including unmapped switches.
                for switch in previous.get(CONF_LOADS, []):
                    selected.pop(switch, None)
                selected.update(previous.get(CONF_LOAD_POWER_SENSORS, {}) or {})
        return self.async_show_form(
            step_id="load_power", errors=errors,
            data_schema=load_power_schema(
                loads, selected,
                (user_input or previous).get(CONF_LOAD_MIN_W, DEFAULT_LOAD_MIN_W),
            ),
            description_placeholders={"switches": restore_description_placeholders(loads)["switches"]},
        )

    async def async_step_evcc(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = evcc_error(user_input)
            if error is None:
                self._pending_data.update(user_input)
                return await self._finish_setup()
            errors["base"] = error
        return self.async_show_form(step_id="evcc", data_schema=evcc_schema(user_input), errors=errors)

    async def async_step_pv_start(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = pv_start_error(user_input, self.hass)
            if error is None:
                self._pending_data.update(user_input)
                self._pending_data[CONF_PV_FORECAST_TOMORROW] = user_input.get(CONF_PV_FORECAST_TOMORROW)
                return await self._finish_cost_setup()
            errors["base"] = error
        return self.async_show_form(
            step_id="pv_start", data_schema=pv_start_schema(user_input, self.hass),
            errors=errors,
        )

    async def async_step_network_costs(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = network_cost_error(user_input)
            if error is None:
                self._pending_data.update(user_input)
                return await self._create_setup_entry()
            errors["base"] = error
        return self.async_show_form(
            step_id="network_costs",
            data_schema=network_cost_schema(user_input),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        return V15OptionsFlow()


class V15OptionsFlow(config_entries.OptionsFlow):
    """Global settings. Shed loads are edited as subentries ("Verbraucher")."""

    def _load_count(self):
        return len(self.config_entry.get_subentries_of_type(SUBENTRY_LOAD))

    async def async_step_init(self, user_input=None):
        """Menu: general settings or the priority overview of all loads."""
        return self.async_show_menu(step_id="init", menu_options=["settings", "priorities"])

    async def async_step_priorities(self, user_input=None):
        """Overview of all loads in shedding order; edit every priority on one page."""
        subs = self.config_entry.get_subentries_of_type(SUBENTRY_LOAD)
        if not subs:
            return self.async_abort(reason="no_loads")
        order = {sub.data[CONF_SWITCH]: n for n, sub in enumerate(subs)}
        ordered = [subs[order[load[CONF_SWITCH]]] for load in ordered_loads(
            [{**sub.data, CONF_NAME: base_name(sub.title)} for sub in subs])]
        labels = priority_labels(ordered)
        if user_input is not None:
            for sub, label in zip(ordered, labels):
                prio = int(user_input[label])
                if prio != sub.data.get(CONF_PRIORITY):
                    data = {**sub.data, CONF_PRIORITY: prio}
                    self.hass.config_entries.async_update_subentry(
                        self.config_entry, sub, data=data,
                        title=load_title(base_name(sub.title), data))
            return self.async_create_entry(title="", data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="priorities",
            data_schema=vol.Schema({
                vol.Required(label, default=int(sub.data.get(CONF_PRIORITY, 1))):
                    vol.All(vol.Coerce(int), vol.Range(min=1, max=999))
                for sub, label in zip(ordered, labels)
            }),
            description_placeholders={"overview": priority_overview(ordered)},
        )

    async def async_step_settings(self, user_input=None):
        errors = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            error = validation_error(user_input, self.hass, self._load_count())
            if error is None:
                self._pending_data = {
                    k: v for k, v in user_input.items() if k not in LEGACY_KEYS}
                self._previous = current
                self._pending_data[CONF_HC_POWERS] = {}
                self._load_watts = {}
                if user_input.get(CONF_RESTORE) and (
                        self._load_count() or user_input.get(CONF_HC_PAUSE)):
                    return await self.async_step_restore()
                return await self._continue_options()
            errors["base"] = error
        return self.async_show_form(
            step_id="settings", data_schema=schema(user_input or current, self.hass, include_loads=False),
            errors=errors,
        )

    async def _continue_options(self):
        if self._pending_data.get(CONF_EVCC_CONFIGURED):
            return await self.async_step_evcc()
        return await self._finish_options()

    async def _finish_options(self):
        if self._pending_data.get(CONF_PV_ENABLED):
            return await self.async_step_pv_start()
        return await self._finish_cost_options()

    async def _finish_cost_options(self):
        if self._pending_data.get(CONF_COST_CONFIGURED):
            return await self.async_step_network_costs()
        return self._create_options_entry()

    def _create_options_entry(self):
        """Store restoration watts in the load subentries, then the options."""
        for subentry in self.config_entry.get_subentries_of_type(SUBENTRY_LOAD):
            watts = self._load_watts.get(subentry.data.get(CONF_SWITCH))
            if watts is not None and subentry.data.get(CONF_SHED_W) != watts:
                data = {**subentry.data, CONF_SHED_W: watts}
                self.hass.config_entries.async_update_subentry(
                    self.config_entry, subentry, data=data,
                    title=load_title(base_name(subentry.title), data))
        return self.async_create_entry(title="", data=self._pending_data)

    async def async_step_restore(self, user_input=None):
        """Restoration power per load, as before (switch watts go to subentries)."""
        subentries = self.config_entry.get_subentries_of_type(SUBENTRY_LOAD)
        switches = [sub.data[CONF_SWITCH] for sub in subentries]
        buttons = self._pending_data.get(CONF_HC_PAUSE, [])
        if user_input is not None:
            self._load_watts = {
                entity_id: float(user_input[entity_id]) for entity_id in switches
            }
            self._pending_data[CONF_HC_POWERS] = {
                entity_id: float(user_input[entity_id]) for entity_id in buttons
            }
            return await self._continue_options()
        previous = {
            **{sub.data[CONF_SWITCH]: sub.data[CONF_SHED_W]
               for sub in subentries if CONF_SHED_W in sub.data},
            **self._previous.get(CONF_HC_POWERS, {}),
        }
        return self.async_show_form(
            step_id="restore", data_schema=restore_schema(switches + buttons, previous),
            description_placeholders=restore_description_placeholders(switches + buttons),
        )

    async def async_step_evcc(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = evcc_error(user_input)
            if error is None:
                self._pending_data.update(user_input)
                return await self._finish_options()
            errors["base"] = error
        return self.async_show_form(
            step_id="evcc", data_schema=evcc_schema(user_input or self._previous),
            errors=errors,
        )

    async def async_step_pv_start(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = pv_start_error(user_input, self.hass)
            if error is None:
                self._pending_data.update(user_input)
                self._pending_data[CONF_PV_FORECAST_TOMORROW] = user_input.get(CONF_PV_FORECAST_TOMORROW)
                return await self._finish_cost_options()
            errors["base"] = error
        return self.async_show_form(
            step_id="pv_start",
            data_schema=pv_start_schema(user_input or self._previous, self.hass),
            errors=errors,
        )

    async def async_step_network_costs(self, user_input=None):
        errors = {}
        if user_input is not None:
            error = network_cost_error(user_input)
            if error is None:
                self._pending_data.update(user_input)
                return self._create_options_entry()
            errors["base"] = error
        return self.async_show_form(
            step_id="network_costs",
            data_schema=network_cost_schema(user_input or self._previous),
            errors=errors,
        )


def _box(minimum, maximum, step, unit=None):
    extra = {"unit_of_measurement": unit} if unit else {}
    return NumberSelector(NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=NumberSelectorMode.BOX, **extra))


def load_subentry_schema(values):
    """Page 1 of a load: switch, priority (1 = shed first), load type, sensor."""
    def suggested(key):
        value = values.get(key)
        return {"suggested_value": value} if value not in (None, "") else None
    return vol.Schema({
        vol.Required(CONF_SWITCH, default=values.get(CONF_SWITCH, vol.UNDEFINED)):
            EntitySelector(EntitySelectorConfig(domain="switch")),
        vol.Required(CONF_PRIORITY, default=values.get(CONF_PRIORITY, 1)):
            vol.All(vol.Coerce(int), vol.Range(min=1, max=999)),
        vol.Required(CONF_LOAD_TYPE, default=values.get(CONF_LOAD_TYPE, LOAD_SIMPLE)):
            SelectSelector(SelectSelectorConfig(
                options=list(LOAD_TYPES), mode=SelectSelectorMode.LIST,
                translation_key=CONF_LOAD_TYPE)),
        vol.Optional(CONF_POWER_SENSOR, description=suggested(CONF_POWER_SENSOR)):
            EntitySelector(EntitySelectorConfig(domain="sensor")),
    })


def load_details_schema(values, *, new, deferrable, capability, watchdog=None):
    """Page 2: powers, times; energy account only for deferrable loads and the
    device fallback switch only if the device offers one. Every field is
    optional and an empty field keeps the behaviour of 3a.
    """
    if not any(key in values for key in SECTIONS):
        values = section_values(values)

    def suggested(key, source=values):
        value = source.get(key)
        return {"suggested_value": value} if value not in (None, "") else None

    def flag(key, default):
        # "Replace by measurement" takes effect only with a sensor.
        return bool(values.get(key, default))

    times = values.get(SECTION_TIMES) or {}
    account = values.get(SECTION_ACCOUNT) or {}
    fallback = values.get(SECTION_FALLBACK) or {}
    fields = {
        vol.Optional(CONF_SHED_W, description=suggested(CONF_SHED_W)):
            _box(10, 25000, 1, "W"),
        # The form shows what applies: new loads checked, existing loads as stored.
        vol.Optional(CONF_SHED_MEASURED, default=flag(CONF_SHED_MEASURED, new)): BooleanSelector(),
        vol.Optional(CONF_MIN_SHED_W, description=suggested(CONF_MIN_SHED_W)):
            _box(10, 25000, 1, "W"),
        vol.Optional(CONF_RESTORE_W, description=suggested(CONF_RESTORE_W)):
            _box(10, 25000, 1, "W"),
        vol.Optional(CONF_RESTORE_MEASURED, default=flag(CONF_RESTORE_MEASURED, new)): BooleanSelector(),
        vol.Optional(SECTION_TIMES): section(vol.Schema({
            vol.Optional(CONF_MIN_OFF_MIN, description=(
                    {"suggested_value": DEFAULT_MIN_OFF_MIN} if new and CONF_MIN_OFF_MIN not in times
                    else suggested(CONF_MIN_OFF_MIN, times))):
                _box(0, 1440, 1, "min"),
            vol.Optional(CONF_MIN_ON_MIN, description=suggested(CONF_MIN_ON_MIN, times)):
                _box(0, 1440, 1, "min"),
            vol.Optional(CONF_MAX_OFF_MIN, description=suggested(CONF_MAX_OFF_MIN, times)):
                _box(1, 1440, 1, "min"),
            vol.Optional(CONF_MAX_REQUESTS, description=suggested(CONF_MAX_REQUESTS, times)):
                _box(0, 1000, 1),
            vol.Optional(CONF_QUOTA_H, description=suggested(CONF_QUOTA_H, times)):
                _box(0.1, 24, 0.1, "h"),
            vol.Optional(CONF_LIMIT_PRIORITY,
                         default=times.get(CONF_LIMIT_PRIORITY) is not False): BooleanSelector(),
            vol.Optional(CONF_RESTORE_ANY_MODE,
                         default=bool(times.get(CONF_RESTORE_ANY_MODE))): BooleanSelector(),
        }), {"collapsed": not times}),
    }
    if deferrable:
        fields[vol.Optional(SECTION_ACCOUNT)] = section(vol.Schema({
            vol.Optional(CONF_MAX_DEFICIT_WH, description=suggested(CONF_MAX_DEFICIT_WH, account)):
                _box(10, 100000, 1, "Wh"),
            vol.Optional(CONF_QUOTA_WH, description=suggested(CONF_QUOTA_WH, account)):
                _box(10, 1000000, 1, "Wh"),
            vol.Optional(CONF_LOSS_PCT, default=account.get(CONF_LOSS_PCT, DEFAULT_LOSS_PCT)):
                _box(0, 60, 1, "%"),
        }), {"collapsed": False})
    guard = {}
    if capability != FALLBACK_NONE:
        # New loads checked, existing loads as stored (absent = off).
        guard[vol.Optional(CONF_DEVICE_FALLBACK,
                           default=bool(fallback.get(CONF_DEVICE_FALLBACK, new)))] = BooleanSelector()
    if watchdog is not None or CONF_WATCHDOG_MIN in fallback:
        # Only with V15's watchdog script on the device; shows its present time.
        guard[vol.Optional(CONF_WATCHDOG_MIN, description={
                "suggested_value": fallback.get(CONF_WATCHDOG_MIN, watchdog)})] = _box(0, 1440, 1, "min")
    # Never preselected: the owner has to confirm this deliberately.
    guard[vol.Optional(CONF_NON_CRITICAL,
                       default=bool(fallback.get(CONF_NON_CRITICAL)))] = BooleanSelector()
    fields[vol.Optional(SECTION_FALLBACK)] = section(vol.Schema(guard), {"collapsed": False})
    return vol.Schema(fields)


def switch_capability(hass, entity_id):
    """Device-side fallback offered by the integration behind a switch."""
    entry = er.async_get(hass).async_get(entity_id) if entity_id else None
    if entry is None:
        return FALLBACK_NONE
    return fallback_capability(entry.platform)


def device_watchdog(hass, entry, entity_id):
    """Minutes set in V15's watchdog script on the device, None without it."""
    monitor = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    guard = monitor.guards.get(entity_id) if monitor else None
    return guard.watchdog.get("max_off_min") if guard and guard.watchdog else None


def capability_text(capability):
    """Language-neutral placeholder text."""
    return {"tasmota": "Tasmota (RuleTimer)"}.get(capability, "–")


def priority_labels(subentries):
    """Unique, readable field labels for the priority page (name, else ID)."""
    names = [base_name(sub.title) for sub in subentries]
    return [name if names.count(name) == 1 else f"{name} ({sub.data[CONF_SWITCH]})"
            for name, sub in zip(names, subentries)]


def priority_overview(subentries):
    """Markdown table of all loads in shedding order."""
    rows = ["| Prio | Name | W | Sensor | 🔋 | 🛟 |", "|---|---|---|---|---|---|"]
    for sub in subentries:
        watts = sub.data.get(CONF_SHED_W)
        if sub.data.get(CONF_DEVICE_FALLBACK):
            guard = "✓"
        elif sub.data.get(CONF_NON_CRITICAL):
            guard = "–"
        else:
            guard = "⚠"  # no device fallback and not confirmed as non-critical
        rows.append("| {} | {} | {} | {} | {} | {} |".format(
            sub.data.get(CONF_PRIORITY, "?"), base_name(sub.title),
            f"{watts:g}" if watts is not None else "–",
            "📈" if sub.data.get(CONF_POWER_SENSOR) else "–",
            DEFERRABLE_MARK if sub.data.get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE else "–",
            guard))
    return "\n".join(rows)


def load_subentry_error(data, entry, own_id=None):
    """Same safety rules as the former list: unique switch and sensor, no grid."""
    config = {**entry.data, **entry.options}
    others = [sub for sid, sub in entry.subentries.items()
              if sub.subentry_type == SUBENTRY_LOAD and sid != own_id]
    if any(sub.data.get(CONF_SWITCH) == data[CONF_SWITCH] for sub in others):
        return "load_already_configured"
    sensor = data.get(CONF_POWER_SENSOR)
    if sensor:
        if sensor == config.get(CONF_GRID) or not sensor.startswith("sensor."):
            return "load_power_sensor_conflict"
        if any(sub.data.get(CONF_POWER_SENSOR) == sensor for sub in others):
            return "load_power_sensor_conflict"
    return None


FIRST_PAGE_KEYS = (CONF_SWITCH, CONF_PRIORITY, CONF_LOAD_TYPE, CONF_POWER_SENSOR)


class V15LoadSubentryFlow(config_entries.ConfigSubentryFlow):
    """Add or edit one shed load ("Verbraucher") on two pages: what it is,
    then how V15 may use it (fields depend on load type and device)."""

    _first = None
    _subentry_id = None
    _previous = None
    _legacy = False
    _shown = None

    def _first_page(self, user_input, own_id):
        data = {k: v for k, v in user_input.items() if v not in (None, "")}
        error = load_subentry_error(data, self._get_entry(), own_id)
        if error is None and (data.get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE
                              and not data.get(CONF_POWER_SENSOR)):
            error = "deferrable_needs_sensor"
        return data, error

    async def async_step_user(self, user_input=None):
        entry = self._get_entry()
        errors = {}
        if user_input is not None:
            data, error = self._first_page(user_input, None)
            if error is None:
                self._first, self._previous = data, {}
                return await self.async_step_details()
            errors["base"] = error
        loads = [dict(sub.data) for sub in entry.get_subentries_of_type(SUBENTRY_LOAD)]
        values = user_input or {CONF_PRIORITY: next_priority(loads)}
        return self.async_show_form(
            step_id="user", data_schema=load_subentry_schema(values), errors=errors,
            last_step=False)

    def _shape(self, data):
        """Which fields the edit form shows: load type and device fallback."""
        return (data.get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE,
                switch_capability(self.hass, data.get(CONF_SWITCH)))

    async def async_step_reconfigure(self, user_input=None):
        """Edit on one page; the fields follow the stored load type and device.

        If the load type or the switch changes so that other fields apply,
        the page is shown again with the matching fields.
        """
        entry = self._get_entry()
        subentry = self._get_reconfigure_subentry()
        stored = dict(subentry.data)
        # Loads from before 3b only get a hint, no forced confirmation.
        legacy = not any(key in stored for key in DETAIL_KEYS)
        errors = {}
        if user_input is None:
            values, shape = section_values(stored), self._shape(stored)
        else:
            data = flatten_sections(user_input)
            shape = self._shape(data)
            first, error = self._first_page(
                {k: v for k, v in data.items() if k in FIRST_PAGE_KEYS}, subentry.subentry_id)
            if error is None and shape != self._shown:
                error = "fields_changed"
            if error is None:
                error = detail_error(data, shape[1])
            if error is None and not legacy and needs_non_critical(data, shape[1]):
                error = "non_critical_required"
            if error is None:
                # Keep a name given via HA "rename" unless the switch changed.
                name = (base_name(subentry.title)
                        if data[CONF_SWITCH] == stored.get(CONF_SWITCH)
                        else switch_title(self.hass, data[CONF_SWITCH]))
                return self.async_update_and_abort(
                    entry, subentry, data=data, title=load_title(name, data),
                    unique_id=data[CONF_SWITCH])
            errors["base"] = error
            # Stored values fill fields that were not shown before.
            values = {**section_values(stored), **user_input}
        self._shown = shape
        deferrable, capability = shape
        schema = {**load_subentry_schema(values).schema,
                  **load_details_schema(
                      values, new=False, deferrable=deferrable, capability=capability,
                      watchdog=device_watchdog(self.hass, entry, values.get(CONF_SWITCH))).schema}
        return self.async_show_form(
            step_id="reconfigure", data_schema=vol.Schema(schema), errors=errors,
            description_placeholders={"fallback": capability_text(capability)})

    async def async_step_details(self, user_input=None):
        entry = self._get_entry()
        first = self._first
        capability = switch_capability(self.hass, first[CONF_SWITCH])
        new = self._subentry_id is None
        errors = {}
        if user_input is not None:
            data = flatten_sections({**first, **user_input})
            error = detail_error(data, capability)
            if error is None and not self._legacy and needs_non_critical(data, capability):
                error = "non_critical_required"
            if error is None:
                if new:
                    return self.async_create_entry(
                        title=load_title(switch_title(self.hass, data[CONF_SWITCH]), data),
                        data=data, unique_id=data[CONF_SWITCH])
                subentry = entry.subentries[self._subentry_id]
                # Keep a name given via HA "rename" unless the switch changed.
                name = (base_name(subentry.title)
                        if data[CONF_SWITCH] == subentry.data.get(CONF_SWITCH)
                        else switch_title(self.hass, data[CONF_SWITCH]))
                return self.async_update_and_abort(
                    entry, subentry, data=data, title=load_title(name, data),
                    unique_id=data[CONF_SWITCH])
            errors["base"] = error
        return self.async_show_form(
            step_id="details",
            data_schema=load_details_schema(
                user_input or self._previous, new=new,
                deferrable=first.get(CONF_LOAD_TYPE) == LOAD_DEFERRABLE,
                capability=capability),
            errors=errors,
            description_placeholders={"fallback": capability_text(capability)})
