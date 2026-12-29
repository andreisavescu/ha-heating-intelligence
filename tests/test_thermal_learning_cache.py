"""Tests for cached, single-pass room thermal learning."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

PATH = Path(__file__).parents[1] / "custom_components" / "heating_intelligence" / "thermal_learning.py"
SPEC = importlib.util.spec_from_file_location("thermal_learning_cache_test", PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _samples():
    start = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    samples = []
    for index in range(13):
        samples.append({
            "time": (start + timedelta(minutes=10 * index)).isoformat(),
            "temperature": 20.0 + index * 0.1, "demand": True,
            "window_open": False, "external_heating": False,
            "window_state_known": True, "demand_state_known": True,
        })
    for index in range(13):
        samples.append({
            "time": (start + timedelta(minutes=130 + 10 * index)).isoformat(),
            "temperature": 21.2 - index * 0.1, "demand": False,
            "window_open": False, "external_heating": False,
            "window_state_known": True, "demand_state_known": True,
        })
    return samples


def test_heating_and_coasting_modes_are_learned_from_one_shared_sample_pass():
    modes = MODULE.build_room_thermal_modes(
        _samples(), datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
    )
    assert modes["heating"]["status"] == "available"
    assert modes["coasting"]["status"] == "available"
    assert modes["heating"]["valid_intervals"] == 12
    assert modes["coasting"]["valid_intervals"] == 12
    assert modes["heating"]["rate_c_per_hour"] > 0
    assert modes["coasting"]["rate_c_per_hour"] < 0


def test_thermal_learning_uses_a_fifty_day_rolling_window():
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)

    def sample(stamp):
        return {
            "time": stamp.isoformat(),
            "temperature": 20.0,
            "demand": True,
            "window_open": False,
            "external_heating": False,
            "window_state_known": True,
            "demand_state_known": True,
        }

    samples = [
        sample(now - timedelta(days=51)),
        sample(now - timedelta(days=40)),
        sample(now - timedelta(days=40) + timedelta(minutes=10)),
    ]
    modes = MODULE.build_room_thermal_modes(samples, now)

    assert MODULE.LEARNING_DAYS == 50
    assert modes["heating"]["sample_count"] == 2


def test_live_room_model_uses_precomputed_modes_without_rescanning_samples(monkeypatch):
    samples = _samples()
    now = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
    modes = MODULE.build_room_thermal_modes(samples, now)

    def unexpected_rescan(*args, **kwargs):
        raise AssertionError("precomputed modes should avoid rescanning samples")

    monkeypatch.setattr(MODULE, "build_room_thermal_modes", unexpected_rescan)
    result = MODULE.build_room_thermal_model(
        {"temperature_samples": samples}, now, 21.0, False,
        window_contact_configured=True, learned_modes=modes,
    )
    assert result["coasting"] == modes["coasting"]
    assert result["heating"] == modes["heating"]
    assert result["mode"] == "coasting"
