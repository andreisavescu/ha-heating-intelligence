"""Live humidity-decay ACH estimates from indoor and outdoor absolute humidity.

This is a bounded observational estimate of background air exchange. It only
fits periods where indoor absolute humidity is above outdoor humidity and is
decaying while configured windows are closed. It does not infer moisture
generation, so estimates remain candidates rather than calibrated building
parameters.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

HISTORY_HOURS = 8.0
MIN_FIT_HOURS = 2.0
MIN_SAMPLES = 12
MIN_START_EXCESS_G_M3 = 1.0
MIN_END_EXCESS_G_M3 = 0.25
MIN_R_SQUARED = 0.65
MIN_ACH = 0.02
MAX_ACH = 5.0
MAX_SAMPLE_GAP_MINUTES = 20.0


def _number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _stamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed
    except (TypeError, ValueError):
        return None


def absolute_humidity_g_m3(temp_c: Any, rh_percent: Any) -> float | None:
    """Convert air temperature and relative humidity to absolute humidity."""
    temp = _number(temp_c)
    rh = _number(rh_percent)
    if temp is None or rh is None or not -40 <= temp <= 60 or not 0 < rh <= 100:
        return None
    saturation_hpa = 6.112 * math.exp(17.67 * temp / (temp + 243.5))
    return 216.7 * ((rh / 100.0) * saturation_hpa) / (temp + 273.15)


def _linear_fit(points: list[tuple[float, float]]) -> tuple[float, float | None]:
    x_mean = sum(x for x, _ in points) / len(points)
    y_mean = sum(y for _, y in points) / len(points)
    denominator = sum((x - x_mean) ** 2 for x, _ in points)
    if denominator <= 0:
        return 0.0, None
    slope = sum((x - x_mean) * (y - y_mean) for x, y in points) / denominator
    predicted = [y_mean + slope * (x - x_mean) for x, _ in points]
    ss_total = sum((y - y_mean) ** 2 for _, y in points)
    ss_error = sum((y - p) ** 2 for (_, y), p in zip(points, predicted))
    r_squared = 1.0 - ss_error / ss_total if ss_total > 0 else None
    return slope, r_squared


def estimate_room_humidity_ach(
    samples: list[dict],
    room: dict,
    now: datetime | None = None,
) -> dict:
    """Fit ln(indoor AH - outdoor AH) over a recent closed-window decay period."""
    room_id = str(room.get("id", "unknown"))
    cutoff_now = now or (max((_stamp(s.get("timestamp")) for s in samples if _stamp(s.get("timestamp"))), default=None))
    if cutoff_now is None:
        return {"status": "awaiting_humidity_history", "ach": None, "confidence": "none"}

    cutoff = cutoff_now - timedelta(hours=HISTORY_HOURS)
    selected_by_observation = {}
    max_pair_skew = timedelta(minutes=MAX_SAMPLE_GAP_MINUTES)
    for sample in samples:
        sample_stamp = _stamp(sample.get("timestamp"))
        room_data = (sample.get("rooms") or {}).get(room_id) or {}
        if sample_stamp is None:
            continue
        if room.get("window_entity") and room_data.get("window_open") is not False:
            continue

        indoor_temp = _number(room_data.get("temperature_c"))
        indoor_rh = _number(room_data.get("humidity_percent"))
        outdoor_temp = _number(sample.get("outdoor_temperature_c"))
        outdoor_rh = _number(sample.get("outdoor_humidity_percent"))
        indoor_temp_stamp = _stamp(room_data.get("temperature_timestamp")) or sample_stamp
        indoor_rh_stamp = _stamp(room_data.get("humidity_timestamp")) or sample_stamp
        outdoor_temp_stamp = _stamp(sample.get("outdoor_temperature_timestamp")) or sample_stamp
        outdoor_rh_stamp = _stamp(sample.get("outdoor_humidity_timestamp")) or sample_stamp

        # Each absolute-humidity value combines two independently updating
        # sensors. Reject stale/misaligned pairs instead of treating a repeated
        # old temperature or RH value as a fresh observation.
        if None in (indoor_temp, indoor_rh, outdoor_temp, outdoor_rh):
            continue
        if abs(indoor_temp_stamp - indoor_rh_stamp) > max_pair_skew:
            continue
        if abs(outdoor_temp_stamp - outdoor_rh_stamp) > max_pair_skew:
            continue
        indoor_ah = absolute_humidity_g_m3(indoor_temp, indoor_rh)
        outdoor_ah = absolute_humidity_g_m3(outdoor_temp, outdoor_rh)
        if indoor_ah is None or outdoor_ah is None:
            continue
        indoor_ah_stamp = max(indoor_temp_stamp, indoor_rh_stamp)
        outdoor_ah_stamp = max(outdoor_temp_stamp, outdoor_rh_stamp)
        if abs(indoor_ah_stamp - outdoor_ah_stamp) > max_pair_skew:
            continue
        # Midpoint keeps the paired indoor/outdoor moisture excess temporally
        # centered without relabelling either sensor's native last_updated.
        observation_stamp = min(
            min(indoor_ah_stamp, outdoor_ah_stamp)
            + abs(indoor_ah_stamp - outdoor_ah_stamp) / 2,
            cutoff_now,
        )
        if observation_stamp < cutoff or observation_stamp > cutoff_now:
            continue
        excess = indoor_ah - outdoor_ah
        if excess <= 0:
            continue
        key = (indoor_temp_stamp, indoor_rh_stamp, outdoor_temp_stamp, outdoor_rh_stamp)
        selected_by_observation[key] = (
            observation_stamp, excess, _number(room_data.get("co2_ppm"))
        )

    selected = sorted(selected_by_observation.values(), key=lambda item: item[0])
    if len(selected) < MIN_SAMPLES:
        return {
            "status": "awaiting_sufficient_closed_window_humidity_samples",
            "ach": None, "confidence": "none", "sample_count": len(selected),
            "required_samples": MIN_SAMPLES,
        }

    # Use the most recent contiguous run. Gaps imply that the decay may have
    # been interrupted by stale sensors or missing Recorder/coordinator data.
    contiguous = [selected[-1]]
    for item in reversed(selected[:-1]):
        gap = (contiguous[0][0] - item[0]).total_seconds() / 60
        if gap > MAX_SAMPLE_GAP_MINUTES:
            break
        contiguous.insert(0, item)
    selected = contiguous
    span_hours = (selected[-1][0] - selected[0][0]).total_seconds() / 3600
    if span_hours < MIN_FIT_HOURS or len(selected) < MIN_SAMPLES:
        return {
            "status": "awaiting_long_enough_humidity_decay",
            "ach": None, "confidence": "none",
            "sample_count": len(selected), "observation_span_hours": round(span_hours, 2),
        }

    first_excess = selected[0][1]
    last_excess = selected[-1][1]
    if first_excess < MIN_START_EXCESS_G_M3 or last_excess < MIN_END_EXCESS_G_M3:
        return {
            "status": "insufficient_indoor_outdoor_moisture_difference",
            "ach": None, "confidence": "none",
            "start_excess_g_m3": round(first_excess, 3),
            "end_excess_g_m3": round(last_excess, 3),
        }

    # Moisture production can mimic low ventilation or invalidate a decay fit.
    # Require the overall moisture excess to fall and reject clear CO2 rises
    # where a CO2 sensor is configured (a rough occupancy/activity guard).
    if last_excess >= first_excess * 0.95:
        return {"status": "humidity_excess_not_decaying", "ach": None, "confidence": "none"}
    co2_values = [item[2] for item in selected if item[2] is not None]
    co2_guard_available = bool(room.get("co2_entity")) and len(co2_values) >= 3
    if co2_guard_available and co2_values[-1] - co2_values[0] > 100:
        return {
            "status": "possible_occupancy_or_moisture_generation",
            "ach": None, "confidence": "none",
        }

    start = selected[0][0]
    fit_points = [
        ((stamp - start).total_seconds() / 3600, math.log(excess))
        for stamp, excess, _ in selected
    ]
    slope, r_squared = _linear_fit(fit_points)
    ach = -slope
    if r_squared is None or r_squared < MIN_R_SQUARED:
        return {
            "status": "humidity_decay_fit_low_quality",
            "ach": None, "confidence": "none",
            "r_squared": round(r_squared, 3) if r_squared is not None else None,
            "sample_count": len(selected),
        }
    if not MIN_ACH <= ach <= MAX_ACH:
        return {
            "status": "humidity_decay_ach_out_of_range",
            "ach": None, "confidence": "none",
            "ach_candidate": round(ach, 3),
            "r_squared": round(r_squared, 3),
        }

    confidence = "medium" if co2_guard_available else "low"
    return {
        "status": "humidity_decay_ach_candidate",
        "ach": round(ach, 3),
        "confidence": confidence,
        "method": "least_squares_decay_of_indoor_outdoor_absolute_humidity_difference",
        "sample_count": len(selected),
        "observation_span_hours": round(span_hours, 2),
        "start_excess_g_m3": round(first_excess, 3),
        "end_excess_g_m3": round(last_excess, 3),
        "r_squared": round(r_squared, 3),
        "co2_occupancy_guard_available": co2_guard_available,
        "window_guard": "closed" if room.get("window_entity") else "not_configured",
        "limitations": [
            "Assumes no significant indoor moisture generation during the fitted decay period.",
            "CO2 trend is only a coarse occupancy/activity guard, not a presence measurement.",
            "Requires indoor and outdoor temperature and humidity to calculate absolute humidity.",
            "Candidate only; it is not automatically promoted into the room's configured ACH or physical solver.",
        ],
    }


def build_humidity_ach_estimates(samples: list[dict], rooms: list[dict], now: datetime | None = None) -> dict:
    """Build bounded per-room humidity-decay ACH candidates."""
    room_results = {
        str(room.get("id", "unknown")): estimate_room_humidity_ach(samples, room, now)
        for room in rooms
    }
    available = sum(result.get("ach") is not None for result in room_results.values())
    return {
        "status": "humidity_ach_candidates_available" if available else "awaiting_observable_humidity_decay",
        "method": "closed_window_indoor_outdoor_absolute_humidity_decay",
        "history_hours": HISTORY_HOURS,
        "minimum_fit_hours": MIN_FIT_HOURS,
        "rooms_with_estimates": available,
        "rooms_configured": len(rooms),
        "rooms": room_results,
        "promotion_policy": "diagnostic_candidates_only_no_automatic_ach_or_rc_parameter_promotion",
    }
