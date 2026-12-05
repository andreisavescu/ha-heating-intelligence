"""Explicit room envelope conductance from measured areas and U-values."""
from __future__ import annotations

from typing import Any

BOUNDARIES = ("outdoor", "ground", "attic", "adjacent_heated")


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 and number < float("inf") else None


def _nonnegative(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 and number < float("inf") else None


def _layer_assembly_u_value(layers: list[dict], boundary: str) -> float | None:
    """Calculate assembly U from a complete series layer stack and surface films.

    ISO 6946 default surface resistances (m²·K/W): vertical wall 0.13/0.04,
    heat flow upward to an attic 0.10/0.04, downward to ground 0.17/0.04.
    For an adjacent heated space, use 0.13 on both sides.
    """
    if not layers:
        return None
    resistance_by_boundary = {
        "outdoor": (0.13, 0.04),
        "attic": (0.10, 0.04),
        "ground": (0.17, 0.04),
        "adjacent_heated": (0.13, 0.13),
    }
    rsi, rse = resistance_by_boundary.get(boundary, (0.13, 0.04))
    total_resistance = rsi + rse
    for layer in layers:
        if not isinstance(layer, dict):
            return None
        thickness = _positive(layer.get("thickness_mm"))
        conductivity = _positive(layer.get("conductivity_w_mk"))
        if thickness is None or conductivity is None:
            return None
        total_resistance += (thickness / 1000.0) / conductivity
    return round(1.0 / total_resistance, 5) if total_resistance > 0 else None


def build_envelope_conductance(options: dict) -> dict:
    """Calculate room UA from complete material stacks or explicit manual U-values."""
    rooms = options.get("rooms", []) or []
    surfaces = options.get("envelope_surfaces", []) or []
    windows = options.get("windows", []) or []
    material_layers = [x for x in (options.get("envelope_layers", options.get("material_layers", [])) or []) if isinstance(x, dict)]
    room_ids = {room.get("id") for room in rooms}
    totals = {rid: {boundary: 0.0 for boundary in BOUNDARIES} for rid in room_ids}
    counts = {rid: {boundary: 0 for boundary in BOUNDARIES} for rid in room_ids}
    incomplete = []
    invalid = []
    records = []
    suspect_records = []
    incomplete_by_room = {rid: 0 for rid in room_ids}
    invalid_by_room = {rid: 0 for rid in room_ids}
    suspect_by_room = {rid: 0 for rid in room_ids}
    opaque_counts = {rid: {boundary: 0 for boundary in BOUNDARIES} for rid in room_ids}
    window_counts = {rid: 0 for rid in room_ids}
    room_areas = {room.get("id"): _positive(room.get("area_m2")) for room in rooms}
    for item in surfaces:
        rid, boundary = item.get("room_id"), item.get("boundary")
        area = _positive(item.get("area_m2"))
        manual_u_value = _positive(item.get("u_value_w_m2k"))
        attached_layers = [
            layer for layer in material_layers
            if str(layer.get("surface_id")) == str(item.get("id"))
        ]
        calculated_u_value = _layer_assembly_u_value(attached_layers, boundary)
        u_value = calculated_u_value or manual_u_value
        if rid not in room_ids or boundary not in BOUNDARIES:
            invalid.append(item.get("name", item.get("id")))
            if rid in room_ids and boundary == "outdoor":
                invalid_by_room[rid] += 1
            continue
        if area is None or u_value is None:
            incomplete.append(item.get("name", item.get("id")))
            if boundary == "outdoor":
                incomplete_by_room[rid] += 1
            continue
        room_area = room_areas.get(rid)
        # The hallway ceiling intentionally includes the staircase void,
        # which has no room/floor-area record of its own. The user confirmed
        # the full 10.30 m² allocation to hol_etaj. Baie Cada has its own
        # separate 4.80 m² attic ceiling and must not inherit the hallway area.
        legacy_building_level = (
            item.get("id") == "tavan_hol_cs"
            and rid == "hol_etaj"
            and boundary == "attic"
        )
        # A user-confirmed legacy allocation is authoritative even when an
        # older saved config contains the default/previous "room" value.
        # Otherwise the persisted value masks this exception and the surface
        # is rejected by the room-area plausibility heuristic.
        allocation_scope = (
            "building_level" if legacy_building_level
            else str(item.get("allocation_scope") or "room")
        )
        max_ratio = 1.5 if boundary in ("ground", "attic") else 3.0
        if (allocation_scope != "building_level" and room_area is not None
                and area > room_area * max_ratio):
            suspect_by_room[rid] += 1
            suspect_records.append({
                "id": item.get("id"), "name": item.get("name"), "room_id": rid,
                "boundary": boundary, "area_m2": area, "room_floor_area_m2": room_area,
                "allocation_scope": allocation_scope,
                "status": "likely_building_level_surface_assigned_to_room",
                "reason": f"Surface area exceeds {max_ratio:g} times the assigned room floor area. Mark as building-level only when the full allocation is intentional.",
            })
            continue
        ua = area * u_value
        totals[rid][boundary] += ua
        counts[rid][boundary] += 1
        opaque_counts[rid][boundary] += 1
        records.append({"id": item.get("id"), "name": item.get("name"), "room_id": rid,
                        "boundary": boundary, "allocation_scope": allocation_scope,
                        "area_m2": area, "u_value_w_m2k": u_value,
                        "manual_u_value_w_m2k": manual_u_value,
                        "calculated_u_value_w_m2k": calculated_u_value,
                        "u_value_source": "material_layer_assembly" if calculated_u_value is not None else "manual_surface_value",
                        "material_layers": attached_layers,
                        "thermal_mass_material": item.get("thermal_mass_material", "not_configured"),
                        "material_thickness_mm": _positive(item.get("material_thickness_mm")) if item.get("thermal_mass_material") not in (None, "", "not_configured") else None,
                        "material_density_kg_m3": _positive(item.get("material_density_kg_m3")) if item.get("thermal_mass_material") not in (None, "", "not_configured") else None,
                        "material_specific_heat_j_kgk": _positive(item.get("material_specific_heat_j_kgk")) if item.get("thermal_mass_material") not in (None, "", "not_configured") else None,
                        "conductance_w_per_k": round(ua, 4),
                        "allocation_scope_source": "user_confirmed_legacy_override" if legacy_building_level else "configured" if item.get("allocation_scope") else "default_room"})
    window_records = []
    for item in windows:
        rid = item.get("room_id")
        glass, frame = _positive(item.get("glass_area_m2")), item.get("frame_area_m2")
        uw = _positive(item.get("whole_window_u_value_w_m2k"))
        frame = _nonnegative(frame) if frame not in (None, "") else None
        if rid not in room_ids:
            invalid.append(item.get("name", item.get("id")))
            continue
        if glass is None or frame is None or uw is None:
            incomplete.append(item.get("name", item.get("id")))
            if rid in room_ids:
                incomplete_by_room[rid] += 1
            continue
        gross = glass + frame
        ua = gross * uw
        totals[rid]["outdoor"] += ua
        counts[rid]["outdoor"] += 1
        window_counts[rid] += 1
        window_records.append({"id": item.get("id"), "name": item.get("name"), "room_id": rid,
                               "gross_area_m2": round(gross, 4), "whole_window_u_value_w_m2k": uw,
                               "conductance_w_per_k": round(ua, 4)})
    room_results = {}
    for rid in room_ids:
        room_results[rid] = {
            "conductance_by_boundary_w_per_k": {b: round(v, 4) if counts[rid][b] else None for b, v in totals[rid].items()},
            "known_conductance_w_per_k": round(sum(totals[rid].values()), 4) if any(counts[rid].values()) else None,
            "configured_surface_count": sum(counts[rid].values()),
            "boundary_surface_counts": counts[rid],
            "opaque_surface_counts": opaque_counts[rid],
            "window_record_count": window_counts[rid],
            "incomplete_outdoor_record_count": incomplete_by_room[rid],
            "invalid_outdoor_record_count": invalid_by_room[rid],
            "suspect_outdoor_record_count": suspect_by_room[rid],
            "anchor_complete": (
                incomplete_by_room[rid] == 0
                and invalid_by_room[rid] == 0
                and suspect_by_room[rid] == 0
            ),
        }
    return {
        "status": "review_required" if suspect_records else "incomplete" if incomplete or invalid or not records and not window_records else "configured",
        "rooms": room_results,
        "surfaces": records,
        "windows": window_records,
        "incomplete_records": incomplete,
        "invalid_records": invalid,
        "suspect_records": suspect_records,
        "intentional_allocation_overrides": [
            {"id": item.get("id"), "room_id": item.get("room_id"),
             "boundary": item.get("boundary"), "allocation_scope": item.get("allocation_scope"),
             "source": item.get("allocation_scope_source")}
            for item in records if item.get("allocation_scope_source") == "user_confirmed_legacy_override"
        ],
        "known_surface_count": len(records) + len(window_records),
        "method": "UA = measured gross area × U-value. A complete attached material-layer stack derives U from layer thermal resistances plus standard surface resistances; otherwise the explicitly entered whole-assembly U-value is used. Boundary conductances remain separate.",

        "limitations": ["Window contribution requires gross glass-plus-frame area and whole-window Uw; center-of-glass Ug is not accepted as Uw.",
                       "Adjacent-heated boundaries are reported separately and are not treated as outdoor heat loss.",
                       "This is an explicit geometry inventory, not a measurement of instantaneous heat flow."],
    }


def build_absolute_anchor_rooms(rooms: list[dict], envelope_inventory: dict) -> list[dict]:
    """Attach the complete explicit outdoor UA to each room as its RC scale anchor.

    Outdoor windows are valid parts of the envelope when their gross area and
    whole-window Uw are known. Ground, attic and adjacent-heated paths are not
    outdoor anchors. Any incomplete, invalid or rejected outdoor record blocks
    the anchor rather than silently producing a partial UA.
    """
    calculated_rooms = (envelope_inventory or {}).get("rooms") or {}
    anchored_rooms = []
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        calculated = calculated_rooms.get(room_id) or {}
        boundaries = calculated.get("conductance_by_boundary_w_per_k") or {}
        outdoor_anchor = _positive(boundaries.get("outdoor"))
        has_outdoor_records = (
            int((calculated.get("opaque_surface_counts") or {}).get("outdoor") or 0)
            + int(calculated.get("window_record_count") or 0)
        ) > 0
        anchor_complete = calculated.get("anchor_complete", True)
        if not has_outdoor_records or not anchor_complete:
            outdoor_anchor = None
        anchored_rooms.append({
            **room,
            "envelope_conductance_w_per_k": outdoor_anchor,
            "envelope_anchor_complete": bool(anchor_complete and has_outdoor_records),
            "envelope_anchor_source": (
                "explicit_outdoor_opaque_surfaces_and_or_complete_windows"
                if outdoor_anchor is not None else
                "withheld_incomplete_outdoor_surface_inventory"
                if has_outdoor_records and not anchor_complete else "withheld_no_complete_outdoor_UA"
            ),
        })
    return anchored_rooms
