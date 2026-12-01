"""Separate background and window-event sensible ventilation heat loss."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any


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


def _room_volume(room: dict) -> float | None:
    volume = _number(room.get("volume_m3"))
    if volume and volume > 0:
        return volume
    area = _number(room.get("area_m2") or room.get("floor_area_m2"))
    height = _number(room.get("height_m") or room.get("ceiling_height_m"))
    return area * height if area and height and area > 0 and height > 0 else None


def build_ventilation_heat_loss(
    rooms: list[dict],
    humidity_ach: dict,
    window_ventilation: dict,
    current_room_temperatures: dict,
    outdoor_temperature_c: Any,
    now: datetime | None = None,
) -> dict:
    """Calculate background sensible loss and separate rolling 24-hour event energy.

    Background loss uses only closed-window humidity-decay ACH candidates.
    Window events are accounted as discrete Wh and are never added to background
    ACH. These diagnostics are not promoted into the calibrated RC model.
    """
    now = now or datetime.now(timezone.utc)
    outdoor = _number(outdoor_temperature_c)
    cutoff = now - timedelta(hours=24)
    room_results = {}
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        volume = _room_volume(room)
        ach_result = (humidity_ach.get("rooms") or {}).get(room_id, {})
        ach = _number(ach_result.get("ach")) if ach_result.get("status") == "humidity_decay_ach_candidate" else None
        indoor = _number(current_room_temperatures.get(room_id))
        delta_t = max(0.0, indoor - outdoor) if indoor is not None and outdoor is not None else None
        background_w = 0.333 * ach * volume * delta_t if ach is not None and volume and delta_t is not None else None

        event_result = (window_ventilation.get("rooms") or {}).get(room_id, {})
        recent_events = []
        for event in event_result.get("events", []):
            event_stamp = _stamp(event.get("closed_at"))
            energy = _number(event.get("estimated_sensible_heat_loss_wh"))
            if event_stamp and cutoff <= event_stamp <= now and energy is not None and energy >= 0:
                recent_events.append({"closed_at": event_stamp.isoformat(), "heat_loss_wh": energy})
        event_wh = sum(item["heat_loss_wh"] for item in recent_events)
        room_results[room_id] = {
            "status": "available" if background_w is not None or recent_events else "insufficient_measurements",
            "room_volume_m3": round(volume, 2) if volume else None,
            "background_ach": ach,
            "background_ach_confidence": ach_result.get("confidence") if ach is not None else None,
            "background_sensible_heat_loss_w": round(background_w, 2) if background_w is not None else None,
            "window_event_sensible_heat_loss_wh_24h": round(event_wh, 2),
            "window_event_count_24h": len(recent_events),
            "window_events_24h": recent_events,
            "total_ventilation_loss_wh_24h": (
                round(event_wh + background_w * 24, 2)
                if background_w is not None else round(event_wh, 2) if recent_events else None
            ),
            "total_24h_method": (
                "24h_extrapolation_of_current_background_power_plus_observed_window_event_energy"
                if background_w is not None
                else "observed_window_event_energy_only_background_unavailable"
                if recent_events else "incomplete_background_measurement"
            ),
            "confidence": "low" if recent_events or ach is not None else "none",
        }

    background_values = [v["background_sensible_heat_loss_w"] for v in room_results.values() if v["background_sensible_heat_loss_w"] is not None]
    event_total = sum(v["window_event_sensible_heat_loss_wh_24h"] for v in room_results.values())
    total_24h = [
        v["total_ventilation_loss_wh_24h"] for v in room_results.values()
        if v["total_ventilation_loss_wh_24h"] is not None
    ]
    return {
        "status": "available" if background_values or event_total > 0 else "awaiting_ventilation_measurements",
        "method": "background_closed_window_humidity_ach_plus_separate_window_event_energy",
        "background_sensible_heat_loss_w": round(sum(background_values), 2) if background_values else None,
        "window_event_sensible_heat_loss_wh_24h": round(event_total, 2),
        "total_ventilation_loss_wh_24h": round(sum(total_24h), 2) if total_24h else None,
        "rooms_with_background_estimate": len(background_values),
        "rooms": room_results,
        "limitations": [
            "Sensible heat only; latent moisture enthalpy is not included.",
            "Background ACH is a low/medium-confidence humidity-decay candidate and assumes no significant indoor moisture generation.",
            "Window-event energy is estimated from humidity-derived exchanged-air fraction and excludes wall, furniture and floor thermal storage.",
            "The 24-hour combined estimate extrapolates the current background power across 24 hours; it is not measured historical energy.",
            "Window-event exchange is kept separate and is not double-counted in background ACH.",
            "Diagnostics only; not fed into calibrated room or house heat-loss parameters.",
        ],
    }
