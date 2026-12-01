from datetime import datetime, timedelta, timezone

import custom_components.heating_intelligence.retrospective_ventilation as ventilation
from custom_components.heating_intelligence.retrospective_ventilation import build_retrospective_ventilation_learning


def _sample(stamp, window, co2=None, co2_stamp=None, temp=None, temp_stamp=None,
            humidity=None, humidity_stamp=None, outdoor=5):
    room = {"window": window, "window_timestamp": stamp}
    if co2 is not None:
        room.update({"co2": co2, "co2_timestamp": co2_stamp or stamp})
    if temp is not None:
        room.update({"temperature": temp, "temperature_timestamp": temp_stamp or stamp})
    if humidity is not None:
        room.update({"humidity": humidity, "humidity_timestamp": humidity_stamp or stamp})
    return {
        "timestamp": stamp,
        "rooms": {"bedroom": room},
        "channels": {
            "outdoor_temperature": outdoor,
            "outdoor_temperature_timestamp": stamp,
        },
    }


def test_window_event_uses_dense_co2_and_delayed_temperature_humidity():
    samples = [
        _sample("2026-12-01T09:55:00+00:00", "off", temp=21, temp_stamp="2026-12-01T09:55:00+00:00",
                humidity=50, humidity_stamp="2026-12-01T09:55:00+00:00"),
        _sample("2026-12-01T10:00:00+00:00", "on", co2=1200),
        _sample("2026-12-01T10:03:00+00:00", "on", co2=900),
        _sample("2026-12-01T10:06:00+00:00", "on", co2=700),
        _sample("2026-12-01T10:07:00+00:00", "off"),
        _sample("2026-12-01T10:17:00+00:00", "off", temp=20.8,
                temp_stamp="2026-12-01T10:17:00+00:00", humidity=46,
                humidity_stamp="2026-12-01T10:17:00+00:00"),
    ]
    result = build_retrospective_ventilation_learning(
        samples, [{"id": "bedroom", "volume_m3": 50}], outdoor_temperature_c=5
    )
    room = result["rooms"]["bedroom"]
    event = room["events"][0]
    assert result["window_events_detected"] == 1
    assert event["co2_fit"]["ach"] is not None
    assert event["temperature_sensor_update_lag_minutes"] == 10
    assert event["humidity_sensor_update_lag_minutes"] == 10
    assert event["indoor_temperature_before_open_c"] == 21
    assert event["estimated_event_heat_loss_wh"] is not None
    assert result["solver_input_enabled"] is False


def test_window_event_without_co2_decay_is_still_retained():
    samples = [
        _sample("2026-12-01T09:55:00+00:00", "off"),
        _sample("2026-12-01T10:00:00+00:00", "on", co2=600),
        _sample("2026-12-01T10:03:00+00:00", "on", co2=610),
        _sample("2026-12-01T10:06:00+00:00", "on", co2=620),
        _sample("2026-12-01T10:07:00+00:00", "off"),
    ]
    result = build_retrospective_ventilation_learning(
        samples, [{"id": "bedroom", "volume_m3": 50}], outdoor_temperature_c=5
    )
    assert result["window_events_detected"] == 1
    assert result["rooms"]["bedroom"]["events"][0]["co2_fit"]["ach"] is None



def test_large_history_indexes_sensor_observations_once(monkeypatch):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    samples = []
    for event_index in range(12):
        opened = start + timedelta(hours=event_index)
        samples.extend([
            _sample((opened - timedelta(minutes=1)).isoformat(), "off"),
            _sample(opened.isoformat(), "on", co2=1200),
            _sample((opened + timedelta(minutes=3)).isoformat(), "on", co2=900),
            _sample((opened + timedelta(minutes=6)).isoformat(), "on", co2=700),
            _sample((opened + timedelta(minutes=7)).isoformat(), "off"),
            _sample((opened + timedelta(minutes=17)).isoformat(), "off", temp=20.8,
                    humidity=46),
        ])

    original_stamp = ventilation._stamp
    stamp_calls = 0

    def counted_stamp(value):
        nonlocal stamp_calls
        stamp_calls += 1
        return original_stamp(value)

    monkeypatch.setattr(ventilation, "_stamp", counted_stamp)
    result = build_retrospective_ventilation_learning(
        samples, [{"id": "bedroom", "volume_m3": 50}], outdoor_temperature_c=5
    )

    assert result["window_events_detected"] == 12
    # Timestamp parsing should scale with Recorder rows, not rows multiplied
    # by the number of detected window events.
    assert stamp_calls <= len(samples) * 7
