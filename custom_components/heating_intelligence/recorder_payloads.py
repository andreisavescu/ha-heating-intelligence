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
