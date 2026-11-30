"""Exploratory occupancy-associated sensible gain identification.

User-confirmed occupied/unoccupied labels are matched to independently gated
Stage 6 room coasting residuals. The difference is an occupancy-associated
residual, not yet a measured human heat output: remaining solar, slab and
inter-room confounding is reported and no solver input is enabled.
"""
from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import Any


def _stamp(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def build_occupancy_gain_model(
    answers: dict[str, dict] | None,
    stage6_model: dict[str, Any] | None,
    minimum_samples_per_class: int = 3,
    match_window_hours: float = 2.0,
) -> dict[str, Any]:
    """Compare confirmed occupied and empty-room coasting residuals by room."""
    answers = answers or {}
    stage6_model = stage6_model or {}
    stage6_rooms = stage6_model.get("rooms") or {}
    room_ids = set(stage6_rooms)
    labelled = []
    for item in answers.values():
        if not isinstance(item, dict) or item.get("answer") not in {"occupied", "unoccupied"}:
            continue
        event = item.get("event") or {}
        rid = str(event.get("room_id") or "")
        stamp = _stamp(event.get("timestamp"))
        if rid and stamp:
            labelled.append((rid, stamp, item["answer"], event))
            room_ids.add(rid)

    results = {}
    for rid in sorted(room_ids):
        residuals = (stage6_rooms.get(rid) or {}).get("coasting_residual_samples") or []
        pairs = []
        for label_rid, label_stamp, answer, event in labelled:
            if label_rid != rid:
                continue
            candidates = []
            for residual in residuals:
                residual_stamp = _stamp(residual.get("timestamp"))
                value = residual.get("net_unattributed_residual_w")
                if residual_stamp is None or value is None:
                    continue
                delta_hours = abs((residual_stamp - label_stamp).total_seconds()) / 3600
                if delta_hours <= match_window_hours:
                    try:
                        candidates.append((delta_hours, float(value), residual))
                    except (TypeError, ValueError):
                        continue
            if candidates:
                _, value, residual = min(candidates, key=lambda row: row[0])
                pairs.append({
                    "answer": answer,
                    "residual_w": value,
                    "label_timestamp": label_stamp.isoformat(),
                    "residual_timestamp": residual.get("timestamp"),
                    "solar_irradiance_w_m2": residual.get("solar_irradiance_w_m2"),
                    "match_delta_hours": round(abs((_stamp(residual.get("timestamp")) - label_stamp).total_seconds()) / 3600, 2),
                    "event_id": event.get("event_id"),
                })
        occupied = [p["residual_w"] for p in pairs if p["answer"] == "occupied"]
        empty = [p["residual_w"] for p in pairs if p["answer"] == "unoccupied"]
        enough = len(occupied) >= minimum_samples_per_class and len(empty) >= minimum_samples_per_class
        delta = median(occupied) - median(empty) if enough else None
        solar_values = [p["solar_irradiance_w_m2"] for p in pairs if p["solar_irradiance_w_m2"] is not None]
        solar_spread = max(solar_values) - min(solar_values) if len(solar_values) >= 2 else None
        results[rid] = {
            "status": "exploratory_occupancy_association_available" if enough else "collecting_confirmed_occupied_and_empty_comparisons",
            "occupied_comparison_count": len(occupied),
            "unoccupied_comparison_count": len(empty),
            "minimum_samples_per_class": minimum_samples_per_class,
            "median_occupied_residual_w": round(median(occupied), 1) if occupied else None,
            "median_unoccupied_residual_w": round(median(empty), 1) if empty else None,
            "occupancy_associated_residual_difference_w": round(delta, 1) if delta is not None else None,
            "estimated_human_heat_w_per_person": None,
            "person_count_identified": False,
            "matched_observations": pairs[-20:],
            "solar_irradiance_spread_w_m2": round(solar_spread, 1) if solar_spread is not None else None,
            "interpretation": (
                "Difference between confirmed occupied and unoccupied Stage 6 coasting residuals. "
                "It is an exploratory occupancy-associated residual, not yet human heat output."
                if enough else
                "More confirmed occupied and unoccupied periods with matched Stage 6 residuals are required."
            ),
            "limitations": [
                "Only user-confirmed occupied/unoccupied labels are used; CO2 is an occupancy cue, not a headcount or heat meter.",
                "Residual matching does not yet fully remove solar, UFH slab release, inter-room transfer or ventilation confounding.",
                "No watts-per-person value is inferred because occupant count and activity are not identified.",
                "This estimate is not fed into the live RC solver or parameter promotion.",
            ],
        }
    supported = [rid for rid, item in results.items() if item["occupancy_associated_residual_difference_w"] is not None]
    return {
        "status": "exploratory_occupancy_association_available" if supported else "collecting_occupancy_labels_and_matched_residuals",
        "method": "user_confirmed_occupancy_labels_matched_to_stage6_coasting_residuals",
        "rooms": results,
        "rooms_with_comparison_evidence": supported,
        "labelled_occupancy_observations": len(labelled),
        "solver_input_enabled": False,
        "human_heat_w_per_person_identified": False,
        "interpretation": "People are modelled as time-varying sensible heat sources only after repeated occupied-versus-empty comparisons; current output is exploratory association evidence.",
    }
