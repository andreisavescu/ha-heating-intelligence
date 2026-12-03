"""Build a user-initiated archive for offline Heating Intelligence model identification."""
from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.util import dt as dt_util

from .const import CONF_CALIBRATION_HISTORY_DAYS, CONF_ROOMS, DEFAULT_CALIBRATION_HISTORY_DAYS, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _collect_entity_ids(value, key: str = "") -> set[str]:
    """Collect configured entity IDs without exporting unrelated HA entities."""
    found: set[str] = set()
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            found.update(_collect_entity_ids(child_value, str(child_key)))
    elif isinstance(value, list):
        for child in value:
            found.update(_collect_entity_ids(child, key))
    elif isinstance(value, str) and "entity" in key.lower() and "." in value:
        found.add(value)
    return found


def _state_to_dict(state):
    """Convert Recorder State objects to JSON-safe dictionaries."""
    if hasattr(state, "as_dict"):
        return state.as_dict()
    if isinstance(state, dict):
        return state
    return {"state": str(state)}


async def async_create_model_export(hass, coordinator) -> bytes:
    """Create a ZIP containing configured model inputs and their Recorder history."""
    from homeassistant.helpers import entity_registry as er

    entry = coordinator.entry
    options = dict(entry.options)
    entity_ids = _collect_entity_ids(options)

    # Include the integration's normalized room-demand entities as well as the
    # source thermostat/contact entities from the options.
    registry = er.async_get(hass)
    for room in options.get(CONF_ROOMS, []):
        room_id = room.get("id")
        if room_id:
            entity_id = registry.async_get_entity_id(
                "binary_sensor", DOMAIN, f"{DOMAIN}_{room_id}_heating_demand"
            )
            if entity_id:
                entity_ids.add(entity_id)

    history_days = int(
        options.get(CONF_CALIBRATION_HISTORY_DAYS, DEFAULT_CALIBRATION_HISTORY_DAYS)
    )
    history_days = max(7, min(365, history_days))
    end = dt_util.utcnow()
    start = end - timedelta(days=history_days)

    history = {}
    if entity_ids:
        recorder = get_instance(hass)
        raw_history = await recorder.async_add_executor_job(
            get_significant_states,
            hass,
            start,
            end,
            sorted(entity_ids),
            None,
            True,
            False,
            True,
            True,
        )
        history = {
            entity_id: [_state_to_dict(state) for state in states]
            for entity_id, states in raw_history.items()
        }

    # Capture the current computed assessment alongside the raw Recorder input.
    live_snapshot = dict(coordinator.data or {})
    persisted_history = dict(getattr(coordinator, "_history", {}) or {})
    assessment_model = {
        "format": "heating_intelligence_assessment_model",
        "format_version": 1,
        "generated_at": end.isoformat(),
        "model_status": (live_snapshot.get("thermal_model") or {}).get("status"),
        "configured_room_count": len(options.get(CONF_ROOMS, []) or []),
        "snapshot": live_snapshot,
        "persisted_learning_history": persisted_history,
    }

    manifest = {
        "format": "heating_intelligence_model_export",
        "format_version": 2,
        "created_at": end.isoformat(),
        "assessment_model_file": "assessment_model.json",
        "assessment_model_sections": sorted(live_snapshot),
        "persisted_learning_history_sections": sorted(persisted_history),
        "history_start": start.isoformat(),
        "history_end": end.isoformat(),
        "history_days": history_days,
        "entity_count": len(entity_ids),
        "entities_with_history": sum(bool(states) for states in history.values()),
        "sample_count": sum(len(states) for states in history.values()),
        "timezone": str(hass.config.time_zone),
        "notes": [
            "Recorder history is exported as recorded; no parameter fitting is performed in Home Assistant.",
            "State attributes are included where Recorder provides them.",
            "The archive may contain personal home-automation data and should be stored securely.",
        ],
    }
    config = {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "options": options,
        "rooms_for_identification": [
            {
                **room,
                "demand_entity": registry.async_get_entity_id(
                    "binary_sensor", DOMAIN, f"{DOMAIN}_{room.get('id', 'unknown')}_heating_demand"
                ) or room.get("demand_entity"),
            }
            for room in options.get(CONF_ROOMS, [])
        ],
        "channels": {
            "outdoor_temperature": options.get("outdoor_temperature_entity"),
            "solar_radiation": options.get("solar_radiation_entity"),
            "attic_temperature": options.get("attic_temperature_entity"),
            "ground_temperature": options.get("ground_temperature_entity"),
            "attic_humidity": options.get("attic_humidity_entity"),
            "outdoor_humidity": options.get("outdoor_humidity_entity"),
            "gas_consumption": options.get("gas_consumption_entity"),
            "water_supply_temperature": options.get("water_temperature_entity"),
            "water_return_temperature": options.get("return_water_temperature_entity"),
            "water_flow_rate": options.get("water_flow_rate_entity"),
            "ac_power": options.get("ac_power_entity"),
            "boiler_burner": options.get("boiler_burner_entity"),
            "boiler_modulation": options.get("boiler_modulation_entity"),
        },
    }

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
        archive.writestr("configuration.json", json.dumps(config, indent=2, default=str))
        archive.writestr("assessment_model.json", json.dumps(assessment_model, indent=2, default=str))
        archive.writestr("recorder_history.json", json.dumps(history, default=str))
        archive.writestr(
            "README.txt",
            "Heating Intelligence assessment-model export\n"
            "===================================================\n\n"
            "This archive contains the selected Heating Intelligence configuration "
            "the current computed assessment, persisted learning history, and Recorder history for configured entities. It is intended for "
            "independent review, identification, calibration and validation.\n\n"
            "No model parameters have been changed by creating this export. "
            "Keep this archive private: it may contain detailed occupancy, "
            "temperature and home-automation history.\n",
        )
    return buffer.getvalue()
