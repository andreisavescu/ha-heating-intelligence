"""Window-open ventilation estimates from delayed room humidity observations.

The estimator pairs confirmed open/close transitions with nearby indoor/outdoor
absolute-humidity observations. Slow sensor updates retain their native
last_updated timestamps; they are never relabelled as measurements at the
window transition time. Results are event candidates, not calibrated ACH.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

MAX_SENSOR_LAG_MINUTES = 45.0
MIN_OPEN_MINUTES = 3.0
MAX_OPEN_MINUTES = 240.0
MIN_EXCESS_G_M3 = 0.75
MAX_EQUIVALENT_ACH = 30.0


def _number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _stamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (TypeError, ValueError):
        return None


def absolute_humidity_g_m3(temp_c: Any, rh_percent: Any) -> float | None:
    temp, rh = _number(temp_c), _number(rh_percent)
    if temp is None or rh is None or not -40 <= temp <= 60 or not 0 < rh <= 100:
        return None
    saturation_hpa = 6.112 * math.exp(17.67 * temp / (temp + 243.5))
    return 216.7 * ((rh / 100.0) * saturation_hpa) / (temp + 273.15)


def _nearest(points: list[tuple[datetime, float]], target: datetime, before: bool):
    eligible = [point for point in points if point[0] <= target] if before else [
        point for point in points if point[0] >= target
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda point: point[0]) if before else min(
        eligible, key=lambda point: point[0]
    )


def estimate_window_events(samples: list[dict], room: dict, tracked_events: list[dict] | None = None) -> dict:
    """Estimate event air exchange using humidity observations around each event."""
    room_id = str(room.get("id", "unknown"))
    volume = _number(room.get("volume_m3"))
    lag = timedelta(minutes=MAX_SENSOR_LAG_MINUTES)
    parsed = []
    for sample in samples:
        stamp = _stamp(sample.get("timestamp"))
        if stamp is not None:
            parsed.append((stamp, sample))
    parsed.sort(key=lambda item: item[0])

    transitions = []
    previous = None
    humidity_points = []
    outdoor_points = []
    indoor_temperature_points = []
    outdoor_temperature_points = []
    for sample_stamp, sample in parsed:
        data = (sample.get("rooms") or {}).get(room_id) or {}
        state = data.get("window_open")
        if isinstance(state, bool):
            event_stamp = _stamp(data.get("window_timestamp")) or sample_stamp
            if previous is not None and state != previous[1]:
                transitions.append((event_stamp, state))
            previous = (event_stamp, state)
        indoor_temp = _number(data.get("temperature_c"))
        indoor_rh = _number(data.get("humidity_percent"))
        indoor_stamp = _stamp(data.get("humidity_timestamp")) or _stamp(data.get("temperature_timestamp")) or sample_stamp
        outdoor_temp = _number(sample.get("outdoor_temperature_c"))
        outdoor_rh = _number(sample.get("outdoor_humidity_percent"))
        outdoor_stamp = _stamp(sample.get("outdoor_humidity_timestamp")) or _stamp(sample.get("outdoor_temperature_timestamp")) or sample_stamp
        indoor_temp_stamp = _stamp(data.get("temperature_timestamp")) or sample_stamp
        outdoor_temp_stamp = _stamp(sample.get("outdoor_temperature_timestamp")) or sample_stamp
        if indoor_temp is not None:
            indoor_temperature_points.append((indoor_temp_stamp, indoor_temp))
        if outdoor_temp is not None:
            outdoor_temperature_points.append((outdoor_temp_stamp, outdoor_temp))
        # Temperature and RH entities update independently. Build absolute
        # humidity only when their native observations are reasonably close;
        # never require their timestamps to be exactly equal.
        if indoor_temp is not None and indoor_rh is not None and abs((indoor_temp_stamp - indoor_stamp).total_seconds()) <= lag.total_seconds():
            indoor_ah = absolute_humidity_g_m3(indoor_temp, indoor_rh)
            if indoor_ah is not None:
                humidity_points.append((max(indoor_temp_stamp, indoor_stamp), indoor_ah))
        if outdoor_temp is not None and outdoor_rh is not None and abs((outdoor_temp_stamp - outdoor_stamp).total_seconds()) <= lag.total_seconds():
            outdoor_ah = absolute_humidity_g_m3(outdoor_temp, outdoor_rh)
            if outdoor_ah is not None:
                outdoor_points.append((max(outdoor_temp_stamp, outdoor_stamp), outdoor_ah))

    # Prefer exact state-change events captured by Home Assistant's event bus.
    # The sampled-transition path remains as a compatibility fallback for callers
    # without a tracker (and for historical unit-test fixtures).
    if tracked_events is not None:
        transitions = []
        for tracked in tracked_events:
            opened = _stamp(tracked.get("opened_at"))
            closed = _stamp(tracked.get("closed_at"))
            if opened is not None:
                transitions.append((opened, True))
            if closed is not None:
                transitions.append((closed, False))
        transitions.sort(key=lambda item: item[0])

    events, opened_at = [], None
    for stamp, is_open in transitions:
        if is_open:
            opened_at = stamp
        elif opened_at is not None and stamp > opened_at:
            duration = (stamp - opened_at).total_seconds() / 60
            if MIN_OPEN_MINUTES <= duration <= MAX_OPEN_MINUTES:
                before = _nearest(humidity_points, opened_at, True)
                after = _nearest(humidity_points, stamp, False)
                outside_before = _nearest(outdoor_points, opened_at, True)
                outside_after = _nearest(outdoor_points, stamp, False)
                event = {
                    "opened_at": opened_at.isoformat(),
                    "closed_at": stamp.isoformat(),
                    "window_open_minutes": round(duration, 1),
                    "status": "awaiting_delayed_humidity_observations",
                }
                if before and after and outside_before and outside_after:
                    before_lag = (opened_at - before[0]).total_seconds() / 60
                    after_lag = (after[0] - stamp).total_seconds() / 60
                    if 0 <= before_lag <= MAX_SENSOR_LAG_MINUTES and 0 <= after_lag <= MAX_SENSOR_LAG_MINUTES:
                        excess_before = before[1] - outside_before[1]
                        excess_after = after[1] - outside_after[1]
                        if excess_before >= MIN_EXCESS_G_M3 and 0 <= excess_after < excess_before:
                            fraction = max(0.0, min(0.99, 1.0 - excess_after / excess_before))
                            duration_hours = duration / 60
                            equivalent_ach = -math.log(max(1e-6, 1.0 - fraction)) / duration_hours
                            delta_t = None
                            # Temperature channels update independently from RH.
                            # Pair each temperature to the corresponding humidity
                            # observation within the same bounded sensor-lag window.
                            if equivalent_ach <= MAX_EQUIVALENT_ACH and volume and volume > 0:
                                indoor_temp_point = _nearest(indoor_temperature_points, before[0], True)
                                outdoor_temp_point = _nearest(outdoor_temperature_points, outside_before[0], True)
                                if indoor_temp_point and outdoor_temp_point:
                                    indoor_temp_lag = abs((before[0] - indoor_temp_point[0]).total_seconds())
                                    outdoor_temp_lag = abs((outside_before[0] - outdoor_temp_point[0]).total_seconds())
                                    if indoor_temp_lag <= lag.total_seconds() and outdoor_temp_lag <= lag.total_seconds():
                                        delta_t = indoor_temp_point[1] - outdoor_temp_point[1]
                            event.update({
                                "status": "humidity_exchange_candidate",
                                "air_exchange_fraction": round(fraction, 3),
                                "equivalent_open_window_ach": round(equivalent_ach, 3) if equivalent_ach <= MAX_EQUIVALENT_ACH else None,
                                "humidity_excess_before_g_m3": round(excess_before, 3),
                                "humidity_excess_after_g_m3": round(excess_after, 3),
                                "pre_event_sensor_lag_minutes": round(before_lag, 1),
                                "post_close_sensor_lag_minutes": round(after_lag, 1),
                                "estimated_replacement_air_volume_m3": round(volume * fraction, 2) if volume else None,
                                "estimated_sensible_heat_loss_wh": round(0.333 * volume * fraction * delta_t, 2) if volume and delta_t is not None and delta_t > 0 else None,
                                "temperature_pairing_status": "paired_within_45_min" if delta_t is not None else "temperature_observation_missing_or_stale",
                                "confidence": "low",
                            })
                        else:
                            event["status"] = "humidity_change_not_observable_or_not_drying"
                    else:
                        event["status"] = "sensor_update_outside_allowed_lag"
                events.append(event)
            opened_at = None

    return {
        "status": "window_humidity_events_available" if events else "awaiting_complete_window_events",
        "room_volume_m3": volume,
        "window_event_count": len(events),
        "events_with_humidity_estimate": sum(e.get("status") == "humidity_exchange_candidate" for e in events),
        "events": events[-20:],
        "limitations": [
            "Humidity response is an indirect proxy for exchanged air; moisture generation and mixing can bias the estimate.",
            "Temperature and humidity readings use their own last_updated timestamps; delayed readings are not treated as transition-time measurements.",
            "Equivalent ACH is normalized to the confirmed window-open duration and is not background infiltration ACH.",
            "Heat-loss energy is an estimate based on exchanged room-air fraction; wall, furniture and floor thermal storage are excluded.",
            "Estimates remain diagnostic candidates and are not promoted into configured ACH or the physical RC solver.",
        ],
    }


def build_window_ventilation_estimates(samples: list[dict], rooms: list[dict], tracked_events: list[dict] | None = None) -> dict:
    results = {
        str(room.get("id", "unknown")): estimate_window_events(
            samples, room,
            [event for event in (tracked_events or []) if event.get("room_id") == str(room.get("id", "unknown"))]
            if tracked_events is not None else None,
        )
        for room in rooms if room.get("window_entity")
    }
    return {
        "status": "window_humidity_events_available" if any(
            result["events_with_humidity_estimate"] for result in results.values()
        ) else "awaiting_observable_window_humidity_events",
        "method": "window_event_absolute_humidity_excess_change_with_timestamped_sensor_lag",
        "maximum_sensor_lag_minutes": MAX_SENSOR_LAG_MINUTES,
        "rooms": results,
        "promotion_policy": "diagnostic_event_candidates_only_no_automatic_ach_or_rc_parameter_promotion",
    }
