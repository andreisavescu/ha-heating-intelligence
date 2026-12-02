"""Bounded live occupancy-based sensible-gain accounting."""
from __future__ import annotations


def update_presence_gain(
    history: dict,
    presence_active: bool | None,
    elapsed_seconds: float,
    assumed_gain_w: float,
    local_date: str,
) -> dict:
    """Integrate observed occupied intervals against an explicit W assumption.

    A first observation or an unavailable sensor never backfills occupancy.
    """
    if history.get("date") != local_date:
        history["date"] = local_date
        history["occupied_seconds_today"] = 0.0
        history["last_state"] = None

    if presence_active is None:
        history["last_state"] = None
        return {
            "power_w": None,
            "energy_wh_today": None,
            "occupied_seconds_today": round(float(history.get("occupied_seconds_today", 0.0))),
            "assumption_w": max(0.0, min(500.0, float(assumed_gain_w))),
            "status": "presence_unavailable",
        }

    if history.get("last_state") is True:
        history["occupied_seconds_today"] = float(
            history.get("occupied_seconds_today", 0.0)
        ) + min(max(0.0, float(elapsed_seconds)), 300.0)
    history["last_state"] = presence_active
    watts = max(0.0, min(500.0, float(assumed_gain_w)))
    seconds = float(history.get("occupied_seconds_today", 0.0))
    return {
        "power_w": watts if presence_active else 0.0,
        "energy_wh_today": round(watts * seconds / 3600.0, 2),
        "occupied_seconds_today": round(seconds),
        "assumption_w": watts,
        "status": "estimated_from_presence_and_configured_wattage",
    }
