"""Physical-model validation, forecasting and isolated what-if scenarios."""
from __future__ import annotations
import math
from datetime import datetime
from typing import Any
from .multizone_thermal_model import simulate_thermal_step

FIXED_ROOM_TEMPERATURES_C = {"baie_matr": 22.0, "baie_parter": 20.5}

def _number(value: Any):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None

def _parameters(rooms, absolute_parameters, include_experimental=False):
    result = {}
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        fit = (absolute_parameters.get("rooms") or {}).get(room_id) or {}
        physical_fit = fit.get("effective_room_capacity") or fit
        capacity = _number(physical_fit.get("effective_room_capacity_wh_per_k"))
        capacity_basis = "identified_or_anchored_room_capacity"
        estimate_quality = physical_fit.get("capacity_estimate_quality")
        if estimate_quality == "low_confidence_exploratory":
            if include_experimental:
                capacity_basis = "exploratory_low_confidence_historical_response_capacity"
            else:
                capacity = None
        if (capacity is None or capacity <= 0) and include_experimental:
            capacity = _number(physical_fit.get("experimental_room_capacity_wh_per_k"))
            if capacity is not None and capacity > 0:
                capacity_basis = "exploratory_air_only_sensible_capacity_lower_bound"
        # The configured room volume is the authoritative fallback for an
        # explicitly labelled air-only lower bound. This keeps experimental
        # simulation independent of whether the identification payload has
        # already materialised the same derived value.
        if (capacity is None or capacity <= 0) and include_experimental:
            volume = _number(room.get("volume_m3"))
            if volume is not None and volume > 0:
                capacity = 1.2 * 1005.0 / 3600.0 * volume
                capacity_basis = "exploratory_air_only_sensible_capacity_lower_bound"
        envelope = _number(physical_fit.get("envelope_anchor_w_per_k"))
        if envelope is None:
            envelope = _number(fit.get("envelope_anchor_w_per_k"))
        sensitivity = fit.get("exploratory_capacity_sensitivity") or {}
        if envelope is None:
            envelope = _number(room.get("envelope_conductance_w_per_k"))
        if capacity is not None and capacity > 0 and envelope is not None and envelope > 0:
            result[room_id] = {
                "capacity": capacity,
                "capacity_basis": capacity_basis,
                "capacity_sensitivity_range": sensitivity.get("capacity_range_wh_per_k"),
                "envelope": envelope,
                "capacity_range": fit.get("effective_room_capacity_range_wh_per_k"),
                "capacity_validation_status": fit.get("capacity_validation_status"),
                "capacity_estimate_quality": fit.get("capacity_estimate_quality"),
                "bootstrap_successful_replicates": int(fit.get("bootstrap_successful_replicates") or 0),
            }
    return result

def _step(initial, outdoor, capacity, envelope, seconds, gains_w=0.0):
    return simulate_thermal_step(
        {"room": {"temperature_c": initial, "capacity_wh_per_k": capacity, "gains_w": gains_w},
         "outdoors": {"fixed_temperature_c": outdoor}},
        [{"from": "room", "to": "outdoors", "conductance_w_per_k": envelope}],
        seconds,
    )["temperatures_c"]["room"]

def build_physical_model_validation(samples, rooms, absolute_parameters, maximum_interval_minutes=60.0):
    """Chronological one-step validation using measured room temperatures only."""
    parameters = _parameters(rooms, absolute_parameters)
    results = {}
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        errors = []
        parameter = parameters.get(room_id)
        prior = None
        if parameter:
            for sample in samples:
                state = (sample.get("rooms") or {}).get(room_id) or {}
                temp = _number(state.get("temperature"))
                outside = _number((sample.get("channels") or {}).get("outdoor_temperature"))
                stamp = sample.get("timestamp")
                if temp is None or outside is None or not stamp:
                    prior = None
                    continue
                if prior:
                    try:
                        seconds = (datetime.fromisoformat(stamp) - datetime.fromisoformat(prior[0])).total_seconds()
                    except (TypeError, ValueError):
                        seconds = 0
                    if 0 < seconds <= maximum_interval_minutes * 60:
                        predicted = _step(prior[1], (prior[2] + outside) / 2,
                                          parameter["capacity"], parameter["envelope"], seconds)
                        errors.append(predicted - temp)
                prior = (stamp, temp, outside)
        if errors:
            results[room_id] = {
                "status": "scored_envelope_only_one_step_validation",
                "valid_intervals": len(errors),
                "mae_c": round(sum(abs(e) for e in errors) / len(errors), 4),
                "rmse_c": round(math.sqrt(sum(e * e for e in errors) / len(errors)), 4),
                "mean_bias_c": round(sum(errors) / len(errors), 4),
            }
        else:
            results[room_id] = {
                "status": "withheld_missing_accepted_absolute_parameters_or_history",
                "valid_intervals": 0, "mae_c": None, "rmse_c": None, "mean_bias_c": None,
            }
    scored = sum(bool(v["valid_intervals"]) for v in results.values())
    return {
        "status": "validation_scores_available" if scored else "awaiting_parameters_and_history",
        "method": "chronological_one_step_rc_envelope_only",
        "rooms_scored": scored, "rooms_configured": len(rooms), "rooms": results,
        "limitations": [
            "Measured starting temperatures only; bathroom fixed values are never validation targets.",
            "Envelope-only: no room coupling, attic, solar, internal gains or UFH slab paths.",
            "One-step scores are not free-running forecast validation.",
        ],
    }

def _initial(room_id, current_rooms):
    value = _number((current_rooms.get(room_id) or {}).get("temperature"))
    if value is not None:
        return value, "live_room_sensor"
    if room_id in FIXED_ROOM_TEMPERATURES_C:
        return FIXED_ROOM_TEMPERATURES_C[room_id], "fixed_scenario_assumption"
    return None, "unavailable"

def build_predictive_forecast(current_rooms, rooms, absolute_parameters, outdoor_temperature_c,
                              horizons_hours=(1, 3, 6, 12, 24)):
    outside = _number(outdoor_temperature_c)
    parameters = _parameters(rooms, absolute_parameters, include_experimental=True)
    forecasts = {}
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        initial, source = _initial(room_id, current_rooms)
        parameter = parameters.get(room_id)
        points = []
        status = "forecast_available_experimental"
        if initial is None or outside is None or parameter is None:
            status = "withheld_missing_temperature_weather_or_accepted_parameters"
        else:
            for horizon in horizons_hours:
                points.append({"hours": float(horizon), "temperature_c": round(_step(
                    initial, outside, parameter["capacity"], parameter["envelope"],
                    float(horizon) * 3600), 3)})
        sensitivity = []
        if status == "forecast_available_experimental" and parameter.get("capacity_sensitivity_range"):
            capacity_range = parameter["capacity_sensitivity_range"]
            low_capacity = _number(capacity_range.get("lower"))
            high_capacity = _number(capacity_range.get("upper"))
            if low_capacity is not None and high_capacity is not None and 0 < low_capacity <= high_capacity:
                for horizon in horizons_hours:
                    sensitivity.append({
                        "hours": float(horizon),
                        "lower_temperature_c": round(_step(
                            initial, outside, low_capacity, parameter["envelope"], float(horizon) * 3600), 3),
                        "upper_temperature_c": round(_step(
                            initial, outside, high_capacity, parameter["envelope"], float(horizon) * 3600), 3),
                    })
        forecasts[room_id] = {"status": status, "initial_temperature_c": initial,
                              "initial_temperature_source": source,
                              "capacity_basis": parameter.get("capacity_basis") if parameter else None,
                              "capacity_sensitivity": sensitivity,
                              "capacity_sensitivity_interpretation": (
                                  "Geometric scenarios, not a statistical confidence interval; the upper case "
                                  "assumes all configured screed and floor finish capacity is instantaneously "
                                  "coupled to room air."
                              ) if sensitivity else None,
                              "forecast": points}
    available = sum(v["status"] == "forecast_available_experimental" for v in forecasts.values())
    return {
        "status": "experimental_forecasts_available" if available else "awaiting_accepted_parameters_or_live_inputs",
        "method": "single_zone_envelope_only_free_coasting_constant_outdoor",
        "outdoor_temperature_c": outside,
        "outdoor_boundary_assumption": "held_constant_for_entire_forecast",
        "rooms_forecast": available, "rooms": forecasts,
        "limitations": ["No future weather, solar, occupancy or heating schedule.",
                        "No room coupling, attic path or UFH slab dynamics.",
                        "Bathroom values are scenario initial conditions, not sensor observations."],
    }

def build_what_if_simulator(current_rooms, rooms, absolute_parameters, outdoor_temperature_c):
    outside = _number(outdoor_temperature_c)
    parameters = _parameters(rooms, absolute_parameters, include_experimental=True)
    scenarios = {
        "baseline": {"outdoor_delta_c": 0.0, "additional_gains_w": 0.0},
        "colder_outdoor_5c": {"outdoor_delta_c": -5.0, "additional_gains_w": 0.0},
        "warmer_outdoor_5c": {"outdoor_delta_c": 5.0, "additional_gains_w": 0.0},
        "additional_internal_gain_200w": {"outdoor_delta_c": 0.0, "additional_gains_w": 200.0},
    }
    results = {}
    for scenario_id, scenario in scenarios.items():
        room_results = {}
        for room in rooms:
            room_id = str(room.get("id", "unknown"))
            initial, source = _initial(room_id, current_rooms)
            parameter = parameters.get(room_id)
            prediction = None
            status = "withheld_missing_temperature_weather_or_accepted_parameters"
            if initial is not None and outside is not None and parameter:
                prediction = round(_step(initial, outside + scenario["outdoor_delta_c"],
                    parameter["capacity"], parameter["envelope"], 21600,
                    scenario["additional_gains_w"]), 3)
                status = "experimental_scenario_available"
            room_results[room_id] = {"status": status, "temperature_after_6h_c": prediction,
                                     "initial_temperature_source": source,
                                     "capacity_basis": parameter.get("capacity_basis") if parameter else None}
        results[scenario_id] = {"inputs": scenario,
            "outdoor_temperature_c": outside + scenario["outdoor_delta_c"] if outside is not None else None,
            "rooms": room_results}
    available = any(v["temperature_after_6h_c"] is not None
                    for scenario in results.values() for v in scenario["rooms"].values())
    return {
        "status": "experimental_scenarios_available" if available else "awaiting_accepted_parameters_or_live_inputs",
        "horizon_hours": 6, "model_scope": "single_room_envelope_only",
        "baseline_comparable_to_coupled_forecast": False,
        "scenarios": results,
        "isolation": "read_only_no_home_assistant_state_or_heating_control_changes",
        "limitations": ["Envelope-only experimental scenarios, not a calibrated whole-house simulator.",
                        "The additional 200 W gain is applied independently to each simulated room.",
                        "No inter-room, attic, solar or UFH slab dynamics.",
                        "Bathroom fixed values are scenario assumptions only."],
    }


def build_simulation_audit(rooms, current_rooms, absolute_parameters, physical_validation,
                           predictive_forecast, identification_dataset, response_identification):
    """Report five independent model lifecycle states for every configured room."""
    parameter_rooms = (absolute_parameters or {}).get("rooms") or {}
    validation_rooms = (physical_validation or {}).get("rooms") or {}
    forecast_rooms = (predictive_forecast or {}).get("rooms") or {}
    response_rooms = (response_identification or {}).get("rooms") or {}
    audited = {}
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        fit = parameter_rooms.get(room_id) or {}
        validation = validation_rooms.get(room_id) or {}
        forecast = forecast_rooms.get(room_id) or {}
        response = response_rooms.get(room_id) or {}
        live_temperature = _number((current_rooms.get(room_id) or {}).get("temperature"))
        has_envelope = (_number(room.get("envelope_conductance_w_per_k")) or 0) > 0
        capacity = _number(fit.get("effective_room_capacity_wh_per_k"))
        experimental_capacity = _number(fit.get("experimental_room_capacity_wh_per_k"))
        has_provisional_parameters = capacity is not None and capacity > 0
        has_exploratory_capacity = (
            not has_provisional_parameters
            and experimental_capacity is not None and experimental_capacity > 0
        )
        forecast_status = str(forecast.get("status") or "not_available")
        forecast_points = forecast.get("forecast") or []
        experimental_forecast_available = (
            "forecast_available_experimental" in forecast_status
            or ("experimental" in forecast_status and bool(forecast_points))
        )
        live_simulation_executed = bool(forecast_points and forecast.get("initial_temperature_source") == "live_room_sensor")
        valid_intervals = int(validation.get("valid_intervals") or 0)
        one_step_evaluated = valid_intervals > 0
        physical_model_validated = (
            validation.get("physical_model_validation_status") == "validated"
            or validation.get("physical_model_validated") is True
        )
        parameter_state = (
            "validated" if fit.get("parameter_state") == "validated"
            else "provisional" if has_provisional_parameters
            else "exploratory" if has_exploratory_capacity else "withheld"
        )
        blockers = []
        if not has_envelope: blockers.append("missing_room_envelope_conductance")
        if not has_provisional_parameters and not has_exploratory_capacity:
            blockers.append("missing_provisional_effective_room_capacity")
        if live_temperature is None: blockers.append("missing_live_room_temperature")
        if _number((predictive_forecast or {}).get("outdoor_temperature_c")) is None:
            blockers.append("missing_live_outdoor_temperature")
        if not experimental_forecast_available and not any(x.startswith("missing_") for x in blockers):
            blockers.append("experimental_forecast_not_available")
        if not one_step_evaluated: blockers.append("one_step_prediction_not_evaluated")
        if not physical_model_validated: blockers.append("physical_model_not_validated")
        audited[room_id] = {
            "status": ("physical_model_validated" if physical_model_validated
                       else "experimental_forecast_available" if experimental_forecast_available
                       else "awaiting_parameters" if not has_provisional_parameters or not has_envelope
                       else "awaiting_live_inputs"),
            "one_step_prediction_evaluation_status": "evaluated" if one_step_evaluated else "not_evaluated",
            "one_step_prediction_evaluation_method": physical_validation.get("method"),
            "parameter_identification_status": fit.get("status", "not_identified"),
            "parameter_state": parameter_state,
            "experimental_forecast_status": "available" if experimental_forecast_available else forecast_status,
            "physical_model_validation_status": "validated" if physical_model_validated else "not_validated",
            "live_simulation_execution_status": "executed" if live_simulation_executed else "not_executed",
            "live_simulation_horizons": [point.get("hours") for point in forecast_points],
            "live_temperature_c": live_temperature,
            "temperature_source": "live_room_sensor" if live_temperature is not None else ("fixed_scenario_assumption_only" if room_id in FIXED_ROOM_TEMPERATURES_C else "unavailable"),
            "envelope_conductance_configured": has_envelope,
            "effective_capacity_wh_per_k": capacity,
            "effective_capacity_source": fit.get("effective_room_capacity_source"),
            "experimental_capacity_wh_per_k": experimental_capacity,
            "experimental_capacity_source": fit.get("experimental_capacity_source"),
            "capacity_basis_used_by_forecast": forecast.get("capacity_basis"),
            "envelope_anchor_source": fit.get("envelope_anchor_source"),
            "capacity_validation_status": fit.get("capacity_validation_status"),
            "bootstrap_successful_replicates": fit.get("bootstrap_successful_replicates"),
            "capacity_range_wh_per_k": fit.get("effective_room_capacity_range_wh_per_k"),
            "coupled_validation_confidence": validation.get("confidence"),
            "improvement_over_persistence_percent": validation.get("improvement_over_persistence_percent"),
            "native_temperature_event_count": ((identification_dataset or {}).get("room_temperature_event_counts") or {}).get(room_id, 0),
            "synchronized_temperature_sample_count": ((identification_dataset or {}).get("room_temperature_synchronized_sample_counts") or {}).get(room_id, 0),
            "core_eligible_sample_count": ((identification_dataset or {}).get("room_core_eligible_sample_counts") or {}).get(room_id, 0),
            "response_identification_status": response.get("status"),
            "forecast_status": forecast_status,
            "validation_intervals": valid_intervals,
            "mae_c": validation.get("mae_c"),
            "rmse_c": validation.get("rmse_c"),
            "persistence_mae_c": validation.get("persistence_mae_c"),
            "beats_persistence": validation.get("beats_persistence"),
            "blockers": blockers,
        }
    simulated = sum(item["live_simulation_execution_status"] == "executed" for item in audited.values())
    evaluated = sum(item["one_step_prediction_evaluation_status"] == "evaluated" for item in audited.values())
    forecasts = sum(item["experimental_forecast_status"] == "available" for item in audited.values())
    provisional = sum(item["parameter_state"] == "provisional" for item in audited.values())
    validated = sum(item["physical_model_validation_status"] == "validated" for item in audited.values())
    return {
        "status": "model_activity_available" if simulated or evaluated or forecasts else "awaiting_parameters_or_live_inputs",
        "rooms_configured": len(audited), "rooms_simulated": simulated,
        "rooms_live_simulation_executed": simulated, "rooms_with_one_step_evaluation": evaluated,
        "rooms_with_experimental_forecast": forecasts, "rooms_with_provisional_parameters": provisional,
        "rooms_with_validated_physical_model": validated, "rooms_validated": validated,
        "rooms_awaiting_parameters": sum(item["status"] == "awaiting_parameters" for item in audited.values()),
        "rooms_awaiting_live_inputs": sum(item["status"] == "awaiting_live_inputs" for item in audited.values()),
        "dataset_status": (identification_dataset or {}).get("status"),
        "dataset_samples": ((identification_dataset or {}).get("event_sample_count") or (identification_dataset or {}).get("aligned_sample_count", 0)),
        "core_eligible_samples": (identification_dataset or {}).get("core_eligible_sample_count", 0),
        "complete_room_state_samples": (identification_dataset or {}).get("complete_room_state_sample_count", 0),
        "room_temperature_synchronized_sample_counts": (identification_dataset or {}).get("room_temperature_synchronized_sample_counts", {}),
        "room_core_eligible_sample_counts": (identification_dataset or {}).get("room_core_eligible_sample_counts", {}),
        "complete_room_state_definition": (identification_dataset or {}).get("complete_room_state_definition"),
        "core_eligible_definition": (identification_dataset or {}).get("core_eligible_definition"),
        "rooms_beating_persistence": sum(item.get("beats_persistence") is True for item in audited.values()),
        "all_configured_rooms_beat_persistence": (physical_validation or {}).get("all_configured_rooms_beat_persistence", False),
        "all_room_capacities_validated": (physical_validation or {}).get("all_room_capacities_validated", False),
        "capacity_validation_gate": (physical_validation or {}).get("capacity_validation_gate", {}),
        "coupled_validation_status": (physical_validation or {}).get("status"),
        "independent_heat_delivery_check": (physical_validation or {}).get("independent_heat_delivery_check", {}),
        "method": "independent_room_statuses_for_prediction_evaluation_forecast_parameters_validation_and_execution",
        "rooms": audited,
        "interpretation": "One-step evaluation, experimental forecast availability, provisional parameter identification, validated physical model and live simulation execution are separate states. A one-step score or experimental forecast never promotes parameters or validates the physical model.",
    }

def build_coupled_network_forecast(current_rooms, rooms, absolute_parameters,
                                   outdoor_temperature_c, multizone_model,
                                   room_heat_inputs_w=None,
                                   horizons_hours=(1, 3, 6, 12, 24)):
    """Run an exploratory coupled room-air and room-level UFH-slab forecast.

    Room-air capacity uses accepted parameters when available, otherwise an
    explicitly labelled air-only lower bound. Stage 5 material priors may
    initialise separate latent slab states with declared upward-transfer
    assumptions. These exploratory states are never promoted to solver
    parameters or treated as independently validated measurements.
    """
    from .multizone_thermal_model import simulate_thermal_step

    outside = _number(outdoor_temperature_c)
    model = multizone_model if isinstance(multizone_model, dict) else {}
    source_nodes = model.get("nodes") or {}
    connections = model.get("configured_connections") or []
    room_heat_inputs_w = room_heat_inputs_w or {}
    params = _parameters(rooms, absolute_parameters, include_experimental=True)
    dynamic = {}
    room_ids = []
    excluded = {}
    slab_specs = {}
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        temp = _number((current_rooms.get(room_id) or {}).get("temperature"))
        parameter = params.get(room_id)
        if temp is None:
            excluded[room_id] = "missing_live_room_temperature"
            continue
        if parameter is None:
            excluded[room_id] = "missing_exploratory_or_accepted_room_capacity"
            continue
        # Air-only heat capacity is a mathematical lower bound, not the
        # effective capacity of a furnished room. Using it as the room-air
        # state makes ordinary envelope losses produce multi-degree hourly
        # drops. Keep the live observation visible, but withhold this forecast
        # until an effective room capacity has been identified/anchored.
        if parameter.get("capacity_basis") == "exploratory_air_only_sensible_capacity_lower_bound":
            excluded[room_id] = "effective_room_capacity_not_identified_air_only_lower_bound"
            continue
        heat_input = max(0.0, _number(room_heat_inputs_w.get(room_id)) or 0.0)
        slab_prior = source_nodes.get("slab:" + room_id) or {}
        slab_capacity = _number(slab_prior.get("combined_material_capacity_prior_wh_per_k"))
        if slab_capacity is None or slab_capacity <= 0:
            slab_capacity = _number(slab_prior.get("screed_capacity_prior_wh_per_k"))
        floor_area = _number(room.get("area_m2"))
        finish_resistance = _number(slab_prior.get("finish_resistance_m2k_w")) or 0.0
        slab_conductance = None
        if slab_capacity is not None and slab_capacity > 0 and floor_area is not None and floor_area > 0:
            # Exploratory upward conductance: configured finish resistance in
            # series with the standardised 0.17 m²K/W room-side surface film.
            # This is a declared prior, not an identified slab transfer.
            slab_conductance = floor_area / (finish_resistance + 0.17)
        if slab_conductance is not None and slab_conductance > 0:
            slab_node_id = "slab:" + room_id
            slab_initial = _number(slab_prior.get("slab_temperature_c"))
            if slab_initial is None:
                slab_initial = temp
            dynamic["room:" + room_id] = {
                "temperature_c": temp,
                "capacity_wh_per_k": parameter["capacity"],
                "gains_w": 0.0,
            }
            dynamic[slab_node_id] = {
                "temperature_c": slab_initial,
                "capacity_wh_per_k": slab_capacity,
                "gains_w": heat_input,
            }
            slab_specs[room_id] = {
                "node_id": slab_node_id,
                "capacity_wh_per_k": slab_capacity,
                "conductance_w_per_k": slab_conductance,
                "initial_temperature_c": slab_initial,
                "initial_temperature_source": (
                    "stage5_observed_slab_temperature"
                    if _number(slab_prior.get("slab_temperature_c")) is not None
                    else "room_air_temperature_initialisation_assumption"
                ),
                "capacity_basis": (
                    "stage5_screed_plus_finish_geometry_material_prior"
                    if _number(slab_prior.get("combined_material_capacity_prior_wh_per_k")) is not None
                    else "stage5_screed_geometry_material_prior"
                ),
                "conductance_basis": "configured_finish_resistance_plus_0.17_m2k_w_surface_film_prior",
                "heat_input_w": heat_input,
            }
        else:
            dynamic["room:" + room_id] = {
                "temperature_c": temp,
                "capacity_wh_per_k": parameter["capacity"],
                "gains_w": heat_input,
            }
        room_ids.append(room_id)

    if outside is None:
        return {"status": "withheld_missing_outdoor_temperature",
                "method": "coupled_multi_zone_rc_with_calibrated_room_heat_inputs",
                "rooms": {}, "rooms_simulated": 0, "excluded_rooms": excluded}
    if not dynamic:
        air_only_withheld = bool(excluded) and all(
            reason == "effective_room_capacity_not_identified_air_only_lower_bound"
            for reason in excluded.values()
        )
        withheld_rooms = {}
        for room_id, reason in excluded.items():
            initial, source = _initial(room_id, current_rooms)
            withheld_rooms[room_id] = {
                "status": "withheld_" + reason,
                "initial_temperature_c": initial,
                "initial_temperature_source": source,
                "forecast": [],
            }
        return {
            "status": (
                "coupled_forecast_withheld_air_only_capacity"
                if air_only_withheld
                else "withheld_no_rooms_with_live_temperature_and_accepted_capacity"
            ),
            "method": "coupled_multi_zone_rc_with_calibrated_room_heat_inputs",
            "rooms": withheld_rooms,
            "rooms_simulated": 0,
            "rooms_withheld": len(excluded),
            "excluded_rooms": excluded,
        }

    nodes = dict(dynamic)
    nodes["boundary:outdoors"] = {"fixed_temperature_c": outside}
    # Hold measured attic and configured ground boundaries at their latest
    # observed/prior temperatures for this experimental forecast. They are
    # boundary conditions, not invented dynamic capacities.
    for boundary_id in ("attic:air", "boundary:ground"):
        boundary = source_nodes.get(boundary_id) or {}
        boundary_temperature = _number(boundary.get("temperature_c"))
        if boundary_temperature is not None:
            nodes[boundary_id] = {"fixed_temperature_c": boundary_temperature}
    usable_paths = []
    skipped_paths = []
    for path in connections:
        source, target = path.get("from"), path.get("to")
        conductance = _number(path.get("conductance_w_per_k"))
        if conductance is None or conductance <= 0:
            continue
        # The present live network has outdoor and inter-room air paths.
        # Attic/ground paths are only used when their boundary temperature is
        # actually observed; otherwise they are explicitly skipped.
        if source in dynamic and target in dynamic:
            usable_paths.append({**path, "from": source, "to": target,
                                 "conductance_w_per_k": conductance})
        elif source in dynamic and target in nodes and "fixed_temperature_c" in nodes[target]:
            usable_paths.append({**path, "from": source, "to": target,
                                 "conductance_w_per_k": conductance})
        elif target in dynamic and source in nodes and "fixed_temperature_c" in nodes[source]:
            usable_paths.append({**path, "from": source, "to": target,
                                 "conductance_w_per_k": conductance})
        else:
            skipped_paths.append({"path": path.get("path"), "from": source,
                                  "to": target, "reason": "boundary_or_node_not_observed"})

    # The latent slab nodes are dynamic only in this explicitly exploratory
    # forecast. No lower-boundary path is fabricated: it remains a documented
    # omission until the floor assembly/under-slab transfer is independently
    # constrained.
    for room_id, spec in slab_specs.items():
        usable_paths.append({
            "from": spec["node_id"],
            "to": "room:" + room_id,
            "conductance_w_per_k": spec["conductance_w_per_k"],
            "path": "exploratory_ufh_slab_to_room",
        })

    # Ventilation is a separate configured heat-loss path. Add it only when
    # the topology has not already supplied that same ventilation edge.
    for path in model.get("ventilation_paths") or []:
        room_node = path.get("from")
        g = _number(path.get("conductance_w_per_k"))
        already_present = any(
            link.get("from") == room_node and link.get("to") == "boundary:outdoors"
            and link.get("path") == "ventilation"
            and abs((_number(link.get("conductance_w_per_k")) or 0) - (g or 0)) < 1e-6
            for link in usable_paths
        )
        if room_node in dynamic and g is not None and g > 0 and not already_present:
            usable_paths.append({"from": room_node, "to": "boundary:outdoors",
                                 "conductance_w_per_k": g, "path": "ventilation"})

    # Avoid duplicate links if a topology producer already included ventilation.
    unique = {}
    for link in usable_paths:
        key = (link["from"], link["to"], round(link["conductance_w_per_k"], 6), link.get("path"))
        unique[key] = link
    usable_paths = list(unique.values())

    room_points = {room_id: [] for room_id in room_ids}
    slab_points = {room_id: [] for room_id in slab_specs}
    energy_checks = []
    for horizon in horizons_hours:
        trial_nodes = {key: dict(value) for key, value in nodes.items()}
        result = simulate_thermal_step(trial_nodes, usable_paths,
                                       float(horizon) * 3600.0)
        for room_id in room_ids:
            room_points[room_id].append({
                "hours": float(horizon),
                "temperature_c": result["temperatures_c"]["room:" + room_id],
            })
        for room_id, spec in slab_specs.items():
            slab_points[room_id].append({
                "hours": float(horizon),
                "temperature_c": result["temperatures_c"][spec["node_id"]],
            })
        energy_checks.append({"hours": float(horizon),
                              "status": result["energy_balance"]["status"],
                              "error_wh": result["energy_balance"]["error_wh"]})

    output = {}
    for room_id in room_ids:
        output[room_id] = {
            "status": "coupled_forecast_available_experimental",
            "initial_temperature_c": nodes["room:" + room_id]["temperature_c"],
            "initial_temperature_source": "live_room_sensor",
            "heat_input_w": (
                slab_specs[room_id]["heat_input_w"]
                if room_id in slab_specs else nodes["room:" + room_id]["gains_w"]
            ),
            "capacity_basis": params[room_id].get("capacity_basis"),
            "forecast": room_points[room_id],
            "ufh_slab": ({
                **slab_specs[room_id],
                "forecast": slab_points[room_id],
                "lower_boundary_path": "omitted_not_independently_configured",
            } if room_id in slab_specs else {
                "status": "not_simulated_missing_screed_geometry_or_room_area"
            }),
        }
    for room_id, reason in excluded.items():
        initial, source = _initial(room_id, current_rooms)
        output[room_id] = {
            "status": "withheld_" + reason,
            "initial_temperature_c": initial,
            "initial_temperature_source": source,
            "forecast": [],
        }
    all_withheld_for_air_only_capacity = bool(excluded) and all(
        reason == "effective_room_capacity_not_identified_air_only_lower_bound"
        for reason in excluded.values()
    ) and not room_ids
    return {
        "status": (
            "coupled_forecast_withheld_air_only_capacity"
            if all_withheld_for_air_only_capacity
            else "coupled_experimental_forecasts_available"
        ),
        "method": "coupled_multi_zone_rc_with_exploratory_room_level_ufh_slab_nodes",
        "rooms_simulated": len(room_ids),
        "rooms_withheld": len(excluded),
        "slab_nodes_simulated": len(slab_specs),
        "rooms_configured": len(rooms),
        "rooms": output,
        "network_paths_used": len(usable_paths),
        "network_paths_skipped": skipped_paths,
        "energy_balance_checks": energy_checks,
        "outdoor_temperature_c": outside,
        "boundary_temperatures_c": {
            key: value["fixed_temperature_c"] for key, value in nodes.items()
            if key.startswith("boundary:") or key == "attic:air"
        },
        "boundary_assumption": "outdoor, attic and ground temperatures are held at their latest observed/configured values; future weather and gains are not forecast",
        "heating_input_assumption": "current calibrated modulation room allocation is held constant and applied to each exploratory slab node when available; otherwise it is applied to room air",
        "ufh_slab_assumptions": {
            "initial_temperature": "measured slab temperature when available; otherwise initialised to measured room-air temperature",
            "slab_capacity": "Stage 5 configured screed and finish geometry/material prior",
            "slab_to_room_conductance": "floor area divided by configured finish resistance plus 0.17 m2K/W room-side surface-film prior",
            "lower_boundary": "omitted because independent room-level lower-boundary transfer is not available",
            "solver_parameter_promotion": False,
        },
        "limitations": [
            "Room-air capacity uses an accepted/anchored estimate when available; otherwise it uses the explicitly labelled air-only sensible-capacity lower bound.",
            "Air-only room-air capacity excludes walls, furnishings and floor layers; the separate UFH slab node retains screed/finish material priors.",
            "Inter-room, outdoor-envelope, measured-attic, configured-ground and ventilation paths are included when their boundary temperatures are available.",
            "UFH slab capacity and slab-to-room conductance are exploratory priors, not identified parameters; slab initial temperature is assumed equal to room air when no slab sensor exists.",
            "No downward slab heat-loss path is included, so this is not a complete floor assembly model.",
            "Solar and occupancy gains are not converted to watts without calibrated gain parameters.",
            "This is an experimental coupled forecast, not a validated free-running prediction.",
        ],
    }


def _build_event_driven_coupled_validation(
    samples, rooms, parameters, model, maximum_interval_minutes,
    stage5_model=None, water_side_output=None, minimum_holdout_intervals=8,
    require_solar_radiation=False, require_ac_power=False,
    require_boiler_burner_off=False, require_boiler_modulation_zero=False,
    require_pump_telemetry=False,
):
    """Score each room's native temperature-event holdout without synthetic cadence."""
    from datetime import timezone

    parsed = []
    for sample in samples or []:
        try:
            stamp = datetime.fromisoformat(str(sample.get("timestamp", "")).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            parsed.append((stamp, sample))
        except (TypeError, ValueError):
            continue
    parsed.sort(key=lambda item: item[0])
    room_ids = [str(room.get("id", "unknown")) for room in rooms]
    room_by_id = {str(room.get("id", "unknown")): room for room in rooms}
    connections = (model or {}).get("configured_connections") or []
    ventilation = (model or {}).get("ventilation_paths") or []
    results = {}

    def is_off(value):
        return str(value).strip().lower() in {"off", "false", "0", "closed"}

    for room_id in room_ids:
        errors, persistence_errors = [], []
        rejected = {}
        parameter = parameters.get(room_id)
        if parameter is None:
            results[room_id] = {
                "status": "withheld_missing_accepted_capacity", "valid_intervals": 0,
                "mae_c": None, "rmse_c": None, "persistence_mae_c": None,
                "beats_persistence": False, "confidence": "unavailable",
                "capacity_validation_status": "withheld_missing_accepted_capacity",
                "bootstrap_successful_replicates": 0,
                "capacity_range_wh_per_k": None,
                "rejected_intervals": {"missing_accepted_capacity": 1},
            }
            continue
        events = []
        for global_index, (stamp, sample) in enumerate(parsed):
            room_data = ((sample.get("rooms") or {}).get(room_id) or {})
            if _number(room_data.get("temperature")) is not None and room_data.get("temperature_is_event") is True:
                events.append((stamp, sample, global_index))
        pairs = []
        anchor = 0
        while anchor < len(events) - 1:
            end_index = anchor + 1
            while end_index < len(events):
                elapsed = (events[end_index][0] - events[anchor][0]).total_seconds() / 60
                if elapsed >= 5:
                    break
                end_index += 1
            if end_index >= len(events):
                break
            stamp0, first, global0 = events[anchor]
            stamp1, second, global1 = events[end_index]
            elapsed = (stamp1 - stamp0).total_seconds() / 60
            if 0 < elapsed <= maximum_interval_minutes:
                intermediate = [row for stamp, row in parsed if stamp0 < stamp <= stamp1]
                pairs.append((stamp0, first, stamp1, second, intermediate, elapsed))
            else:
                rejected["interval_outside_5_to_maximum_minutes"] = rejected.get("interval_outside_5_to_maximum_minutes", 0) + 1
            anchor = end_index
        split_at = int(len(pairs) * 0.7)
        for stamp0, first, stamp1, second, intermediate, minutes in pairs[split_at:]:
            left = ((first.get("rooms") or {}).get(room_id) or {})
            right = ((second.get("rooms") or {}).get(room_id) or {})
            target0, target1 = _number(left.get("temperature")), _number(right.get("temperature"))
            if target0 is None or target1 is None:
                rejected["missing_target_temperature"] = rejected.get("missing_target_temperature", 0) + 1
                continue
            target_ages = (_number(left.get("temperature_age_minutes")), _number(right.get("temperature_age_minutes")))
            if any(age is not None and age > 90 for age in target_ages):
                rejected["stale_target_temperature"] = rejected.get("stale_target_temperature", 0) + 1
                continue
            room_config = room_by_id[room_id]
            demand_ok = is_off(left.get("demand")) and is_off(right.get("demand"))
            window_ok = not room_config.get("window_entity") or (
                is_off(left.get("window")) and is_off(right.get("window"))
            )
            if demand_ok and window_ok:
                for row in intermediate:
                    row_state = ((row.get("rooms") or {}).get(room_id) or {})
                    if not is_off(row_state.get("demand")):
                        demand_ok = False
                        break
                    if room_config.get("window_entity") and not is_off(row_state.get("window")):
                        window_ok = False
                        break
            if not demand_ok:
                rejected["target_demand_not_confirmed_off"] = rejected.get("target_demand_not_confirmed_off", 0) + 1
                continue
            if not window_ok:
                rejected["target_window_not_confirmed_closed"] = rejected.get("target_window_not_confirmed_closed", 0) + 1
                continue
            channels0, channels1 = first.get("channels") or {}, second.get("channels") or {}
            outside0, outside1 = _number(channels0.get("outdoor_temperature")), _number(channels1.get("outdoor_temperature"))
            outside_ages = (_number(channels0.get("outdoor_temperature_age_minutes")), _number(channels1.get("outdoor_temperature_age_minutes")))
            if outside0 is None or outside1 is None or any(age is not None and age > 90 for age in outside_ages):
                rejected["missing_or_stale_outdoor_temperature"] = rejected.get("missing_or_stale_outdoor_temperature", 0) + 1
                continue
            interval_rows = [first, *intermediate]
            interval_channels = [row.get("channels") or {} for row in interval_rows]
            solar_failed = False
            for channels in interval_channels:
                raw_solar = _number(channels.get("solar_radiation"))
                solar_age = _number(channels.get("solar_radiation_age_minutes"))
                solar_unit = str(channels.get("solar_radiation_unit") or "").strip().lower()
                solar_unit = solar_unit.replace("²", "2").replace("^", "").replace(" ", "")
                solar_scales = {
                    "w/m2": 1.0, "watt/m2": 1.0, "watts/m2": 1.0,
                    "kw/m2": 1000.0, "kilowatt/m2": 1000.0, "mw/m2": 0.001,
                }
                if raw_solar is None or solar_age is None or solar_age > 90 or solar_unit not in solar_scales:
                    if require_solar_radiation:
                        solar_failed = True
                        break
                elif raw_solar * solar_scales[solar_unit] > 30.0:
                    solar_failed = True
                    break
            if solar_failed:
                rejected["solar_missing_stale_unsupported_or_high"] = rejected.get("solar_missing_stale_unsupported_or_high", 0) + 1
                continue

            ac_failed = False
            for channels in interval_channels:
                raw_ac = _number(channels.get("ac_power"))
                if raw_ac is None:
                    if require_ac_power:
                        ac_failed = True
                        break
                    continue
                ac_age = _number(channels.get("ac_power_age_minutes"))
                ac_unit = str(channels.get("ac_power_unit") or "").strip().lower().replace(" ", "")
                power_scales = {"w": 1.0, "watt": 1.0, "watts": 1.0, "kw": 1000.0, "mw": 0.001}
                if ac_age is None or ac_age > 90 or ac_unit not in power_scales:
                    ac_failed = True
                    break
                if raw_ac * power_scales[ac_unit] > 50.0:
                    ac_failed = True
                    break
            if ac_failed:
                rejected["ac_active_or_unavailable"] = rejected.get("ac_active_or_unavailable", 0) + 1
                continue

            boiler_failed = False
            for channels in interval_channels:
                if require_boiler_burner_off:
                    burner = channels.get("boiler_burner")
                    burner_age = _number(channels.get("boiler_burner_age_minutes"))
                    if not is_off(burner) or burner_age is None or burner_age > 90:
                        boiler_failed = True
                        break
                if require_boiler_modulation_zero:
                    modulation = _number(channels.get("boiler_modulation"))
                    modulation_age = _number(channels.get("boiler_modulation_age_minutes"))
                    if modulation is None or modulation_age is None or modulation_age > 90 or modulation > 0.1:
                        boiler_failed = True
                        break
            if boiler_failed:
                rejected["boiler_active_or_unavailable"] = rejected.get("boiler_active_or_unavailable", 0) + 1
                continue

            pump_failed = False
            for channels in interval_channels:
                pump_keys = [key for key in channels if key.startswith("pump:") and key.endswith(":power")]
                if require_pump_telemetry and not pump_keys:
                    pump_failed = True
                    break
                for key in pump_keys:
                    pump_power = _number(channels.get(key))
                    pump_age = _number(channels.get(key + "_age_minutes"))
                    if pump_power is None or pump_age is None or pump_age > 90 or pump_power > 5:
                        pump_failed = True
                        break
                if pump_failed:
                    break
            if pump_failed:
                rejected["manifold_pump_active_or_unavailable"] = rejected.get("manifold_pump_active_or_unavailable", 0) + 1
                continue

            # Even without configured selectors, reject any observed active boiler or pump.
            if not (require_boiler_burner_off or require_boiler_modulation_zero or require_pump_telemetry):
                active_heat = any(
                    str(channels.get("boiler_burner") or "").strip().lower() in {"on", "true", "1"}
                    or ((_number(channels.get("boiler_modulation")) or 0) > 0.1)
                    or any(
                        key.startswith("pump:") and key.endswith(":power")
                        and (_number(value) or 0) > 5
                        for key, value in channels.items()
                    )
                    for channels in interval_channels
                )
                if active_heat:
                    rejected["active_boiler_or_manifold_pump"] = rejected.get("active_boiler_or_manifold_pump", 0) + 1
                    continue
            dynamic = {}
            for other_id, other_parameter in parameters.items():
                other_data = ((first.get("rooms") or {}).get(other_id) or {})
                other_temp = _number(other_data.get("temperature"))
                other_age = _number(other_data.get("temperature_age_minutes"))
                if other_temp is None or (other_age is not None and other_age > 90):
                    continue
                dynamic["room:" + other_id] = {
                    "temperature_c": other_temp,
                    "capacity_wh_per_k": other_parameter["capacity"],
                }
            target_node = "room:" + room_id
            if target_node not in dynamic:
                rejected["target_missing_from_synchronized_state"] = rejected.get("target_missing_from_synchronized_state", 0) + 1
                continue
            nodes = dict(dynamic)
            nodes["boundary:outdoors"] = {"fixed_temperature_c": (outside0 + outside1) / 2.0}
            links = []
            for link in connections:
                source, target = link.get("from"), link.get("to")
                conductance = _number(link.get("conductance_w_per_k"))
                if conductance is not None and conductance > 0 and source in dynamic and (target in dynamic or target == "boundary:outdoors"):
                    links.append({"from": source, "to": target, "conductance_w_per_k": conductance})
                elif conductance is not None and conductance > 0 and target in dynamic and source == "boundary:outdoors":
                    links.append({"from": source, "to": target, "conductance_w_per_k": conductance})
            for link in ventilation:
                source = link.get("from")
                conductance = _number(link.get("conductance_w_per_k"))
                if source in dynamic and conductance is not None and conductance > 0:
                    links.append({"from": source, "to": "boundary:outdoors", "conductance_w_per_k": conductance})
            try:
                predicted = simulate_thermal_step(nodes, links, minutes * 60)["temperatures_c"][target_node]
            except (ValueError, KeyError):
                rejected["simulation_step_failed"] = rejected.get("simulation_step_failed", 0) + 1
                continue
            errors.append(predicted - target1)
            persistence_errors.append(target0 - target1)
        if errors:
            mae = sum(abs(value) for value in errors) / len(errors)
            persistence_mae = sum(abs(value) for value in persistence_errors) / len(persistence_errors)
            confidence = "higher" if len(errors) >= 50 else "moderate" if len(errors) >= 24 else "low"
            results[room_id] = {
                "status": "chronological_event_holdout_evaluated",
                "validation_scope": "final_30_percent_of_room_native_temperature_event_intervals",
                "valid_intervals": len(errors),
                "mae_c": round(mae, 4),
                "rmse_c": round(math.sqrt(sum(value * value for value in errors) / len(errors)), 4),
                "persistence_mae_c": round(persistence_mae, 4),
                "beats_persistence": mae < persistence_mae,
                "improvement_over_persistence_percent": round(100 * (persistence_mae - mae) / persistence_mae, 1) if persistence_mae > 0 else None,
                "confidence": confidence,
                "capacity_validation_status": parameter.get("capacity_validation_status"),
                "bootstrap_successful_replicates": parameter.get("bootstrap_successful_replicates", 0),
                "capacity_range_wh_per_k": parameter.get("capacity_range"),
                "rejected_intervals": rejected,
            }
        else:
            results[room_id] = {
                "status": "withheld_no_eligible_event_holdout_intervals",
                "valid_intervals": 0, "mae_c": None, "rmse_c": None,
                "persistence_mae_c": None, "beats_persistence": False,
                "confidence": "unavailable",
                "capacity_validation_status": parameter.get("capacity_validation_status"),
                "bootstrap_successful_replicates": parameter.get("bootstrap_successful_replicates", 0),
                "capacity_range_wh_per_k": parameter.get("capacity_range"),
                "rejected_intervals": rejected,
            }
    scored = sum(item.get("valid_intervals", 0) > 0 for item in results.values())
    beating = sum(item.get("beats_persistence") is True for item in results.values())
    all_rooms_beat = len(results) == len(rooms) and bool(results) and all(
        item.get("valid_intervals", 0) >= minimum_holdout_intervals and item.get("beats_persistence") is True
        for item in results.values()
    )
    water = water_side_output or {}
    water_available = water.get("status") == "system_water_side_output_available" and int(water.get("valid_samples") or 0) > 0
    slab_identified = (stage5_model or {}).get("transfer_identification_status") == "identified"
    independent_check = water_available and slab_identified
    all_capacities_validated = len(parameters) == len(rooms) and bool(rooms) and all(
        parameters.get(str(room.get("id", "unknown")), {}).get("capacity_validation_status")
        == "chronological_holdout_beats_persistence"
        and parameters.get(str(room.get("id", "unknown")), {}).get("bootstrap_successful_replicates", 0) >= 40
        for room in rooms
    )
    validated = all_rooms_beat and all_capacities_validated and independent_check
    for item in results.values():
        item["physical_model_validation_status"] = "validated" if validated else "experimental_only"
    return {
        "status": "validated" if validated else "experimental_holdout_scores_available" if scored else "awaiting_event_holdout_data",
        "method": "event_driven_coupled_multizone_rc_one_step_holdout_with_room_specific_targets",
        "validation_scope": "final_30_percent_chronological_holdout_per_room",
        "persistence_baseline": "previous_native_room_temperature_event_held_constant",
        "rooms_scored": scored,
        "rooms_configured": len(rooms),
        "rooms_beating_persistence": beating,
        "all_configured_rooms_beat_persistence": all_rooms_beat,
        "all_room_capacities_validated": all_capacities_validated,
        "capacity_validation_gate": {
            "validated_rooms": sum(
                1 for room in rooms
                if parameters.get(str(room.get("id", "unknown")), {}).get("capacity_validation_status")
                == "chronological_holdout_beats_persistence"
                and parameters.get(str(room.get("id", "unknown")), {}).get("bootstrap_successful_replicates", 0) >= 40
            ),
            "configured_rooms": len(rooms),
            "minimum_bootstrap_replicates": 40,
        },
        "independent_heat_delivery_check": {
            "water_side_measurement_available": water_available,
            "water_side_valid_samples": int(water.get("valid_samples") or 0),
            "slab_transfer_identified": slab_identified,
            "passed": independent_check,
        },
        "physical_model_validated": validated,
        "rooms": results,
        "limitations": [
            "The event dataset retains native Recorder timestamps; each target room is scored only on its own real temperature events.",
            "Other room temperatures are bounded sample-and-hold predictors with their original source timestamps and ages.",
            "No fixed-cadence resampling or synthetic room measurements are introduced.",
            "Room-air holdout scores remain experimental until all configured rooms beat persistence and independent water-side heat delivery plus slab transfer are evidenced.",
            "Screed and floor-finish capacities are material priors, not dynamically identified transfer coefficients.",
        ],
    }


def build_coupled_network_validation(samples, rooms, absolute_parameters, multizone_model,
                                     maximum_interval_minutes=120.0, stage5_model=None,
                                     water_side_output=None, minimum_holdout_intervals=8,
                                     require_solar_radiation=False, require_ac_power=False,
                                     require_boiler_burner_off=False, require_boiler_modulation_zero=False,
                                     require_pump_telemetry=False):
    """Validate coupled room-air dynamics on native Recorder events or legacy aligned rows."""
    event_mode = any(
        "temperature_is_event" in (((sample.get("rooms") or {}).get(str(room.get("id", "unknown"))) or {}))
        for sample in (samples or []) for room in rooms
    )
    if event_mode:
        parameters = _parameters(rooms, absolute_parameters)
        return _build_event_driven_coupled_validation(
            samples, rooms, parameters, multizone_model, maximum_interval_minutes,
            stage5_model, water_side_output, minimum_holdout_intervals,
            require_solar_radiation, require_ac_power,
            require_boiler_burner_off, require_boiler_modulation_zero,
            require_pump_telemetry,
        )
    from datetime import datetime
    from .multizone_thermal_model import simulate_thermal_step

    parameters = _parameters(rooms, absolute_parameters)
    model = multizone_model if isinstance(multizone_model, dict) else {}
    connections = model.get("configured_connections") or []
    results = {}
    errors = {str(room.get("id")): [] for room in rooms}
    persistence_errors = {str(room.get("id")): [] for room in rooms}
    eligible = {str(room.get("id")): 0 for room in rooms}
    rejection = {str(room.get("id")): {} for room in rooms}
    ordered_samples = list(samples or [])
    holdout_start = max(1, int(len(ordered_samples) * 0.7))
    holdout_samples = ordered_samples[holdout_start - 1:]
    for previous, current in zip(holdout_samples, holdout_samples[1:]):
        try:
            t0 = datetime.fromisoformat(previous.get("timestamp"))
            t1 = datetime.fromisoformat(current.get("timestamp"))
            seconds = (t1 - t0).total_seconds()
        except (TypeError, ValueError):
            continue
        if seconds <= 0 or seconds > maximum_interval_minutes * 60:
            continue
        outside0 = _number((previous.get("channels") or {}).get("outdoor_temperature"))
        outside1 = _number((current.get("channels") or {}).get("outdoor_temperature"))
        if outside0 is None or outside1 is None:
            for room in rooms:
                rejection[str(room.get("id"))]["missing_outdoor_temperature"] = (
                    rejection[str(room.get("id"))].get("missing_outdoor_temperature", 0) + 1)
            continue
        dynamic = {}
        target_values = {}
        for room in rooms:
            rid = str(room.get("id"))
            p = parameters.get(rid)
            a = _number(((previous.get("rooms") or {}).get(rid) or {}).get("temperature"))
            b = _number(((current.get("rooms") or {}).get(rid) or {}).get("temperature"))
            if p is None or a is None or b is None:
                reason = "missing_accepted_capacity" if p is None else "room_temperature_unobserved"
                rejection[rid][reason] = rejection[rid].get(reason, 0) + 1
                continue
            dynamic["room:" + rid] = {"temperature_c": a,
                                       "capacity_wh_per_k": p["capacity"]}
            target_values[rid] = b
        if not dynamic:
            continue
        nodes = dict(dynamic)
        nodes["boundary:outdoors"] = {"fixed_temperature_c": (outside0 + outside1) / 2.0}
        links = []
        for link in connections:
            source, target = link.get("from"), link.get("to")
            g = _number(link.get("conductance_w_per_k"))
            if g is not None and g > 0 and source in dynamic and target in dynamic:
                links.append({"from": source, "to": target, "conductance_w_per_k": g})
            elif g is not None and g > 0 and source in dynamic and target == "boundary:outdoors":
                links.append({"from": source, "to": target, "conductance_w_per_k": g})
            elif g is not None and g > 0 and target in dynamic and source == "boundary:outdoors":
                links.append({"from": source, "to": target, "conductance_w_per_k": g})
        for link in model.get("ventilation_paths") or []:
            rid = link.get("from")
            g = _number(link.get("conductance_w_per_k"))
            if rid in dynamic and g is not None and g > 0:
                links.append({"from": rid, "to": "boundary:outdoors",
                              "conductance_w_per_k": g})
        try:
            predicted = simulate_thermal_step(nodes, links, seconds)["temperatures_c"]
        except (ValueError, KeyError):
            continue
        for rid, actual in target_values.items():
            errors[rid].append(predicted["room:" + rid] - actual)
            persistence_errors[rid].append(dynamic["room:" + rid]["temperature_c"] - actual)
            eligible[rid] += 1

    for room in rooms:
        rid = str(room.get("id"))
        values = errors[rid]
        if values:
            mae = sum(abs(x) for x in values) / len(values)
            persistence_mae = sum(abs(x) for x in persistence_errors[rid]) / len(persistence_errors[rid])
            results[rid] = {
                "status": "chronological_holdout_one_step_evaluated",
                "validation_scope": "final_30_percent_chronological_holdout",
                "valid_intervals": len(values),
                "mae_c": round(mae, 4),
                "rmse_c": round(math.sqrt(sum(x*x for x in values) / len(values)), 4),
                "mean_bias_c": round(sum(values) / len(values), 4),
                "persistence_mae_c": round(persistence_mae, 4),
                "beats_persistence": mae < persistence_mae,
                "rejected_intervals": rejection[rid],
            }
        else:
            results[rid] = {
                "status": "withheld_no_eligible_coupled_intervals",
                "valid_intervals": 0, "mae_c": None, "rmse_c": None,
                "mean_bias_c": None, "rejected_intervals": rejection[rid],
            }
    scored = sum(bool(item["valid_intervals"]) for item in results.values())
    return {
        "status": "coupled_validation_scores_available" if scored else "awaiting_coupled_history_or_parameters",
        "method": "chronological_holdout_coupled_multizone_rc_one_step_measured_room_targets",
        "validation_scope": "final_30_percent_chronological_holdout",
        "persistence_baseline": "previous_measured_room_temperature_held_constant",
        "rooms_scored": scored, "rooms_configured": len(rooms), "rooms": results,
        "limitations": [
            "Measured starting and target room temperatures only; uninstrumented bathrooms are not imputed.",
            "The current validation is one-step and initializes from measured states at each interval; it is not free-running holdout validation.",
            "Heating, solar and occupancy gains are not applied unless separately measured and mapped into the Recorder event dataset.",
            "Slab storage remains excluded until slab temperature and slab-to-room conductance are identifiable.",
        ],
    }


def select_predictive_forecast(coupled_forecast, fallback_forecast):
    """Select the coupled forecast without creating a self-referential attribute tree.

    Keep the attempted coupled result alongside the legacy fallback only when
    the coupled network cannot produce a forecast. When it succeeds, it is
    already the published forecast and must not be attached to itself.
    """
    if coupled_forecast.get("rooms_simulated", 0) > 0:
        return coupled_forecast
    # Do not silently fall back to the same physically invalid air-only
    # capacity assumption in the legacy single-zone forecast.
    if coupled_forecast.get("status") == "coupled_forecast_withheld_air_only_capacity":
        return coupled_forecast
    return {**fallback_forecast, "coupled_network_attempt": coupled_forecast}
