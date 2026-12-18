"""Safe parsing and validation of offline calibrated-model imports."""
from __future__ import annotations

import json
from typing import Any

MAX_CALIBRATED_MODEL_BYTES = 5 * 1024 * 1024


def validate_calibrated_model_payload(
    payload: bytes,
    configured_room_ids: set[str] | list[str] | tuple[str, ...],
    *,
    previous: dict[str, Any] | None = None,
    checked_at: str | None = None,
) -> dict[str, Any]:
    """Parse a bounded JSON artifact and promote only validated normalized fits."""
    if not isinstance(payload, (bytes, bytearray)):
        raise ValueError("Calibrated model payload must be bytes")
    if not payload or len(payload) > MAX_CALIBRATED_MODEL_BYTES:
        raise ValueError("Calibrated model payload is empty or exceeds the 5 MiB limit")
    try:
        artifact = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError("Calibrated model must be valid UTF-8 JSON") from err
    if not isinstance(artifact, dict):
        raise ValueError("Calibrated model JSON must contain an object")

    from .validated_learning import validated_learning_from_calibrated_model

    return validated_learning_from_calibrated_model(
        artifact,
        configured_room_ids,
        checked_at=checked_at,
        previous=previous,
    )
