#!/usr/bin/env python3
"""Profile JSON payload serialization and Recorder-safe overview compaction.

Input: a UTF-8 JSON object containing the overview sensor's extra_state_attributes.
The report is deterministic apart from elapsed time and peak Python allocation.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "custom_components" / "heating_intelligence" / "recorder_payloads.py"
SPEC = importlib.util.spec_from_file_location("hi_recorder_payloads", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attributes", type=Path, help="JSON file containing overview sensor attributes")
    args = parser.parse_args()
    payload = json.loads(args.attributes.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        parser.error("input JSON must be an object")
    if isinstance(payload.get("attributes"), dict):
        payload = payload["attributes"]

    tracemalloc.start()
    started = time.perf_counter()
    chunks, characters = MODULE.serialize_payload_chunks(payload)
    serialized = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), default=str)
    compact = MODULE.limit_recorder_attributes(payload)
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    compact_bytes = len(json.dumps(compact, ensure_ascii=True, separators=(",", ":"), default=str).encode("utf-8"))
    report = {
        "input_bytes": len(serialized.encode("utf-8")),
        "serialized_characters": characters,
        "chunk_count_at_9000_characters": len(chunks),
        "recorder_safe_overview_bytes": compact_bytes,
        "recorder_limit_bytes": 16384,
        "under_recorder_limit": compact_bytes < 16384,
        "elapsed_seconds": round(elapsed, 6),
        "peak_python_allocation_bytes": peak,
    }
    print(json.dumps(report, indent=2))
    return 0 if report["under_recorder_limit"] else 1


if __name__ == "__main__":
    sys.exit(main())
