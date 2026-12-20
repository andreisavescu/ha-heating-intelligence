"""Tests for Recorder-safe diagnostic payload chunking."""

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).parents[1] / "custom_components" / "heating_intelligence" / "recorder_payloads.py"
SPEC = importlib.util.spec_from_file_location("recorder_payloads_test", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_payload_larger_than_eight_chunks_has_a_sensor_slot_for_every_chunk():
    # The reported HA payload was 80,657 characters and required nine chunks.
    chunks, total_chars = MODULE.serialize_payload_chunks({"payload": "x" * 80644}, 9000)
    assert total_chars > 8 * 9000
    assert len(chunks) == 9
    assert MODULE.DIAGNOSTIC_PAYLOAD_PARTS >= len(chunks)


def test_payload_sensor_capacity_allows_growth_beyond_current_nine_chunks():
    assert MODULE.DIAGNOSTIC_PAYLOAD_PARTS == 16
    assert MODULE.DIAGNOSTIC_PAYLOAD_PARTS * 9000 >= 144000


def test_overview_payload_sensor_capacity_covers_large_room_history_payload():
    # The current 959,110-character overview requires 107 chunks at 9 kB.
    required_chunks = (959110 + 9000 - 1) // 9000
    assert required_chunks == 107
    assert MODULE.OVERVIEW_PAYLOAD_PARTS >= required_chunks
    assert MODULE.OVERVIEW_PAYLOAD_PARTS * 9000 >= 959110



def test_overview_attributes_are_capped_below_recorder_limit():
    attributes = {
        "overview_payload_format": "json_chunks",
        "overview_payload_part_count": 107,
        "overview_payload_characters": 959558,
        "room_count": 9,
        "heating_rooms": 3,
        "average_room_temperature": 21.4,
        "water_temperature": 35.0,
        "water_return_temperature": 29.0,
        "running_pumps": 2,
        "total_pump_power": 42.0,
        "total_pump_energy": 12.3,
        "rooms": {"room": {"history": "x" * 20000}},
        "pumps": {"pump": {"details": "x" * 20000}},
        "pwm_timers": {"timer": "x" * 20000},
        "pump_synchronization": {"diagnostics": "x" * 20000},
    }
    result = MODULE.limit_recorder_attributes(attributes)
    import json
    assert len(json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) <= 16000
    assert result["overview_payload_format"] == "json_chunks"
    assert result["room_count"] == 9
    assert "rooms" not in result


def test_overview_limit_preserves_compact_fields_when_optional_fields_are_removed():
    attributes = {
        "overview_payload_format": "json_chunks",
        "overview_payload_part_count": 1,
        "overview_payload_characters": 10,
        "room_count": 9,
        "heating_rooms": 2,
        "average_room_temperature": 20.5,
        "rooms": {"room": {"history": "x" * 20000}},
    }
    result = MODULE.limit_recorder_attributes(attributes)
    assert result["room_count"] == 9
    assert result["heating_rooms"] == 2
    assert "rooms" not in result


def test_boiler_experiment_sensor_attributes_exclude_retained_ledgers():
    import json

    history = {
        "boiler_meter_interval_input_kwh": 0.12,
        "boiler_meter_interval_useful_heat_kwh": 0.108,
        "boiler_meter_interval_seconds": 60,
        "boiler_allocation_status": "allocated",
        "boiler_meter_sync_count": 123,
        "boiler_last_meter_sync": "2026-12-18T10:00:00+00:00",
        "boiler_meter_reset_detected": False,
        "boiler_meter_reset_count": 0,
        "boiler_efficiency_assumption": 0.9,
        "boiler_gas_energy_factor_kwh_m3": 10.55,
        "boiler_calibration_factor": 1.1,
        "boiler_modulation_calibration_status": "calibrated",
        "boiler_daily_generated_heat_kwh": {f"2026-12-{day:02d}": 10.0 for day in range(1, 19)},
        "boiler_daily_room_energy_kwh": {f"2026-12-{day:02d}": {"room": 10.0} for day in range(1, 19)},
        "boiler_modulation_room_interval_diagnostics": {"room": {"payload": "x" * 20000}},
        "boiler_energy_model_note": "Compact diagnostic note.",
    }
    attributes = MODULE.compact_boiler_experiment_attributes(history)
    serialized = json.dumps(attributes, ensure_ascii=True, separators=(",", ":"))
    assert len(serialized.encode("utf-8")) < 2000
    assert attributes["boiler_allocation_status"] == "allocated"
    assert "boiler_daily_generated_heat_kwh" not in attributes
    assert "boiler_daily_room_energy_kwh" not in attributes
    assert "boiler_modulation_room_interval_diagnostics" not in attributes



def test_diagnostic_attributes_are_capped_and_report_omitted_sections():
    import json

    attributes = {
        "status": "complete",
        "configured_circuits": 16,
        "configured_rooms": 10,
        "audit": {"rooms": {f"room_{i}": {"detail": "x" * 2500} for i in range(10)}},
        "heat_delivery_calibration": {"days": [{"detail": "y" * 3000} for _ in range(8)]},
    }
    result = MODULE.limit_diagnostic_attributes(attributes)
    encoded = json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    assert len(encoded) <= 15_000
    assert result["status"] == "complete"
    assert result["configured_circuits"] == 16
    assert result["recorder_attributes_truncated"] is True
    assert result["recorder_omitted_sections"]


def test_diagnostic_attributes_preserve_full_small_audit():
    attributes = {
        "status": "complete",
        "configured_circuits": 16,
        "circuits": {"circuit_1": {"flow_l_min": 1.2}},
    }
    result = MODULE.limit_diagnostic_attributes(attributes)
    assert result == attributes
