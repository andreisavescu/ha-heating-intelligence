"""Simple room-level solar gains estimated from configured windows and solar irradiance."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

_ORIENTATION_AZIMUTH = {"north": 0.0, "east": 90.0, "south": 180.0, "west": 270.0}
_G_VALUE = {"triple": 0.50, "double": 0.60, "unknown": 0.55}
_SHADING = {"none": 1.0, "blinds": 0.70, "shutters": 0.30, "external": 0.20, "mixed": 0.50, "unknown": 0.70}
_BEHAVIOUR = {"raised_when_sunny": 1.0, "usually_closed": 0.25, "manual_variable": 0.70, "fixed": 0.50, "unknown": 0.70}


def _solar_position(now: datetime, latitude: float, longitude: float) -> tuple[float, float]:
    """Return approximate solar altitude and azimuth in degrees (azimuth from north)."""
    stamp = now.astimezone(timezone.utc)
    day = stamp.timetuple().tm_yday
    hour = stamp.hour + stamp.minute / 60 + stamp.second / 3600
    gamma = 2 * math.pi / 365 * (day - 1 + (hour - 12) / 24)
    equation = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                         - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
    declination = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
                   - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
                   - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    solar_minutes = hour * 60 + equation + 4 * longitude
    hour_angle = math.radians(solar_minutes / 4 - 180)
    lat = math.radians(latitude)
    cos_zenith = max(-1.0, min(1.0, math.sin(lat) * math.sin(declination)
                                + math.cos(lat) * math.cos(declination) * math.cos(hour_angle)))
    zenith = math.acos(cos_zenith)
    altitude = 90 - math.degrees(zenith)
    azimuth = (math.degrees(math.atan2(math.sin(hour_angle),
                 math.cos(hour_angle) * math.sin(lat) - math.tan(declination) * math.cos(lat))) + 180) % 360
    return altitude, azimuth


def _irradiance_w_m2(value: Any, unit: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    normalized = str(unit or "").strip().lower().replace(" ", "").replace("²", "2")
    scales = {
        "w/m2": 1.0,
        "kw/m2": 1000.0,
        "mw/m2": 0.001,
        # Approximate photometric-to-radiometric conversion for daylight.
        # The factor varies with spectrum, so the result remains explicitly estimated.
        "lux": 1.0 / 120.0,
        "klux": 1000.0 / 120.0,
    }
    if normalized in scales:
        return number * scales[normalized]
    # Do not suppress a useful estimate solely because a sensor omits its unit.
    # Treat unknown numeric units as W/m² rather than withholding the estimate.
    # The returned metadata makes this fallback visible to the user.
    return number


def estimate_solar_gains(
    windows: list[dict[str, Any]],
    solar_radiation: Any,
    solar_unit: Any,
    latitude: float,
    longitude: float,
    now: datetime,
) -> dict[str, Any]:
    """Estimate transmitted solar power through configured windows.

    The configured sensor is treated as global horizontal irradiance (GHI).
    A simple diffuse/direct split and vertical-plane geometry approximate
    orientation exposure; this is an estimate, not a facade pyranometer reading.
    """
    ghi = _irradiance_w_m2(solar_radiation, solar_unit)
    normalized_unit = str(solar_unit or "").strip().lower().replace(" ", "").replace("²", "2")
    if normalized_unit in {"w/m2", "kw/m2", "mw/m2"}:
        unit_assumption = "converted_from_configured_irradiance_unit"
    elif normalized_unit in {"lux", "klux"}:
        unit_assumption = "approximate_lux_to_w_m2_conversion_120_lux_per_w_m2"
    else:
        unit_assumption = "unknown_or_missing_unit_assumed_w_m2"
    rooms: dict[str, dict[str, Any]] = {}
    if ghi is None:
        return {"status": "missing_or_unsupported_irradiance", "solar_gain_w": None,
                "daily_energy_kwh": None, "rooms": {}, "windows_used": 0,
                "irradiance_unit_assumption": unit_assumption,
                "note": "Solar estimate unavailable because the sensor value is not numeric."}
    altitude, sun_azimuth = _solar_position(now, latitude, longitude)
    if altitude <= 0 or ghi <= 0:
        return {"status": "night_or_no_irradiance", "solar_gain_w": 0.0,
                "daily_energy_kwh": 0.0, "rooms": {}, "windows_used": 0,
                "sun_altitude_deg": round(altitude, 1), "note": "No above-horizon solar input."}
    diffuse = ghi * 0.25
    direct_normal = max(0.0, ghi - diffuse) / max(math.sin(math.radians(altitude)), 0.15)
    for window in windows or []:
        room_id = window.get("room_id")
        orientation = str(window.get("orientation", "")).lower()
        area = window.get("glass_area_m2")
        if not room_id or orientation not in _ORIENTATION_AZIMUTH:
            continue
        try:
            area = float(area)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(area) or area <= 0:
            continue
        delta = math.radians((sun_azimuth - _ORIENTATION_AZIMUTH[orientation] + 180) % 360 - 180)
        incidence = max(0.0, math.cos(math.radians(altitude)) * math.cos(delta))
        vertical_irradiance = direct_normal * incidence + diffuse * 0.5 + ghi * 0.05
        glazing = str(window.get("glazing", "unknown")).lower()
        shading = str(window.get("shading", "unknown")).lower()
        behaviour = str(window.get("shading_behaviour", "unknown")).lower()
        g_value = _G_VALUE.get(glazing, _G_VALUE["unknown"])
        shading_factor = _SHADING.get(shading, _SHADING["unknown"]) * _BEHAVIOUR.get(behaviour, _BEHAVIOUR["unknown"])
        power = area * vertical_irradiance * g_value * shading_factor
        item = rooms.setdefault(room_id, {"solar_gain_w": 0.0, "window_count": 0, "glass_area_m2": 0.0})
        item["solar_gain_w"] += power
        item["window_count"] += 1
        item["glass_area_m2"] += area
    total = sum(item["solar_gain_w"] for item in rooms.values())
    for item in rooms.values():
        item["solar_gain_w"] = round(item["solar_gain_w"], 1)
        item["glass_area_m2"] = round(item["glass_area_m2"], 2)
    return {
        "status": "estimated",
        "solar_gain_w": round(total, 1),
        "daily_energy_kwh": None,
        "rooms": rooms,
        "windows_used": sum(item["window_count"] for item in rooms.values()),
        "solar_irradiance_w_m2": round(ghi, 1),
        "irradiance_unit_assumption": unit_assumption,
        "sun_altitude_deg": round(altitude, 1),
        "sun_azimuth_deg": round(sun_azimuth, 1),
        "method": "approximate_vertical_facade_irradiance_from_global_horizontal_irradiance",
        "note": "Estimated solar energy transmitted through glazing. It is not the heat retained by room air; floor, walls and furnishings store part of it.",
    }
