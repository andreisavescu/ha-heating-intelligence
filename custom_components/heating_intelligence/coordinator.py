"""Coordinator for read-only heating state snapshots."""
from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from datetime import timedelta
from types import SimpleNamespace

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .room_analytics import demand_is_active, room_statistics, update_room_history
from .thermal_analytics import record_temperature_sample, room_thermal_cache_key, room_thermal_learning_cache_key, thermal_statistics
from .efficiency_analytics import update_efficiency_history, efficiency_statistics
from .advanced_diagnostics import build_advanced_diagnostics
from .solar_gains import estimate_solar_gains
from .floor_efficiency import build_floor_performance, weather_normalised_efficiency
from .house_assessment import build_house_assessment, build_configured_construction_snapshot
from .building_audits import build_house_audit, build_thermal_readiness_audit, build_measurement_audit
from .envelope_conductance import build_envelope_conductance, build_absolute_anchor_rooms
from .room_heat_loss import update_ground_temperature_model, build_room_boundary_heat_loss, update_daily_room_heat_loss
from .indoor_air_quality import build_indoor_air_analysis
from .thermal_learning import build_room_thermal_model, build_room_thermal_modes, build_house_thermal_model
from .attic_thermal import build_attic_thermal_analysis
from .multizone_thermal_model import build_multizone_observation_model
from .gain_diagnostics import build_gain_diagnostics
from .multizone_historical_replay import build_multizone_historical_replay
from .validated_learning import build_validated_learning_state, validated_learning_diagnostics
from .thermal_storage import build_thermal_storage_response_analysis
from .ufh_hydraulics import build_ufh_hydraulic_snapshot
from .occupancy_gains import update_presence_gain
from .ufh_calibration import build_ufh_topology_audit, build_heat_delivery_calibration
from .boiler_energy_model import daily_room_energy_for_day, update_boiler_energy_model
from .system_history import record_system_sample
from .pump_countdown import start_deadline, timer_snapshot
from .absolute_thermal_identification import identify_absolute_room_parameters
from .stage3_thermal_capacity import build_stage3_thermal_capacity
from .stage5_ufh_slab_model import build_stage5_ufh_slab_model, build_estimated_water_return_temperature, update_global_return_temperature_estimate
from .stage6_gain_model import build_stage6_gain_model
from .ventilation_learning import build_ventilation_learning
from .humidity_ach import build_humidity_ach_estimates
from .window_ventilation import build_window_ventilation_estimates
from .ventilation_heat_loss import build_ventilation_heat_loss
from .retrospective_ventilation import build_retrospective_ventilation_learning
from .thermal_experiments import build_physical_model_validation, build_coupled_network_validation
from .recorder_diagnostics import (
    RECORDER_HISTORY_ANALYSIS_VERSION,
    build_recorder_failure_summary,
    audit_solar_history_metadata,
    recorder_history_cache_ttl,
)
from .history_validation import build_recorder_history_summary, build_recorder_room_response, build_preliminary_room_calibration, build_held_out_room_validation, build_house_effective_rc_calibration, build_recorder_calibration_dataset, build_recorder_event_calibration_dataset, build_multizone_response_identification, build_multizone_physical_calibration_readiness, build_ufh_slab_observability, build_thermal_input_energy_observability, build_thermal_input_room_response_alignment, build_room_level_excitation_identifiability, build_water_side_thermal_output, build_floor_thermal_output_observability, build_floor_room_heat_allocation_inference, build_floor_room_demand_lag_analysis, build_solar_room_response_analysis, build_control_event_inventory

from .identification_constants import MULTIZONE_MINIMUM_TRAIN_INTERVALS, MULTIZONE_MINIMUM_HOLDOUT_INTERVALS
from .const import (
    CONF_DEMAND_ENTITY,
    CONF_CALIBRATION_HISTORY_DAYS,
    DEFAULT_CALIBRATION_HISTORY_DAYS,
    CONF_COMFORT_TARGET_C,
    CONF_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_SOLAR_RADIATION_ENTITY,
    CONF_WEATHER_ENTITY,
    CONF_WIND_SPEED_ENTITY,
    CONF_WIND_DIRECTION_ENTITY,
    CONF_WIND_GUST_ENTITY,
    CONF_OUTDOOR_HUMIDITY_ENTITY,
    CONF_DEW_POINT_ENTITY,
    CONF_OUTDOOR_PRESSURE_ENTITY,
    CONF_ATTIC_TEMPERATURE_ENTITY,
    CONF_GROUND_TEMPERATURE_ENTITY,
    CONF_ATTIC_HUMIDITY_ENTITY,
    CONF_DELTA_T_ENTITY,
    CONF_GAS_CONSUMPTION_ENTITY,
    CONF_HEATING_GAS_ENTITY,
    CONF_DHW_GAS_ENTITY,
    CONF_ELECTRICITY_BOILER_POWER_ENTITY,
    CONF_ELECTRICITY_BOILER_ENERGY_ENTITY,
    CONF_ELECTRICITY_BOILER_ENTITY,
    CONF_GAS_ENERGY_FACTOR,
    CONF_BOILER_EFFICIENCY,
    CONF_ENVELOPE_AREA,
    CONF_AC_POWER_ENTITY,
    CONF_AC_ENERGY_ENTITY,
    CONF_AC_HEATING_COP,
    CONF_BOILER_BURNER_ENTITY,
    CONF_BOILER_MODULATION_ENTITY,
    CONF_FLOOR,
    CONF_ACH,
    CONF_PUMPS,
    CONF_ROOMS,
    CONF_TEMPERATURE_ENTITY,
    CONF_WATER_TEMPERATURE_ENTITY,
    CONF_RETURN_WATER_TEMPERATURE_ENTITY,
    CONF_WATER_FLOW_RATE_ENTITY,
    CONF_WINDOWS,
    CONF_GROUND_FLOOR_THERMAL_OUTPUT_ENTITY,
    CONF_UPSTAIRS_THERMAL_OUTPUT_ENTITY,
    CONF_WINDOW_ENTITY,
    CONF_HUMIDITY_ENTITY,
    CONF_CO2_ENTITY,
    CONF_PRESENCE_ENTITY,
    CONF_OCCUPANCY_GAIN_W,
    CONF_WINDOWS,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
RUNNING_THRESHOLD_W = 5
HISTORY_SAVE_INTERVAL_SECONDS = 60


def _state_snapshot(hass: HomeAssistant, entity_id: str | None):
    """Copy the small amount of HA state needed by background CPU analysis."""
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return None
    return SimpleNamespace(
        state=state.state,
        last_updated=state.last_updated,
        attributes=dict(state.attributes or {}),
    )
SYNC_TOLERANCE_SECONDS = 60


class HeatingIntelligenceCoordinator(DataUpdateCoordinator):
    """Collect current room, pump and global states, plus persisted pump cycles."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self._store = Store(hass, 1, f"{DOMAIN}_{entry.entry_id}_pump_history")
        self._window_event_store = Store(hass, 1, f"{DOMAIN}_{entry.entry_id}_window_events")
        self._window_events: list[dict] = []
        self._window_unsubscribe = None
        self._history: dict = {"pumps": {}, "sync_mismatch_count": 0, "last_sync_result": "unknown"}
        self._calibration_dataset_samples: list[dict] = []
        self._identification_dataset_samples: list[dict] = []
        self.ufh_flow_rates: dict[str, float] = {}
        self.ufh_circuit_state: dict[str, dict] = {}
        self._historical_validation_task = None
        self._historical_validation_schedule_pending = False
        self._historical_validation_armed = False
        self._diagnostic_payload_cache = None
        self._last_diagnostic_payload_build_at = None
        self._recorder_history_attempted = False
        self._retrospective_ventilation_cache_key = None
        self._retrospective_ventilation_cache = None
        self._humidity_ach_samples: list[dict] = []
        self._humidity_ach_last_sample_at = None
        self._stage6_gain_cache_key = None
        self._stage6_gain_cache = None
        self._physical_analysis_lock = asyncio.Lock()
        self._envelope_inventory_cache = None
        self._stage3_thermal_capacity_cache_key = None
        self._stage3_thermal_capacity_cache = None
        self._coupled_validation_cache_key = None
        self._coupled_validation_cache = None
        self._last_history_save_at = None
        self._dashboard_data_cache: dict = {}
        self._room_thermal_cache: dict = {}
        super().__init__(
            hass,
            logger=_LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=10),
        )
        # Keep entities safe during startup or a failed first refresh.
        self.data = {
            "rooms": {},
            "pumps": {},
            "water_temperature": None,
            "water_temperature_entity": None,
            "water_return_temperature": None,
            "water_return_temperature_entity": None,
            "sync": {"status": "unknown", "mismatch_count": 0},
            "daily": {},
            "floor_analysis": {},
            "efficiency": {},
            "house_assessment": {},
            "indoor_air_quality": {},
            "thermal_model": {},
            "weather": {},
            "attic_thermal": {},
            "pwm_timers": {},
        }

    def async_start_historical_validation(self, event=None) -> None:
        """Arm and schedule Recorder learning only after Home Assistant has started."""
        self._historical_validation_armed = True
        self._schedule_historical_validation(dt_util.utcnow())

    def _schedule_window_state_save(self) -> None:
        """Persist event timestamps and the bounded humidity context needed to estimate them."""
        payload = {
            "events": self._window_events[-100:],
            "humidity_samples": self._humidity_ach_samples[-300:],
        }
        self.hass.async_create_task(self._window_event_store.async_save(payload))

    def async_start_window_tracking(self) -> None:
        """Capture configured window contact transitions and persist them immediately."""
        if self._window_unsubscribe is not None:
            return
        entity_rooms = {
            str(room.get(CONF_WINDOW_ENTITY)): str(room.get("id", "unknown"))
            for room in self.entry.options.get(CONF_ROOMS, [])
            if room.get(CONF_WINDOW_ENTITY) and room.get("id")
        }
        if not entity_rooms:
            return

        @callback
        def _handle_window_change(event) -> None:
            entity_id = event.data.get("entity_id")
            room_id = entity_rooms.get(entity_id)
            if room_id is None:
                return
            old_state = event.data.get("old_state")
            new_state = event.data.get("new_state")
            if new_state is None or new_state.state in ("unknown", "unavailable"):
                return
            old_value = old_state.state if old_state is not None else None
            new_value = new_state.state
            if new_value not in ("on", "off") or old_value == new_value:
                return
            stamp = event.time_fired.isoformat()
            if new_value == "on":
                # Avoid duplicate opens if HA emits a repeated state transition.
                if any(item.get("room_id") == room_id and not item.get("closed_at") for item in self._window_events):
                    return
                self._window_events.append({
                    "room_id": room_id, "opened_at": stamp, "closed_at": None,
                    "source": "home_assistant_state_changed_event",
                })
            else:
                active = next((item for item in reversed(self._window_events)
                               if item.get("room_id") == room_id and not item.get("closed_at")), None)
                if active is None:
                    return
                active["closed_at"] = stamp
            self._window_events = self._window_events[-100:]
            self._schedule_window_state_save()

        self._window_unsubscribe = async_track_state_change_event(
            self.hass, list(entity_rooms), _handle_window_change
        )

        # Reconcile a persisted open interval with the current HA state after restart.
        for entity_id, room_id in entity_rooms.items():
            state = self.hass.states.get(entity_id)
            if state is None or state.state not in ("on", "off"):
                continue
            active = next((item for item in reversed(self._window_events)
                           if item.get("room_id") == room_id and not item.get("closed_at")), None)
            if active is not None and state.state == "off":
                active["closed_at"] = state.last_changed.isoformat()
                active["source"] = "restart_reconciled_from_current_state"
            elif active is None and state.state == "on":
                self._window_events.append({
                    "room_id": room_id,
                    "opened_at": state.last_changed.isoformat(),
                    "closed_at": None,
                    "source": "startup_seed_from_current_state",
                })
        self._schedule_window_state_save()

    async def async_shutdown(self) -> None:
        """Cancel coordinator-owned historical work before the entry unloads."""
        if self._window_unsubscribe is not None:
            self._window_unsubscribe()
            self._window_unsubscribe = None
        task = self._historical_validation_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._historical_validation_task = None

    def _get_envelope_inventory(self) -> dict:
        """Build static envelope/material topology once per config-entry lifetime."""
        if self._envelope_inventory_cache is None:
            inventory = build_envelope_conductance(dict(self.entry.options))
            inventory["material_layers"] = self.entry.options.get("envelope_layers", [])
            inventory["internal_walls"] = self.entry.options.get("internal_walls", [])
            self._envelope_inventory_cache = inventory
        return self._envelope_inventory_cache

    async def _async_apply_physical_model_experiments(
        self, snapshot: dict, validation: dict
    ) -> None:
        """Run CPU-heavy, state-independent physical modelling outside the event loop."""
        options = dict(self.entry.options)
        envelope_inventory = self._get_envelope_inventory()
        entry_id = self.entry.entry_id
        identification_samples = self._identification_dataset_samples
        boiler_energy_experiment = copy.deepcopy(
            self._history.get("boiler_energy_experiment", {})
        )
        captured_now_utc = dt_util.utcnow()
        async with self._physical_analysis_lock:
            await self.hass.async_add_executor_job(
                self._apply_physical_model_experiments,
                snapshot,
                validation,
                options,
                envelope_inventory,
                entry_id,
                identification_samples,
                boiler_energy_experiment,
                captured_now_utc,
            )

    def set_ufh_flow_rate(self, circuit_id: str, value: float) -> None:
        """Keep the manually entered flowmeter value available to analysis."""
        self.ufh_flow_rates[circuit_id] = round(max(0.0, min(6.0, float(value))), 2)

    async def async_load_history(self) -> None:
        """Restore pump history and durable window-open event state."""
        window_stored = await self._window_event_store.async_load()
        if isinstance(window_stored, dict):
            self._window_events = list(window_stored.get("events", []))[-100:]
            self._humidity_ach_samples = list(window_stored.get("humidity_samples", []))[-300:]
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._history.update(stored)
            self._history.setdefault("pumps", {})
            self._history.setdefault("sync_mismatch_count", 0)
            self._history.setdefault("last_sync_result", "unknown")
            cached_summary = self._history.get("recorder_history_summary")
            if cached_summary and cached_summary.get("analysis_schema_version") != RECORDER_HISTORY_ANALYSIS_VERSION:
                # Invalidate persisted analysis produced by older algorithms.
                # In particular, v0.23.1 changed multizone identification from
                # aligned samples to native Recorder event timestamps.
                self._history.pop("recorder_history_summary", None)
                self._history.pop("recorder_history_checked_at", None)

    async def _async_recorder_history_summary(self, now, efficiency=None):
        """Read a bounded Recorder window and process its history off the event loop."""
        last_value = self._history.get("recorder_history_checked_at")
        last_check = dt_util.parse_datetime(last_value) if last_value else None
        cached = self._history.get("recorder_history_summary")
        cache_ttl = recorder_history_cache_ttl(cached) if cached else 0
        if last_check and cached and self._recorder_history_attempted and (now - last_check).total_seconds() < cache_ttl:
            return cached

        self._recorder_history_attempted = True
        entity_ids = set()
        option_keys = (
            CONF_OUTDOOR_TEMPERATURE_ENTITY, CONF_SOLAR_RADIATION_ENTITY,
            CONF_ATTIC_TEMPERATURE_ENTITY, CONF_ATTIC_HUMIDITY_ENTITY, CONF_OUTDOOR_HUMIDITY_ENTITY,
            CONF_GAS_CONSUMPTION_ENTITY, CONF_WATER_TEMPERATURE_ENTITY,
            CONF_RETURN_WATER_TEMPERATURE_ENTITY, CONF_WATER_FLOW_RATE_ENTITY,
            CONF_GROUND_FLOOR_THERMAL_OUTPUT_ENTITY, CONF_UPSTAIRS_THERMAL_OUTPUT_ENTITY, CONF_AC_POWER_ENTITY,
            CONF_AC_ENERGY_ENTITY, CONF_BOILER_BURNER_ENTITY,
            CONF_BOILER_MODULATION_ENTITY, CONF_ELECTRICITY_BOILER_POWER_ENTITY,
            CONF_ELECTRICITY_BOILER_ENERGY_ENTITY, CONF_ELECTRICITY_BOILER_ENTITY,
        )
        for key in option_keys:
            entity_id = self.entry.options.get(key)
            if entity_id:
                entity_ids.add(entity_id)
        configured_rooms = self.entry.options.get(CONF_ROOMS, [])
        entity_registry = er.async_get(self.hass)
        recorder_rooms = []
        room_demand_entity_map = {}
        for room in configured_rooms:
            recorder_room = dict(room)
            room_id = str(room.get("id", "unknown"))
            normalized_demand_entity = entity_registry.async_get_entity_id(
                "binary_sensor", DOMAIN, f"{DOMAIN}_{room_id}_heating_demand"
            )
            recorder_room["source_demand_entity"] = room.get(CONF_DEMAND_ENTITY)
            recorder_room[CONF_DEMAND_ENTITY] = normalized_demand_entity
            if normalized_demand_entity:
                entity_ids.add(normalized_demand_entity)
            room_demand_entity_map[room_id] = {
                "source_entity": room.get(CONF_DEMAND_ENTITY),
                "canonical_entity": normalized_demand_entity,
                "history_source": (
                    "heating_intelligence_room_demand"
                    if normalized_demand_entity else "canonical_entity_not_found"
                ),
            }
            recorder_rooms.append(recorder_room)
        for room in configured_rooms:
            for key in (CONF_TEMPERATURE_ENTITY, CONF_WINDOW_ENTITY, CONF_HUMIDITY_ENTITY, CONF_CO2_ENTITY):
                entity_id = room.get(key)
                if entity_id:
                    entity_ids.add(entity_id)
        for pump in self.entry.options.get(CONF_PUMPS, []):
            for key in ("power_entity", "energy_entity"):
                entity_id = pump.get(key)
                if entity_id:
                    entity_ids.add(entity_id)
        if not entity_ids:
            return {
                "status": "no_entities_configured",
                "source": "home_assistant_recorder",
                "entity_count": 0,
                "entities_with_history": 0,
                "total_samples": 0,
                "entities": {},
                "raw_history_retained": False,
            }

        history_days = int(self.entry.options.get(CONF_CALIBRATION_HISTORY_DAYS, DEFAULT_CALIBRATION_HISTORY_DAYS))
        history_days = max(7, min(365, history_days))
        start = now - timedelta(days=history_days)
        failed_stage = "recorder_query"
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.history import get_significant_states

            recorder = get_instance(self.hass)
            history = await recorder.async_add_executor_job(
                get_significant_states,
                self.hass, start, now, sorted(entity_ids), None,
                True, False, True, True,
            )
            # Keep the broad Recorder read compact, but re-read the configured
            # irradiance entity with attributes. The primary query intentionally
            # omits attributes; without this targeted read the historical solar
            # unit disappears and valid W/m² observations are rejected.
            solar_entity = self.entry.options.get(CONF_SOLAR_RADIATION_ENTITY)
            solar_history_metadata_status = "not_configured"
            solar_history_state_count = 0
            solar_history_states_with_attributes = 0
            solar_history_states_with_unit = 0
            solar_history_unit_counts = {}
            if solar_entity:
                try:
                    solar_history = await recorder.async_add_executor_job(
                        get_significant_states,
                        self.hass, start, now, [solar_entity], None,
                        True, False, False, False,
                    )
                    solar_states = solar_history.get(solar_entity, []) or []
                    solar_audit = audit_solar_history_metadata(solar_states)
                    solar_history_metadata_status = solar_audit["history_metadata_status"]
                    solar_history_state_count = solar_audit["history_state_count"]
                    solar_history_states_with_attributes = solar_audit["history_states_with_attributes"]
                    solar_history_states_with_unit = solar_audit["history_states_with_unit"]
                    solar_history_unit_counts = solar_audit["recorder_query_unit_counts"]
                    if solar_states:
                        history[solar_entity] = solar_states
                except Exception as err:
                    solar_history_metadata_status = "query_failed"
                    _LOGGER.warning(
                        "Unable to retrieve solar irradiance Recorder attributes: %s", err
                    )
            failed_stage = "history_processing"

            options = dict(self.entry.options)
            captured_solar_state = _state_snapshot(self.hass, options.get(CONF_SOLAR_RADIATION_ENTITY))
            captured_ground_state = _state_snapshot(self.hass, options.get(CONF_GROUND_TEMPERATURE_ENTITY))
            captured_ac_state = _state_snapshot(self.hass, options.get(CONF_AC_POWER_ENTITY))

            def _process_history():
                calibration_dataset_samples = []
                identification_samples = []
                summary = None
                summary = build_recorder_history_summary(history, start, now)
                summary["requested_history_days"] = history_days
                summary["control_event_resolution"] = "native_recorder_timestamps"
                summary["control_event_note"] = ("State changes retain their original Recorder timestamps; "
                    "they are not downsampled to the 30-minute thermal-model cadence. "
                    "Use the raw event timestamps to reconstruct PWM pulse timing.")
                summary["room_demand_entity_map"] = room_demand_entity_map
                control_entity_roles = {}
                for room in recorder_rooms:
                    demand_entity = room.get(CONF_DEMAND_ENTITY)
                    if demand_entity:
                        control_entity_roles.setdefault(demand_entity, []).append(
                            f"room:{room.get('id', 'unknown')}:demand"
                        )
                burner_entity = options.get(CONF_BOILER_BURNER_ENTITY)
                if burner_entity:
                    control_entity_roles.setdefault(burner_entity, []).append("boiler:burner")
                summary["control_event_inventory"] = build_control_event_inventory(
                    history, control_entity_roles
                )
                calibration_channels = {
                    "outdoor_temperature": options.get(CONF_OUTDOOR_TEMPERATURE_ENTITY),
                    "solar_radiation": options.get(CONF_SOLAR_RADIATION_ENTITY),
                    "attic_temperature": options.get(CONF_ATTIC_TEMPERATURE_ENTITY),
                    "ground_temperature": options.get(CONF_GROUND_TEMPERATURE_ENTITY),
                    "attic_humidity": options.get(CONF_ATTIC_HUMIDITY_ENTITY),
                    "outdoor_humidity": options.get(CONF_OUTDOOR_HUMIDITY_ENTITY),
                    "gas_consumption": options.get(CONF_GAS_CONSUMPTION_ENTITY),
                    "boiler_power": options.get(CONF_ELECTRICITY_BOILER_POWER_ENTITY),
                    "boiler_energy": options.get(CONF_ELECTRICITY_BOILER_ENERGY_ENTITY) or options.get(CONF_ELECTRICITY_BOILER_ENTITY),
                    "ac_power": options.get(CONF_AC_POWER_ENTITY),
                    "ac_energy": options.get(CONF_AC_ENERGY_ENTITY),
                    "water_supply_temperature": options.get(CONF_WATER_TEMPERATURE_ENTITY),
                    "water_return_temperature": options.get(CONF_RETURN_WATER_TEMPERATURE_ENTITY),
                    "water_flow_rate": options.get(CONF_WATER_FLOW_RATE_ENTITY),
                    "ground_floor_thermal_output": options.get(CONF_GROUND_FLOOR_THERMAL_OUTPUT_ENTITY),
                    "upstairs_thermal_output": options.get(CONF_UPSTAIRS_THERMAL_OUTPUT_ENTITY),
                    "boiler_burner": options.get(CONF_BOILER_BURNER_ENTITY),
                    "boiler_modulation": options.get(CONF_BOILER_MODULATION_ENTITY),
                }
                for pump in options.get(CONF_PUMPS, []):
                    pump_id = pump.get("id", "pump")
                    calibration_channels[f"pump:{pump_id}:power"] = pump.get("power_entity")
                    calibration_channels[f"pump:{pump_id}:energy"] = pump.get("energy_entity")
                aligned_dataset = build_recorder_calibration_dataset(
                    history, recorder_rooms, calibration_channels, start, now,
                    interval_minutes=30, max_age_minutes=45, include_samples=True,
                )
                calibration_dataset_samples = aligned_dataset.pop("samples", [])
                summary["calibration_dataset"] = aligned_dataset
                summary["thermal_storage_response_analysis"] = build_thermal_storage_response_analysis(
                    calibration_dataset_samples,
                    recorder_rooms,
                    options.get(CONF_PUMPS, []),
                    interval_minutes=30,
                    max_age_minutes=45,
                    ac_active_threshold_w=20.0,
                    pump_off_threshold_w=5.0,
                    minimum_period_samples=4,
                )
                summary["room_level_excitation_identifiability"] = build_room_level_excitation_identifiability(
                    calibration_dataset_samples, recorder_rooms, interval_minutes=30, minimum_mode_intervals=4,
                )
                summary["thermal_input_room_response_alignment"] = build_thermal_input_room_response_alignment(
                    calibration_dataset_samples, recorder_rooms, interval_minutes=30, max_age_minutes=45,
                )
                summary["thermal_input_energy_observability"] = build_thermal_input_energy_observability(
                    calibration_dataset_samples, interval_minutes=30, max_age_minutes=45,
                )
                summary["solar_room_response_analysis"] = build_solar_room_response_analysis(
                    calibration_dataset_samples, recorder_rooms,
                    interval_minutes=30, max_age_minutes=45,
                    maximum_lag_intervals=4, minimum_pairs=32,
                )
                summary["solar_internal_gain_diagnostics"] = build_gain_diagnostics(
                    calibration_dataset_samples,
                    recorder_rooms,
                    options.get("house_assessment", {}),
                )
                summary["floor_thermal_output_observability"] = build_floor_thermal_output_observability(
                    calibration_dataset_samples, interval_minutes=30, max_age_minutes=45,
                )
                summary["floor_room_heat_allocation_inference"] = build_floor_room_heat_allocation_inference(
                    calibration_dataset_samples, recorder_rooms,
                    interval_minutes=30, max_age_minutes=45, minimum_intervals=24,
                )
                summary["floor_room_demand_lag_analysis"] = build_floor_room_demand_lag_analysis(
                    calibration_dataset_samples, recorder_rooms,
                    interval_minutes=30, max_age_minutes=45,
                    maximum_lag_intervals=4, minimum_pairs=20,
                )
                summary["water_side_thermal_output"] = build_water_side_thermal_output(
                    calibration_dataset_samples, interval_minutes=30, max_age_minutes=45,
                )
                summary["ufh_slab_observability"] = build_ufh_slab_observability(
                    calibration_dataset_samples, recorder_rooms, interval_minutes=30,
                )
                # Identification uses native Recorder event timestamps, not a
                # synthetic 10-minute grid. Each room contributes its own actual
                # temperature observations; missing temperatures in other rooms
                # do not invalidate the target room.
                identification_dataset = build_recorder_event_calibration_dataset(
                    history, recorder_rooms, calibration_channels, start, now,
                    max_age_minutes=90, include_samples=True,
                )
                identification_samples = identification_dataset.pop("samples", [])
                summary["multizone_identification_dataset"] = identification_dataset
                # Core physical identification and water-side integration use native
                # Recorder events. The legacy cadence dataset remains for descriptive
                # diagnostics only; it is not the physical-model source of truth.
                summary["water_side_thermal_output"] = build_water_side_thermal_output(
                    identification_samples, max_age_minutes=45, max_gap_minutes=90,
                )
                summary["solar_internal_gain_diagnostics"] = build_gain_diagnostics(
                    identification_samples, recorder_rooms,
                    options.get("house_assessment", {}),
                )
                solar_entity = options.get(CONF_SOLAR_RADIATION_ENTITY)
                solar_state = captured_solar_state
                solar_age_minutes = (
                    max(0.0, (now - solar_state.last_updated).total_seconds() / 60)
                    if solar_state else None
                )
                summary["solar_radiation_source_audit"] = {
                    "entity_id": solar_entity,
                    "current_state": solar_state.state if solar_state else None,
                    "unit_of_measurement": solar_state.attributes.get("unit_of_measurement") if solar_state else None,
                    "last_updated": solar_state.last_updated.isoformat() if solar_state else None,
                    "current_age_minutes": round(solar_age_minutes, 2) if solar_age_minutes is not None else None,
                    "current_fresh_within_90_minutes": solar_age_minutes is not None and solar_age_minutes <= 90,
                    "history_metadata_status": solar_history_metadata_status,
                    "history_state_count": solar_history_state_count,
                    "history_states_with_attributes": solar_history_states_with_attributes,
                    "history_states_with_unit": solar_history_states_with_unit,
                    "recorder_query_unit_counts": solar_history_unit_counts,
                    "history_unit_counts": identification_dataset.get("solar_radiation_measurement_audit", {}).get("observed_unit_counts", {}),
                    "history_fresh_supported_samples": identification_dataset.get("solar_radiation_measurement_audit", {}).get("fresh_supported_unit_samples", 0),
                    "history_stale_samples": identification_dataset.get("solar_radiation_measurement_audit", {}).get("stale_samples", 0),
                    "history_missing_unit_samples": identification_dataset.get("solar_radiation_measurement_audit", {}).get("missing_unit_samples", 0),
                    "history_unsupported_unit_samples": identification_dataset.get("solar_radiation_measurement_audit", {}).get("unsupported_or_invalid_unit_samples", 0),
                    "normalization_policy": "only explicitly unit-labelled global irradiance is converted to W/m2; it remains a covariate, not façade irradiance",
                }
                ground_temperature_c = 12.0
                ground_temperature_source = "default_12_c_prior"
                ground_entity_id = options.get(CONF_GROUND_TEMPERATURE_ENTITY)
                ground_state = captured_ground_state
                if ground_state is not None:
                    try:
                        configured_ground_temperature = float(ground_state.state)
                        if math.isfinite(configured_ground_temperature):
                            ground_temperature_c = configured_ground_temperature
                            ground_temperature_source = "configured_ground_temperature_entity"
                    except (TypeError, ValueError):
                        pass
                envelope_inventory = build_envelope_conductance(options)
                response_identification = build_multizone_response_identification(
                    identification_samples,
                    recorder_rooms,
                    interval_minutes=30,
                    train_fraction=0.7,
                    minimum_train_intervals=MULTIZONE_MINIMUM_TRAIN_INTERVALS,
                    minimum_holdout_intervals=MULTIZONE_MINIMUM_HOLDOUT_INTERVALS,
                    require_ac_power=bool(options.get(CONF_AC_POWER_ENTITY)),
                    require_boiler_burner_off=False,
                    require_boiler_modulation_zero=False,
                    max_age_minutes=90,
                    max_interval_minutes=120,
                    room_connections=(options.get("house_assessment", {}) or {}).get("room_connections", []),
                    post_demand_off_holdoff_hours=6.0,
                    ground_temperature_c=ground_temperature_c,
                    boundary_conductances_by_room={
                        room_id: {
                            **(room_data.get("conductance_by_boundary_w_per_k") or {}),
                            **{
                                "adjacent:" + str(link.get("to_room") if str(link.get("from_room")) == str(room_id) else link.get("from_room")): float(link.get("conductance_w_per_k"))
                                for link in (options.get("house_assessment", {}) or {}).get("room_connections", [])
                                if str(room_id) in {str(link.get("from_room")), str(link.get("to_room"))}
                                and link.get("conductance_w_per_k") is not None
                            },
                        }
                        for room_id, room_data in (envelope_inventory.get("rooms") or {}).items()
                    },
                    include_ground_prior_in_physical_fit=bool(ground_entity_id and ground_temperature_source == "configured_ground_temperature_entity"),
                )
                # Make the actual input path auditable. This is deliberately
                # distinct from the legacy fixed-cadence calibration dataset used
                # by the other historical diagnostics.
                response_identification["input_dataset"] = {
                    "source": identification_dataset.get("source"),
                    "sampling_method": identification_dataset.get("sampling_method"),
                    "cadence_minutes": identification_dataset.get("cadence_minutes"),
                    "event_sample_count": identification_dataset.get("event_sample_count", 0),
                    "samples_passed_to_fitter": len(identification_samples),
                    "room_temperature_event_counts": identification_dataset.get(
                        "room_temperature_event_counts", {}
                    ),
                    "room_temperature_synchronized_sample_counts": identification_dataset.get(
                        "room_temperature_synchronized_sample_counts", {}
                    ),
                    "room_core_eligible_sample_counts": identification_dataset.get(
                        "room_core_eligible_sample_counts", {}
                    ),
                    "core_eligible_sample_count": identification_dataset.get("core_eligible_sample_count", 0),
                    "complete_room_state_sample_count": identification_dataset.get("complete_room_state_sample_count", 0),
                }
                response_identification["ground_temperature_source"] = ground_temperature_source
                response_identification["ground_temperature_entity_id"] = ground_entity_id
                summary["multizone_response_identification"] = response_identification
                # Use the same explicit surface inventory as Thermal Readiness.
                # Complete outdoor windows contribute valid UA alongside opaque walls.
                absolute_anchor_rooms = build_absolute_anchor_rooms(
                    recorder_rooms, envelope_inventory,
                )
                summary["absolute_parameter_identification"] = identify_absolute_room_parameters(
                    summary["multizone_response_identification"],
                    absolute_anchor_rooms,
                )
                summary["stage6_gain_model"] = build_stage6_gain_model(
                    identification_samples,
                    absolute_anchor_rooms,
                    summary["absolute_parameter_identification"],
                    require_ac_power=bool(options.get(CONF_AC_POWER_ENTITY)),
                )
                summary["multi_zone_historical_replay"] = build_multizone_historical_replay(
                    identification_samples,
                    recorder_rooms,
                    summary["multizone_response_identification"],
                    interval_minutes=30,
                    max_age_minutes=45,
                    require_ac_power=bool(options.get(CONF_AC_POWER_ENTITY)),
                    require_boiler_burner_off=bool(options.get(CONF_BOILER_BURNER_ENTITY)),
                    require_boiler_modulation_zero=bool(options.get(CONF_BOILER_MODULATION_ENTITY)),
                )
                # Physical validation is based only on chronological Recorder samples.
                summary["physical_model_validation"] = build_physical_model_validation(
                    calibration_dataset_samples, absolute_anchor_rooms,
                    summary["absolute_parameter_identification"],
                )
                ac_power_entity = options.get(CONF_AC_POWER_ENTITY)
                ac_state = captured_ac_state
                ac_unit = (ac_state.attributes.get("unit_of_measurement") or "") if ac_state else ""
                ac_scale = {"kW": 1000.0, "MW": 1_000_000.0, "mW": 0.001}.get(ac_unit.strip(), 1.0)
                summary["room_response"] = build_recorder_room_response(
                    history, recorder_rooms, ac_power_entity, ac_scale,
                )
                outdoor_entity = options.get(CONF_OUTDOOR_TEMPERATURE_ENTITY)
                summary["preliminary_calibration"] = build_preliminary_room_calibration(
                    history, recorder_rooms, outdoor_entity,
                )
                summary["held_out_validation"] = build_held_out_room_validation(
                    history, recorder_rooms, outdoor_entity,
                )
                efficiency = efficiency or {}
                house_u = _as_float(efficiency.get("heat_loss_u_value_7d"))
                envelope_area = _as_float(efficiency.get("thermal_model_envelope_area_m2"))
                house_heat_loss = house_u * envelope_area if house_u and envelope_area else None
                h_sensitivity = (
                    (efficiency.get("heat_loss_assumption_sensitivity_30d") or {}).get("heat_loss_coefficient_range_w_k")
                    or (efficiency.get("heat_loss_assumption_sensitivity_7d") or {}).get("heat_loss_coefficient_range_w_k")
                )
                summary["house_effective_rc_calibration"] = build_house_effective_rc_calibration(
                    history, recorder_rooms, outdoor_entity, house_heat_loss,
                    options.get(CONF_SOLAR_RADIATION_ENTITY),
                    heat_loss_sensitivity_range_w_k=h_sensitivity,
                )
                summary["multizone_physical_calibration_readiness"] = build_multizone_physical_calibration_readiness(
                    calibration_dataset_samples,
                    recorder_rooms,
                    summary["multizone_response_identification"],
                    summary["thermal_input_energy_observability"],
                    summary["ufh_slab_observability"],
                    summary["water_side_thermal_output"],
                    summary["house_effective_rc_calibration"],
                    summary["floor_thermal_output_observability"],
                    summary["floor_room_heat_allocation_inference"],
                    summary["floor_room_demand_lag_analysis"],
                    summary["solar_room_response_analysis"],
                )
    
                return summary, calibration_dataset_samples, identification_samples

            failed_stage = "history_processing"
            summary, calibration_samples, identification_samples = await self.hass.async_add_executor_job(
                _process_history
            )
            self._calibration_dataset_samples = calibration_samples
            self._identification_dataset_samples = identification_samples
        except Exception as err:
            _LOGGER.exception(
                "Recorder thermal validation failed during %s",
                failed_stage,
            )
            summary = build_recorder_failure_summary(
                failed_stage=failed_stage,
                error=err,
                entity_count=len(entity_ids),
                history_days=history_days,
                attempted_at=now.isoformat(),
            )
            self._calibration_dataset_samples = []
            self._identification_dataset_samples = []

        summary["analysis_schema_version"] = RECORDER_HISTORY_ANALYSIS_VERSION
        self._history["recorder_history_checked_at"] = now.isoformat()
        self._history["recorder_history_summary"] = summary
        return summary

    def _apply_physical_model_experiments(
        self,
        snapshot: dict,
        validation: dict,
        options: dict,
        envelope_inventory: dict,
        entry_id: str,
        identification_samples: list[dict],
        boiler_energy_experiment: dict,
        now_utc,
    ) -> None:
        """Expose physical experiments using only captured non-HA data."""
        snapshot["entry_id"] = entry_id
        absolute_parameters = validation.get("absolute_parameter_identification") or {}
        configured_rooms = [
            {
                **room,
                "floor_finish_zones": [
                    zone for zone in options.get("floor_finish_zones", [])
                    if zone.get("room_id") == room.get("id")
                ],
            }
            for room in options.get(CONF_ROOMS, [])
        ]
        current_room_snapshot = {
            room_id: {"temperature": room_data.get("temperature")}
            for room_id, room_data in (snapshot.get("rooms") or {}).items()
        }
        outdoor = (snapshot.get("weather") or {}).get("outdoor_temperature")
        if isinstance(outdoor, dict):
            outdoor = outdoor.get("value")

        physical_validation = validation.get("physical_model_validation")
        if not isinstance(physical_validation, dict):
            physical_validation = {
                "status": "awaiting_recorder_history_refresh",
                "rooms_scored": 0,
                "rooms_configured": len(configured_rooms),
                "rooms": {},
                "note": "A Recorder history pass is required to calculate chronological one-step scores.",
            }
        snapshot["physical_model_validation"] = physical_validation
        snapshot["multizone_identification_dataset"] = validation.get("multizone_identification_dataset", {})
        snapshot["multizone_response_identification"] = validation.get("multizone_response_identification", {})
        snapshot["absolute_parameter_identification"] = absolute_parameters
        snapshot["stage6_gain_model"] = validation.get("stage6_gain_model", {})
        envelope_inventory = envelope_inventory
        absolute_anchor_rooms = build_absolute_anchor_rooms(configured_rooms, envelope_inventory)
        snapshot["solar_radiation_source_audit"] = validation.get("solar_radiation_source_audit", {})
        snapshot["solar_internal_gain_diagnostics"] = validation.get("solar_internal_gain_diagnostics", {})
        stage3_cache_key = (
            id(validation.get("multizone_response_identification")),
            id(envelope_inventory),
        )
        if stage3_cache_key != self._stage3_thermal_capacity_cache_key:
            self._stage3_thermal_capacity_cache = build_stage3_thermal_capacity(
                validation.get("multizone_response_identification", {}),
                absolute_anchor_rooms,
                envelope_inventory,
            )
            self._stage3_thermal_capacity_cache_key = stage3_cache_key
        snapshot["stage3_thermal_capacity"] = self._stage3_thermal_capacity_cache
        # Refresh Stage 5 with Recorder-derived measured water-side evidence.
        # This is system-side input only, never a room-level heat allocation.
        configured_rooms_with_finishes = [
            {
                **room,
                "floor_finish_zones": [
                    zone for zone in options.get("floor_finish_zones", [])
                    if zone.get("room_id") == room.get("id")
                ],
            }
            for room in configured_rooms
        ]
        # The 10-second live coordinator already publishes a fresh Stage 5
        # model. Reuse it here rather than rebuilding the same screed/finish
        # material capacities and circuit allocation a second time.
        if not isinstance(snapshot.get("stage5_ufh_slab_model"), dict):
            snapshot["stage5_ufh_slab_model"] = build_stage5_ufh_slab_model(
                configured_rooms_with_finishes,
                options.get("ufh_circuits", []),
                snapshot.get("ufh_hydraulics", {}),
                boiler_energy_experiment,
                snapshot.get("water_temperature"),
                validation.get("water_side_thermal_output", {}),
            )
        # Native Recorder event samples are intentionally held in memory only.
        # After a restart, the cached Recorder summary can still contain a valid
        # Stage 6 result while this private list is empty. Do not overwrite that
        # result with an empty recomputation that looks like zero eligible and
        # zero rejected intervals.
        if identification_samples:
            stage6_samples = identification_samples
            stage5_transfer_status = (
                snapshot.get("stage5_ufh_slab_model") or {}
            ).get("transfer_identification_status")
            stage6_cache_key = (
                id(stage6_samples),
                len(stage6_samples),
                stage6_samples[0].get("timestamp") if stage6_samples else None,
                stage6_samples[-1].get("timestamp") if stage6_samples else None,
                id(validation.get("absolute_parameter_identification")),
                tuple(
                    (
                        str(room.get("id", "unknown")),
                        _as_float(room.get("envelope_conductance_w_per_k")),
                        bool(room.get("window_entity")),
                    )
                    for room in absolute_anchor_rooms
                ),
                stage5_transfer_status,
                bool(options.get(CONF_AC_POWER_ENTITY)),
                bool(options.get(CONF_BOILER_BURNER_ENTITY)),
                bool(options.get(CONF_BOILER_MODULATION_ENTITY)),
                bool(options.get(CONF_PUMPS)),
            )
            if stage6_cache_key != self._stage6_gain_cache_key:
                self._stage6_gain_cache = build_stage6_gain_model(
                    stage6_samples,
                    absolute_anchor_rooms,
                    absolute_parameters,
                    require_ac_power=bool(options.get(CONF_AC_POWER_ENTITY)),
                    stage5_model={
                        "transfer_identification_status": stage5_transfer_status,
                    },
                    require_boiler_burner_off=bool(options.get(CONF_BOILER_BURNER_ENTITY)),
                    require_boiler_modulation_zero=bool(options.get(CONF_BOILER_MODULATION_ENTITY)),
                    require_pump_telemetry=bool(options.get(CONF_PUMPS)),
                )
                self._stage6_gain_cache_key = stage6_cache_key
            snapshot["stage6_gain_model"] = self._stage6_gain_cache
        elif isinstance(validation.get("stage6_gain_model"), dict) and validation.get("stage6_gain_model"):
            snapshot["stage6_gain_model"] = validation["stage6_gain_model"]
        else:
            snapshot["stage6_gain_model"] = {
                "status": "awaiting_native_recorder_samples",
                "stage": 6,
                "native_event_samples_received": 0,
                "rooms": {},
                "note": "No in-memory native Recorder event samples are available yet; waiting for the background Recorder refresh.",
            }
        diagnostic_keys = (
            "status", "failed_stage", "exception_type", "exception_message",
            "attempted_at", "requested_history_days", "entity_count",
            "entities_with_history", "total_samples", "retry_after_seconds", "note",
        )
        snapshot["recorder_diagnostics"] = {
            key: validation[key] for key in diagnostic_keys if key in validation
        }
        multi_zone = (
            (snapshot.get("thermal_model") or {}).get("multi_zone") or {}
        )
        room_heat_inputs_w = {}
        for floor in ((snapshot.get("stage5_ufh_slab_model") or {}).get("floors") or {}).values():
            room_heat_inputs_w.update(floor.get("allocated_room_power_w") or {})
        coupled_samples = identification_samples or []
        if coupled_samples:
            sample_fingerprint = (
                id(coupled_samples),
                len(coupled_samples),
                coupled_samples[0].get("timestamp"),
                coupled_samples[-1].get("timestamp"),
            )
            parameter_fingerprint = tuple(sorted(
                (
                    str(room_id),
                    _as_float((fit or {}).get("effective_room_capacity_wh_per_k")),
                    _as_float((fit or {}).get("envelope_anchor_w_per_k")),
                    (fit or {}).get("capacity_estimate_quality"),
                )
                for room_id, fit in (absolute_parameters.get("rooms") or {}).items()
            ))
            room_fingerprint = tuple(
                (
                    str(room.get("id", "unknown")),
                    _as_float(room.get("envelope_conductance_w_per_k")),
                    bool(room.get("window_entity")),
                )
                for room in absolute_anchor_rooms
            )
            topology_fingerprint = (
                tuple(
                    (
                        str(link.get("from")),
                        str(link.get("to")),
                        _as_float(link.get("conductance_w_per_k")),
                        str(link.get("path")),
                    )
                    for link in (multi_zone.get("configured_connections") or [])
                ),
                tuple(
                    (
                        str(link.get("from")),
                        _as_float(link.get("conductance_w_per_k")),
                    )
                    for link in (multi_zone.get("ventilation_paths") or [])
                ),
            )
            eligibility_fingerprint = (
                bool(options.get(CONF_SOLAR_RADIATION_ENTITY)),
                bool(options.get(CONF_AC_POWER_ENTITY)),
                bool(options.get(CONF_BOILER_BURNER_ENTITY)),
                bool(options.get(CONF_BOILER_MODULATION_ENTITY)),
                bool(options.get(CONF_PUMPS)),
            )
            coupled_cache_key = (
                sample_fingerprint,
                parameter_fingerprint,
                room_fingerprint,
                topology_fingerprint,
                eligibility_fingerprint,
                id(validation.get("water_side_thermal_output")),
                (snapshot.get("stage5_ufh_slab_model") or {}).get("transfer_identification_status"),
            )
            if coupled_cache_key != self._coupled_validation_cache_key:
                self._coupled_validation_cache = build_coupled_network_validation(
                    coupled_samples,
                    absolute_anchor_rooms,
                    absolute_parameters,
                    multi_zone,
                    stage5_model=snapshot.get("stage5_ufh_slab_model"),
                    water_side_output=validation.get("water_side_thermal_output"),
                    require_solar_radiation=eligibility_fingerprint[0],
                    require_ac_power=eligibility_fingerprint[1],
                    require_boiler_burner_off=eligibility_fingerprint[2],
                    require_boiler_modulation_zero=eligibility_fingerprint[3],
                    require_pump_telemetry=eligibility_fingerprint[4],
                )
                self._coupled_validation_cache_key = coupled_cache_key
            # The native-event result remains authoritative, even when it
            # withholds scores. Do not fall back to fixed-cadence RC validation.
            physical_validation = self._coupled_validation_cache
            snapshot["physical_model_validation"] = physical_validation
        outdoor_humidity = (snapshot.get("weather") or {}).get("outdoor_humidity")
        if isinstance(outdoor_humidity, dict):
            outdoor_humidity = outdoor_humidity.get("value")
        retrospective_samples = identification_samples or []
        room_analysis_fingerprint = tuple(
            (
                str(room.get("id", "unknown")),
                str(room.get("name") or room.get("id") or "unknown"),
                _as_float(room.get("volume_m3")),
            )
            for room in configured_rooms
        )
        sample_fingerprint = (
            id(identification_samples),
            len(retrospective_samples),
            retrospective_samples[0].get("timestamp") if retrospective_samples else None,
            retrospective_samples[-1].get("timestamp") if retrospective_samples else None,
        )
        outdoor_temperature = _as_float(outdoor)
        outdoor_humidity = _as_float(outdoor_humidity)
        weather_fingerprint = (
            round(outdoor_temperature, 2) if outdoor_temperature is not None else None,
            round(outdoor_humidity, 2) if outdoor_humidity is not None else None,
        )

        # Recorder-backed ventilation analysis is cached independently of the
        # live coordinator cadence.
        recorder_learning_cache_key = (
            sample_fingerprint,
            room_analysis_fingerprint,
            weather_fingerprint,
        )
        if recorder_learning_cache_key != self._recorder_learning_cache_key:
            self._recorder_learning_cache = build_ventilation_learning(
                retrospective_samples,
                configured_rooms,
                outdoor_temperature_c=outdoor_temperature,
                outdoor_humidity_percent=outdoor_humidity,
                current_room_temperatures={},
            )
            self._recorder_learning_cache_key = recorder_learning_cache_key

        legacy_ventilation = copy.deepcopy(self._recorder_learning_cache or {})
        for room in configured_rooms:
            room_id = str(room.get("id", "unknown"))
            room_result = (legacy_ventilation.get("rooms") or {}).get(room_id)
            if not isinstance(room_result, dict):
                continue
            ach = _as_float(room_result.get("ach_estimate"))
            volume = _as_float(room_result.get("volume_m3"))
            live_room = (snapshot.get("rooms") or {}).get(room_id) or {}
            room_temperature = _as_float(live_room.get("temperature"))
            delta_t = (
                room_temperature - outdoor_temperature
                if room_temperature is not None and outdoor_temperature is not None
                else None
            )
            room_result["sensible_ventilation_heat_loss_w"] = (
                round(0.333 * ach * volume * delta_t, 1)
                if ach is not None and volume is not None and volume > 0
                and delta_t is not None and delta_t > 0
                else None
            )

        retrospective_cache_key = (
            sample_fingerprint,
            room_analysis_fingerprint,
            weather_fingerprint[0],
        )
        if retrospective_cache_key != self._retrospective_ventilation_cache_key:
            self._retrospective_ventilation_cache = build_retrospective_ventilation_learning(
                retrospective_samples,
                configured_rooms,
                outdoor_temperature_c=outdoor_temperature,
            )
            self._retrospective_ventilation_cache_key = retrospective_cache_key
        snapshot["ventilation_learning"] = dict(self._retrospective_ventilation_cache or {})
        snapshot["ventilation_learning"]["legacy_interval_analysis"] = legacy_ventilation
    async def _async_refresh_historical_validation(self) -> None:
        """Run expensive Recorder analysis after live data is already available."""
        try:
            now = dt_util.utcnow()
            current = dict(self.data or {})
            validation = await self._async_recorder_history_summary(
                now, current.get("efficiency", {})
            )
            await self._store.async_save(self._history)

            # Merge into the latest live snapshot, preserving newer sensor readings.
            current = dict(self.data or {})
            thermal_model = dict(current.get("thermal_model") or {})
            identification = validation.get("multizone_response_identification", {})
            learning_state = build_validated_learning_state(
                self._history.get("validated_calibration_learning"),
                identification,
                self._history.get("recorder_history_checked_at") or now.isoformat(),
            )
            self._history["validated_calibration_learning"] = learning_state
            thermal_model["validated_learning"] = validated_learning_diagnostics(learning_state)
            thermal_model["historical_validation"] = {
                **validation,
                "validated_learning": thermal_model["validated_learning"],
            }

            house_profile = dict(self.entry.options.get("house_assessment", {}))
            house_profile["house_effective_rc_calibration"] = validation.get(
                "house_effective_rc_calibration", {}
            )
            efficiency = current.get("efficiency") or {}
            heat_loss_u = _as_float(efficiency.get("heat_loss_u_value_7d"))
            envelope_area = _as_float(efficiency.get("thermal_model_envelope_area_m2"))
            thermal_model["multi_zone"] = await self.hass.async_add_executor_job(
                build_multizone_observation_model,
                current.get("rooms", {}),
                current.get("weather", {}),
                current.get("attic_thermal", {}),
                house_profile,
                {
                    "water_temperature": current.get("water_temperature"),
                    "water_return_temperature": current.get("water_return_temperature"),
                    "boiler_context": current.get("boiler_context", {}),
                    "pumps": current.get("pumps", {}),
                    "ground": current.get("ground_temperature_model", {}),
                    "ufh_slab_observability": validation.get("ufh_slab_observability", {}),
                    "stage5_ufh_slab_model": current.get("stage5_ufh_slab_model", {}),
                    "house_heat_loss_coefficient_w_k": (
                        heat_loss_u * envelope_area
                        if heat_loss_u is not None and envelope_area is not None else None
                    ),
                },
                self.entry.options.get("ufh_circuits", []),
                self._get_envelope_inventory(),
            )
            current["thermal_model"] = thermal_model
            self.async_set_updated_data(current)
            await self._store.async_save(self._history)
        except Exception:
            _LOGGER.exception("Background Recorder thermal validation failed")
        finally:
            self._historical_validation_task = None

    def _schedule_historical_validation(self, now) -> None:
        """Queue history scheduling onto Home Assistant's event-loop thread."""
        if self._historical_validation_schedule_pending:
            return
        self._historical_validation_schedule_pending = True
        self.hass.add_job(self._schedule_historical_validation_on_loop, now)

    @callback
    def _schedule_historical_validation_on_loop(self, now) -> None:
        """Start one background history pass on Home Assistant's event loop."""
        self._historical_validation_schedule_pending = False
        last_value = self._history.get("recorder_history_checked_at")
        last_check = dt_util.parse_datetime(last_value) if last_value else None
        cached = self._history.get("recorder_history_summary")
        cache_ttl = recorder_history_cache_ttl(cached) if cached else 0
        fresh = bool(
            last_check and cached
            and (now - last_check).total_seconds() < cache_ttl
        )
        if (
            self._historical_validation_armed
            and not fresh
            and self._historical_validation_task is None
        ):
            self._historical_validation_task = self.hass.async_create_task(
                self._async_refresh_historical_validation()
            )

    async def _async_update_data(self):
        """Return a snapshot and update pump cycle accounting on state transitions."""
        update_started = time.perf_counter()
        stage_started = update_started
        stage_timings = {}

        def finish_stage(name):
            nonlocal stage_started
            stage_timings[name] = time.perf_counter() - stage_started
            stage_started = time.perf_counter()

        now = dt_util.utcnow()
        local_date = dt_util.now().date().isoformat()
        last_update = self._history.get("last_update")
        try:
            previous_update = (
                dt_util.parse_datetime(last_update)
                if isinstance(last_update, str) and last_update
                else None
            )
        except (TypeError, ValueError):
            _LOGGER.warning("Ignoring invalid stored last_update timestamp: %r", last_update)
            previous_update = None
        elapsed = (now - previous_update).total_seconds() if previous_update else 0.0
        continuity_gap = previous_update is None or elapsed < 0 or elapsed > 90
        if continuity_gap:
            elapsed = 0.0
        now_local = dt_util.now()
        interval_start_local = (
            dt_util.as_local(previous_update)
            if previous_update is not None and elapsed > 0
            else now_local
        )
        self._history["last_update"] = now.isoformat()
        daily = self._history.setdefault("daily", {})
        if daily.get("date") != local_date:
            daily.clear()
            daily.update({"date": local_date})
            for item in self._history.setdefault("pumps", {}).values():
                item["daily_runtime_seconds"] = 0.0
                item["daily_cycle_count"] = 0
                item["daily_energy_kwh"] = 0.0
        result = {
            "rooms": {},
            "pumps": {},
            "water_temperature": None,
            "water_temperature_entity": None,
            "efficiency": {},
            "weather": {},
            "attic_thermal": {},
        }
        water_entity = self.entry.options.get(CONF_WATER_TEMPERATURE_ENTITY)
        if water_entity:
            state = self.hass.states.get(water_entity)
            result["water_temperature_entity"] = water_entity
            result["water_temperature"] = _as_float(state.state) if state else None
        return_entity = self.entry.options.get(CONF_RETURN_WATER_TEMPERATURE_ENTITY)
        if return_entity:
            return_state = self.hass.states.get(return_entity)
            result["water_return_temperature_entity"] = return_entity
            result["water_return_temperature"] = _as_float(return_state.state) if return_state else None

        configured_pumps = self.entry.options.get(CONF_PUMPS, [])
        changed = False
        for pump in configured_pumps:
            pump_id = pump["id"]
            power_state = self.hass.states.get(pump["power_entity"])
            energy_state = self.hass.states.get(pump["energy_entity"])
            power = _as_float(power_state.state) if power_state else None
            energy = _as_float(energy_state.state) if energy_state else None
            history = self._history.setdefault("pumps", {}).setdefault(pump_id, {
                "running": False,
                "cycle_count": 0,
                "total_runtime_seconds": 0.0,
                "cycle_start": None,
                "last_cycle_start": None,
                "last_cycle_duration_seconds": None,
                "daily_runtime_seconds": 0.0,
                "daily_cycle_count": 0,
                "daily_energy_kwh": 0.0,
                "last_energy_reading": None,
            })
            for key, default in (("daily_runtime_seconds", 0.0), ("daily_cycle_count", 0), ("daily_energy_kwh", 0.0), ("last_energy_reading", None)):
                history.setdefault(key, default)
            observed_running = None if power is None else power > RUNNING_THRESHOLD_W
            was_running = bool(history.get("running", False))

            if observed_running is True and not was_running:
                history["running"] = True
                history["cycle_start"] = now.isoformat()
                history["last_cycle_start"] = now.isoformat()
                # The 25-minute manifold countdown is owned by the coordinator,
                # not the Lovelace card, so it continues while no dashboard is open.
                history["pwm_timer_next_at"] = start_deadline(now).isoformat()
                history["cycle_count"] = int(history.get("cycle_count", 0)) + 1
                history["daily_cycle_count"] = int(history.get("daily_cycle_count", 0)) + 1
                changed = True

                other_ids = [p["id"] for p in configured_pumps if p["id"] != pump_id]
                other_running_id = next(
                    (other_id for other_id in other_ids
                     if self._history.get("pumps", {}).get(other_id, {}).get("running")),
                    None,
                )
                if other_running_id:
                    other_start = dt_util.parse_datetime(
                        self._history["pumps"][other_running_id].get("cycle_start") or ""
                    )
                    difference = abs((now - other_start).total_seconds()) if other_start else None
                    if difference is not None and difference <= SYNC_TOLERANCE_SECONDS:
                        self._history["last_sync_result"] = "synchronised"
                        self._history["last_sync_delta_seconds"] = round(difference)
                    else:
                        self._history["last_sync_result"] = "out_of_sync"
                        self._history["last_sync_delta_seconds"] = round(difference) if difference is not None else None
                        self._history["sync_mismatch_count"] = int(self._history.get("sync_mismatch_count", 0)) + 1
                    changed = True
                else:
                    self._history["last_sync_result"] = "single_pump_cycle"
                    self._history["last_sync_delta_seconds"] = None
                    changed = True

            elif observed_running is False and was_running:
                started = dt_util.parse_datetime(history.get("cycle_start") or "")
                duration = max(0.0, (now - started).total_seconds()) if started else 0.0
                history["running"] = False
                history["total_runtime_seconds"] = float(history.get("total_runtime_seconds", 0)) + duration
                history["last_cycle_duration_seconds"] = round(duration)
                history["cycle_start"] = None
                changed = True

            elif observed_running is True and was_running and not history.get("cycle_start"):
                # Recover gracefully if an older stored record lacks an active start time.
                history["cycle_start"] = now.isoformat()
                changed = True

            # Account runtime only across two consecutive valid running observations.
            if observed_running is True and was_running and elapsed:
                history["daily_runtime_seconds"] = float(history.get("daily_runtime_seconds", 0)) + elapsed

            # Convert the cumulative energy meter into a daily delta. A meter reset
            # establishes a fresh baseline and never creates negative consumption.
            previous_energy = _as_float(history.get("last_energy_reading"))
            if energy is not None:
                if previous_energy is not None and energy >= previous_energy:
                    history["daily_energy_kwh"] = float(history.get("daily_energy_kwh", 0)) + energy - previous_energy
                history["last_energy_reading"] = energy

            cycle_start = dt_util.parse_datetime(history.get("cycle_start") or "")
            running = bool(history.get("running", False))
            current_duration = max(0.0, (now - cycle_start).total_seconds()) if running and cycle_start else 0.0
            result["pumps"][pump_id] = {
                "id": pump_id,
                "name": pump["name"],
                "power_entity": pump["power_entity"],
                "power": power,
                "energy_entity": pump["energy_entity"],
                "energy": energy,
                "energy_unit": energy_state.attributes.get("unit_of_measurement") if energy_state else None,
                "running": running,
                "power_source_state": power_state.state if power_state else "missing",
                "energy_source_state": energy_state.state if energy_state else "missing",
                "cycle_count": int(history.get("cycle_count", 0)),
                "total_runtime_seconds": round(float(history.get("total_runtime_seconds", 0))),
                "current_cycle_seconds": round(current_duration),
                "last_cycle_start": history.get("last_cycle_start"),
                "last_cycle_duration_seconds": history.get("last_cycle_duration_seconds"),
                "daily_runtime_seconds": round(float(history.get("daily_runtime_seconds", 0))),
                "daily_cycle_count": int(history.get("daily_cycle_count", 0)),
                "daily_energy_kwh": round(float(history.get("daily_energy_kwh", 0)), 4),
            }

        # Each manifold owns a separate persisted deadline under its own pump ID.
        # Building one snapshot never reads or modifies the other manifold's timer.
        pwm_timers = {}
        for floor_id in ("ground_floor", "upstairs"):
            pump_history = self._history.get("pumps", {}).get(floor_id, {})
            pwm_timers[floor_id], timer_changed = timer_snapshot(pump_history, now)
            changed = changed or timer_changed
        result["pwm_timers"] = pwm_timers

        result["sync"] = {
            "status": self._history.get("last_sync_result", "unknown"),
            "mismatch_count": int(self._history.get("sync_mismatch_count", 0)),
            "start_delta_seconds": self._history.get("last_sync_delta_seconds"),
            "tolerance_seconds": SYNC_TOLERANCE_SECONDS,
        }

        result["daily"] = {
            "date": local_date,
            "pump_runtime_seconds": sum(p.get("daily_runtime_seconds", 0) for p in result["pumps"].values()),
            "pump_energy_kwh": round(sum(p.get("daily_energy_kwh", 0) for p in result["pumps"].values()), 4),
            "pump_cycles": sum(p.get("daily_cycle_count", 0) for p in result["pumps"].values()),
        }

        ac_power_entity = self.entry.options.get(CONF_AC_POWER_ENTITY)
        ac_power_state = self.hass.states.get(ac_power_entity) if ac_power_entity else None
        ac_power_value = _as_float(ac_power_state.state) if ac_power_state else None
        ac_power_unit = (ac_power_state.attributes.get("unit_of_measurement") or "") if ac_power_state else ""
        if ac_power_value is not None:
            if ac_power_unit.lower() == "kw":
                ac_power_value *= 1000
            elif ac_power_unit == "MW":
                ac_power_value *= 1_000_000
            elif ac_power_unit == "mW":
                ac_power_value /= 1000
        # Exclude room samples while the configured AC electrical input indicates active use.
        ac_heating_active = bool(ac_power_entity) and (ac_power_value is None or ac_power_value > 50)

        learned_room_models = {}
        room_analytics_inputs = {}
        floor_analysis = {
            "ground_floor": {"active_rooms": 0, "pump_running": bool(result["pumps"].get("ground_floor", {}).get("running")), "pump_power_w": result["pumps"].get("ground_floor", {}).get("power")},
            "upstairs": {"active_rooms": 0, "pump_running": bool(result["pumps"].get("upstairs", {}).get("running")), "pump_power_w": result["pumps"].get("upstairs", {}).get("power")},
            "unassigned": {"active_rooms": 0},
        }
        for room in self.entry.options.get(CONF_ROOMS, []):
            room_id = room["id"]
            demand_entity = room.get(CONF_DEMAND_ENTITY)
            temperature_entity = room.get(CONF_TEMPERATURE_ENTITY)
            demand = self.hass.states.get(demand_entity) if demand_entity else None
            temperature = self.hass.states.get(temperature_entity) if temperature_entity else None
            window_id = room.get(CONF_WINDOW_ENTITY)
            window = self.hass.states.get(window_id) if window_id else None
            humidity_id = room.get(CONF_HUMIDITY_ENTITY)
            humidity_state = self.hass.states.get(humidity_id) if humidity_id else None
            co2_id = room.get(CONF_CO2_ENTITY)
            co2_state = self.hass.states.get(co2_id) if co2_id else None
            presence_id = room.get(CONF_PRESENCE_ENTITY)
            presence_state = self.hass.states.get(presence_id) if presence_id else None
            presence_known = bool(presence_state and presence_state.state not in ("unknown", "unavailable"))
            presence_active = presence_state.state == "on" if presence_known else None
            humidity_value = _as_float(humidity_state.state) if humidity_state else None
            co2_value = _as_float(co2_state.state) if co2_state else None
            if humidity_value is not None and not 0 <= humidity_value <= 100:
                humidity_value = None
            if co2_value is not None and co2_value < 0:
                co2_value = None
            humidity_status = ("low" if humidity_value < 30 else "high" if humidity_value > 60 else "comfortable") if humidity_value is not None else None
            co2_status = ("good" if co2_value < 800 else "elevated" if co2_value < 1200 else "high" if co2_value < 2000 else "very_high") if co2_value is not None else None
            demand_state = demand.state if demand else None
            demand_active = demand_is_active(demand_state)
            demand_state_known = bool(demand and demand_state != "unknown")
            room_history = update_room_history(
                self._history,
                room_id,
                demand_active,
                dt_util.as_local(demand.last_changed) if demand else None,
                interval_start_local,
                now_local,
                continuity_gap,
            )
            # Presence-based internal gain is an explicit configured assumption.
            # Accumulate only intervals bounded by consecutive observations.
            gain_result = update_presence_gain(
                room_history.setdefault("occupancy_gain", {}), presence_active, elapsed,
                room.get(CONF_OCCUPANCY_GAIN_W, 70.0), local_date,
            )
            assumed_gain_w = gain_result["assumption_w"]
            internal_gain_w = gain_result["power_w"]
            internal_gain_wh_today = gain_result["energy_wh_today"]
            window_open = bool(window and window.state == "on")
            window_state_known = bool(window_id and window and window.state not in ("unknown", "unavailable"))
            if room_history.get("window_open_demand_date") != local_date:
                room_history["window_open_demand_date"] = local_date
                room_history["window_open_demand_seconds_today"] = 0.0
            if demand_active and window_open and elapsed > 0:
                room_history["window_open_demand_seconds_today"] = float(
                    room_history.get("window_open_demand_seconds_today", 0.0)
                ) + elapsed
            temperature_value = _as_float(temperature.state) if temperature else None
            record_temperature_sample(
                room_history, now_local, temperature_value, demand_active, window_open,
                external_heating=ac_heating_active,
                window_state_known=window_state_known,
                demand_state_known=demand_state_known,
            )
            room_analytics_inputs[room_id] = {
                "history": room_history,
                "now": now_local,
                "temperature": temperature_value,
                "demand": demand_active,
                "ac_power_sensor_configured": bool(ac_power_entity),
                "external_heating_active": ac_heating_active,
                "window_open": window_open,
                "window_state_known": window_state_known,
                "window_contact_configured": bool(window_id),
                "demand_state_known": demand_state_known,
            }
            floor = room.get(CONF_FLOOR, "unassigned")
            floor_data = floor_analysis.setdefault(floor, {"active_rooms": 0})
            if demand_active:
                floor_data["active_rooms"] = int(floor_data.get("active_rooms", 0)) + 1
            result["rooms"][room_id] = {
                "floor": floor,
                "area_m2": _as_float(room.get("area_m2")),
                "envelope_conductance_w_per_k": _as_float(room.get("envelope_conductance_w_per_k")),
                "attic_floor_conductance_w_per_k": _as_float(
                    (self.entry.options.get("house_assessment", {}).get(
                        "attic_floor_room_conductances_w_per_k", {}
                    ) or {}).get(room_id)
                ),
                "volume_m3": _as_float(room.get("volume_m3")),
                "air_changes_per_hour": _as_float(room.get(CONF_ACH)),
                "floor_label": {"ground_floor": "Downstairs", "upstairs": "Upstairs", "unassigned": "Unassigned"}.get(floor, floor),
                "id": room_id,
                "name": room["name"],
                "demand_entity": demand_entity,
                "demand_state": demand_state,
                "demand": demand_active,
                "thermal_model": None,
                "window_open_demand_seconds_today": round(float(room_history.get("window_open_demand_seconds_today", 0))),
                "temperature_history": [
                    {"time": sample.get("time"), "temperature": sample.get("temperature"),
                     "demand": sample.get("demand", False), "window_open": sample.get("window_open", False)}
                    for sample in room_history.get("temperature_samples", [])[-96:]
                ],
                "temperature_entity": temperature_entity,
                "temperature": temperature_value,
                "humidity_entity": humidity_id,
                "humidity": humidity_value,
                "humidity_status": humidity_status,
                "co2_entity": co2_id,
                "presence_entity": presence_id,
                "presence_state": presence_state.state if presence_state else None,
                "presence_state_known": presence_known,
                "presence_active": presence_active,
                "internal_gain_estimated_w": internal_gain_w,
                "internal_gain_estimated_wh_today": round(internal_gain_wh_today, 2) if internal_gain_wh_today is not None else None,
                "internal_gain_status": "estimated_from_presence_and_configured_wattage" if presence_known else "presence_unavailable_or_not_configured",
                "internal_gain_method": "presence_sensor_times_configured_sensible_wattage",
                "internal_gain_assumption_w": assumed_gain_w,
                "presence_occupied_seconds_today": round(float(gain_result["occupied_seconds_today"])),
                "co2_ppm": co2_value,
                "co2_status": co2_status,
                "window_entity": window_id,
                "window_state": window.state if window else None,
                "window_open": window_open,
                "window_state_known": window_state_known,
                "demand_state_known": demand_state_known,
                "daily_demand_seconds": 0,
                "demand_history": [{"start": item.get("start"), "end": item.get("end"), "duration_seconds": item.get("duration_seconds")} for item in room_history.get("cycles", []) if item.get("start") and item.get("end")][-150:] + ([{"start": room_history.get("cycle_start"), "end": now_local.isoformat(), "duration_seconds": max(0, (now_local - dt_util.parse_datetime(room_history["cycle_start"])).total_seconds()), "active": True}] if room_history.get("last_demand") is True and room_history.get("cycle_start") else []),
            }
        room_analytics_started = time.perf_counter()
        room_analytics, self._room_thermal_cache = await self.hass.async_add_executor_job(
            _build_room_analytics, room_analytics_inputs, dict(self._room_thermal_cache)
        )
        room_analytics_duration = time.perf_counter() - room_analytics_started
        if room_analytics_duration >= 1.0:
            _LOGGER.warning(
                "Room analytics executor build took %.3fs (rooms=%d, trend_cache=%d/%d hits, learning_cache=%d/%d hits)",
                room_analytics_duration,
                len(room_analytics),
                sum(1 for value in room_analytics.values() if value.get("thermal_statistics_cache_hit")),
                len(room_analytics),
                sum(1 for value in room_analytics.values() if value.get("thermal_learning_cache_hit")),
                len(room_analytics),
            )
        for room_id, analysis in room_analytics.items():
            room_snapshot = result["rooms"][room_id]
            room_snapshot.update(analysis["statistics"])
            room_snapshot.update(analysis["thermal"])
            room_snapshot["thermal_model"] = analysis["thermal_model"]
            room_snapshot["daily_demand_seconds"] = round(
                analysis["statistics"]["demand_seconds_today"]
            )
            learned_room_models[room_id] = analysis["thermal_model"]
            daily["room_demand_" + room_id] = analysis["statistics"]["demand_seconds_today"]
        finish_stage("room_snapshots_and_room_models")
        result["ufh_hydraulics"] = build_ufh_hydraulic_snapshot(
            self.entry.options.get("ufh_circuits", []),
            result["rooms"],
            result["pumps"],
            self.ufh_flow_rates,
            self.ufh_circuit_state,
            now,
        )
        result["indoor_air_quality"] = build_indoor_air_analysis(result["rooms"])
        for room_id, air_assessment in result["indoor_air_quality"].get("rooms", {}).items():
            if room_id in result["rooms"]:
                result["rooms"][room_id]["air_quality_assessment"] = air_assessment
        for floor_id in ("ground_floor", "upstairs"):
            floor_data = floor_analysis[floor_id]
            floor_data["demand_hours_today"] = round(sum(float(daily.get("room_demand_" + room["id"], 0.0)) for room in self.entry.options.get(CONF_ROOMS, []) if room.get(CONF_FLOOR, "unassigned") == floor_id) / 3600, 2)
            floor_data["demand_pump_state"] = ("demand_without_pump" if floor_data["active_rooms"] > 0 and not floor_data["pump_running"] else "pump_without_demand" if floor_data["active_rooms"] == 0 and floor_data["pump_running"] else "demand_and_pump" if floor_data["active_rooms"] > 0 and floor_data["pump_running"] else "idle")
        result["floor_analysis"] = floor_analysis
        result["floor_performance"] = build_floor_performance(
            result["rooms"],
            float(self.entry.options.get(CONF_COMFORT_TARGET_C, 21.0)),
        )

        def read_sensor(option_key):
            entity_id = self.entry.options.get(option_key)
            state = self.hass.states.get(entity_id) if entity_id else None
            return {
                "value": _as_float(state.state) if state else None,
                "unit": state.attributes.get("unit_of_measurement") if state else None,
                "entity_id": entity_id,
            } if entity_id else None

        indoor_values = [
            room_data["temperature"] for room_data in result["rooms"].values()
            if room_data.get("temperature") is not None
        ]
        solar_reading = read_sensor(CONF_SOLAR_RADIATION_ENTITY)
        solar_estimate = estimate_solar_gains(
            self.entry.options.get(CONF_WINDOWS, []),
            solar_reading.get("value") if solar_reading else None,
            solar_reading.get("unit") if solar_reading else None,
            float(self.hass.config.latitude),
            float(self.hass.config.longitude),
            now_local,
        )
        if solar_estimate.get("solar_gain_w") is not None and elapsed > 0 and not continuity_gap:
            solar_energy_kwh = solar_estimate["solar_gain_w"] * elapsed / 3_600_000
            daily["solar_gain_kwh"] = float(daily.get("solar_gain_kwh", 0.0)) + solar_energy_kwh
            room_daily = daily.setdefault("solar_room_kwh", {})
            for room_id, room_gain in solar_estimate.get("rooms", {}).items():
                room_daily[room_id] = float(room_daily.get(room_id, 0.0)) + float(room_gain.get("solar_gain_w", 0.0)) * elapsed / 3_600_000
        solar_estimate["daily_energy_kwh"] = round(float(daily.get("solar_gain_kwh", 0.0)), 3)
        for room_id, room_gain in solar_estimate.get("rooms", {}).items():
            room_gain["daily_energy_kwh"] = round(float(daily.get("solar_room_kwh", {}).get(room_id, 0.0)), 3)
        result["solar_gains"] = solar_estimate
        result["daily"]["solar_gain_kwh"] = solar_estimate.get("daily_energy_kwh")
        for room_id, room_data in result["rooms"].items():
            room_data["solar_gain_w"] = solar_estimate.get("rooms", {}).get(room_id, {}).get("solar_gain_w", 0.0)
            room_data["solar_gain_daily_kwh"] = solar_estimate.get("rooms", {}).get(room_id, {}).get("daily_energy_kwh", 0.0)

        readings = {
            "outdoor_temperature": read_sensor(CONF_OUTDOOR_TEMPERATURE_ENTITY),
            "solar_radiation": read_sensor(CONF_SOLAR_RADIATION_ENTITY),
            "delta_t": read_sensor(CONF_DELTA_T_ENTITY),
            "gas": read_sensor(CONF_GAS_CONSUMPTION_ENTITY),
            # Reuse the cumulative energy meters already selected in Pump settings.
            "electricity": None,
            "electricity_meters": {
                pump_id: ({
                    "value": pump_data.get("energy"),
                    "unit": pump_data.get("energy_unit"),
                    "entity_id": pump_data.get("energy_entity"),
                } if pump_data.get("energy") is not None else None)
                for pump_id, pump_data in result["pumps"].items()
            } | {
                "boiler": (
                    read_sensor(CONF_ELECTRICITY_BOILER_ENERGY_ENTITY)
                    or read_sensor(CONF_ELECTRICITY_BOILER_ENTITY)
                ),
                "ac": read_sensor(CONF_AC_ENERGY_ENTITY),
            },
            "boiler_power": read_sensor(CONF_ELECTRICITY_BOILER_POWER_ENTITY),
            "ac_power": read_sensor(CONF_AC_POWER_ENTITY),
            "ac_energy": read_sensor(CONF_AC_ENERGY_ENTITY),
            "indoor_temperature": {
                "value": sum(indoor_values) / len(indoor_values),
                "unit": "°C",
            } if indoor_values else None,
        }
        attic_temperature_entity = self.entry.options.get(CONF_ATTIC_TEMPERATURE_ENTITY)
        ground_temperature_entity = self.entry.options.get(CONF_GROUND_TEMPERATURE_ENTITY)
        attic_humidity_entity = self.entry.options.get(CONF_ATTIC_HUMIDITY_ENTITY)
        attic_temperature_state = self.hass.states.get(attic_temperature_entity) if attic_temperature_entity else None
        attic_humidity_state = self.hass.states.get(attic_humidity_entity) if attic_humidity_entity else None
        attic_temperature = _as_float(attic_temperature_state.state) if attic_temperature_state else None
        ground_temperature_state = self.hass.states.get(ground_temperature_entity) if ground_temperature_entity else None
        ground_temperature = _as_float(ground_temperature_state.state) if ground_temperature_state and ground_temperature_state.state not in ("unknown", "unavailable") else None
        ground_state, ground_model = update_ground_temperature_model(
            ground_temperature,
            self._history.get("ground_temperature_model"),
            elapsed,
            entity_id=ground_temperature_entity,
        )
        self._history["ground_temperature_model"] = ground_state
        result["ground_temperature_model"] = ground_model
        attic_humidity = _as_float(attic_humidity_state.state) if attic_humidity_state else None
        if attic_humidity is not None and not 0 <= attic_humidity <= 100:
            attic_humidity = None
        upstairs_rooms = [
            room_data["temperature"] for room_id, room_data in result["rooms"].items()
            if room_data.get("floor") == "upstairs" and room_data.get("temperature") is not None
        ]
        upstairs_average = sum(upstairs_rooms) / len(upstairs_rooms) if upstairs_rooms else None

        weather_entity_id = self.entry.options.get(CONF_WEATHER_ENTITY)
        weather_state = self.hass.states.get(weather_entity_id) if weather_entity_id else None

        def weather_value(option_key, attribute=None):
            configured = read_sensor(option_key)
            if configured and configured.get("value") is not None:
                return configured
            if weather_state and attribute:
                value = _as_float(weather_state.attributes.get(attribute))
                if value is not None:
                    return {
                        "value": value,
                        "unit": {
                            "temperature": weather_state.attributes.get("temperature_unit", "°C"),
                            "humidity": "%",
                            "pressure": weather_state.attributes.get("pressure_unit"),
                            "wind_speed": weather_state.attributes.get("wind_speed_unit"),
                            "wind_bearing": "°",
                        }.get(attribute),
                        "entity_id": weather_entity_id,
                        "source": "weather_entity_attribute",
                    }
            return configured

        result["weather"] = {
            "entity_id": weather_entity_id,
            "condition": weather_state.state if weather_state else None,
            "outdoor_temperature": weather_value(CONF_OUTDOOR_TEMPERATURE_ENTITY, "temperature"),
            "outdoor_humidity": weather_value(CONF_OUTDOOR_HUMIDITY_ENTITY, "humidity"),
            "pressure": weather_value(CONF_OUTDOOR_PRESSURE_ENTITY, "pressure"),
            "wind_speed": weather_value(CONF_WIND_SPEED_ENTITY, "wind_speed"),
            "wind_direction": weather_value(CONF_WIND_DIRECTION_ENTITY, "wind_bearing"),
            "wind_gust": weather_value(CONF_WIND_GUST_ENTITY),
            "dew_point": read_sensor(CONF_DEW_POINT_ENTITY),
            "solar_radiation": read_sensor(CONF_SOLAR_RADIATION_ENTITY),
        }

        # Sample live indoor/outdoor moisture at a bounded five-minute cadence.
        # The history is intentionally in-memory and capped; Recorder history
        # remains the source for longer retrospective analysis.
        if self._humidity_ach_last_sample_at is None or (
            now - self._humidity_ach_last_sample_at
        ).total_seconds() >= 300:
            outdoor_t_data = result["weather"].get("outdoor_temperature") or {}
            outdoor_rh_data = result["weather"].get("outdoor_humidity") or {}
            outdoor_t = _as_float(outdoor_t_data.get("value"))
            outdoor_rh = _as_float(outdoor_rh_data.get("value"))
            def _fresh_sensor_value(entity_id):
                state = self.hass.states.get(entity_id) if entity_id else None
                if state is None or state.state in ("unknown", "unavailable"):
                    return None
                age = (now - state.last_updated).total_seconds()
                return _as_float(state.state) if 0 <= age <= 1200 else None

            # Configured outdoor sensors must be fresh. For weather-entity
            # attributes, use the weather entity's own update timestamp.
            outdoor_t_entity = self.entry.options.get(CONF_OUTDOOR_TEMPERATURE_ENTITY)
            outdoor_rh_entity = self.entry.options.get(CONF_OUTDOOR_HUMIDITY_ENTITY)
            if outdoor_t_entity and _fresh_sensor_value(outdoor_t_entity) is None:
                outdoor_t = None
            if outdoor_rh_entity and _fresh_sensor_value(outdoor_rh_entity) is None:
                outdoor_rh = None
            if not outdoor_rh_entity and weather_state is not None:
                age = (now - weather_state.last_updated).total_seconds()
                if age < 0 or age > 1200:
                    outdoor_rh = None
                    if not outdoor_t_entity:
                        outdoor_t = None
            outdoor_t_state = self.hass.states.get(outdoor_t_entity) if outdoor_t_entity else weather_state
            outdoor_rh_state = self.hass.states.get(outdoor_rh_entity) if outdoor_rh_entity else weather_state
            humidity_sample = {
                "timestamp": now.isoformat(),
                "outdoor_temperature_c": outdoor_t,
                "outdoor_humidity_percent": outdoor_rh,
                "outdoor_temperature_timestamp": outdoor_t_state.last_updated.isoformat() if outdoor_t_state else now.isoformat(),
                "outdoor_humidity_timestamp": outdoor_rh_state.last_updated.isoformat() if outdoor_rh_state else now.isoformat(),
                "rooms": {},
            }
            for configured_room in self.entry.options.get(CONF_ROOMS, []):
                room_id = str(configured_room.get("id", "unknown"))
                room_data = result["rooms"].get(room_id, {})
                temp_entity = configured_room.get(CONF_TEMPERATURE_ENTITY)
                humidity_entity = configured_room.get(CONF_HUMIDITY_ENTITY)
                temp_value = _fresh_sensor_value(temp_entity)
                humidity_value = _fresh_sensor_value(humidity_entity)
                co2_value = _fresh_sensor_value(configured_room.get(CONF_CO2_ENTITY))
                window_entity = configured_room.get(CONF_WINDOW_ENTITY)
                window_known = bool(window_entity and room_data.get("window_state_known"))
                temp_state = self.hass.states.get(temp_entity) if temp_entity else None
                humidity_state = self.hass.states.get(humidity_entity) if humidity_entity else None
                window_state = self.hass.states.get(window_entity) if window_entity else None
                humidity_sample["rooms"][room_id] = {
                    "temperature_c": temp_value,
                    "temperature_timestamp": temp_state.last_updated.isoformat() if temp_state else None,
                    "humidity_percent": humidity_value,
                    "humidity_timestamp": humidity_state.last_updated.isoformat() if humidity_state else None,
                    "co2_ppm": co2_value,
                    "window_open": (
                        False if window_known and not room_data.get("window_open")
                        else True if window_known and room_data.get("window_open")
                        else None
                    ),
                    "window_timestamp": window_state.last_changed.isoformat() if window_state else None,
                }
            self._humidity_ach_samples.append(humidity_sample)
            cutoff = now - timedelta(hours=24)
            self._humidity_ach_samples = [
                sample for sample in self._humidity_ach_samples
                if dt_util.parse_datetime(sample["timestamp"]) >= cutoff
            ][-300:]
            self._humidity_ach_last_sample_at = now
            self._schedule_window_state_save()

        humidity_ach = build_humidity_ach_estimates(
            self._humidity_ach_samples,
            self.entry.options.get(CONF_ROOMS, []),
            now=now,
        )
        result["humidity_ach"] = humidity_ach
        window_ventilation = build_window_ventilation_estimates(
            self._humidity_ach_samples,
            self.entry.options.get(CONF_ROOMS, []),
            tracked_events=self._window_events,
        )
        result["window_ventilation"] = window_ventilation
        current_room_temperatures = {
            room_id: room_data.get("temperature")
            for room_id, room_data in result.get("rooms", {}).items()
        }
        latest_humidity_sample = self._humidity_ach_samples[-1] if self._humidity_ach_samples else {}
        ventilation_heat_loss = build_ventilation_heat_loss(
            self.entry.options.get(CONF_ROOMS, []),
            humidity_ach,
            window_ventilation,
            current_room_temperatures,
            latest_humidity_sample.get("outdoor_temperature_c"),
            now=now,
        )
        result["ventilation_heat_loss"] = ventilation_heat_loss
        for room_id, estimate in ventilation_heat_loss.get("rooms", {}).items():
            if room_id in result["rooms"]:
                result["rooms"][room_id]["ventilation_heat_loss"] = estimate
        for room_id, estimate in window_ventilation.get("rooms", {}).items():
            if room_id in result["rooms"]:
                result["rooms"][room_id]["window_ventilation"] = estimate
        for room_id, estimate in humidity_ach.get("rooms", {}).items():
            if room_id in result["rooms"]:
                result["rooms"][room_id]["humidity_ach"] = estimate.get("ach")
                result["rooms"][room_id]["humidity_ach_status"] = estimate.get("status")
                result["rooms"][room_id]["humidity_ach_confidence"] = estimate.get("confidence")
        if result["weather"].get("outdoor_temperature"):
            weather_outdoor = result["weather"]["outdoor_temperature"]
            if weather_outdoor.get("value") is not None:
                readings["outdoor_temperature"] = weather_outdoor
        if result["weather"].get("solar_radiation"):
            weather_solar = result["weather"]["solar_radiation"]
            if weather_solar.get("value") is not None:
                readings["solar_radiation"] = weather_solar

        update_efficiency_history(
            self._history,
            readings,
            now_local,
            elapsed,
            continuity_gap,
            float(self.entry.options.get(CONF_GAS_ENERGY_FACTOR, 10.55)),
        )
        finish_stage("weather_and_floor_analysis")
        result["efficiency"] = efficiency_statistics(self._history, now_local)
        result["efficiency"]["weather"] = result["weather"]
        outdoor_temperature_value = result["weather"].get("outdoor_temperature") or readings.get("outdoor_temperature")
        outdoor_temperature = outdoor_temperature_value.get("value") if outdoor_temperature_value else None
        result["attic_thermal"] = build_attic_thermal_analysis(
            attic_temperature,
            attic_humidity,
            upstairs_average,
            outdoor_temperature,
            self.entry.options.get("house_assessment", {}),
        )
        result["attic_thermal"]["temperature_entity"] = attic_temperature_entity
        result["attic_thermal"]["humidity_entity"] = attic_humidity_entity
        from .thermal_performance import thermal_performance_statistics
        result["efficiency"].update(thermal_performance_statistics(self._history, now_local,
            float(self.entry.options.get(CONF_BOILER_EFFICIENCY, 0.90)),
            float(self.entry.options.get(CONF_ENVELOPE_AREA, 361.26)),
            float(self.entry.options.get(CONF_AC_HEATING_COP, 3.0)),
            float(self.entry.options.get(CONF_GAS_ENERGY_FACTOR, 10.55))))
        weather_model = weather_normalised_efficiency(
            self._history.get("efficiency_daily", {}),
            local_date,
        )
        result["efficiency"]["weather_normalised"] = weather_model
        result["thermal_model"] = build_house_thermal_model(learned_room_models, result["efficiency"])
        validation = self._history.get("recorder_history_summary") or {
            "status": "pending",
            "source": "home_assistant_recorder",
            "note": "Historical thermal validation is running in the background; live monitoring is available.",
        }
        result["thermal_model"]["historical_validation"] = validation
        identification = validation.get("multizone_response_identification", {})
        learning_state = build_validated_learning_state(
            self._history.get("validated_calibration_learning"),
            identification,
            self._history.get("recorder_history_checked_at") or now.isoformat(),
        )
        self._history["validated_calibration_learning"] = learning_state
        result["thermal_model"]["validated_learning"] = validated_learning_diagnostics(learning_state)
        result["thermal_model"]["historical_validation"]["validated_learning"] = result["thermal_model"]["validated_learning"]
        house_profile = dict(self.entry.options.get("house_assessment", {}))
        house_profile["house_effective_rc_calibration"] = (
            result["thermal_model"]["historical_validation"].get("house_effective_rc_calibration", {})
        )
        # The final live network is built once, after Stage 5 is available below.
        # Building it here would create an incomplete network and immediately
        # discard it during the post-Stage-5 rebuild.
        result["thermal_model"]["ac_heating_filter"] = (
            "sensor_unavailable" if ac_power_entity and ac_power_value is None
            else "active" if ac_heating_active
            else "inactive" if ac_power_entity else "not_configured"
        )
        finish_stage("thermal_learning_and_house_assessment")
        result["house_assessment"] = build_house_assessment(
            self.entry.options.get("house_assessment", {}),
            result["efficiency"],
            result["rooms"],
        )
        result["house_assessment"]["configured_construction"] = build_configured_construction_snapshot(self.entry.options)
        result["house_assessment"]["attic_thermal"] = result["attic_thermal"]
        result["house_assessment"]["cross_system_context"] = {
            "indoor_air_quality_status": result["indoor_air_quality"].get("co2", {}).get("status"),
            "humidity_status": result["indoor_air_quality"].get("humidity", {}).get("status"),
            "thermal_model_status": result["thermal_model"].get("status"),
            "thermal_model_rooms": result["thermal_model"].get("rooms_modelled", 0),
            "measured_performance_status": result["house_assessment"].get("performance_status"),
        }
        result["envelope_conductance"] = self._get_envelope_inventory()
        # Additional building-level envelope surfaces are deliberately kept
        # separate from room-level envelope totals to prevent double counting.
        building_surfaces = self.entry.options.get("building_level_heat_loss", {})
        floor_temperature_values = {
            "ground_floor": [
                room.get("temperature") for room in result.get("rooms", {}).values()
                if room.get("floor") == "ground_floor" and room.get("temperature") is not None
            ],
            "upstairs": [
                room.get("temperature") for room in result.get("rooms", {}).values()
                if room.get("floor") == "upstairs" and room.get("temperature") is not None
            ],
        }
        floor_temperatures = {
            floor: (sum(values) / len(values) if values else None)
            for floor, values in floor_temperature_values.items()
        }
        building_boundary_specs = (
            ("ground_floor", "ground", "ground_temperature_c",
             (ground_model or {}).get("estimated_ground_boundary_temperature_c")),
            ("ground_floor", "outdoor", "outdoor_temperature_c", outdoor_temperature),
            ("upstairs", "attic", "attic_temperature_c",
             (result.get("attic_thermal") or {}).get("attic_temperature")),
            ("upstairs", "outdoor", "outdoor_temperature_c", outdoor_temperature),
        )
        additional_building_heat_flow = {
            "status": "available",
            "floors": {},
            "total_heat_loss_w": 0.0,
            "total_heat_gain_w": 0.0,
            "net_heat_flow_w": 0.0,
            "valid_surface_count": 0,
        }
        for floor, boundary, boundary_key, boundary_temperature in building_boundary_specs:
            prefix = f"{floor}_{boundary}"
            area = _as_float(building_surfaces.get(prefix + "_area_m2"))
            u_value = _as_float(building_surfaces.get(prefix + "_u_value_w_m2k"))
            indoor_temperature = floor_temperatures.get(floor)
            flow_w = (
                area * u_value * (indoor_temperature - boundary_temperature)
                if area is not None and u_value is not None
                and indoor_temperature is not None and boundary_temperature is not None
                else None
            )
            floor_result = additional_building_heat_flow["floors"].setdefault(
                floor, {"surfaces": {}, "net_heat_flow_w": 0.0}
            )
            floor_result["surfaces"][boundary] = {
                "area_m2": area, "u_value_w_m2k": u_value,
                "indoor_temperature_c": indoor_temperature,
                "boundary_temperature_c": boundary_temperature,
                "heat_flow_w": round(flow_w, 2) if flow_w is not None else None,
            }
            if flow_w is None:
                additional_building_heat_flow["status"] = "partial"
                continue
            floor_result["net_heat_flow_w"] += flow_w
            additional_building_heat_flow["net_heat_flow_w"] += flow_w
            additional_building_heat_flow["valid_surface_count"] += 1
            if flow_w >= 0:
                additional_building_heat_flow["total_heat_loss_w"] += flow_w
            else:
                additional_building_heat_flow["total_heat_gain_w"] += abs(flow_w)
        for floor_data in additional_building_heat_flow["floors"].values():
            floor_data["net_heat_flow_w"] = round(floor_data["net_heat_flow_w"], 2)
        for key in ("total_heat_loss_w", "total_heat_gain_w"):
            additional_building_heat_flow[key] = round(additional_building_heat_flow[key], 2)
        additional_building_heat_flow["net_heat_flow_w"] = (
            round(additional_building_heat_flow["net_heat_flow_w"], 2)
            if additional_building_heat_flow["valid_surface_count"] else None
        )
        result["additional_building_heat_flow"] = additional_building_heat_flow

        result["room_heat_loss"] = build_room_boundary_heat_loss(
            result.get("rooms", {}),
            result["envelope_conductance"],
            outdoor_temperature,
            result.get("attic_thermal", {}).get("attic_temperature"),
            ground_model,
        )
        result["room_heat_loss"] = update_daily_room_heat_loss(
            result["room_heat_loss"], self._history, local_date, elapsed,
            additional_building_heat_flow,
        )
        result["house_audit"] = build_house_audit(
            self.entry.options, result.get("rooms", {}),
            self.entry.options.get(CONF_WINDOWS, []),
        )
        result["thermal_readiness_audit"] = build_thermal_readiness_audit(
            self.entry.options, result.get("rooms", {}),
            result["house_audit"], result.get("attic_thermal", {}),
            result.get("envelope_conductance", {}),
        )
        normalised_by_date = {
            item["date"]: item for item in weather_model.get("recent_days", [])
        }
        result["energy_history"] = [
            {
                "date": date_key,
                "gas_kwh": round(day.get("gas_kwh", 0.0), 3),
                "electricity_kwh": round(day.get("electricity_kwh", 0.0), 3),
                "weather_normalised_gas_kwh": normalised_by_date.get(date_key, {}).get("weather_normalised_gas_kwh"),
            }
            for date_key, day in sorted(self._history.get("efficiency_daily", {}).items())[-30:]
        ]
        boiler_power = readings.get("boiler_power")
        boiler_power_w = boiler_power.get("value") if boiler_power else None
        boiler_power_unit = (boiler_power.get("unit") or "").lower() if boiler_power else ""
        if boiler_power_w is not None:
            if boiler_power_unit == "kw":
                boiler_power_w *= 1000
            elif boiler_power_unit == "mw":
                boiler_power_w /= 1000
        result["efficiency"]["boiler_power_w"] = boiler_power_w
        ac_power = readings.get("ac_power")
        ac_power_w = ac_power.get("value") if ac_power else None
        ac_power_unit = (ac_power.get("unit") or "").lower() if ac_power else ""
        if ac_power_w is not None:
            if ac_power_unit == "kw":
                ac_power_w *= 1000
            elif ac_power_unit == "mw":
                ac_power_w /= 1000
        result["efficiency"]["ac_power_w"] = ac_power_w
        result["efficiency"]["sources"] = {
            key: value.get("entity_id") if value else None
            for key, value in readings.items() if key != "electricity_meters"
        }
        result["efficiency"]["electricity_meter_sources"] = {
            key: value.get("entity_id") if value else None
            for key, value in readings["electricity_meters"].items()
        }
        finish_stage("envelope_audits_and_energy_history")
        advanced = build_advanced_diagnostics(result["rooms"], result["efficiency"], self._history)
        for room_id, metrics in advanced["room_diagnostics"].items():
            result["rooms"][room_id].update(metrics)
        result["advanced_diagnostics"] = advanced
        burner_entity = self.entry.options.get(CONF_BOILER_BURNER_ENTITY)
        modulation_entity = self.entry.options.get(CONF_BOILER_MODULATION_ENTITY)
        burner_state = self.hass.states.get(burner_entity) if burner_entity else None
        modulation_state = self.hass.states.get(modulation_entity) if modulation_entity else None
        heating_gas_entity = self.entry.options.get(CONF_HEATING_GAS_ENTITY)
        dhw_gas_entity = self.entry.options.get(CONF_DHW_GAS_ENTITY)
        heating_gas_state = self.hass.states.get(heating_gas_entity) if heating_gas_entity else None
        dhw_gas_state = self.hass.states.get(dhw_gas_entity) if dhw_gas_entity else None
        heating_gas_m3 = _as_float(heating_gas_state.state) if heating_gas_state else None
        dhw_gas_m3 = _as_float(dhw_gas_state.state) if dhw_gas_state else None
        burner_on = (
            burner_state.state.lower() in ("on", "true", "1")
            if burner_state and burner_state.state.lower() not in ("unknown", "unavailable")
            else None
        )
        finish_stage("advanced_diagnostics")
        result["boiler_energy_experiment"] = update_boiler_energy_model(
            self._history,
            heating_gas_m3,
            dhw_gas_m3,
            burner_on,
            _as_float(modulation_state.state) if modulation_state else None,
            result.get("ufh_hydraulics", {}).get("circuits", {}),
            result.get("rooms", {}),
            elapsed,
            float(self.entry.options.get(CONF_GAS_ENERGY_FACTOR, 10.55)),
            float(self.entry.options.get(CONF_BOILER_EFFICIENCY, 0.90)),
            now_local,
        )
        configured_rooms_with_finishes = [
            {
                **room,
                "floor_finish_zones": [
                    zone for zone in self.entry.options.get("floor_finish_zones", [])
                    if zone.get("room_id") == room.get("id")
                ],
            }
            for room in self.entry.options.get(CONF_ROOMS, [])
        ]
        result["stage5_ufh_slab_model"] = build_stage5_ufh_slab_model(
            configured_rooms_with_finishes,
            self.entry.options.get("ufh_circuits", []),
            result.get("ufh_hydraulics", {}),
            self._history.get("boiler_energy_experiment", {}),
            result.get("water_temperature"),
            (result.get("thermal_model", {}).get("historical_validation", {}) or {}).get("water_side_thermal_output", {}),
        )
        active_return_estimate = build_estimated_water_return_temperature(result["stage5_ufh_slab_model"])
        result["estimated_water_return_temperature"] = update_global_return_temperature_estimate(
            self._history,
            active_return_estimate,
            _as_float(modulation_state.state) if modulation_state else None,
            result.get("water_temperature"),
            now,
        )
        # Rebuild the observation network after Stage 5 is available so its
        # room-level slab nodes and finish priors reach the physical model.
        finish_stage("boiler_energy_and_ufh_slab_model")
        live_house_profile = dict(self.entry.options.get("house_assessment", {}))
        live_house_profile["house_effective_rc_calibration"] = (
            result["thermal_model"]["historical_validation"].get("house_effective_rc_calibration", {})
        )
        live_heat_loss_u = _as_float(result["efficiency"].get("heat_loss_u_value_7d"))
        live_envelope_area = _as_float(result["efficiency"].get("thermal_model_envelope_area_m2"))
        multizone_started = time.perf_counter()
        result["thermal_model"]["multi_zone"] = {
            "status": "offline_identification_required",
            "nodes": {},
            "configured_connections": [],
            "note": "Historical multi-zone identification and response modelling are performed by the offline Model Builder, not on the 10-second Home Assistant update loop.",
        }
        multizone_duration = time.perf_counter() - multizone_started
        if multizone_duration >= 1.0:
            _LOGGER.warning(
                "Live multi-zone model build took %.3fs (rooms=%d, UFH circuits=%d)",
                multizone_duration,
                len(result.get("rooms") or {}),
                len(self.entry.options.get("ufh_circuits", [])),
            )
        else:
            _LOGGER.debug(
                "Live multi-zone model build took %.3fs (rooms=%d, UFH circuits=%d)",
                multizone_duration,
                len(result.get("rooms") or {}),
                len(self.entry.options.get("ufh_circuits", [])),
            )
        finish_stage("multi_zone_model")
        result["ufh_topology_audit"] = build_ufh_topology_audit(
            self.entry.options.get("ufh_circuits", []),
            result.get("rooms", {}),
            result.get("pumps", {}),
            result.get("ufh_hydraulics", {}),
        )
        result["heat_delivery_calibration"] = build_heat_delivery_calibration(
            result["boiler_energy_experiment"].get("boiler_daily_generated_heat_kwh", {}),
            result["boiler_energy_experiment"].get("boiler_daily_modulation_generated_heat_kwh", {}),
            result["ufh_topology_audit"],
            result.get("water_return_temperature") is not None,
            result.get("water_temperature") is not None,
            bool(self.entry.options.get(CONF_WATER_FLOW_RATE_ENTITY)),
        )
        result["measurement_audit"] = build_measurement_audit(
            self.entry.options, result.get("rooms", {}), result,
        )
        # Keep the modulation and gas-reconciled daily comparison. The retired
        # hydraulic estimate is intentionally no longer calculated or recorded.
        comparison = self._history.setdefault("algorithm_daily_comparison", {})
        day_key = now_local.date().isoformat()
        experiment_today = float(
            result["boiler_energy_experiment"].get("boiler_daily_allocated_heat_kwh", {}).get(day_key, 0.0)
        )
        # Restored history may contain legacy/malformed nested room values.
        # Keep valid numeric allocations, but never let one bad historical value
        # abort the entire coordinator refresh or silently count a mapping as energy.
        modulation_room_energy = {
            room_id: round(value, 6)
            for room_id, value in daily_room_energy_for_day(
                result["boiler_energy_experiment"].get(
                    "boiler_daily_modulation_room_energy_kwh", {}
                ),
                day_key,
            ).items()
        }
        modulation_total_energy = float(
            result["boiler_energy_experiment"].get("boiler_daily_modulation_generated_heat_kwh", {}).get(day_key, 0.0)
        )
        modulation_floor_energy = {"ground_floor": 0.0, "upstairs": 0.0}
        for room_id, value in modulation_room_energy.items():
            floor_id = result.get("rooms", {}).get(room_id, {}).get("floor", "unassigned")
            if floor_id in modulation_floor_energy:
                modulation_floor_energy[floor_id] += value
        comparison[day_key] = {
            "date": day_key,
            "boiler_gas_calibrated_heat_kwh": round(experiment_today, 6),
            "boiler_allocated_heat_kwh": round(float(
                result["boiler_energy_experiment"].get("boiler_daily_allocated_heat_kwh", {}).get(day_key, 0.0)
            ), 6),
            "boiler_unallocated_heat_kwh": round(float(
                result["boiler_energy_experiment"].get("boiler_daily_unallocated_heat_kwh", {}).get(day_key, 0.0)
            ), 6),
            "modulation_generated_energy_kwh": round(modulation_total_energy, 6),
            "modulation_room_energy_kwh": modulation_room_energy,
            "modulation_floor_energy_kwh": {key: round(value, 6) for key, value in modulation_floor_energy.items()},
        }
        for old_day in list(comparison):
            try:
                if (now_local.date() - dt_util.parse_date(old_day)).days > 30:
                    del comparison[old_day]
            except (TypeError, ValueError):
                del comparison[old_day]
        result["algorithm_daily_comparison"] = [comparison[key] for key in sorted(comparison)]
        for room_id, energy_kwh in result["boiler_energy_experiment"].get("boiler_room_energy_kwh", {}).items():
            if room_id in result["rooms"]:
                result["rooms"][room_id]["boiler_generated_heat_energy_kwh"] = energy_kwh
        record_system_sample(self._history, now_local, {
            "pump_power_w": sum(float(p.get("power") or 0.0) for p in result.get("pumps", {}).values()),
            "boiler_power_w": result.get("efficiency", {}).get("boiler_power_w"),
            "active_flow_l_min": sum(float(v.get("active_configured_flow_l_min") or 0.0) for v in result.get("ufh_hydraulics", {}).get("circuits", {}).values()),
            "water_supply_c": result.get("water_temperature"),
            "water_return_c": result.get("water_return_temperature"),
            "indoor_average_c": sum(indoor_values) / len(indoor_values) if indoor_values else None,
            "outdoor_c": (result.get("weather", {}).get("outdoor_temperature") or {}).get("value"),
            "attic_c": result.get("attic_thermal", {}).get("attic_temperature"),
            "burner": burner_state.state if burner_state else None,
            "modulation": _as_float(modulation_state.state) if modulation_state else None,
            "modulation_output_kw": result.get("boiler_energy_experiment", {}).get("boiler_modulation_estimated_output_kw"),
            "modulation_calibrated_output_kw": result.get("boiler_energy_experiment", {}).get("boiler_modulation_calibrated_output_kw"),
            "circuits": result.get("ufh_hydraulics", {}).get("circuits", {}),
            "rooms": result.get("rooms", {}),
        })
        result["system_history"] = self._history.get("system_samples", [])
        finish_stage("audits_and_energy_allocation")
        finish_stage("physical_model_experiments_offloaded")
        save_due = (
            self._last_history_save_at is None
            or (now - self._last_history_save_at).total_seconds()
            >= HISTORY_SAVE_INTERVAL_SECONDS
        )
        if changed or save_due:
            await self._store.async_save(self._history)
            self._last_history_save_at = now
        # Materialize the dashboard contract once per coordinator snapshot. The
        # WebSocket handler only returns this cached object; it never rebuilds
        # the large room/diagnostic view on the Home Assistant event loop.
        from .sensor import _build_overview_attributes

        dashboard_snapshot = dict(result)
        dashboard_started = time.perf_counter()
        # This is lightweight dictionary assembly over the completed snapshot.
        # Sending it through HA's shared executor adds queue latency without
        # offloading meaningful CPU work.
        dashboard_attributes = _build_overview_attributes(dashboard_snapshot)
        dashboard_duration = time.perf_counter() - dashboard_started
        if dashboard_duration >= 1.0:
            _LOGGER.warning(
                "Dashboard overview materialization took %.3fs (rooms=%d)",
                dashboard_duration,
                len(result.get("rooms", {})),
            )
        dashboard_snapshot.update(dashboard_attributes)
        self._dashboard_data_cache = dashboard_snapshot
        finish_stage("dashboard_snapshot_materialization")

        update_duration = time.perf_counter() - update_started
        if update_duration >= 1.0:
            slow_stages = sorted(
                stage_timings.items(), key=lambda item: item[1], reverse=True
            )
            _LOGGER.warning(
                "Heating Intelligence coordinator update took %.3f s "
                "(rooms=%d, circuits=%d, stages=%s)",
                update_duration,
                len(result.get("rooms", {})),
                len(self.entry.options.get("ufh_circuits", [])),
                ", ".join(f"{name}={duration:.3f}s" for name, duration in slow_stages[:5]),
            )
        else:
            _LOGGER.debug("Heating Intelligence coordinator update took %.3f s", update_duration)
        return result


def _as_float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _build_room_analytics(room_inputs: dict, thermal_cache: dict | None = None) -> tuple[dict, dict]:
    """Build live room summaries while caching expensive sample-derived work."""
    results = {}
    next_cache = {}
    thermal_cache = thermal_cache or {}
    for room_id, inputs in room_inputs.items():
        room_history = inputs["history"]
        now = inputs["now"]
        ac_configured = inputs["ac_power_sensor_configured"]
        cached = thermal_cache.get(room_id) or {}

        statistics_key = room_thermal_cache_key(
            room_history, now, ac_power_sensor_configured=ac_configured
        )
        statistics_hit = cached.get("statistics_key") == statistics_key
        thermal = (
            cached["thermal_statistics"]
            if statistics_hit
            else thermal_statistics(room_history, now)
        )

        learning_key = room_thermal_learning_cache_key(
            room_history, now, ac_power_sensor_configured=ac_configured
        )
        learning_hit = cached.get("learning_key") == learning_key
        learned_modes = (
            cached["learned_modes"]
            if learning_hit
            else build_room_thermal_modes(
                room_history.get("temperature_samples", []), now, ac_configured
            )
        )
        # Apply live sensor values each refresh without rescanning the 30-day history.
        thermal_model = build_room_thermal_model(
            room_history, now, inputs["temperature"], inputs["demand"],
            ac_configured, inputs["external_heating_active"],
            inputs["window_open"], inputs["window_state_known"],
            inputs["window_contact_configured"], inputs["demand_state_known"],
            learned_modes=learned_modes,
        )
        next_cache[room_id] = {
            "statistics_key": statistics_key,
            "thermal_statistics": thermal,
            "learning_key": learning_key,
            "learned_modes": learned_modes,
        }
        results[room_id] = {
            "statistics": room_statistics(room_history, now),
            "thermal": thermal,
            "thermal_model": thermal_model,
            "thermal_statistics_cache_hit": statistics_hit,
            "thermal_learning_cache_hit": learning_hit,
        }
    return results, next_cache

