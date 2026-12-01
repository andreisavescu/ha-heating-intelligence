"""Tests for observational ventilation and heat-loss estimates."""
import importlib.util
import math
from pathlib import Path
import sys
import types

ROOT = Path(__file__).parents[1]
PACKAGE = "heating_intelligence_ventilation_test"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "heating_intelligence")]
sys.modules.setdefault(PACKAGE, package)
spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.ventilation_learning",
    ROOT / "custom_components" / "heating_intelligence" / "ventilation_learning.py",
)
MODULE = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = MODULE
spec.loader.exec_module(MODULE)
humidity_spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.humidity_ach",
    ROOT / "custom_components" / "heating_intelligence" / "humidity_ach.py",
)
HUMIDITY_MODULE = importlib.util.module_from_spec(humidity_spec)
sys.modules[humidity_spec.name] = HUMIDITY_MODULE
humidity_spec.loader.exec_module(HUMIDITY_MODULE)


def test_co2_decay_estimates_ach_only_while_window_is_open():
    samples = [
        {"timestamp": "2026-11-01T10:00:00+00:00", "rooms": {"living": {"window": "on", "co2": 1200, "temperature": 22, "humidity": 50}}},
        {"timestamp": "2026-11-01T11:00:00+00:00", "rooms": {"living": {"window": "on", "co2": 398 + (1200-398) / 2, "temperature": 21, "humidity": 48}}},
    ]
    result = MODULE.build_ventilation_learning(
        samples, [{"id": "living", "volume_m3": 90}],
        outdoor_temperature_c=5, outdoor_humidity_percent=80,
        current_room_temperatures={"living": 21},
    )
    room = result["rooms"]["living"]
    assert room["ach_estimate"] == 0.693
    assert room["sensible_ventilation_heat_loss_w"] == 332.4
    assert result["outdoor_co2_background_ppm"] == 398.0
    assert result["outdoor_co2_background_range_ppm"] == [395.0, 400.0]
    assert room["co2_candidates"][0]["ach_sensitivity_range_for_outdoor_co2_ppm"] is not None


def test_closed_or_unknown_window_does_not_promote_co2_decay_to_ach():
    samples = [
        {"timestamp": "2026-11-01T10:00:00+00:00", "rooms": {"bedroom": {"window": "off", "co2": 1200, "temperature": 21}}},
        {"timestamp": "2026-11-01T11:00:00+00:00", "rooms": {"bedroom": {"window": "off", "co2": 700, "temperature": 20}}},
    ]
    result = MODULE.build_ventilation_learning(samples, [{"id": "bedroom", "volume_m3": 30}], 5, 80, {"bedroom": 20})
    assert result["rooms"]["bedroom"]["ach_estimate"] is None
    assert result["rooms"]["bedroom"]["sensible_ventilation_heat_loss_w"] is None


def test_humidity_is_never_used_as_solo_ach_promotion():
    samples = [
        {"timestamp": "2026-11-01T10:00:00+00:00", "rooms": {"bedroom": {"window": "on", "temperature": 22, "humidity": 60}}},
        {"timestamp": "2026-11-01T11:00:00+00:00", "rooms": {"bedroom": {"window": "on", "temperature": 21, "humidity": 50}}},
    ]
    result = MODULE.build_ventilation_learning(samples, [{"id": "bedroom", "volume_m3": 30}], 5, 80, {"bedroom": 21})
    assert result["rooms"]["bedroom"]["ach_estimate"] is None
    assert result["rooms"]["bedroom"]["humidity_is_corroboration_only"] is True


from datetime import datetime, timedelta, timezone


def _relative_humidity_for_absolute_humidity(absolute_humidity, temperature_c):
    import math
    saturation_hpa = 6.112 * math.exp(17.67 * temperature_c / (temperature_c + 243.5))
    return absolute_humidity * (temperature_c + 273.15) / (216.7 * saturation_hpa) * 100


def test_humidity_decay_estimates_background_ach_from_closed_window_period():
    start = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    indoor_temp, outdoor_temp, outdoor_rh = 21.0, 5.0, 80.0
    outdoor_ah = HUMIDITY_MODULE.absolute_humidity_g_m3(outdoor_temp, outdoor_rh)
    samples = []
    for index in range(37):
        stamp = start + timedelta(minutes=5 * index)
        elapsed_hours = index * 5 / 60
        excess = 4.0 * math.exp(-0.5 * elapsed_hours)
        rh = _relative_humidity_for_absolute_humidity(outdoor_ah + excess, indoor_temp)
        samples.append({
            "timestamp": stamp.isoformat(),
            "outdoor_temperature_c": outdoor_temp,
            "outdoor_humidity_percent": outdoor_rh,
            "rooms": {
                "bedroom": {
                    "temperature_c": indoor_temp,
                    "humidity_percent": rh,
                    "co2_ppm": 650,
                    "window_open": False,
                }
            },
        })

    result = HUMIDITY_MODULE.estimate_room_humidity_ach(
        samples,
        {"id": "bedroom", "volume_m3": 32, "window_entity": "binary_sensor.window", "co2_entity": "sensor.co2"},
        now=start + timedelta(hours=3),
    )
    assert result["status"] == "humidity_decay_ach_candidate"
    assert result["ach"] == 0.5
    assert result["confidence"] == "medium"
    assert result["r_squared"] > 0.99


def test_humidity_decay_requires_closed_window_and_observable_excess():
    start = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    outdoor_ah = HUMIDITY_MODULE.absolute_humidity_g_m3(5, 80)
    samples = []
    for index in range(37):
        stamp = start + timedelta(minutes=5 * index)
        excess = 4.0 * math.exp(-0.5 * index * 5 / 60)
        rh = _relative_humidity_for_absolute_humidity(outdoor_ah + excess, 21)
        samples.append({
            "timestamp": stamp.isoformat(),
            "outdoor_temperature_c": 5,
            "outdoor_humidity_percent": 80,
            "rooms": {"bedroom": {
                "temperature_c": 21, "humidity_percent": rh,
                "window_open": True,
            }},
        })

    result = HUMIDITY_MODULE.estimate_room_humidity_ach(
        samples, {"id": "bedroom", "window_entity": "binary_sensor.window"},
        now=start + timedelta(hours=3),
    )
    assert result["ach"] is None
    assert result["status"] == "awaiting_sufficient_closed_window_humidity_samples"


def test_humidity_decay_rejects_non_decaying_moisture_excess():
    from custom_components.heating_intelligence.humidity_ach import (
        absolute_humidity_g_m3,
        estimate_room_humidity_ach,
    )

    start = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)
    outdoor_ah = absolute_humidity_g_m3(5, 80)
    rh = _relative_humidity_for_absolute_humidity(outdoor_ah + 3.0, 21)
    samples = [{
        "timestamp": (start + timedelta(minutes=5 * index)).isoformat(),
        "outdoor_temperature_c": 5,
        "outdoor_humidity_percent": 80,
        "rooms": {"bedroom": {"temperature_c": 21, "humidity_percent": rh}},
    } for index in range(37)]

    result = estimate_room_humidity_ach(
        samples, {"id": "bedroom"}, now=start + timedelta(hours=3)
    )
    assert result["ach"] is None
    assert result["status"] == "humidity_excess_not_decaying"


window_spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.window_ventilation",
    ROOT / "custom_components" / "heating_intelligence" / "window_ventilation.py",
)
WINDOW_MODULE = importlib.util.module_from_spec(window_spec)
sys.modules[window_spec.name] = WINDOW_MODULE
window_spec.loader.exec_module(WINDOW_MODULE)


def _window_event_samples(post_close_lag_minutes=5):
    start = datetime(2026, 12, 2, 9, 55, tzinfo=timezone.utc)
    outdoor_temp, outdoor_rh, indoor_temp = 5.0, 80.0, 21.0
    outdoor_ah = WINDOW_MODULE.absolute_humidity_g_m3(outdoor_temp, outdoor_rh)
    before_rh = _relative_humidity_for_absolute_humidity(outdoor_ah + 4.0, indoor_temp)
    after_rh = _relative_humidity_for_absolute_humidity(outdoor_ah + 1.5, indoor_temp)
    after_stamp = start + timedelta(minutes=35 + post_close_lag_minutes - 5)
    return [
        {
            "timestamp": start.isoformat(),
            "outdoor_temperature_c": outdoor_temp,
            "outdoor_humidity_percent": outdoor_rh,
            "outdoor_temperature_timestamp": start.isoformat(),
            "outdoor_humidity_timestamp": start.isoformat(),
            "rooms": {"bedroom": {
                "temperature_c": indoor_temp, "temperature_timestamp": start.isoformat(),
                "humidity_percent": before_rh, "humidity_timestamp": start.isoformat(),
                "window_open": False, "window_timestamp": start.isoformat(),
            }},
        },
        {
            "timestamp": (start + timedelta(minutes=5)).isoformat(),
            "outdoor_temperature_c": outdoor_temp,
            "outdoor_humidity_percent": outdoor_rh,
            "outdoor_temperature_timestamp": (start + timedelta(minutes=5)).isoformat(),
            "outdoor_humidity_timestamp": (start + timedelta(minutes=5)).isoformat(),
            "rooms": {"bedroom": {
                "temperature_c": indoor_temp, "temperature_timestamp": start.isoformat(),
                "humidity_percent": before_rh, "humidity_timestamp": start.isoformat(),
                "window_open": True, "window_timestamp": (start + timedelta(minutes=5)).isoformat(),
            }},
        },
        {
            "timestamp": (start + timedelta(minutes=35)).isoformat(),
            "outdoor_temperature_c": outdoor_temp,
            "outdoor_humidity_percent": outdoor_rh,
            "outdoor_temperature_timestamp": (start + timedelta(minutes=35)).isoformat(),
            "outdoor_humidity_timestamp": (start + timedelta(minutes=35)).isoformat(),
            "rooms": {"bedroom": {
                "temperature_c": indoor_temp, "temperature_timestamp": after_stamp.isoformat(),
                "humidity_percent": after_rh, "humidity_timestamp": after_stamp.isoformat(),
                "window_open": False, "window_timestamp": (start + timedelta(minutes=35)).isoformat(),
            }},
        },
    ]


def test_window_event_estimates_air_exchange_from_timestamped_humidity_change():
    result = WINDOW_MODULE.estimate_window_events(
        _window_event_samples(),
        {"id": "bedroom", "volume_m3": 32, "window_entity": "binary_sensor.window"},
    )
    event = result["events"][0]
    assert event["status"] == "humidity_exchange_candidate"
    assert event["air_exchange_fraction"] == 0.625
    assert event["estimated_replacement_air_volume_m3"] == 20.0
    assert event["equivalent_open_window_ach"] > 1.0
    assert event["confidence"] == "low"


def test_window_event_rejects_sensor_update_beyond_allowed_lag():
    result = WINDOW_MODULE.estimate_window_events(
        _window_event_samples(post_close_lag_minutes=60),
        {"id": "bedroom", "volume_m3": 32, "window_entity": "binary_sensor.window"},
    )
    assert result["events"][0]["status"] == "sensor_update_outside_allowed_lag"
