"""Regression contracts for live performance and payload profiling."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
COORDINATOR = ROOT / "custom_components" / "heating_intelligence" / "coordinator.py"
PROFILE_TOOL = ROOT / "tools" / "profile_recorder_payloads.py"


def test_live_coordinator_keeps_stage_timing_and_slow_update_warning():
    source = COORDINATOR.read_text(encoding="utf-8")
    assert "time.perf_counter()" in source
    assert 'if update_duration >= 1.0:' in source
    assert "Heating Intelligence coordinator update took %.3f s" in source
    assert "slow_stages[:5]" in source


def test_live_coordinator_does_not_import_or_query_recorder_history():
    source = COORDINATOR.read_text(encoding="utf-8")
    assert "get_significant_states" not in source
    assert "build_recorder_history_summary" not in source
    assert "_async_recorder_history_summary" not in source
    assert "_apply_physical_model_experiments" not in source


def test_payload_profiler_reports_bounded_recorder_size_and_peak_memory(tmp_path):
    payload = {
        "overview_payload_format": "json_chunks",
        "overview_payload_part_count": 1,
        "overview_payload_characters": 25000,
        "room_count": 9,
        "heating_rooms": 3,
        "average_room_temperature": 21.0,
        "rooms": {"living": {"history": "x" * 25000}},
    }
    source = tmp_path / "overview.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(PROFILE_TOOL), str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["under_recorder_limit"] is True
    assert report["recorder_safe_overview_bytes"] < report["recorder_limit_bytes"]
    assert report["peak_python_allocation_bytes"] > 0
    assert report["elapsed_seconds"] >= 0
