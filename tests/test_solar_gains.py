from datetime import datetime, timezone

from custom_components.heating_intelligence.solar_gains import estimate_solar_gains


def test_solar_gain_is_allocated_to_configured_room_and_window():
    windows = [{
        "id": "living_south", "room_id": "living", "orientation": "south",
        "glass_area_m2": 4.0, "glazing": "triple", "shading": "none",
        "shading_behaviour": "raised_when_sunny",
    }]
    result = estimate_solar_gains(
        windows, 500, "W/m²", 45.0, 25.0,
        datetime(2026, 6, 21, 10, 0, tzinfo=timezone.utc),
    )
    assert result["status"] == "estimated"
    assert result["windows_used"] == 1
    assert result["solar_gain_w"] > 0
    assert result["rooms"]["living"]["solar_gain_w"] == result["solar_gain_w"]


def test_lux_reading_is_converted_to_approximate_irradiance():
    result = estimate_solar_gains(
        [{"room_id": "living", "orientation": "south", "glass_area_m2": 4}],
        60000, "lux", 45.0, 25.0, datetime(2026, 6, 21, 10, tzinfo=timezone.utc),
    )
    assert result["status"] == "estimated"
    assert result["solar_gain_w"] > 0


def test_missing_unit_withholds_estimate_instead_of_assuming_w_per_m2():
    result = estimate_solar_gains(
        [{"room_id": "living", "orientation": "south", "glass_area_m2": 4}],
        500, None, 45.0, 25.0, datetime(2026, 6, 21, 10, tzinfo=timezone.utc),
    )
    assert result["status"] == "missing_or_unsupported_irradiance"
    assert result["solar_gain_w"] is None
    assert result["irradiance_unit_assumption"] == "unknown_or_missing_unit_withheld"


def test_solar_gain_is_zero_at_night():
    result = estimate_solar_gains(
        [{"room_id": "living", "orientation": "south", "glass_area_m2": 4}],
        0, "W/m²", 45.0, 25.0,
        datetime(2026, 6, 21, 0, 0, tzinfo=timezone.utc),
    )
    assert result["status"] == "night_or_no_irradiance"
    assert result["solar_gain_w"] == 0.0
