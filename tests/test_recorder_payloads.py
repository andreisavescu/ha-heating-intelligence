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
