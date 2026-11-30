"""Anchored absolute RC parameter identification.

The existing multi-zone regression estimates G/C rates. This module converts
those rates into conditional W/K and Wh/K estimates only when a room's
configured envelope conductance is available as an explicit absolute anchor.
It never invents UFH slab capacity or promotes estimates to solver parameters.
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


def identify_absolute_room_parameters(
    response_identification: dict[str, Any] | None,
    rooms: list[dict[str, Any]],
) -> dict[str, Any]:
    """Convert normalized G/C rates to anchored absolute room RC estimates.

    A configured room-envelope conductance is the absolute scale anchor.
    A positive envelope G/C rate with a usable bootstrap range and sufficient
    training/holdout data produces a provisional capacity. Beating persistence
    is a separate promotion gate: it must not prevent the model from obtaining
    a starting estimate and testing it experimentally.

    These estimates remain provisional: the envelope anchor is configuration,
    not a new measurement, and free-coasting regressions can retain bias from
    hidden gains and unmodelled paths. No UFH slab capacity is inferred.
    """
    response_identification = response_identification or {}
    response_rooms = response_identification.get("rooms") or {}
    minimum_train_intervals = int(response_identification.get("minimum_train_intervals") or 24)
    minimum_holdout_intervals = int(response_identification.get("minimum_holdout_intervals") or 8)
    results: dict[str, Any] = {}
    identified = 0
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        fit = response_rooms.get(room_id) or {}
        rates = fit.get("normalized_rates_per_hour") or {}
        uncertainty = fit.get("coefficient_uncertainty") or {}
        envelope_g = _number(room.get("envelope_conductance_w_per_k"))
        envelope_rate = _number(rates.get("envelope"))
        envelope_range = uncertainty.get("envelope") or {}
        rate_low = _number(envelope_range.get("lower_90_percentile_1_per_hour"))
        rate_high = _number(envelope_range.get("upper_90_percentile_1_per_hour"))
        holdout_mae = _number(fit.get("holdout_mae_c"))
        baseline_mae = _number(fit.get("persistence_baseline_mae_c"))
        holdout_better = (
            holdout_mae is not None and baseline_mae is not None
            and holdout_mae < baseline_mae
        )
        estimation_gates = {
            "configured_positive_envelope_anchor": envelope_g is not None and envelope_g > 0,
            "positive_identifiable_envelope_rate": envelope_rate is not None and envelope_rate > 1e-8,
            "bootstrap_range_available": (
                rate_low is not None and rate_high is not None
                and rate_low > 0 and rate_high >= rate_low
                and int(envelope_range.get("successful_replicates") or 0) >= 40
            ),
            "fit_has_training_and_holdout": (
                int(fit.get("training_intervals") or 0) >= minimum_train_intervals
                and int(fit.get("holdout_intervals") or 0) >= minimum_holdout_intervals
            ),
        }
        zero_boundary_solution = envelope_rate is not None and envelope_rate <= 1e-8
        promotion_gates = {
            **estimation_gates,
            "chronological_holdout_beats_persistence": holdout_better,
        }
        gates = {
            **estimation_gates,
            "envelope_rate_boundary_solution": zero_boundary_solution,
            "chronological_holdout_beats_persistence": holdout_better,
            "capacity_estimate_available": all(estimation_gates.values()),
            "capacity_validation_passed": all(promotion_gates.values()),
        }
        capacity = capacity_low = capacity_high = None
        capacity_source = None
        physical_fit = fit.get("single_parameter_physical_capacity_fit") or {}
        physical_range = physical_fit.get("capacity_range_90_percent_wh_per_k") or {}
        physical_capacity = _number(physical_fit.get("effective_room_capacity_wh_per_k"))
        physical_low = _number(physical_range.get("lower"))
        physical_high = _number(physical_range.get("upper"))
        physical_fit_available = (
            physical_capacity is not None and physical_capacity > 0
            and physical_low is not None and physical_high is not None
            and physical_low > 0 and physical_high >= physical_low
            and int(physical_range.get("successful_replicates") or 0) >= 40
        )
        conductances: dict[str, Any] = {}
        if physical_fit_available:
            capacity, capacity_low, capacity_high = physical_capacity, physical_low, physical_high
            capacity_source = "single_parameter_configured_physical_conductance_fit"
        elif all(estimation_gates.values()):
            capacity = envelope_g / envelope_rate
            capacity_low = envelope_g / rate_high
            capacity_high = envelope_g / rate_low
            capacity_source = "explicit_outdoor_surface_plus_configured_ventilation_anchor_times_bootstrapped_normalized_G_over_C_rate"
        elif (
            envelope_g is not None and envelope_g > 0
            and envelope_rate is not None and envelope_rate > 1e-8
        ):
            # Exploratory fallback: use the best available historical G/C
            # response even when sample-count or bootstrap gates are not met.
            # This is deliberately broad and explicitly low-confidence; it is
            # not eligible for physical validation or solver promotion.
            capacity = envelope_g / envelope_rate
            capacity_low = capacity * 0.5
            capacity_high = capacity * 2.0
            capacity_source = "low_confidence_historical_envelope_g_over_c_exploratory_estimate"
        if physical_fit_available:
            gates["capacity_estimate_available"] = True
            gates["chronological_holdout_beats_persistence"] = bool(physical_fit.get("validated"))
            gates["capacity_validation_passed"] = bool(physical_fit.get("validated"))
        if physical_fit_available:
            holdout_better = bool(physical_fit.get("validated"))
        if capacity is not None:
            for path, rate_value in rates.items():
                rate = _number(rate_value)
                if rate is None or rate < 0:
                    continue
                path_range = uncertainty.get(path) or {}
                path_low = _number(path_range.get("lower_90_percentile_1_per_hour"))
                path_high = _number(path_range.get("upper_90_percentile_1_per_hour"))
                conductances[path] = {
                    "conductance_w_per_k": round(rate * capacity, 3),
                    "conditional_range_w_per_k": (
                        {
                            "lower": round(path_low * capacity_low, 3),
                            "upper": round(path_high * capacity_high, 3),
                        }
                        if path_low is not None and path_high is not None
                        and path_low >= 0 and path_high >= path_low else None
                    ),
                    "source": (
                        "configured_outdoor_surface_plus_ventilation_anchor_times_identified_normalized_rate"
                    ),
                }
            identified += 1
        volume_m3 = _number(room.get("volume_m3"))
        air_only_capacity = (
            1.2 * 1005.0 / 3600.0 * volume_m3
            if volume_m3 is not None and volume_m3 > 0 else None
        )
        experimental_capacity = (
            air_only_capacity
            if capacity is None and air_only_capacity is not None and air_only_capacity > 0
            else None
        )
        results[room_id] = {
            "status": (
                "anchored_absolute_estimate_provisional_validated"
                if capacity is not None and holdout_better
                else "anchored_absolute_estimate_provisional_unvalidated"
                if capacity is not None
                else "absolute_parameters_withheld_zero_boundary_solution"
                if zero_boundary_solution else "absolute_parameters_withheld"
            ),
            "effective_room_capacity_wh_per_k": round(capacity, 2) if capacity is not None else None,
            "experimental_room_capacity_wh_per_k": (
                round(experimental_capacity, 2) if experimental_capacity is not None else None
            ),
            "experimental_capacity_source": (
                "air_only_sensible_capacity_lower_bound_from_configured_room_volume"
                if experimental_capacity is not None else None
            ),
            "experimental_capacity_status": (
                "exploratory_lower_bound_excludes_walls_furnishings_floors_and_slab"
                if experimental_capacity is not None else "not_available"
            ),
            "configured_room_volume_m3": volume_m3,
            "effective_room_capacity_source": capacity_source,
            "envelope_conductance_configured": envelope_g is not None and envelope_g > 0,
            "bootstrap_successful_replicates": int(envelope_range.get("successful_replicates") or 0),
            "capacity_validation_status": (
                "chronological_holdout_beats_persistence"
                if gates["capacity_validation_passed"]
                else "provisional_not_validated"
                if gates["capacity_estimate_available"]
                else "exploratory_low_confidence_not_validated"
                if capacity_source == "low_confidence_historical_envelope_g_over_c_exploratory_estimate"
                else "withheld_insufficient_identification_evidence"
            ),
            "capacity_estimate_quality": (
                "low_confidence_exploratory"
                if capacity_source == "low_confidence_historical_envelope_g_over_c_exploratory_estimate"
                else "provisional_bootstrapped"
                if capacity is not None else "unavailable"
            ),
            "effective_room_capacity_range_wh_per_k": (
                {"lower": round(capacity_low, 2), "upper": round(capacity_high, 2)}
                if capacity_low is not None and capacity_high is not None else None
            ),
            "absolute_conductances": conductances,
            "envelope_anchor_w_per_k": envelope_g,
            "envelope_anchor_source": room.get("envelope_anchor_source", "legacy_room_input"),
            "normalized_rates_per_hour": rates or None,
            "gates": gates,
            "holdout_mae_c": holdout_mae,
            "persistence_baseline_mae_c": baseline_mae,
            "training_intervals": int(fit.get("training_intervals") or 0),
            "holdout_intervals": int(fit.get("holdout_intervals") or 0),
            "interpretation": (
                (
                    "Provisional single-parameter physical capacity fit using configured path conductances. "
                    "It is available for experimental simulation, but is not promoted as validated unless "
                    "the chronological holdout beats persistence. Bootstrap ranges omit conductance and "
                    "model-structure uncertainty."
                    if capacity_source == "single_parameter_configured_physical_conductance_fit" else
                    "Provisional absolute RC estimate anchored to configured outdoor conductance. It is "
                    "available for experimental simulation, but is not promoted as validated unless the "
                    "chronological holdout beats persistence. Bootstrap ranges omit anchor and model uncertainty."
                )
                if capacity is not None else
                "The envelope coefficient is an NNLS boundary solution at zero; this is a non-identifiable "
                "allocation result, not evidence of zero physical heat loss. Capacity remains withheld. "
                if zero_boundary_solution else
                "No positive historical envelope G/C response and configured absolute envelope anchor "
                "were simultaneously available. Capacity remains withheld."
            ),
        }
    return {
        "status": (
            "provisional_absolute_room_parameters_available"
            if identified else "collecting_evidence_absolute_parameters_withheld"
        ),
        "method": "configured_envelope_anchor_times_multizone_normalized_G_over_C",
        "rooms_with_provisional_absolute_parameters": identified,
        "rooms_with_experimental_air_only_capacity": sum(
            item.get("experimental_room_capacity_wh_per_k") is not None
            for item in results.values()
        ),
        "configured_rooms": len(rooms),
        "rooms": results,
        "ufh_slab_capacities": {
            "ground_floor": {
                "capacity_wh_per_k": None,
                "status": "withheld_no_independent_slab_temperature_and_heat_input",
            },
            "upstairs": {
                "capacity_wh_per_k": None,
                "status": "withheld_no_independent_slab_temperature_and_heat_input",
            },
        },
        "solver_parameter_promotion": "withheld_pending_independent_physical_validation",
        "limitations": [
            "Room capacity is conditional on the configured envelope conductance being accurate.",
            "A provisional estimate may be used for experimental simulation even when it fails the persistence promotion gate.",
            "Normalized free-coasting rates may include unmodelled coupling and residual gains.",
            "Bootstrap ranges do not include anchor, sensor-bias or model-structure uncertainty.",
            "Air-only experimental capacities are lower-bound scenario inputs, not effective room capacities.",
            "Air-only capacity excludes walls, furnishings, floor layers and UFH slab storage.",
            "UFH slab capacities are not inferred from pump timing or room-air response alone.",
        ],
    }
