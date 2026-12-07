"""Room-level transmission heat-flow estimates from explicit envelope surfaces.

Ground heat flow uses only a user-selected ground-temperature sensor. It never
substitutes outdoor temperature for a missing ground measurement.
"""
from __future__ import annotations

import math
from typing import Any

def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def update_ground_temperature_model(
    ground_temperature_c: float | None,
    previous_state: dict | None = None,
    elapsed_seconds: float = 0.0,
    *,
    entity_id: str | None = None,
) -> tuple[dict, dict]:
    """Expose the configured measured ground-boundary temperature, if valid."""
    temperature = _number(ground_temperature_c)
    state = dict(previous_state or {})
    if temperature is None:
        return state, {
            "ground_temperature_c": None,
            "estimated_ground_boundary_temperature_c": None,
            "temperature_entity": entity_id,
            "status": "unavailable_missing_ground_temperature_sensor" if not entity_id else "unavailable_ground_temperature_sensor",
            "method": "direct user-selected Home Assistant ground-temperature entity; no outdoor-temperature proxy",
        }
    state = {"last_ground_temperature_c": temperature, "temperature_entity": entity_id}
    return state, {
        "ground_temperature_c": temperature,
        "estimated_ground_boundary_temperature_c": temperature,
        "temperature_entity": entity_id,
        "status": "observed_ground_temperature_sensor",
        "method": "direct user-selected Home Assistant ground-temperature entity; no outdoor-temperature proxy",
    }


def build_room_boundary_heat_loss(
    rooms: dict[str, dict],
    envelope_audit: dict,
    outdoor_temperature_c: float | None,
    attic_temperature_c: float | None,
    ground_temperature_model: dict,
) -> dict:
    """Calculate signed room-to-boundary heat flow from explicit surface UA.

    Positive values mean heat flows out of the room; negative values mean the
    boundary is warmer and transfers heat into the room. Known totals are partial
    whenever a boundary inventory is missing or incomplete.
    """
    audited_rooms = (envelope_audit or {}).get("rooms") or {}
    ground_temperature = (
        _number((ground_temperature_model or {}).get("estimated_ground_boundary_temperature_c"))
        if (ground_temperature_model or {}).get("status") == "observed_ground_temperature_sensor"
        else None
    )
    outside = _number(outdoor_temperature_c)
    attic = _number(attic_temperature_c)
    results = {}
    for room_id, room in (rooms or {}).items():
        surface = audited_rooms.get(room_id) or {}
        conductances = surface.get("conductance_by_boundary_w_per_k") or {}
        outdoor_ua = _number(conductances.get("outdoor"))
        attic_ua = _number(conductances.get("attic"))
        ground_ua = _number(conductances.get("ground"))
        measured_room_temp = _number(room.get("temperature"))
        # Heat-flow estimates always use the actual measured room temperature.
        # If it is unavailable, the boundary flow remains unavailable rather
        # than substituting a design/reference temperature.
        room_temp = measured_room_temp
        reference_temperature_source = "measured_room_temperature"

        def flow(ua: float | None, boundary_temp: float | None):
            if ua is None or ua < 0 or room_temp is None or boundary_temp is None:
                return None
            return round(ua * (room_temp - boundary_temp), 2)

        outdoor_flow = flow(outdoor_ua, outside)
        attic_flow = flow(attic_ua, attic)
        ground_flow = flow(ground_ua, ground_temperature)
        known = [value for value in (outdoor_flow, attic_flow, ground_flow) if value is not None]
        opaque_count = int((surface.get("opaque_surface_counts") or {}).get("outdoor") or 0)
        window_count = int(surface.get("window_record_count") or 0)
        outdoor_inventory_complete = opaque_count > 0
        ground_inventory_configured = ground_ua is not None
        attic_inventory_configured = attic_ua is not None
        # Boundary expectations follow the actual room position in the house.
        # Upstairs rooms face outdoors and the attic; downstairs rooms face
        # outdoors and the ground. Bucătărie is the one downstairs exception:
        # its configured ceiling also borders the attic.
        room_name = str(room.get("name") or "").strip().casefold()
        is_kitchen = room_name in {"bucătărie", "bucatarie", "kitchen"} or room_id.casefold() in {"bucatarie", "bucătărie", "kitchen"}
        if room.get("floor") == "upstairs":
            expected_boundaries = ["outdoor", "attic"]
        elif is_kitchen:
            expected_boundaries = ["outdoor", "ground", "attic"]
        else:
            expected_boundaries = ["outdoor", "ground"]
        # Coverage is complete only when every required boundary has both
        # an accepted UA inventory and a usable boundary temperature. Previously
        # this flag checked configuration alone, so a missing attic/outdoor
        # temperature could still make a partial wattage total look complete.
        boundary_flows = {
            "outdoor": outdoor_flow,
            "attic": attic_flow,
            "ground": ground_flow,
        }
        boundary_ua_configured = {
            "outdoor": outdoor_inventory_complete and outdoor_ua is not None,
            "attic": attic_inventory_configured,
            "ground": ground_inventory_configured,
        }
        missing_boundaries = []
        if not outdoor_inventory_complete:
            missing_boundaries.append("outdoor_surface_inventory")
        elif outdoor_flow is None:
            missing_boundaries.append("outdoor_temperature_or_room_temperature")
        for boundary in expected_boundaries:
            if boundary == "outdoor":
                continue
            if not boundary_ua_configured[boundary]:
                missing_boundaries.append(f"{boundary}_surface_ua")
            elif boundary_flows[boundary] is None:
                missing_boundaries.append(f"{boundary}_temperature_or_room_temperature")
        boundary_complete = not missing_boundaries

        # Preserve the individual accepted surface records alongside the
        # aggregate boundary totals, so a surprising room total can be traced
        # to its exact configured geometry and temperature difference.
        surface_contributions = []
        for record in (envelope_audit or {}).get("surfaces") or []:
            if record.get("room_id") != room_id:
                continue
            boundary = record.get("boundary")
            boundary_temperature = {
                "outdoor": outside, "attic": attic, "ground": ground_temperature,
            }.get(boundary)
            ua = _number(record.get("conductance_w_per_k"))
            delta_t = room_temp - boundary_temperature if room_temp is not None and boundary_temperature is not None else None
            surface_contributions.append({
                "id": record.get("id"),
                "name": record.get("name"),
                "boundary": boundary,
                "area_m2": record.get("area_m2"),
                "u_value_w_m2k": record.get("u_value_w_m2k"),
                "conductance_w_per_k": ua,
                "boundary_temperature_c": boundary_temperature,
                "temperature_difference_k": round(delta_t, 2) if delta_t is not None else None,
                "heat_flow_w": round(ua * delta_t, 2) if ua is not None and delta_t is not None else None,
            })
        for record in (envelope_audit or {}).get("windows") or []:
            if record.get("room_id") != room_id:
                continue
            ua = _number(record.get("conductance_w_per_k"))
            delta_t = room_temp - outside if room_temp is not None and outside is not None else None
            surface_contributions.append({
                "id": record.get("id"),
                "name": record.get("name"),
                "boundary": "outdoor",
                "area_m2": record.get("gross_area_m2"),
                "u_value_w_m2k": record.get("whole_window_u_value_w_m2k"),
                "conductance_w_per_k": ua,
                "boundary_temperature_c": outside,
                "temperature_difference_k": round(delta_t, 2) if delta_t is not None else None,
                "heat_flow_w": round(ua * delta_t, 2) if ua is not None and delta_t is not None else None,
            })
        surface_contributions.sort(key=lambda item: (str(item.get("boundary")), str(item.get("name") or item.get("id") or "")))
        results[room_id] = {
            "room_name": room.get("name", room_id),
            "room_temperature_c": room_temp,
            "measured_room_temperature_c": measured_room_temp,
            "reference_temperature_source": reference_temperature_source,
            "outdoor": {
                "conductance_w_per_k": outdoor_ua,
                "boundary_temperature_c": outside,
                "heat_flow_w": outdoor_flow,
                "status": "calculated" if outdoor_flow is not None and outdoor_inventory_complete
                    else "partial_surface_inventory" if outdoor_flow is not None
                    else "unavailable_missing_ua_or_temperature",
                "opaque_surface_count": opaque_count,
                "window_record_count": window_count,
            },
            "attic": {
                "conductance_w_per_k": attic_ua,
                "boundary_temperature_c": attic,
                "heat_flow_w": attic_flow,
                "status": "calculated" if attic_flow is not None
                    else "not_applicable" if "attic" not in expected_boundaries
                    else "unavailable_missing_ua_or_temperature",
            },
            "ground": {
                "conductance_w_per_k": ground_ua,
                "boundary_temperature_c": ground_temperature,
                "heat_flow_w": ground_flow,
                "status": "calculated" if ground_flow is not None
                    else "unavailable_missing_explicit_ground_ua" if ground_ua is None
                    else "unavailable_ground_temperature_sensor" if ground_temperature is None
                    else "unavailable_missing_room_temperature",
                "temperature_model_status": (ground_temperature_model or {}).get("status"),
            },
            "known_boundary_heat_flow_w": round(sum(known), 2) if known else None,
            "known_boundary_heat_flow_is_complete": bool(boundary_complete),
            "missing_or_incomplete_boundaries": missing_boundaries,
            "surface_contributions": surface_contributions,
            "surface_contribution_count": len(surface_contributions),
            "surface_contribution_heat_flow_sum_w": round(sum(
                item["heat_flow_w"] for item in surface_contributions
                if item["heat_flow_w"] is not None
            ), 2) if any(item["heat_flow_w"] is not None for item in surface_contributions) else None,
            "interpretation": "Signed conductive transmission heat flow only; positive is outward. Known total is partial when any required boundary inventory is missing. It excludes ventilation, inter-room transfer, solar/internal gains and UFH slab storage.",
        }
    return {
        "status": "available" if any(item["known_boundary_heat_flow_w"] is not None for item in results.values()) else "awaiting_room_temperatures_or_boundary_data",
        "method": "surface-derived UA × measured room-to-boundary temperature difference",
        "sign_convention": "positive outward heat loss; negative inward heat gain",
        "rooms": results,
        "ground_temperature_model": ground_temperature_model or {},
        "limitations": [
            "Conductances come only from explicit accepted surface records and whole-window Uw records.",
            "Room heat-flow diagnostics include per-surface contributions; verify accepted surface inventory against the configured physical room boundaries.",
            "Ground heat flow uses only the configured ground-temperature sensor; outdoor temperature is never substituted.",
            "No ground heat flow is calculated until an explicit ground-boundary surface UA is configured.",
            "Outdoor heat flow is marked partial where opaque exterior surfaces are missing, even if window UA is known.",
        ],
    }


def update_daily_room_heat_loss(room_heat_loss: dict, history: dict, local_date: str, elapsed_seconds: float, additional_building_heat_flow: dict | None = None) -> dict:
    """Integrate room and additional building-level outward heat flow into daily kWh."""
    ledger = history.setdefault("room_envelope_heat_loss_daily", {})
    if ledger.get("date") != local_date:
        ledger.clear()
        ledger.update({"date": local_date, "rooms": {}})
    seconds = max(0.0, _number(elapsed_seconds) or 0.0)
    for room_id, room in ((room_heat_loss or {}).get("rooms") or {}).items():
        entry = ledger.setdefault("rooms", {}).setdefault(room_id, {
            "outdoor_kwh": 0.0, "attic_kwh": 0.0, "ground_kwh": 0.0,
            "observed_seconds": {"outdoor": 0.0, "attic": 0.0, "ground": 0.0},
        })
        for boundary in ("outdoor", "attic", "ground"):
            flow = _number((room.get(boundary) or {}).get("heat_flow_w"))
            if flow is None:
                continue
            entry["observed_seconds"][boundary] += seconds
            if flow > 0 and seconds > 0:
                entry[f"{boundary}_kwh"] += flow * seconds / 3_600_000.0
        room["daily_envelope_heat_loss"] = {
            "total_kwh": round(sum(entry[f"{key}_kwh"] for key in ("outdoor", "attic", "ground")), 6),
            "outdoor_kwh": round(entry["outdoor_kwh"], 6),
            "attic_kwh": round(entry["attic_kwh"], 6),
            "ground_kwh": round(entry["ground_kwh"], 6),
            "observed_seconds": {key: round(value, 1) for key, value in entry["observed_seconds"].items()},
            "coverage_complete": room.get("known_boundary_heat_flow_is_complete", False),
            "missing_or_incomplete_boundaries": list(room.get("missing_or_incomplete_boundaries") or []),
            "method": "Positive outward conductive heat flow integrated over coordinator sample intervals; inward flow is excluded",
            "status": "complete" if room.get("known_boundary_heat_flow_is_complete", False) else "partial_boundary_coverage",
        }
    # Building-level surfaces are tracked in a separate ledger because they
    # are not room surfaces and must not be mixed into room coverage.
    building_ledger = history.setdefault("building_envelope_heat_loss_daily", {})
    if building_ledger.get("date") != local_date:
        building_ledger.clear()
        building_ledger.update({
            "date": local_date,
            "outdoor_kwh": 0.0, "attic_kwh": 0.0, "ground_kwh": 0.0,
            "observed_seconds": {"outdoor": 0.0, "attic": 0.0, "ground": 0.0},
        })
    for floor_data in ((additional_building_heat_flow or {}).get("floors") or {}).values():
        for boundary, surface in (floor_data.get("surfaces") or {}).items():
            if boundary not in ("outdoor", "attic", "ground"):
                continue
            flow = _number(surface.get("heat_flow_w"))
            if flow is None:
                continue
            building_ledger["observed_seconds"][boundary] += seconds
            if flow > 0 and seconds > 0:
                building_ledger[f"{boundary}_kwh"] += flow * seconds / 3_600_000.0
    building_ledger["total_kwh"] = sum(
        building_ledger[f"{key}_kwh"] for key in ("outdoor", "attic", "ground")
    )
    building_history = history.setdefault("building_envelope_heat_loss_daily_history", {})
    building_history[local_date] = {
        key: round(_number(building_ledger.get(key)) or 0.0, 6)
        for key in ("total_kwh", "outdoor_kwh", "attic_kwh", "ground_kwh")
    }
    for old_date in sorted(building_history)[:-400]:
        building_history.pop(old_date, None)
    if additional_building_heat_flow is not None:
        additional_building_heat_flow["daily_heat_loss"] = {
            **building_history[local_date],
            "observed_seconds": dict(building_ledger["observed_seconds"]),
            "method": "Positive outward building-level conductive heat flow integrated over coordinator sample intervals; inward heat gain is excluded",
        }

    # Retain daily room ledgers so whole-house totals can be aggregated over
    # calendar weeks, months, and the heating season without rereading Recorder.
    daily_history = history.setdefault("room_envelope_heat_loss_daily_history", {})
    daily_history[local_date] = {
        room_id: {
            key: round(_number((room.get("daily_envelope_heat_loss") or {}).get(key)) or 0.0, 6)
            for key in ("total_kwh", "outdoor_kwh", "attic_kwh", "ground_kwh")
        }
        for room_id, room in ((room_heat_loss or {}).get("rooms") or {}).items()
    }
    # Keep a little over one heating season; old entries are no longer needed.
    for old_date in sorted(daily_history)[:-400]:
        daily_history.pop(old_date, None)

    from datetime import date, timedelta
    today = date.fromisoformat(local_date)
    season_start_year = today.year if today.month >= 9 else today.year - 1
    season_start = date(season_start_year, 9, 1)
    season_end = date(season_start_year + 1, 5, 1)
    if today >= season_end:
        season_start = date(today.year, 9, 1)
        season_end = date(today.year + 1, 5, 1)
    monday = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)

    def aggregate(start_date, end_date):
        totals = {key: 0.0 for key in ("total_kwh", "outdoor_kwh", "attic_kwh", "ground_kwh")}
        building_totals = {key: 0.0 for key in ("total_kwh", "outdoor_kwh", "attic_kwh", "ground_kwh")}
        days = 0
        for day_key, rooms_data in daily_history.items():
            try:
                day = date.fromisoformat(day_key)
            except (TypeError, ValueError):
                continue
            if not (start_date <= day <= end_date):
                continue
            days += 1
            for room_data in rooms_data.values():
                for key in totals:
                    totals[key] += _number(room_data.get(key)) or 0.0
            building_data = (building_history.get(day_key) or {})
            for key in totals:
                building_totals[key] += _number(building_data.get(key)) or 0.0
        combined = {key: round(totals[key] + building_totals[key], 6) for key in totals}
        combined["room_total_kwh"] = round(totals["total_kwh"], 6)
        combined["building_level_kwh"] = round(building_totals["total_kwh"], 6)
        combined.update({f"building_level_{key}": round(value, 6) for key, value in building_totals.items() if key != "total_kwh"})
        return combined | {"days_with_data": days}

    periods = {
        "daily": aggregate(today, today),
        "weekly": aggregate(monday, today),
        "monthly": aggregate(month_start, today),
        "season": aggregate(season_start, today),
    }
    coverage = {
        "rooms_with_data": sum(bool((room.get("daily_envelope_heat_loss") or {}).get("observed_seconds"))
                               for room in (room_heat_loss or {}).get("rooms", {}).values()),
        "configured_rooms": len((room_heat_loss or {}).get("rooms", {})),
        "room_coverage": {
            room_id: {
                "coverage_complete": (room.get("daily_envelope_heat_loss") or {}).get("coverage_complete", False),
                "missing_or_incomplete_boundaries": (room.get("daily_envelope_heat_loss") or {}).get("missing_or_incomplete_boundaries", []),
            }
            for room_id, room in (room_heat_loss or {}).get("rooms", {}).items()
        },
    }
    room_heat_loss["house_total"] = {
        "periods": periods,
        "coverage": coverage,
        "method": "Sum of positive outward conductive envelope heat loss across configured rooms; daily values are integrated from measured room-to-boundary temperature differences.",
        "scope": "External outdoor, attic and ground boundaries only; excludes ventilation, inter-room transfer, solar/internal gains and UFH slab storage.",
        "heating_season": {"start": season_start.isoformat(), "end": season_end.isoformat()},
    }
    return room_heat_loss
