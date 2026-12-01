"""Tests for separate background and window-event ventilation heat loss."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "ventilation_heat_loss_test",
    ROOT / "custom_components" / "heating_intelligence" / "ventilation_heat_loss.py",
)
MODULE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MODULE)


def test_background_sensible_loss_uses_humidity_ach_candidate():
    result = MODULE.build_ventilation_heat_loss(
        [{"id": "bedroom", "volume_m3": 32}],
        {"rooms": {"bedroom": {"status": "humidity_decay_ach_candidate", "ach": 0.5, "confidence": "medium"}}},
        {"rooms": {}},
        {"bedroom": 21},
        5,
        now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
    )
    room = result["rooms"]["bedroom"]
    assert room["background_sensible_heat_loss_w"] == 85.25
    assert room["window_event_sensible_heat_loss_wh_24h"] == 0
    assert room["total_ventilation_loss_wh_24h"] == 2045.95


def test_window_event_energy_is_separate_and_not_added_to_background_ach():
    now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    result = MODULE.build_ventilation_heat_loss(
        [{"id": "bedroom", "volume_m3": 32}],
        {"rooms": {"bedroom": {"status": "humidity_decay_ach_candidate", "ach": 0.5, "confidence": "low"}}},
        {"rooms": {"bedroom": {"events": [
            {"closed_at": "2026-12-02T10:00:00+00:00", "status": "humidity_exchange_candidate", "estimated_sensible_heat_loss_wh": 120}
        ]}}},
        {"bedroom": 21},
        5,
        now=now,
    )
    room = result["rooms"]["bedroom"]
    assert room["background_ach"] == 0.5
    assert room["background_sensible_heat_loss_w"] == 85.25
    assert room["window_event_sensible_heat_loss_wh_24h"] == 120
    assert room["total_ventilation_loss_wh_24h"] == 2165.95
    assert result["window_event_sensible_heat_loss_wh_24h"] == 120


def test_missing_background_measurements_do_not_invent_total_energy():
    result = MODULE.build_ventilation_heat_loss(
        [{"id": "bedroom", "area_m2": 12}],
        {"rooms": {"bedroom": {"status": "awaiting_observation", "ach": None}}},
        {"rooms": {}},
        {"bedroom": 21},
        5,
    )
    room = result["rooms"]["bedroom"]
    assert room["background_sensible_heat_loss_w"] is None
    assert room["total_ventilation_loss_wh_24h"] is None



def test_window_event_energy_remains_reported_when_background_ach_is_unavailable():
    result = MODULE.build_ventilation_heat_loss(
        [{"id": "bedroom", "volume_m3": 32}],
        {"rooms": {"bedroom": {"status": "awaiting_observation", "ach": None}}},
        {"rooms": {"bedroom": {"events": [
            {
                "closed_at": "2026-12-02T10:00:00+00:00",
                "status": "humidity_exchange_candidate",
                "estimated_sensible_heat_loss_wh": 95,
            }
        ]}}},
        {"bedroom": 21},
        5,
        now=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
    )
    room = result["rooms"]["bedroom"]
    assert room["background_sensible_heat_loss_w"] is None
    assert room["window_event_sensible_heat_loss_wh_24h"] == 95
    assert room["total_ventilation_loss_wh_24h"] == 95
    assert room["total_24h_method"] == "observed_window_event_energy_only_background_unavailable"
