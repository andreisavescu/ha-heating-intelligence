"""Tests for sparse room thermal analytics."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

PATH = Path(__file__).parents[1] / "custom_components" / "heating_intelligence" / "thermal_analytics.py"
SPEC = importlib.util.spec_from_file_location("thermal_analytics", PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_heating_response_and_temperature_trend():
    room = {}
    start = datetime(2026, 11, 12, 7, 0, tzinfo=timezone.utc)
    MODULE.record_temperature_sample(room, start, 20.0, False, False)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=10), 20.0, True, False)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=20), 20.5, True, False)
    stats = MODULE.thermal_statistics(room, start + timedelta(minutes=20))
    assert stats["heating_response_minutes"] == 10
    assert stats["temperature_change_1h"] is None
    assert stats["temperature_sample_count"] == 3


def test_cooling_rate_excludes_open_window_periods():
    room = {}
    start = datetime(2026, 11, 12, 7, 0, tzinfo=timezone.utc)
    MODULE.record_temperature_sample(room, start, 22.0, False, False)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=30), 21.5, False, False)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=40), 21.0, False, True)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=50), 20.5, False, True)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=60), 20.5, False, False)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=90), 20.0, False, False)
    stats = MODULE.thermal_statistics(room, start + timedelta(minutes=90))
    assert stats["cooling_rate_c_per_hour"] == 1.0
    assert stats["heat_retention_hours_per_degree"] == 1.0


def test_temperature_samples_are_sparse_and_retained():
    room = {}
    start = datetime(2026, 11, 12, 7, 0, tzinfo=timezone.utc)
    MODULE.record_temperature_sample(room, start, 20.0, False, False)
    MODULE.record_temperature_sample(room, start + timedelta(minutes=1), 20.05, False, False)
    assert len(room["temperature_samples"]) == 1


def test_temperature_history_is_fifty_days_and_prunes_when_sensor_is_unavailable():
    now = datetime(2026, 12, 29, 7, 0, tzinfo=timezone.utc)
    expired = now - timedelta(days=51)
    retained = now - timedelta(days=49)
    room = {"temperature_samples": [
        {"time": expired.isoformat(), "temperature": 20.0,
         "demand": False, "window_open": False},
        {"time": retained.isoformat(), "temperature": 20.1,
         "demand": False, "window_open": False},
    ]}

    assert MODULE.RETENTION_DAYS == 50
    MODULE.record_temperature_sample(room, now, None, False, False)

    assert [item["time"] for item in room["temperature_samples"]] == [
        retained.isoformat()
    ]


def test_heating_response_uses_only_the_latest_twenty_responses_in_fifty_days():
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    samples = []

    def add(stamp, temperature, demand):
        samples.append({
            "time": stamp.isoformat(),
            "temperature": temperature,
            "demand": demand,
            "window_open": False,
            "external_heating": False,
            "window_state_known": True,
            "demand_state_known": True,
        })

    # This older 60-minute response must fall outside the 50-day window.
    old_start = now - timedelta(days=51)
    add(old_start, 20.0, False)
    add(old_start + timedelta(minutes=1), 20.0, True)
    add(old_start + timedelta(minutes=61), 20.5, True)
    add(old_start + timedelta(minutes=62), 20.5, False)

    # Twenty recent cycles each respond in ten minutes.
    cursor = now - timedelta(hours=12)
    for index in range(20):
        baseline = 21.0 + index * 0.01
        add(cursor, baseline, False)
        add(cursor + timedelta(minutes=1), baseline, True)
        add(cursor + timedelta(minutes=11), baseline + 0.5, True)
        add(cursor + timedelta(minutes=12), baseline + 0.5, False)
        cursor += timedelta(minutes=30)

    stats = MODULE.thermal_statistics(
        {"temperature_samples": samples}, now
    )
    assert stats["heating_response_minutes"] == 10.0
    assert stats["heating_response_samples"] == 20


def test_room_thermal_cache_key_tracks_samples_and_minute_not_live_state():
    room = {"temperature_samples": [
        {"time": "2026-11-12T07:00:00+00:00", "temperature": 20.0},
        {"time": "2026-11-12T07:10:00+00:00", "temperature": 20.2},
    ]}
    now = datetime(2026, 11, 12, 7, 10, 5, tzinfo=timezone.utc)
    first = MODULE.room_thermal_cache_key(room, now, ac_power_sensor_configured=False)
    assert MODULE.room_thermal_cache_key(
        room, now.replace(second=45), ac_power_sensor_configured=False
    ) == first
    assert MODULE.room_thermal_cache_key(
        room, now + timedelta(minutes=1), ac_power_sensor_configured=False
    ) != first
    room["temperature_samples"].append(
        {"time": "2026-11-12T07:11:00+00:00", "temperature": 20.4}
    )
    assert MODULE.room_thermal_cache_key(
        room, now, ac_power_sensor_configured=False
    ) != first


def test_room_learning_cache_key_changes_only_for_new_samples_or_new_day():
    room = {"temperature_samples": [
        {"time": "2026-11-12T07:00:00+00:00", "temperature": 20.0},
    ]}
    now = datetime(2026, 11, 12, 7, 10, 5, tzinfo=timezone.utc)
    first = MODULE.room_thermal_learning_cache_key(room, now)
    assert MODULE.room_thermal_learning_cache_key(
        room, now + timedelta(minutes=30)
    ) == first
    assert MODULE.room_thermal_learning_cache_key(
        room, now + timedelta(days=1)
    ) != first


def test_record_temperature_sample_does_not_rebuild_history_when_no_pruning_is_needed():
    room = {"temperature_samples": [
        {"time": "2026-11-12T07:00:00+00:00", "temperature": 20.0,
         "demand": False, "window_open": False},
    ]}
    samples = room["temperature_samples"]
    MODULE.record_temperature_sample(
        room, datetime(2026, 11, 12, 7, 1, tzinfo=timezone.utc),
        20.0, False, False,
    )
    assert room["temperature_samples"] is samples


def test_record_temperature_sample_prunes_expired_samples():
    now = datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc)
    expired = now - timedelta(days=51)
    room = {"temperature_samples": [
        {"time": expired.isoformat(), "temperature": 20.0,
         "demand": False, "window_open": False},
    ]}
    MODULE.record_temperature_sample(room, now, 20.5, False, False)
    assert len(room["temperature_samples"]) == 1
    assert room["temperature_samples"][0]["time"] == now.isoformat()


def test_room_learning_cache_key_tracks_utc_cutoff_day():
    local_before_utc_midnight = datetime(
        2026, 11, 12, 1, 30, tzinfo=timezone(timedelta(hours=2))
    )
    local_after_utc_midnight = local_before_utc_midnight + timedelta(hours=1)
    room = {"temperature_samples": []}
    assert local_before_utc_midnight.date() == local_after_utc_midnight.date()
    assert MODULE.room_thermal_learning_cache_key(
        room, local_before_utc_midnight
    ) != MODULE.room_thermal_learning_cache_key(room, local_after_utc_midnight)
