"""Regression tests for timestamp-aligned background humidity ACH observations."""
import importlib.util
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "humidity_ach_test",
    ROOT / "custom_components" / "heating_intelligence" / "humidity_ach.py",
)
MODULE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MODULE)


def _sample(start, minute):
    stamp = start + timedelta(minutes=minute)
    outdoor_temp = 5.0
    outdoor_rh = 80.0
    outdoor_ah = MODULE.absolute_humidity_g_m3(outdoor_temp, outdoor_rh)
    excess = 4.0 * math.exp(-0.3 * minute / 60.0)
    indoor_temp = 21.0
    saturation_hpa = 6.112 * math.exp(17.67 * indoor_temp / (indoor_temp + 243.5))
    indoor_ah = outdoor_ah + excess
    indoor_rh = indoor_ah * (indoor_temp + 273.15) / (216.7 * saturation_hpa) * 100.0
    return {
        "timestamp": stamp.isoformat(),
        "outdoor_temperature_c": outdoor_temp,
        "outdoor_humidity_percent": outdoor_rh,
        "outdoor_temperature_timestamp": (stamp - timedelta(minutes=2)).isoformat(),
        "outdoor_humidity_timestamp": stamp.isoformat(),
        "rooms": {"bedroom": {
            "temperature_c": indoor_temp,
            "temperature_timestamp": (stamp - timedelta(minutes=1)).isoformat(),
            "humidity_percent": indoor_rh,
            "humidity_timestamp": stamp.isoformat(),
            "window_open": False,
        }},
    }


def test_background_ach_uses_native_sensor_times_and_deduplicates_repeated_samples():
    start = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
    samples = []
    for minute in range(0, 181, 5):
        sample = _sample(start, minute)
        samples.extend([sample, dict(sample)])  # repeated coordinator snapshot, same sensor observations

    result = MODULE.estimate_room_humidity_ach(
        samples,
        {"id": "bedroom", "window_entity": "binary_sensor.bedroom_window"},
        now=start + timedelta(hours=3),
    )
    assert result["status"] == "humidity_decay_ach_candidate"
    assert result["ach"] == 0.3
    assert result["sample_count"] == 37


def test_background_ach_rejects_temperature_humidity_pairs_that_are_too_far_apart():
    start = datetime(2026, 12, 2, 8, tzinfo=timezone.utc)
    samples = []
    for minute in range(0, 181, 5):
        sample = _sample(start, minute)
        sample["rooms"]["bedroom"]["temperature_timestamp"] = (
            start + timedelta(minutes=minute - 30)
        ).isoformat()
        samples.append(sample)

    result = MODULE.estimate_room_humidity_ach(
        samples,
        {"id": "bedroom", "window_entity": "binary_sensor.bedroom_window"},
        now=start + timedelta(hours=3),
    )
    assert result["status"] == "awaiting_sufficient_closed_window_humidity_samples"
    assert result["sample_count"] == 0
