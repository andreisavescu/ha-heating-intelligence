"""Stage 5: room-level UFH slab nodes and manifold hydraulic diagnostics.

Each room owns a separate latent UFH slab node. Floor-level values are
aggregations for manifold reporting only; they are not shared slab states.
Screed and finish capacities remain separate material priors. Return
temperatures are estimates only when active flow and calibrated output exist.
"""
from __future__ import annotations

from typing import Any
from datetime import datetime

WATER_HEAT_CAPACITY_J_KG_K = 4180.0
WATER_DENSITY_KG_L = 0.997
DEFAULT_SCREED_THICKNESS_CM = 4.5
DEFAULT_VOLUMETRIC_HEAT_CAPACITY_WH_M3K = 550.0
SCREED_CAPACITY_RANGE_WH_M3K = (450.0, 650.0)
DEFAULT_PIPE_INNER_DIAMETER_MM = 12.0


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < float("inf") else None


def _finish_properties(zones: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float, float, float]:
    records: list[dict[str, Any]] = []
    capacity = 0.0
    conductance_area = 0.0
    area_total = 0.0
    for zone in zones:
        area = _positive(zone.get("area_m2"))
        thickness = _positive(zone.get("thickness_mm"))
        conductivity = _positive(zone.get("conductivity_w_mk"))
        density = _positive(zone.get("density_kg_m3"))
        specific_heat = _positive(zone.get("specific_heat_j_kgk"))
        valid = all(v is not None for v in (area, thickness, conductivity, density, specific_heat))
        resistance = thickness / 1000.0 / conductivity if valid else None
        zone_capacity = (
            area * thickness / 1000.0 * density * specific_heat / 3600.0
            if valid else None
        )
        if valid:
            area_total += area
            capacity += zone_capacity
            conductance_area += area / resistance
        records.append({
            "id": zone.get("id"),
            "name": zone.get("name", zone.get("id")),
            "material": zone.get("material", "custom"),
            "area_m2": round(area, 3) if area is not None else None,
            "thickness_mm": round(thickness, 2) if thickness is not None else None,
            "conductivity_w_mk": conductivity,
            "density_kg_m3": density,
            "specific_heat_j_kgk": specific_heat,
            "thermal_resistance_m2k_w": round(resistance, 5) if resistance is not None else None,
            "thermal_capacity_wh_per_k": round(zone_capacity, 3) if zone_capacity is not None else None,
            "status": "configured" if valid else "withheld_invalid_or_incomplete_zone",
        })
    equivalent_resistance = area_total / conductance_area if conductance_area > 0 else None
    return records, capacity, area_total, equivalent_resistance


def build_stage5_ufh_slab_model(
    rooms: list[dict[str, Any]],
    circuits: list[dict[str, Any]],
    hydraulics: dict[str, Any],
    boiler_model: dict[str, Any],
    supply_temperature_c: float | None,
    water_side_output: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one latent slab node per room plus floor-level hydraulic totals."""
    room_by_id = {str(room.get("id")): room for room in rooms if room.get("id")}
    circuit_live = (hydraulics or {}).get("circuits") or {}
    diagnostics = (boiler_model or {}).get("last_modulation_room_diagnostics") or {}
    calibrated_output_kw = _positive(
        (boiler_model or {}).get("last_modulation_interval_calibrated_output_kw")
    )

    circuit_records_by_floor: dict[str, list[dict[str, Any]]] = {
        "ground_floor": [], "upstairs": [],
    }
    circuit_records_by_room: dict[str, list[dict[str, Any]]] = {
        room_id: [] for room_id in room_by_id
    }
    for circuit in circuits:
        cid = str(circuit.get("id", ""))
        floor_id = circuit.get("floor", "ground_floor")
        if floor_id not in circuit_records_by_floor:
            continue
        live = circuit_live.get(cid) or {}
        configured_flow = _positive(live.get("configured_flow_l_min"))
        active_flow = _positive(live.get("active_configured_flow_l_min")) or 0.0
        length = _positive(circuit.get("pipe_length_m"))
        segments = [
            {
                "room_id": str(segment.get("room_id")),
                "length_m": _positive(segment.get("length_m")),
                "heat_transfer": bool(segment.get("heat_transfer", True)),
            }
            for segment in (circuit.get("segments") or [])
            if isinstance(segment, dict) and segment.get("room_id")
        ]
        heat_segments = [
            segment for segment in segments
            if segment["heat_transfer"] and segment["length_m"] is not None
            and segment["length_m"] > 0 and segment["room_id"] in room_by_id
        ]
        # New segment records define physical heat destinations. Legacy
        # served_rooms remain the fallback for circuits not yet segmented.
        legacy_recipients = list(dict.fromkeys(circuit.get("served_rooms") or circuit.get("demand_rooms") or []))
        served = (
            list(dict.fromkeys(segment["room_id"] for segment in heat_segments))
            if segments else (legacy_recipients if len(legacy_recipients) == 1 else [])
        )
        record = {
            "id": cid,
            "name": circuit.get("name", cid),
            "pipe_length_m": length,
            "segments": segments,
            "heat_transfer_segments": heat_segments,
            "heat_delivery_room_lengths_m": {
                room_id: round(sum(segment["length_m"] for segment in heat_segments if segment["room_id"] == room_id), 1)
                for room_id in dict.fromkeys(segment["room_id"] for segment in heat_segments)
            },
            "flow_l_min": round(active_flow, 3),
            "configured_flow_l_min": round(configured_flow, 3) if configured_flow is not None else None,
            "active_flow_l_min": round(active_flow, 3),
            "flow_is_manual_input": bool(live.get("flow_is_manual_input", configured_flow is not None)),
            "circulation_confirmed": bool(live.get("circulation_confirmed")),
            "served_rooms": served,
            "water_volume_l_assuming_12mm_internal_diameter": (
                round(3.141592653589793 * (DEFAULT_PIPE_INNER_DIAMETER_MM / 2000.0) ** 2 * length * 1000.0, 3)
                if length is not None else None
            ),
        }
        circuit_records_by_floor[floor_id].append(record)
        for room_id in served:
            if room_id in circuit_records_by_room:
                circuit_records_by_room[room_id].append(record)

    water_output = water_side_output or {}
    water_output_available = (
        water_output.get("status") == "system_water_side_output_available"
        and int(water_output.get("valid_samples") or 0) > 0
    )
    measured_system_power_w = _positive(water_output.get("median_thermal_output_w")) if water_output_available else None
    measured_system_energy_kwh = _positive(water_output.get("integrated_water_side_energy_kwh")) if water_output_available else None

    # A system-side heat measurement can be distributed for room-level
    # diagnostics using the configured circuit-flow topology. This is an
    # allocation estimate, not a room-level measurement.
    room_flow_weights = {room_id: 0.0 for room_id in room_by_id}
    for room_id, assigned in circuit_records_by_room.items():
        for circuit_record in assigned:
            recipients = [
                recipient for recipient in (circuit_record.get("served_rooms") or [])
                if recipient in room_by_id
            ]
            flow_weight = (
                circuit_record.get("configured_flow_l_min")
                or circuit_record.get("active_flow_l_min")
                or 0.0
            )
            heat_lengths = circuit_record.get("heat_delivery_room_lengths_m") or {}
            total_heat_length = sum(heat_lengths.values())
            if total_heat_length > 0 and room_id in heat_lengths:
                room_flow_weights[room_id] += flow_weight * heat_lengths[room_id] / total_heat_length
            elif not circuit_record.get("segments") and len(recipients) == 1 and room_id in recipients:
                room_flow_weights[room_id] += flow_weight
    total_room_flow_weight = sum(room_flow_weights.values())
    total_configured_circuit_flow = sum(
        float(record.get("configured_flow_l_min") or 0.0)
        for floor_records in circuit_records_by_floor.values()
        for record in floor_records
    )

    room_nodes: dict[str, dict[str, Any]] = {}
    floor_results: dict[str, dict[str, Any]] = {}
    for room_id, room in room_by_id.items():
        area = _positive(room.get("area_m2"))
        thickness = _positive(room.get("ufh_screed_thickness_cm")) or DEFAULT_SCREED_THICKNESS_CM
        volume = area * thickness / 100.0 if area is not None else None
        screed_capacity = volume * DEFAULT_VOLUMETRIC_HEAT_CAPACITY_WH_M3K if volume is not None else None
        screed_low = volume * SCREED_CAPACITY_RANGE_WH_M3K[0] if volume is not None else None
        screed_high = volume * SCREED_CAPACITY_RANGE_WH_M3K[1] if volume is not None else None
        finish_records, finish_capacity, finish_area, finish_resistance = _finish_properties(
            room.get("floor_finish_zones") or []
        )
        assigned_circuits = circuit_records_by_room.get(room_id, [])
        def room_flow_share(circuit_record: dict[str, Any], flow_key: str) -> float:
            flow_value = circuit_record.get(flow_key) or 0.0
            heat_lengths = circuit_record.get("heat_delivery_room_lengths_m") or {}
            total_heat_length = sum(heat_lengths.values())
            if total_heat_length > 0:
                return flow_value * heat_lengths.get(room_id, 0.0) / total_heat_length
            recipients = circuit_record.get("served_rooms") or []
            return flow_value if room_id in recipients and len(recipients) == 1 else 0.0

        configured_flow = sum(room_flow_share(item, "configured_flow_l_min") for item in assigned_circuits)
        active_flow = sum(room_flow_share(item, "active_flow_l_min") for item in assigned_circuits)
        output_share = _positive((diagnostics.get(room_id) or {}).get("allocation_share")) or 0.0
        flow_weight = room_flow_weights.get(room_id, 0.0)
        measured_allocation_share = (
            flow_weight / total_configured_circuit_flow
            if total_configured_circuit_flow > 0 and flow_weight > 0 else None
        )
        allocated_measured_power_w = (
            measured_system_power_w * measured_allocation_share
            if measured_system_power_w is not None and measured_allocation_share is not None else None
        )
        allocated_measured_energy_kwh = (
            measured_system_energy_kwh * measured_allocation_share
            if measured_system_energy_kwh is not None and measured_allocation_share is not None else None
        )
        allocated_power_w = (
            calibrated_output_kw * 1000.0 * output_share
            if calibrated_output_kw is not None and output_share > 0 else None
        )
        room_nodes[room_id] = {
            "name": room.get("name", room_id),
            "floor": room.get("floor", "ground_floor"),
            "slab_node": "one_latent_ufh_slab_node_per_room",
            "node_status": "room_level_node_configured",
            "floor_area_m2": area,
            "screed": {
                "status": "geometry_material_prior" if screed_capacity is not None else "withheld_missing_area",
                "thickness_cm": round(thickness, 2),
                "thickness_source": "configured_per_room" if _positive(room.get("ufh_screed_thickness_cm")) else "default_4.5_cm",
                "volume_m3": round(volume, 4) if volume is not None else None,
                "capacity_wh_per_k": round(screed_capacity, 2) if screed_capacity is not None else None,
                "capacity_range_wh_per_k": (
                    {"lower": round(screed_low, 2), "upper": round(screed_high, 2)}
                    if screed_low is not None and screed_high is not None else None
                ),
            },
            "floor_finish": {
                "status": "configured_material_estimate_separate_from_screed" if finish_records else "not_configured",
                "zones": finish_records,
                "configured_area_m2": round(finish_area, 3),
                "equivalent_parallel_resistance_m2k_w": round(finish_resistance, 5) if finish_resistance is not None else None,
                "capacity_wh_per_k": round(finish_capacity, 3),
            },
            "combined_screed_and_finish_capacity_wh_per_k": (
                round(screed_capacity + finish_capacity, 2) if screed_capacity is not None else None
            ),
            "circuits": [c["id"] for c in assigned_circuits],
            "configured_flow_l_min": round(configured_flow, 3),
            "active_flow_l_min": round(active_flow, 3),
            "allocated_useful_heat_power_w": round(allocated_power_w, 2) if allocated_power_w is not None else None,
            "allocated_measured_water_side_heat_power_w": (
                round(allocated_measured_power_w, 2) if allocated_measured_power_w is not None else None
            ),
            "allocated_measured_water_side_energy_kwh": (
                round(allocated_measured_energy_kwh, 5) if allocated_measured_energy_kwh is not None else None
            ),
            "measured_water_side_allocation_share": (
                round(measured_allocation_share, 5) if measured_allocation_share is not None else None
            ),
            "measured_water_side_allocation_basis": (
                "configured_circuit_flow_weighted_by_heat_transfer_segment_length"
                if measured_allocation_share is not None else None
            ),
            "room_level_heat_delivery_measured": False,
            "slab_temperature_c": None,
            "slab_to_room_conductance_w_per_k": None,
            "slab_to_lower_boundary_conductance_w_per_k": None,
            "transfer_coefficients_status": "not_identifiable_without_room_slab_temperature_or_independent_room_heat_input",
            "interpretation": (
                "Room-specific latent UFH slab node. Screed and finish capacities are material priors; "
                "neither is a measured dynamic state or calibrated heat-transfer coefficient."
            ),
        }

    for floor_id in ("ground_floor", "upstairs"):
        floor_rooms = [
            (rid, room) for rid, room in room_by_id.items()
            if room.get("floor", "ground_floor") == floor_id
        ]
        area_total = 0.0
        screed_capacity = screed_low = screed_high = finish_capacity = 0.0
        room_screed_capacity = {}
        room_finish_zones = {}
        room_power = {}
        measured_room_power = {}
        measured_room_energy = {}
        for room_id, _room in floor_rooms:
            node = room_nodes[room_id]
            area_total += node.get("floor_area_m2") or 0.0
            screed = node["screed"]
            if screed["capacity_wh_per_k"] is not None:
                screed_capacity += screed["capacity_wh_per_k"]
                screed_low += screed["capacity_range_wh_per_k"]["lower"]
                screed_high += screed["capacity_range_wh_per_k"]["upper"]
            room_screed_capacity[room_id] = {
                "status": screed["status"],
                "area_m2": node["floor_area_m2"],
                "thickness_cm": screed["thickness_cm"],
                "thickness_source": screed["thickness_source"],
                "screed_volume_m3": screed["volume_m3"],
                "capacity_wh_per_k": screed["capacity_wh_per_k"],
                "capacity_range_wh_per_k": screed["capacity_range_wh_per_k"],
            }
            finish = node["floor_finish"]
            finish_capacity += finish["capacity_wh_per_k"]
            room_finish_zones[room_id] = finish["zones"]
            if node["allocated_useful_heat_power_w"] is not None:
                room_power[room_id] = node["allocated_useful_heat_power_w"]
            if node["allocated_measured_water_side_heat_power_w"] is not None:
                measured_room_power[room_id] = node["allocated_measured_water_side_heat_power_w"]
            if node["allocated_measured_water_side_energy_kwh"] is not None:
                measured_room_energy[room_id] = node["allocated_measured_water_side_energy_kwh"]

        floor_circuits = circuit_records_by_floor[floor_id]
        configured_flow = sum(c.get("configured_flow_l_min") or 0.0 for c in floor_circuits)
        active_flow = sum(c.get("active_flow_l_min") or 0.0 for c in floor_circuits)
        floor_power_w = sum(room_power.values())
        delta_t = return_temperature = None
        status = "awaiting_valid_flow_and_power"
        if active_flow > 0 and floor_power_w > 0 and supply_temperature_c is not None:
            mass_flow_kg_s = active_flow / 60.0 * WATER_DENSITY_KG_L
            delta_t = floor_power_w / (mass_flow_kg_s * WATER_HEAT_CAPACITY_J_KG_K)
            return_temperature = supply_temperature_c - delta_t
            status = "estimated_from_modulation_allocation_and_active_flow"
        floor_results[floor_id] = {
            "status": status,
            "floor_area_m2": round(area_total, 2),
            "screed_capacity_wh_per_k": round(screed_capacity, 1) if screed_capacity else None,
            "screed_capacity_range_wh_per_k": (
                {"lower": round(screed_low, 1), "upper": round(screed_high, 1)}
                if screed_capacity else None
            ),
            "room_screed_capacity": room_screed_capacity,
            "finish_capacity_wh_per_k": round(finish_capacity, 2),
            "room_finish_zones": room_finish_zones,
            "combined_screed_and_finish_capacity_wh_per_k": round(screed_capacity + finish_capacity, 2),
            "finish_storage_status": "configured_material_estimate_separate_from_screed" if finish_capacity else "no_finish_zones_configured",
            "slab_node": "room_level_nodes_aggregated_for_floor_reporting",
            "slab_temperature_c": None,
            "slab_to_room_conductance_w_per_k": None,
            "slab_to_lower_boundary_conductance_w_per_k": None,
            "transfer_coefficients_status": "room_level_transfer_coefficients_not_identifiable_without_independent_slab_state_and_heat_input",
            "configured_total_flow_l_min": round(configured_flow, 3),
            "active_total_flow_l_min": round(active_flow, 3),
            "allocated_useful_heat_power_w": round(floor_power_w, 1) if floor_power_w else None,
            "allocated_measured_water_side_heat_power_w": (
                round(sum(measured_room_power.values()), 2) if measured_room_power else None
            ),
            "allocated_measured_water_side_energy_kwh": (
                round(sum(measured_room_energy.values()), 5) if measured_room_energy else None
            ),
            "measured_water_side_room_power_w": measured_room_power,
            "measured_water_side_room_energy_kwh": measured_room_energy,
            "estimated_supply_return_delta_t_c": round(delta_t, 3) if delta_t is not None else None,
            "estimated_return_temperature_c": round(return_temperature, 2) if return_temperature is not None else None,
            "estimated_return_temperature_source": (
                "calibrated_modulation_room_allocation_and_active_configured_flow"
                if return_temperature is not None else None
            ),
            "estimated_return_temperature_is_independent_measurement": False,
            "derived_water_side_heat_output_w": round(floor_power_w, 1) if return_temperature is not None else None,
            "derived_water_side_heat_output_source": (
                "same_modulation_power_used_to_derive_return_temperature"
                if return_temperature is not None else None
            ),
            "allocated_room_power_w": room_power,
            "circuits": floor_circuits,
        }

    measured_water_side_input = {
        "status": water_output.get("status", "withheld_no_historical_water_side_output"),
        "valid_samples": int(water_output.get("valid_samples") or 0),
        "median_thermal_output_w": water_output.get("median_thermal_output_w"),
        "median_flow_rate_l_min": water_output.get("median_flow_rate_l_min"),
        "median_supply_temperature_c": water_output.get("median_supply_temperature_c"),
        "median_return_temperature_c": water_output.get("median_return_temperature_c"),
        "median_supply_return_delta_t_k": water_output.get("median_supply_return_delta_t_k"),
        "integrated_water_side_energy_kwh": water_output.get("integrated_water_side_energy_kwh"),
        "integrated_valid_intervals": int(water_output.get("integrated_valid_intervals") or 0),
        "flow_units_observed": water_output.get("flow_units_observed", []),
        "source_scope": "measured_system_water_side_input_not_room_level_delivery",
        "available": water_output_available,
    }
    transfer_identification_status = (
        "measured_water_side_input_available_room_transfer_still_withheld"
        if water_output_available
        else "withheld_waiting_for_measured_flow_and_supply_return_delta_t"
    )
    return {
        "status": "available" if any(
            item["estimated_return_temperature_c"] is not None for item in floor_results.values()
        ) else "collecting_hydraulic_and_modulation_evidence",
        "stage": 5,
        "slab_representation": "one_latent_ufh_slab_node_per_room",
        "rooms": room_nodes,
        "floors": floor_results,
        "boiler_modulation_calibrated_output_kw": calibrated_output_kw,
        "supply_temperature_c": supply_temperature_c,
        "estimated_water_side_output": {
            "status": (
                "derived_from_modulation_and_active_configured_flow"
                if any(floor.get("estimated_return_temperature_c") is not None for floor in floor_results.values())
                else "unavailable_no_active_flow_and_allocated_modulation_output"
            ),
            "floors": {
                floor_id: {
                    "active_flow_l_min": floor.get("active_total_flow_l_min"),
                    "supply_temperature_c": supply_temperature_c,
                    "estimated_return_temperature_c": floor.get("estimated_return_temperature_c"),
                    "estimated_delta_t_k": floor.get("estimated_supply_return_delta_t_c"),
                    "derived_heat_output_w": floor.get("derived_water_side_heat_output_w"),
                    "source": floor.get("derived_water_side_heat_output_source"),
                    "independent_measurement": False,
                }
                for floor_id, floor in floor_results.items()
            },
            "independent_measurement": False,
            "interpretation": (
                "Derived consistency view only: return temperature is calculated from modulation "
                "allocation and active configured flow, so recomputing water-side output from it "
                "is circular and is not independent heat-delivery validation."
            ),
        },
        "measured_water_side_input": measured_water_side_input,
        "measured_water_side_room_allocation": {
            "status": (
                "system_water_side_output_allocated_by_circuit_flow_weights"
                if measured_system_power_w is not None and total_room_flow_weight > 0
                else "withheld_missing_measured_system_output_or_room_flow_weights"
            ),
            "system_measured_power_w": measured_system_power_w,
            "system_integrated_energy_kwh": measured_system_energy_kwh,
            "total_room_flow_weight_l_min": round(total_room_flow_weight, 4),
            "total_configured_circuit_flow_l_min": round(total_configured_circuit_flow, 4),
            "unallocated_configured_flow_l_min": round(max(0.0, total_configured_circuit_flow - total_room_flow_weight), 4),
            "allocation_basis": "configured_circuit_flow_weighted_by_heat_transfer_segment_length",
            "rooms": {
                room_id: {
                    "flow_weight_l_min": round(room_flow_weights.get(room_id, 0.0), 4),
                    "allocation_share": room_nodes[room_id]["measured_water_side_allocation_share"],
                    "allocated_heat_power_w": room_nodes[room_id]["allocated_measured_water_side_heat_power_w"],
                    "allocated_energy_kwh": room_nodes[room_id]["allocated_measured_water_side_energy_kwh"],
                    "room_level_heat_delivery_measured": False,
                }
                for room_id in room_nodes
            },
            "interpretation": (
                "Measured flow and supply/return delta-T establish system-side water heat input. "
                "The room split uses configured circuit-flow weights weighted by physical heat-transfer pipe length and served-room mappings; "
                "it is an allocation estimate, not an individual room heat measurement."
            ),
            "solver_input_enabled": False,
        },
        "transfer_identification_status": transfer_identification_status,
        "transfer_identification_note": (
            "Measured flow and supply/return delta-T establish system-side water heat input only. "
            "Room-level slab-to-room and slab-to-boundary coefficients remain withheld until "
            "independent slab-state evidence and defensible room-level heat allocation are available. "
            "Screed and finish capacities remain separate geometry/material priors."
        ),
        "transfer_identification_blockers": (
            ["independent_slab_state_or_identifiable_room_level_heat_allocation_missing"]
            if water_output_available else
            ["fresh_measured_flow_missing_or_stale", "fresh_measured_supply_return_delta_t_missing_or_stale"]
        ),
        "transfer_identification_required_inputs": [
            "fresh measured water flow",
            "fresh supply and return water temperatures",
            "independent slab-state evidence or independently constrained room-level heat allocation",
            "sufficient heating and cooling excitation to identify transfer coefficients",
        ],
        "water_density_kg_l_assumed": WATER_DENSITY_KG_L,
        "water_specific_heat_j_kg_k": WATER_HEAT_CAPACITY_J_KG_K,
        "pipe_inner_diameter_mm_assumed_for_volume_and_delay": DEFAULT_PIPE_INNER_DIAMETER_MM,
        "method": (
            "Room-specific latent slab nodes with separate screed and finish material priors. "
            "Floor manifold return estimate = supply temperature - floor-allocated calibrated "
            "modulation power / (active measured flow × water specific heat)."
        ),
        "limitations": [
            "Floor-level capacities are sums of room capacities for reporting; no shared floor slab state is created.",
            "Finish properties are editable material priors, not measured values; finish storage remains separate from screed storage.",
            "Configured manual flow is an allocation weight while pumps are stopped; only confirmed active configured flow contributes to return-temperature estimates.",
            "Estimated return temperature and corresponding derived water-side output use the same modulation allocation and active configured flow; they are not independent measurements or validation.",
            "Boiler modulation output is an inferred useful-output estimate; transient boiler and pipe losses may bias return temperature.",
            "No individual circuit return temperatures are claimed because circuit-level heat absorption is not independently known.",
            "The 12 mm pipe internal diameter is an explicit volume/delay assumption, not a measured pipe dimension.",
            "Room slab-to-room and slab-to-lower-boundary conductances remain unidentified until independently constrained.",
        ],
    }


RETURN_TEMPERATURE_COOLDOWN_SECONDS = 180

def update_global_return_temperature_estimate(history, active_estimate, modulation_percent, supply_temperature_c, now):
    """Apply one system-wide 180-second return-temperature cooldown.

    The timer starts on the positive-to-zero modulation transition and does
    not depend on either manifold pump state.
    """
    modulation = _positive(modulation_percent)
    previous_modulation = history.get("return_temperature_last_modulation_percent")
    active_value = _positive(active_estimate.get("value_c"))
    supply = _positive(supply_temperature_c)

    if modulation is not None:
        if active_value is not None and supply is not None:
            history["return_temperature_last_delta_c"] = max(0.0, supply - active_value)
        history["return_temperature_cooldown_started_at"] = None
        history["return_temperature_cooldown_delta_c"] = None
        history["return_temperature_last_modulation_percent"] = modulation
        if active_value is not None:
            return {**active_estimate, "status": "active_modulation_estimate", "countdown_seconds_remaining": 0}
        return {**active_estimate, "value_c": None, "status": "active_estimate_unavailable_insufficient_flow", "countdown_seconds_remaining": 0}

    if modulation_percent is not None:
        if previous_modulation is not None and float(previous_modulation) > 0:
            history["return_temperature_cooldown_started_at"] = now.isoformat()
            history["return_temperature_cooldown_delta_c"] = max(0.0, float(history.get("return_temperature_last_delta_c") or 0.0))
        history["return_temperature_last_modulation_percent"] = 0.0

    started_value = history.get("return_temperature_cooldown_started_at")
    started_at = datetime.fromisoformat(started_value) if started_value else None
    if started_at is not None:
        elapsed = max(0.0, (now - started_at).total_seconds())
        remaining = max(0, int(RETURN_TEMPERATURE_COOLDOWN_SECONDS - elapsed + 0.999))
        delta = max(0.0, float(history.get("return_temperature_cooldown_delta_c") or 0.0))
        if elapsed >= RETURN_TEMPERATURE_COOLDOWN_SECONDS:
            return {
                "value_c": round(supply, 2) if supply is not None else None,
                "status": "settled_assumption",
                "active_flow_l_min": None,
                "floor_estimates": active_estimate.get("floor_estimates", {}),
                "method": "assumed_supply_return_equal_after_180s_from_zero_modulation",
                "countdown_seconds_remaining": 0,
                "limitations": ["Estimated, not measured.", "After 180 seconds at zero modulation, return is assumed equal to supply.", "Manifold pump states are ignored."],
            }
        progress = min(1.0, elapsed / RETURN_TEMPERATURE_COOLDOWN_SECONDS)
        value = supply - delta * (1.0 - progress) if supply is not None else None
        return {
            "value_c": round(value, 2) if value is not None else None,
            "status": "modulation_off_cooldown",
            "active_flow_l_min": None,
            "floor_estimates": active_estimate.get("floor_estimates", {}),
            "method": "linear_180s_ramp_from_last_active_delta_after_modulation_reaches_zero",
            "countdown_seconds_remaining": remaining,
            "limitations": ["Estimated, not measured.", "The 180-second timer starts when modulation reaches zero.", "Manifold pump states are ignored; one global timer is used."],
        }
    return {**active_estimate, "value_c": None, "status": "idle_no_recent_modulation", "countdown_seconds_remaining": 0}

def build_estimated_water_return_temperature(stage5_model: dict[str, Any] | None) -> dict[str, Any]:
    """Flow-weight floor return estimates; keep this distinct from measured return input."""
    floors = (stage5_model or {}).get("floors") or {}
    valid = [
        floor for floor in floors.values()
        if _positive(floor.get("estimated_return_temperature_c")) is not None
        and _positive(floor.get("active_total_flow_l_min")) is not None
    ]
    total_flow = sum(float(floor["active_total_flow_l_min"]) for floor in valid)
    value = (
        sum(float(floor["estimated_return_temperature_c"]) * float(floor["active_total_flow_l_min"]) for floor in valid) / total_flow
        if total_flow > 0 else None
    )
    return {
        "value_c": round(value, 2) if value is not None else None,
        "status": "estimated_from_modulation_power_and_configured_active_flow" if value is not None else "unavailable_insufficient_active_heat_or_flow",
        "active_flow_l_min": round(total_flow, 3) if total_flow > 0 else None,
        "floor_estimates": {
            floor_id: {
                "estimated_return_temperature_c": floor.get("estimated_return_temperature_c"),
                "active_total_flow_l_min": floor.get("active_total_flow_l_min"),
                "allocated_useful_heat_power_w": floor.get("allocated_useful_heat_power_w"),
                "status": floor.get("status"),
            } for floor_id, floor in floors.items()
        },
        "method": "flow_weighted_mean_of_floor_return_estimates",
        "limitations": [
            "Estimated from calibrated boiler modulation heat allocation and configured circuit flow values while each manifold is active.",
            "Circuit flow values are manually configured calibrated values, not live flow-meter readings.",
            "This estimate is not a measured return temperature and is never substituted for the configured return-temperature sensor.",
        ],
    }
