"""Window, CO2 and humidity based ventilation identification.

Estimates are deliberately observational: CO2 decay is usable only during a
known window-open interval and uses the lowest recent concentration as an
estimated background. Humidity decay is reported as corroborating evidence,
not as an independent ACH measurement, because occupant moisture generation
is not observed.
"""
from __future__ import annotations

import math
from datetime import datetime
from statistics import median
from typing import Any

OUTDOOR_CO2_ASSUMPTION_PPM = 398.0
OUTDOOR_CO2_MEASURED_RANGE_PPM = (395.0, 400.0)
MIN_INTERVAL_MINUTES = 5.0
MAX_INTERVAL_HOURS = 4.0


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _stamp(sample: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(sample.get("timestamp")))
    except (TypeError, ValueError):
        return None


def _absolute_humidity_g_m3(temp_c: float, rh_percent: float) -> float | None:
    if not -40 <= temp_c <= 60 or not 0 < rh_percent <= 100:
        return None
    saturation_hpa = 6.112 * math.exp((17.67 * temp_c) / (temp_c + 243.5))
    return 216.7 * ((rh_percent / 100.0) * saturation_hpa) / (temp_c + 273.15)


def _window_open(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"on", "open", "true", "1", "opening"}:
        return True
    if text in {"off", "closed", "false", "0", "closing"}:
        return False
    return None


def _room_observation(sample: dict, room_id: str) -> dict:
    return (sample.get("rooms") or {}).get(room_id) or {}


def build_ventilation_learning(
    samples: list[dict],
    rooms: list[dict],
    outdoor_temperature_c: float | None = None,
    outdoor_humidity_percent: float | None = None,
    current_room_temperatures: dict[str, float] | None = None,
    outdoor_co2_ppm: float = OUTDOOR_CO2_ASSUMPTION_PPM,
    outdoor_co2_range_ppm: tuple[float, float] = OUTDOOR_CO2_MEASURED_RANGE_PPM,
) -> dict:
    """Estimate ACH candidates from CO2 decay; use humidity as corroboration."""
    current_room_temperatures = current_room_temperatures or {}
    outside_t = _number(outdoor_temperature_c)
    outside_rh = _number(outdoor_humidity_percent)
    co2_background = _number(outdoor_co2_ppm)
    co2_range = (
        (_number(outdoor_co2_range_ppm[0]), _number(outdoor_co2_range_ppm[1]))
        if isinstance(outdoor_co2_range_ppm, (tuple, list)) and len(outdoor_co2_range_ppm) == 2
        else OUTDOOR_CO2_MEASURED_RANGE_PPM
    )
    if co2_background is None or co2_background < 250 or co2_background > 1000:
        co2_background = OUTDOOR_CO2_ASSUMPTION_PPM
    outside_ah = _absolute_humidity_g_m3(outside_t, outside_rh) if outside_t is not None and outside_rh is not None else None
    ordered = sorted(
        (sample for sample in samples if _stamp(sample) is not None),
        key=lambda item: _stamp(item),
    )
    room_results = {}
    for room in rooms:
        rid = str(room.get("id", "unknown"))
        volume = _number(room.get("volume_m3"))
        observations = []
        for sample in ordered:
            state = _room_observation(sample, rid)
            channels = sample.get("channels") or {}
            observations.append({
                "time": _stamp(sample),
                "window": _window_open(state.get("window")),
                "co2": _number(state.get("co2")),
                "temperature": _number(state.get("temperature")),
                "humidity": _number(state.get("humidity")),
                "outdoor_humidity": _number(channels.get("outdoor_humidity")),
                "outdoor_temperature": _number(channels.get("outdoor_temperature")),
            })
        co2_candidates = []
        humidity_candidates = []
        open_events = 0
        for first, last in zip(observations, observations[1:]):
            if first["window"] is True:
                open_events += 1
            if first["window"] is not True or last["window"] is not True:
                continue
            minutes = (last["time"] - first["time"]).total_seconds() / 60
            if not MIN_INTERVAL_MINUTES <= minutes <= MAX_INTERVAL_HOURS * 60:
                continue
            hours = minutes / 60
            c1, c2 = first["co2"], last["co2"]
            # Use only a decay segment above the assumed outdoor background.
            if c1 is not None and c2 is not None and c1 > c2 > co2_background + 25:
                ach = -math.log((c2 - co2_background) /
                                (c1 - co2_background)) / hours
                if 0 < ach <= 30:
                    sensitivity = []
                    for background in co2_range:
                        if background is not None and c1 > c2 > background + 25:
                            candidate_ach = -math.log((c2 - background) / (c1 - background)) / hours
                            if 0 < candidate_ach <= 30:
                                sensitivity.append(candidate_ach)
                    co2_candidates.append({
                        "ach": ach, "duration_minutes": minutes,
                        "start_co2_ppm": c1, "end_co2_ppm": c2,
                        "outdoor_co2_background_ppm": co2_background,
                        "ach_sensitivity_range_for_outdoor_co2_ppm": (
                            {"minimum": round(min(sensitivity), 3), "maximum": round(max(sensitivity), 3)}
                            if sensitivity else None
                        ),
                        "method": "co2_decay_open_window",
                    })
            pair_outside_t = last["outdoor_temperature"] if last["outdoor_temperature"] is not None else outside_t
            pair_outside_rh = last["outdoor_humidity"] if last["outdoor_humidity"] is not None else outside_rh
            pair_outside_ah = (
                _absolute_humidity_g_m3(pair_outside_t, pair_outside_rh)
                if pair_outside_t is not None and pair_outside_rh is not None else None
            )
            if pair_outside_ah is not None and first["temperature"] is not None and last["temperature"] is not None:
                ah1 = _absolute_humidity_g_m3(first["temperature"], first["humidity"]) if first["humidity"] is not None else None
                ah2 = _absolute_humidity_g_m3(last["temperature"], last["humidity"]) if last["humidity"] is not None else None
                if ah1 is not None and ah2 is not None and ah1 > ah2 > pair_outside_ah + 0.3:
                    ach_h = -math.log((ah2 - pair_outside_ah) / (ah1 - pair_outside_ah)) / hours
                    if 0 < ach_h <= 30:
                        humidity_candidates.append(ach_h)
        ach_values = [x["ach"] for x in co2_candidates]
        ach_median = median(ach_values) if ach_values else None
        temp = _number(current_room_temperatures.get(rid))
        sensible_loss = (
            0.333 * ach_median * volume * (temp - outside_t)
            if ach_median is not None and volume and temp is not None and outside_t is not None
            else None
        )
        room_results[rid] = {
            "status": "co2_decay_candidates_available" if ach_median is not None else "awaiting_valid_co2_decay_window",
            "volume_m3": volume,
            "known_window_open_event_intervals": open_events,
            "co2_decay_candidate_count": len(co2_candidates),
            "ach_estimate": round(ach_median, 3) if ach_median is not None else None,
            "ach_candidate_range": (
                {"minimum": round(min(ach_values), 3), "maximum": round(max(ach_values), 3)}
                if ach_values else None
            ),
            "co2_candidates": [
                {**item, "ach": round(item["ach"], 3)} for item in co2_candidates[-20:]
            ],
            "humidity_decay_candidate_count": len(humidity_candidates),
            "humidity_decay_ach_median": round(median(humidity_candidates), 3) if humidity_candidates else None,
            "humidity_is_corroboration_only": True,
            "sensible_ventilation_heat_loss_w": round(sensible_loss, 1) if sensible_loss is not None else None,
            "sensible_heat_loss_method": "0.333 * ACH * room_volume_m3 * (indoor_outdoor_delta_C)",
            "latent_heat_loss_w": None,
            "latent_loss_status": "withheld_until_moisture_balance_and_outdoor_humidity_are_validated",
            "outdoor_co2_background_ppm": co2_background,
            "outdoor_co2_background_range_ppm": list(co2_range),
            "outdoor_co2_background_source": "user_reported_outdoor_measurement",
            "limitations": [
                "Outdoor CO2 uses the user's reported 395–400 ppm range (398 ppm midpoint); a continuous outdoor sensor is not configured.",
                "CO2 generation during the decay interval biases ACH low; occupancy must be absent or stable.",
                "Humidity decay is corroboration only because occupant moisture generation is not measured.",
                "Heat loss is a sensible ventilation estimate at the supplied indoor and outdoor temperatures.",
                "No ACH estimate is promoted to an accepted building parameter automatically.",
            ],
        }
    available = sum(value["ach_estimate"] is not None for value in room_results.values())
    return {
        "status": "ventilation_candidates_available" if available else "awaiting_observable_window_events",
        "method": "window_gated_co2_decay_with_humidity_corroboration",
        "outdoor_co2_background_ppm": co2_background,
        "outdoor_co2_background_range_ppm": list(co2_range),
        "outdoor_co2_background_source": "user_reported_outdoor_measurement",
        "rooms_with_ach_candidates": available,
        "rooms_configured": len(rooms),
        "outdoor_temperature_c": outside_t,
        "outdoor_absolute_humidity_g_m3": round(outside_ah, 2) if outside_ah is not None else None,
        "rooms": room_results,
        "promotion_policy": "diagnostic_candidates_only_no_automatic_ach_or_rc_parameter_promotion",
    }
