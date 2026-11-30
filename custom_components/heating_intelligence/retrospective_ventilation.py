"""Retrospective room ventilation events from native Recorder timestamps.

Window contacts delimit events; frequent CO2 observations estimate open-window
air exchange. Slower temperature/humidity sensors are joined by their own source
timestamps after the event. Results are exploratory and never promoted to RC inputs.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

OUTDOOR_CO2_PPM = 398.0
MIN_OPEN_MINUTES = 5.0
MAX_SENSOR_LAG_MINUTES = 45.0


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


def _window(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"on", "open", "true", "1", "opening"}:
        return True
    if text in {"off", "closed", "false", "0", "closing"}:
        return False
    return None


def _absolute_humidity(temp_c: float | None, rh: float | None) -> float | None:
    if temp_c is None or rh is None or not -40 <= temp_c <= 60 or not 0 < rh <= 100:
        return None
    saturation_hpa = 6.112 * math.exp(17.67 * temp_c / (temp_c + 243.5))
    return 216.7 * ((rh / 100) * saturation_hpa) / (temp_c + 273.15)


def _fit_open_window_ach(points: list[tuple[datetime, float]]) -> dict:
    points = sorted(points, key=lambda item: item[0])
    if len(points) < 3:
        return {"status": "insufficient_co2_samples_during_open_interval", "ach": None}
    elapsed = [(stamp - points[0][0]).total_seconds() / 3600 for stamp, _ in points]
    duration_minutes = (points[-1][0] - points[0][0]).total_seconds() / 60
    if duration_minutes < MIN_OPEN_MINUTES:
        return {"status": "open_interval_below_five_minutes", "ach": None,
                "co2_observation_span_minutes": round(duration_minutes, 2)}
    excess = [value - OUTDOOR_CO2_PPM for _, value in points]
    if any(value <= 25 for value in excess) or excess[-1] >= excess[0]:
        return {"status": "co2_decay_not_observable", "ach": None,
                "co2_observation_span_minutes": round(duration_minutes, 2)}
    y = [math.log(value) for value in excess]
    x_mean, y_mean = sum(elapsed) / len(elapsed), sum(y) / len(y)
    denominator = sum((x - x_mean) ** 2 for x in elapsed)
    if denominator <= 0:
        return {"status": "insufficient_time_spread", "ach": None}
    slope = sum((x - x_mean) * (v - y_mean) for x, v in zip(elapsed, y)) / denominator
    intercept = y_mean - slope * x_mean
    predicted = [intercept + slope * x for x in elapsed]
    ss_total = sum((v - y_mean) ** 2 for v in y)
    ss_error = sum((v - p) ** 2 for v, p in zip(y, predicted))
    r_squared = 1 - ss_error / ss_total if ss_total > 0 else None
    ach = -slope
    if not 0 < ach <= 30:
        return {"status": "co2_decay_fit_out_of_range", "ach": None}
    return {
        "status": "exploratory_open_window_co2_fit",
        "ach": round(ach, 3),
        "r_squared": round(r_squared, 3) if r_squared is not None else None,
        "co2_observation_count": len(points),
        "co2_observation_span_minutes": round(duration_minutes, 2),
        "start_co2_ppm": round(points[0][1], 1),
        "end_co2_ppm": round(points[-1][1], 1),
        "outdoor_co2_assumption_ppm": OUTDOOR_CO2_PPM,
        "method": "least_squares_slope_of_ln_co2_excess_during_confirmed_window_open_interval",
    }


def build_retrospective_ventilation_learning(
    samples: list[dict],
    rooms: list[dict],
    outdoor_temperature_c: float | None = None,
    maximum_sensor_lag_minutes: float = MAX_SENSOR_LAG_MINUTES,
) -> dict:
    """Pair window events with dense CO2 and delayed temperature/humidity updates."""
    ordered = sorted(
        (sample for sample in samples if _stamp(sample.get("timestamp")) is not None),
        key=lambda sample: _stamp(sample.get("timestamp")),
    )
    room_results: dict[str, dict] = {}
    total_events = 0
    rooms_with_estimates = 0
    for room in rooms:
        rid = str(room.get("id", "unknown"))
        volume = _number(room.get("volume_m3"))
        rows = []
        for sample in ordered:
            data = (sample.get("rooms") or {}).get(rid) or {}
            rows.append((_stamp(sample.get("timestamp")), data, sample.get("channels") or {}))
        transitions = []
        previous_state = None
        for stamp, data, _channels in rows:
            state = _window(data.get("window"))
            source_stamp = _stamp(data.get("window_timestamp")) or stamp
            if state is not None and previous_state is not None and state != previous_state:
                transitions.append((source_stamp, state))
            if state is not None:
                previous_state = state
        events = []
        opened_at = None
        for stamp, is_open in transitions:
            if is_open:
                opened_at = stamp
            elif opened_at is not None and stamp > opened_at:
                events.append((opened_at, stamp))
                opened_at = None

        room_events = []
        for opened_at, closed_at in events:
            duration_minutes = (closed_at - opened_at).total_seconds() / 60
            if duration_minutes <= 0 or duration_minutes > 240:
                continue
            co2_by_stamp = {}
            for sample_stamp, data, _channels in rows:
                co2_stamp = _stamp(data.get("co2_timestamp"))
                co2_value = _number(data.get("co2"))
                if co2_stamp and co2_value is not None and opened_at <= co2_stamp <= closed_at:
                    co2_by_stamp[co2_stamp] = co2_value
            co2_fit = _fit_open_window_ach(list(co2_by_stamp.items()))

            before_temp = None
            after_temp = None
            before_rh = None
            after_rh = None
            outdoor_at_open = _number(outdoor_temperature_c)
            for sample_stamp, data, channels in rows:
                temp_stamp = _stamp(data.get("temperature_timestamp"))
                temp_value = _number(data.get("temperature"))
                if temp_stamp and temp_value is not None:
                    if (temp_stamp <= opened_at and (opened_at - temp_stamp).total_seconds() <= maximum_sensor_lag_minutes * 60\n                            and (before_temp is None or temp_stamp > before_temp[0])):
                        before_temp = (temp_stamp, temp_value)
                    if closed_at < temp_stamp <= closed_at + timedelta(minutes=maximum_sensor_lag_minutes):
                        if after_temp is None or temp_stamp < after_temp[0]:
                            after_temp = (temp_stamp, temp_value)
                rh_stamp = _stamp(data.get("humidity_timestamp"))
                rh_value = _number(data.get("humidity"))
                if rh_stamp and rh_value is not None:
                    if (rh_stamp <= opened_at and (opened_at - rh_stamp).total_seconds() <= maximum_sensor_lag_minutes * 60\n                            and (before_rh is None or rh_stamp > before_rh[0])):
                        before_rh = (rh_stamp, rh_value)
                    if closed_at < rh_stamp <= closed_at + timedelta(minutes=maximum_sensor_lag_minutes):
                        if after_rh is None or rh_stamp < after_rh[0]:
                            after_rh = (rh_stamp, rh_value)
                outside_stamp = _stamp(channels.get("outdoor_temperature_timestamp"))
                outside_value = _number(channels.get("outdoor_temperature"))
                if outside_stamp and outside_value is not None and outside_stamp <= opened_at:
                    if opened_at - timedelta(minutes=maximum_sensor_lag_minutes) <= outside_stamp <= opened_at:
                        outdoor_at_open = outside_value

            ach = co2_fit.get("ach")
            indoor_at_open = before_temp[1] if before_temp else None
            delta_t = indoor_at_open - outdoor_at_open if indoor_at_open is not None and outdoor_at_open is not None else None
            heat_loss_w = (
                0.333 * ach * volume * delta_t
                if ach is not None and volume is not None and volume > 0 and delta_t is not None and delta_t > 0
                else None
            )
            event_energy_wh = heat_loss_w * duration_minutes / 60 if heat_loss_w is not None else None
            humidity_change = None
            if before_rh and after_rh and before_temp and after_temp:
                ah_before = _absolute_humidity(before_temp[1], before_rh[1])
                ah_after = _absolute_humidity(after_temp[1], after_rh[1])
                if ah_before is not None and ah_after is not None:
                    humidity_change = round(ah_after - ah_before, 2)
            room_events.append({
                "opened_at": opened_at.isoformat(),
                "closed_at": closed_at.isoformat(),
                "window_open_minutes": round(duration_minutes, 2),
                "co2_fit": co2_fit,
                "room_volume_m3": volume,
                "indoor_temperature_before_open_c": round(indoor_at_open, 2) if indoor_at_open is not None else None,
                "indoor_temperature_before_timestamp": before_temp[0].isoformat() if before_temp else None,
                "indoor_temperature_after_close_c": round(after_temp[1], 2) if after_temp else None,
                "indoor_temperature_after_timestamp": after_temp[0].isoformat() if after_temp else None,
                "outdoor_temperature_at_open_c": round(outdoor_at_open, 2) if outdoor_at_open is not None else None,
                "temperature_sensor_update_lag_minutes": round((after_temp[0] - closed_at).total_seconds() / 60, 1) if after_temp else None,
                "humidity_sensor_update_lag_minutes": round((after_rh[0] - closed_at).total_seconds() / 60, 1) if after_rh else None,
                "absolute_humidity_change_g_m3": humidity_change,
                "sensible_ventilation_heat_loss_w": round(heat_loss_w, 1) if heat_loss_w is not None else None,
                "estimated_event_heat_loss_wh": round(event_energy_wh, 2) if event_energy_wh is not None else None,
                "status": "event_heat_loss_candidate_available" if event_energy_wh is not None else co2_fit["status"],
                "interpretation": "Exploratory sensible heat required to warm replacement air during the confirmed open interval; not the measured room-temperature drop.",
            })
        total_events += len(room_events)
        valid_ach = [event["co2_fit"]["ach"] for event in room_events if event["co2_fit"].get("ach") is not None]
        if valid_ach:
            rooms_with_estimates += 1
        room_results[rid] = {
            "status": "retrospective_window_events_available" if room_events else "awaiting_complete_window_open_close_events",
            "room_volume_m3": volume,
            "window_event_count": len(room_events),
            "events_with_ach": len(valid_ach),
            "median_open_window_ach": round(median(valid_ach), 3) if valid_ach else None,
            "events": room_events[-20:],
            "total_estimated_window_ventilation_heat_loss_wh": round(sum(
                event["estimated_event_heat_loss_wh"] or 0 for event in room_events
            ), 2),
            "limitations": [
                "CO2-derived ACH is an exploratory fit during the confirmed open interval; occupant CO2 generation, mixing and sensor placement can bias it.",
                "Delayed temperature/humidity observations are joined using their native Recorder timestamps and never treated as measurements at window close.",
                "Heat-loss energy is calculated only for the confirmed open duration; post-close background infiltration is not included.",
                "No ventilation estimate is promoted into the physical RC solver.",
            ],
        }
    return {
        "status": "retrospective_window_events_available" if total_events else "awaiting_complete_window_events",
        "method": "window_contact_event_with_dense_co2_fit_and_timestamp_joined_slow_sensors",
        "rooms_configured": len(rooms),
        "rooms_with_ach_estimates": rooms_with_estimates,
        "window_events_detected": total_events,
        "outdoor_co2_assumption_ppm": OUTDOOR_CO2_PPM,
        "maximum_delayed_sensor_lag_minutes": maximum_sensor_lag_minutes,
        "rooms": room_results,
        "solver_input_enabled": False,
        "promotion_policy": "exploratory_event_estimates_only_no_automatic_rc_or_ach_promotion",
    }
