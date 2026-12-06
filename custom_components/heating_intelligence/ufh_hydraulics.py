"""Pure helpers for timed UFH circuit activation and configured-flow status."""
from __future__ import annotations

from datetime import datetime
import math
from typing import Any

FLOW_START_POWER_THRESHOLD_W = 7.0
FLOW_START_DELAY_SECONDS = 180


def evaluate_activation(demand_values: list[bool | None], logic: str = "or") -> bool | None:
    """Evaluate configured room demands, preserving unknown source states."""
    if not demand_values:
        return None
    if logic == "and":
        if False in demand_values:
            return False
        return None if None in demand_values else True
    if True in demand_values:
        return True
    return None if None in demand_values else False


def build_ufh_hydraulic_snapshot(
    circuits: list[dict[str, Any]],
    rooms: dict[str, dict[str, Any]],
    pumps: dict[str, dict[str, Any]],
    flow_rates: dict[str, float],
    circuit_state: dict[str, dict[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    """Apply timed circuit activation and expose manual flow as a calculation input."""
    circuit_results: dict[str, dict[str, Any]] = {}
    pump_totals: dict[str, float] = {}
    now_ts = now.timestamp()

    for circuit in circuits:
        circuit_id = str(circuit.get("id", ""))
        if not circuit_id:
            continue
        demand_scope = circuit.get("demand_scope", "selected_rooms")
        if demand_scope == "floor_any":
            floor_id = circuit.get("floor", "unassigned")
            demand_room_ids = [
                room_id for room_id, room_data in rooms.items()
                if room_data.get("floor", "unassigned") == floor_id
            ]
        else:
            demand_room_ids = list(circuit.get("demand_rooms", []))[:4]
        demand_values = []
        for room_id in demand_room_ids:
            room = rooms.get(room_id)
            state = room.get("demand_state") if room else None
            if state in (None, "unavailable", "unknown"):
                demand_values.append(None)
            else:
                demand_values.append(state == "on" and bool(room.get("demand", False)))

        demand_active = evaluate_activation(demand_values, "or")
        pump_id = circuit.get("pump_id")
        pump = pumps.get(pump_id) if pump_id else None
        pump_power = pump.get("power") if pump else None
        try:
            pump_power = float(pump_power) if pump_power is not None else None
        except (TypeError, ValueError):
            pump_power = None
        pump_running_long_enough = False
        state = circuit_state.setdefault(circuit_id, {})
        pending_since = state.get("pump_above_threshold_since")
        flow_active = bool(state.get("flow_active", False))

        # The three-minute timer belongs exclusively to pump power. It starts
        # as soon as the pump exceeds 7 W, regardless of relay/Wi-Fi demand delay.
        if pump_power is None or pump_power <= FLOW_START_POWER_THRESHOLD_W:
            state["pump_above_threshold_since"] = None
            state["flow_active"] = False
            flow_active = False
        else:
            if pending_since is None:
                state["pump_above_threshold_since"] = now_ts
                pending_since = now_ts
            pump_running_long_enough = (
                now_ts - float(pending_since) >= FLOW_START_DELAY_SECONDS
            )
            flow_active = demand_active is True and pump_running_long_enough
            state["flow_active"] = flow_active


        configured_flow = round(max(0.0, min(6.0, float(flow_rates.get(circuit_id, 0.0)))), 2)
        active_flow = configured_flow if flow_active else 0.0
        if flow_active and pump_id:
            pump_totals[pump_id] = pump_totals.get(pump_id, 0.0) + active_flow

        circuit_results[circuit_id] = {
            "name": circuit.get("name", circuit_id),
            "room_id": circuit.get("room_id"),
            "pipe_length_m": circuit.get("pipe_length_m"),
            "pump_id": pump_id,
            "demand_rooms": list(demand_room_ids),
            "served_rooms": list(circuit.get("served_rooms") or circuit.get("demand_rooms", [])),
            "segments": [
                {"room_id": str(segment.get("room_id")), "length_m": segment.get("length_m"),
                 "heat_transfer": bool(segment.get("heat_transfer", True))}
                for segment in (circuit.get("segments") or [])
                if isinstance(segment, dict) and segment.get("room_id")
            ],
            "demand_room_names": [rooms[room_id].get("name", room_id) for room_id in demand_room_ids if room_id in rooms],
            "demand_scope": demand_scope,
            "demand_floor": circuit.get("floor", "unassigned"),
            "demand_logic": "or",
            "demand_active": demand_active,
            "pump_power_w": pump_power,
            "pump_start_threshold_w": FLOW_START_POWER_THRESHOLD_W,
            "pump_confirmation_delay_seconds": FLOW_START_DELAY_SECONDS,
            "pump_above_threshold_seconds": round(max(0.0, now_ts - float(pending_since))) if pending_since is not None and pump_power is not None and pump_power > FLOW_START_POWER_THRESHOLD_W else 0,
            "flow_active": flow_active,
            "circulation_confirmed": flow_active,
            "configured_flow_l_min": configured_flow,
            "active_configured_flow_l_min": active_flow,
            "flow_is_manual_input": True,
        }

    return {
        "circuits": circuit_results,
        "pump_configured_flow_totals_l_min": {
            pump_id: round(value, 2) for pump_id, value in sorted(pump_totals.items())
        },
        "flow_semantics": (
            "The 180-second timer starts when associated pump power first stays above "
            "7 W, independently of demand relay availability. Flow activates once that "
            "timer has elapsed and the configured demand is on. Demand may be a selected "
            "room set or any room on the circuit floor. It stops immediately when either "
            "condition is no longer true. Thermal power is estimated from manual flow "
            "without inferring thermal output from configured flow."
        ),
    }


def allocate_room_flow_weights(circuits: dict[str, dict[str, Any]], rooms: dict[str, dict[str, Any]], *, active_only: bool = True) -> dict[str, Any]:
    """Allocate circuit flow to physical heat-transfer rooms by segment length.

    Shared circuits without valid segment lengths remain unallocated. A legacy
    circuit with exactly one known recipient is unambiguous.
    """
    room_weights = {str(room_id): 0.0 for room_id in rooms}
    circuit_allocations: dict[str, dict[str, Any]] = {}
    total_circuit_flow = allocated_flow = unallocated_flow = 0.0
    for circuit_id, circuit in circuits.items():
        if active_only and not circuit.get("flow_active"):
            continue
        try:
            flow = max(0.0, float(circuit.get("active_configured_flow_l_min") or circuit.get("configured_flow_l_min") or 0.0))
        except (TypeError, ValueError):
            flow = 0.0
        if flow <= 0:
            continue
        total_circuit_flow += flow
        segments = circuit.get("segments") or []
        lengths: dict[str, float] = {}
        if segments:
            for segment in segments:
                if not isinstance(segment, dict) or not segment.get("heat_transfer", True):
                    continue
                room_id = str(segment.get("room_id") or "")
                if room_id not in rooms:
                    continue
                try:
                    length = float(segment.get("length_m") or 0.0)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(length) and length > 0:
                    lengths[room_id] = lengths.get(room_id, 0.0) + length
        else:
            served = [str(rid) for rid in (circuit.get("served_rooms") or circuit.get("demand_rooms") or []) if str(rid) in rooms]
            if len(served) == 1:
                lengths[served[0]] = 1.0
        total_length = sum(lengths.values())
        contributions = {}
        if total_length > 0:
            for room_id, length in lengths.items():
                share = flow * length / total_length
                room_weights[room_id] += share
                contributions[room_id] = share
            allocated_flow += flow
        else:
            unallocated_flow += flow
        circuit_allocations[str(circuit_id)] = {
            "circuit_flow_l_min": round(flow, 6),
            "heat_transfer_pipe_length_by_room_m": {rid: round(length, 3) for rid, length in lengths.items()},
            "room_flow_l_min": {rid: round(value, 6) for rid, value in contributions.items()},
            "allocated_flow_l_min": round(flow if total_length > 0 else 0.0, 6),
            "unallocated_flow_l_min": round(0.0 if total_length > 0 else flow, 6),
            "allocation_method": "heat_transfer_segment_length" if segments else ("single_recipient_legacy_circuit" if total_length > 0 else "withheld_missing_segment_allocation"),
        }
    return {
        "rooms": {rid: {
            "flow_weight_l_min": round(flow, 6),
            "pipe_length_m": round(sum(item["heat_transfer_pipe_length_by_room_m"].get(rid, 0.0) for item in circuit_allocations.values()), 3),
            "allocation_share": round(flow / total_circuit_flow, 8) if total_circuit_flow > 0 else 0.0,
        } for rid, flow in room_weights.items() if flow > 0},
        "circuits": circuit_allocations,
        "total_active_circuit_flow_l_min": round(total_circuit_flow, 6),
        "allocated_flow_l_min": round(allocated_flow, 6),
        "unallocated_flow_l_min": round(unallocated_flow, 6),
        "allocated_share": round(allocated_flow / total_circuit_flow, 8) if total_circuit_flow > 0 else 0.0,
        "unallocated_share": round(unallocated_flow / total_circuit_flow, 8) if total_circuit_flow > 0 else 0.0,
        "allocation_method": "per_circuit_heat_transfer_segment_length",
    }


def allocate_room_active_flow(circuits: dict[str, dict[str, Any]], room_id: str) -> tuple[float, list[dict[str, Any]]]:
    """Return a room's active flow from physical heat-transfer pipe segments."""
    known_rooms = {room_id: {}}
    for circuit in circuits.values():
        for segment in (circuit.get("segments") or []):
            if isinstance(segment, dict) and segment.get("room_id"):
                known_rooms[str(segment["room_id"])] = {}
    result = allocate_room_flow_weights(circuits, known_rooms)
    total = float(result["rooms"].get(room_id, {}).get("flow_weight_l_min", 0.0))
    allocations = []
    for circuit_id, circuit in result["circuits"].items():
        share = circuit["room_flow_l_min"].get(room_id, 0.0)
        if share <= 0:
            continue
        allocations.append({
            "circuit_id": circuit_id, "circuit_name": circuits[circuit_id].get("name", circuit_id),
            "active_circuit_flow_l_min": circuit["circuit_flow_l_min"],
            "room_pipe_length_m": circuit["heat_transfer_pipe_length_by_room_m"].get(room_id, 0.0),
            "room_share_l_min": round(share, 3), "allocation_method": circuit["allocation_method"],
        })
    return round(total, 3), allocations
