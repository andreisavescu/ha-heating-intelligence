"""Recorder-safe serialization helpers for detailed diagnostic payloads."""

import json

# Home Assistant Recorder refuses state attributes larger than 16,384 bytes.
# Keep a margin for serialization/storage overhead and future small additions.
OVERVIEW_ATTRIBUTE_MAX_BYTES = 16_000


def limit_recorder_attributes(attributes: dict, max_bytes: int = OVERVIEW_ATTRIBUTE_MAX_BYTES) -> dict:
    """Return overview attributes guaranteed to fit within the Recorder byte limit."""
    result = dict(attributes)

    def serialized_size(value: dict) -> int:
        return len(json.dumps(
            value,
            ensure_ascii=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8"))

    # Remove optional, bulky fields first; the full overview remains available
    # through the dedicated JSON chunk entities.
    for key in ("rooms", "pump_synchronization", "pwm_timers", "pumps"):
        if serialized_size(result) <= max_bytes:
            break
        result.pop(key, None)

    if serialized_size(result) <= max_bytes:
        return result

    # Last-resort compact contract: retain key status and numeric summaries.
    # This path protects Recorder even if a future attribute grows unexpectedly.
    keep = (
        "overview_payload_format",
        "overview_payload_part_count",
        "overview_payload_characters",
        "room_count",
        "heating_rooms",
        "average_room_temperature",
        "water_temperature",
        "water_return_temperature",
        "running_pumps",
        "total_pump_power",
        "total_pump_energy",
    )
    compact = {key: result[key] for key in keep if key in result}
    if serialized_size(compact) > max_bytes:
        raise ValueError("Compact Heating Intelligence overview exceeds Recorder attribute limit")
    return compact


def limit_diagnostic_attributes(
    attributes: dict, max_bytes: int = 15_000
) -> dict:
    """Bound diagnostic entity attributes while retaining useful scalar summaries.

    Detailed nested audit structures remain in coordinator data for live
    dashboard/API consumers. Recorder-facing entity attributes retain the
    compact top-level summary and explicitly report which nested sections
    were omitted to stay below Home Assistant's 16 KiB limit.
    """
    result = dict(attributes)

    def serialized_size(value: dict) -> int:
        return len(json.dumps(
            value,
            ensure_ascii=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8"))

    omitted = []
    nested_keys = sorted(
        (
            key for key, value in result.items()
            if isinstance(value, (dict, list, tuple))
        ),
        key=lambda key: serialized_size({key: result[key]}),
        reverse=True,
    )
    for key in nested_keys:
        if serialized_size(result) <= max_bytes:
            break
        result.pop(key, None)
        omitted.append(key)

    if omitted:
        result["recorder_attributes_truncated"] = True
        result["recorder_omitted_sections"] = omitted

    if serialized_size(result) > max_bytes:
        # Defensive fallback for unexpectedly large scalar/string attributes.
        result = {
            key: value for key, value in result.items()
            if key not in {"recorder_omitted_sections"}
            and isinstance(value, (str, int, float, bool, type(None)))
        }
        result["recorder_attributes_truncated"] = True
        result["recorder_omitted_sections"] = omitted + ["oversized_scalar_fields"]
    if serialized_size(result) > max_bytes:
        raise ValueError("Compact diagnostic attributes exceed Recorder limit")
    return result


BOILER_EXPERIMENT_ATTRIBUTE_KEYS = (
    "boiler_meter_interval_input_kwh", "boiler_meter_interval_useful_heat_kwh",
    "boiler_meter_interval_seconds", "boiler_allocation_status",
    "boiler_meter_sync_count", "boiler_last_meter_sync",
    "boiler_meter_reset_detected", "boiler_meter_reset_count",
    "boiler_efficiency_assumption", "boiler_gas_energy_factor_kwh_m3",
    "boiler_calibration_factor", "boiler_modulation_calibration_status",
    "boiler_calibration_daily_status", "boiler_calibration_daily_reason",
    "boiler_heating_season", "boiler_energy_model_note",
)


def compact_boiler_experiment_attributes(data: dict) -> dict:
    """Return scalar diagnostics only; retained ledgers stay in persistent storage."""
    return {
        key: data[key] for key in BOILER_EXPERIMENT_ATTRIBUTE_KEYS
        if key in data and (
            data[key] is None or isinstance(data[key], (str, int, float, bool))
        )
    }


# Fixed sensor slots allow payloads to grow without silently losing later chunks.
DIAGNOSTIC_PAYLOAD_PARTS = 16
# The overview contains per-room temperature and demand history. The current
# installation payload is >950 kB (107 chunks at 9 kB), so it needs a larger
# dedicated slot pool. Keep the other diagnostic streams on the smaller pool.
OVERVIEW_PAYLOAD_PARTS = 128


def serialize_payload_chunks(payload, chunk_size: int = 9000) -> tuple[list[str], int]:
    """Serialize a payload as deterministic ASCII JSON and split it into safe chunks."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    serialized = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )
    chunks = [
        serialized[index:index + chunk_size]
        for index in range(0, len(serialized), chunk_size)
    ] or ["{}"]
    return chunks, len(serialized)
