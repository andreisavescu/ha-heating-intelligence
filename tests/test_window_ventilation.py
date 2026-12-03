"""Tests for event-driven window ventilation estimates."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "window_ventilation_test",
    ROOT / "custom_components" / "heating_intelligence" / "window_ventilation.py",
)
MODULE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MODULE)


def _sample(stamp, indoor_rh):
    return {
        "timestamp": stamp,
        "outdoor_temperature_c": 5,
        "outdoor_humidity_percent": 80,
        "outdoor_temperature_timestamp": stamp,
        "outdoor_humidity_timestamp": stamp,
        "rooms": {
            "bedroom": {
                "temperature_c": 21,
                "temperature_timestamp": stamp,
                "humidity_percent": indoor_rh,
                "humidity_timestamp": stamp,
                # Event-based tracker is authoritative; sampled state is not
                # required to contain either transition.
                "window_open": None,
                "window_timestamp": None,
            }
        },
    }


def test_tracked_window_event_uses_delayed_humidity_observations():
    samples = [
        _sample("2026-12-02T10:00:00+00:00", 60),
        _sample("2026-12-02T10:25:00+00:00", 50),
    ]
    tracked = [{
        "room_id": "bedroom",
        "opened_at": "2026-12-02T10:05:00+00:00",
        "closed_at": "2026-12-02T10:20:00+00:00",
        "source": "home_assistant_state_changed_event",
    }]
    result = MODULE.build_window_ventilation_estimates(
        samples,
        [{"id": "bedroom", "window_entity": "binary_sensor.bedroom_window", "volume_m3": 34.05}],
        tracked_events=tracked,
    )
    room = result["rooms"]["bedroom"]
    assert room["window_event_count"] == 1
    assert room["events_with_humidity_estimate"] == 1
    event = room["events"][0]
    assert event["opened_at"] == tracked[0]["opened_at"]
    assert event["closed_at"] == tracked[0]["closed_at"]
    assert event["status"] == "humidity_exchange_candidate"
    assert event["estimated_sensible_heat_loss_wh"] > 0


def test_tracked_open_event_waits_for_close_before_estimation():
    result = MODULE.build_window_ventilation_estimates(
        [_sample("2026-12-02T10:00:00+00:00", 60)],
        [{"id": "bedroom", "window_entity": "binary_sensor.bedroom_window", "volume_m3": 34.05}],
        tracked_events=[{
            "room_id": "bedroom",
            "opened_at": "2026-12-02T10:05:00+00:00",
            "closed_at": None,
        }],
    )
    assert result["rooms"]["bedroom"]["window_event_count"] == 0
    assert result["rooms"]["bedroom"]["status"] == "awaiting_complete_window_events"


def test_async_temperature_timestamps_still_produce_event_heat_loss():
    before = {
        "timestamp": "2026-12-02T10:00:00+00:00",
        "outdoor_temperature_c": 5,
        "outdoor_humidity_percent": 80,
        "outdoor_temperature_timestamp": "2026-12-02T09:55:00+00:00",
        "outdoor_humidity_timestamp": "2026-12-02T10:00:00+00:00",
        "rooms": {"bedroom": {
            "temperature_c": 21,
            "temperature_timestamp": "2026-12-02T09:50:00+00:00",
            "humidity_percent": 60,
            "humidity_timestamp": "2026-12-02T10:00:00+00:00",
            "window_open": None,
        }},
    }
    after = {
        "timestamp": "2026-12-02T10:25:00+00:00",
        "outdoor_temperature_c": 5,
        "outdoor_humidity_percent": 80,
        "outdoor_temperature_timestamp": "2026-12-02T10:20:00+00:00",
        "outdoor_humidity_timestamp": "2026-12-02T10:25:00+00:00",
        "rooms": {"bedroom": {
            "temperature_c": 21,
            "temperature_timestamp": "2026-12-02T10:15:00+00:00",
            "humidity_percent": 50,
            "humidity_timestamp": "2026-12-02T10:25:00+00:00",
            "window_open": None,
        }},
    }
    result = MODULE.build_window_ventilation_estimates(
        [before, after],
        [{"id": "bedroom", "window_entity": "binary_sensor.bedroom_window", "volume_m3": 34.05}],
        tracked_events=[{"room_id": "bedroom", "opened_at": "2026-12-02T10:05:00+00:00", "closed_at": "2026-12-02T10:20:00+00:00"}],
    )
    event = result["rooms"]["bedroom"]["events"][0]
    assert event["status"] == "humidity_exchange_candidate"
    assert event["estimated_sensible_heat_loss_wh"] > 0
    assert event["temperature_pairing_status"] == "paired_within_45_min"
