"""Recorder-safe serialization helpers for detailed diagnostic payloads."""

import json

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
