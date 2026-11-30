"""Stage 6: gain-aware RC residual diagnostics.

The model estimates net unexplained thermal input during eligible room coasting
intervals. It does not claim to separate solar from internal gains: room coupling,
UFH slab release, sensor bias and unmodelled paths remain confounders.
"""
from __future__ import annotations

import math
from datetime import datetime
from statistics import median
from typing import Any


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _switch(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("on", "true", "1", "open", "heat", "heating"):
        return True
    if text in ("off", "false", "0", "closed", "idle"):
        return False
    return None


def _stamp(value: Any):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed
    except (TypeError, ValueError):
        return None


def _native_event_pairs(parsed, room_id: str, maximum_interval_minutes: float):
    """Return non-overlapping native room-temperature event pairs."""
    event_mode = any(
        "temperature_is_event" in (((sample.get("rooms") or {}).get(room_id) or {}))
        for _stamp, sample in parsed
    )
    room_events = []
    for stamp, sample in parsed:
        room_data = ((sample.get("rooms") or {}).get(room_id) or {})
        if event_mode and room_data.get("temperature_is_event") is not True:
            continue
        room_events.append((stamp, sample))
    pairs = []
    anchor_index = 0
    while anchor_index < len(room_events) - 1:
        end_index = anchor_index + 1
        while end_index < len(room_events):
            elapsed = (room_events[end_index][0] - room_events[anchor_index][0]).total_seconds() / 60
            if elapsed >= 5:
                break
            end_index += 1
        if end_index >= len(room_events):
            break
        stamp0, first = room_events[anchor_index]
        stamp1, second = room_events[end_index]
        elapsed = (stamp1 - stamp0).total_seconds() / 60
        if 0 < elapsed <= maximum_interval_minutes:
            intermediate = [row for stamp, row in parsed if stamp0 < stamp <= stamp1]
            pairs.append((stamp0, first, stamp1, second, intermediate, elapsed))
        anchor_index = end_index
    return pairs


def build_stage6_gain_model(
    samples: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    absolute_parameters: dict[str, Any] | None,
    minimum_intervals: int = 12,
    maximum_interval_minutes: float = 120.0,
    require_ac_power: bool = False,
    stage5_model: dict[str, Any] | None = None,
    max_age_minutes: float = 90.0,
    require_boiler_burner_off: bool = False,
    require_boiler_modulation_zero: bool = False,
    require_pump_telemetry: bool = False,
) -> dict[str, Any]:
    """Estimate net residual heat input in gated, demand-off intervals.

    Q_residual = C * dT/dt + G_envelope * (T_room - T_outdoor).
    Positive values indicate net heat entering the room beyond the configured
    outdoor-envelope path. They are not uniquely solar or internal gains.
    """
    fits = (absolute_parameters or {}).get("rooms") or {}
    stage5_model = stage5_model or {}
    slab_transfer_identified = stage5_model.get("transfer_identification_status") == "identified"
    parsed = []
    for sample in samples or []:
        stamp = _stamp(sample.get("timestamp"))
        if stamp is not None:
            parsed.append((stamp, sample))
    parsed.sort(key=lambda item: item[0])

    results = {}
    candidate_interval_counts = {}
    rooms_with_capacity_and_anchor = 0
    for room in rooms:
        room_id = str(room.get("id", "unknown"))
        fit = fits.get(room_id) or {}
        # Stage 3 nests anchored capacity under effective_room_capacity while
        # older diagnostic payloads expose it at the room-fit root.
        capacity_fit = fit.get("effective_room_capacity") or fit
        capacity = _number(capacity_fit.get("effective_room_capacity_wh_per_k"))
        capacity_basis = "identified_or_anchored_room_capacity"
        if capacity is None or capacity <= 0:
            capacity = _number(capacity_fit.get("experimental_room_capacity_wh_per_k"))
            if capacity is not None and capacity > 0:
                capacity_basis = "exploratory_air_only_sensible_capacity_lower_bound"
        capacity_sensitivity = fit.get("exploratory_capacity_sensitivity") or {}
        capacity_range = capacity_sensitivity.get("capacity_range_wh_per_k") or {}
        capacity_low = _number(capacity_range.get("lower"))
        capacity_high = _number(capacity_range.get("upper"))
        if capacity_low is not None and capacity_high is not None and not (0 < capacity_low <= capacity_high):
            capacity_low = capacity_high = None
        envelope = _number(room.get("envelope_conductance_w_per_k"))
        eligible = []
        excluded = {
            "missing_temperature": 0,
            "stale_temperature_or_boundary": 0,
            "slab_transfer_not_identified": 0,
            "capacity_not_validated": 0,
            "demand_not_confirmed_off": 0,
            "window_not_confirmed_closed": 0,
            "missing_outdoor": 0,
            "ac_active_or_unknown": 0,
            "invalid_interval": 0,
            "missing_absolute_parameters": 0,
            "boiler_or_pump_active_or_unavailable": 0,
        }
        capacity_validated = (
            capacity_basis == "identified_or_anchored_room_capacity"
            and (
                capacity_fit.get("capacity_validation_status") == "chronological_holdout_beats_persistence"
                or (capacity_fit.get("gates") or {}).get("capacity_validation_passed") is True
            )
        )
        exploratory_capacity = capacity_basis == "exploratory_air_only_sensible_capacity_lower_bound"
        # Build target-room candidate intervals independently of parameter
        # availability so missing-capacity diagnostics count real opportunities,
        # rather than unrelated global Recorder rows.
        event_pairs = _native_event_pairs(parsed, room_id, maximum_interval_minutes)
        candidate_interval_counts[room_id] = len(event_pairs)
        # Residual diagnostics are useful before promotion gates pass. They
        # require a provisional C estimate and explicit outdoor UA anchor, but
        # do not require persistence validation or identified slab transfer.
        if capacity is None or capacity <= 0 or envelope is None or envelope <= 0:
            excluded["missing_absolute_parameters"] = len(event_pairs)
        else:
            rooms_with_capacity_and_anchor += 1
            # Stage 6 is a gated residual diagnostic, not a fitted predictor;
            # use all eligible native-event intervals once upstream gates pass.
            for t0, first, t1, second, intermediate, minutes in event_pairs:
                left = ((first.get("rooms") or {}).get(room_id) or {})
                right = ((second.get("rooms") or {}).get(room_id) or {})
                temp0 = _number(left.get("temperature"))
                temp1 = _number(right.get("temperature"))
                temp_age0 = _number(left.get("temperature_age_minutes"))
                temp_age1 = _number(right.get("temperature_age_minutes"))
                outdoor_age0 = _number((first.get("channels") or {}).get("outdoor_temperature_age_minutes"))
                outdoor_age1 = _number((second.get("channels") or {}).get("outdoor_temperature_age_minutes"))
                if temp0 is None or temp1 is None:
                    excluded["missing_temperature"] += 1
                    continue
                if any(age is not None and age > max_age_minutes for age in (temp_age0, temp_age1, outdoor_age0, outdoor_age1)):
                    excluded["stale_temperature_or_boundary"] += 1
                    continue
                if (_switch(left.get("demand")) is not False
                    or _switch(right.get("demand")) is not False
                    or any(_switch(((row.get("rooms") or {}).get(room_id) or {}).get("demand")) is not False for row in intermediate)):
                    excluded["demand_not_confirmed_off"] += 1
                    continue
                if room.get("window_entity") and (
                    _switch(left.get("window")) is not False or _switch(right.get("window")) is not False
                    or any(_switch(((row.get("rooms") or {}).get(room_id) or {}).get("window")) is not False for row in intermediate)
                ):
                    excluded["window_not_confirmed_closed"] += 1
                    continue
                channels0, channels1 = first.get("channels") or {}, second.get("channels") or {}
                outside0 = _number(channels0.get("outdoor_temperature"))
                outside1 = _number(channels1.get("outdoor_temperature"))
                if outside0 is None or outside1 is None:
                    excluded["missing_outdoor"] += 1
                    continue
                ac_failed = False
                for ac_channels in [first, *intermediate]:
                    channels = ac_channels.get("channels") or {}
                    raw_ac = _number(channels.get("ac_power"))
                    if raw_ac is None:
                        if require_ac_power:
                            ac_failed = True
                            break
                        continue
                    ac_age = _number(channels.get("ac_power_age_minutes"))
                    ac_unit = str(channels.get("ac_power_unit") or "").strip().lower().replace(" ", "")
                    power_scales = {"w": 1.0, "watt": 1.0, "watts": 1.0, "kw": 1000.0, "mw": 0.001, "mwatt": 0.001}
                    if ac_age is None or ac_age > max_age_minutes or ac_unit not in power_scales:
                        ac_failed = True
                        break
                    if raw_ac * power_scales[ac_unit] > 50.0:
                        ac_failed = True
                        break
                if ac_failed:
                    excluded["ac_active_or_unknown"] += 1
                    continue
                if room.get("window_entity") and (
                    left.get("window") is None or right.get("window") is None
                ):
                    excluded["window_not_confirmed_closed"] += 1
                    continue
                plant_failed = False
                for row in [first, *intermediate]:
                    channels = row.get("channels") or {}
                    if require_boiler_burner_off:
                        burner = channels.get("boiler_burner")
                        age = _number(channels.get("boiler_burner_age_minutes"))
                        if _switch(burner) is not False or age is None or age > max_age_minutes:
                            plant_failed = True
                            break
                    if require_boiler_modulation_zero:
                        modulation = _number(channels.get("boiler_modulation"))
                        age = _number(channels.get("boiler_modulation_age_minutes"))
                        if modulation is None or age is None or age > max_age_minutes or modulation > 0.1:
                            plant_failed = True
                            break
                    pump_keys = [key for key in channels if key.startswith("pump:") and key.endswith(":power")]
                    if require_pump_telemetry and not pump_keys:
                        plant_failed = True
                        break
                    for key in pump_keys:
                        power = _number(channels.get(key))
                        age = _number(channels.get(key + "_age_minutes"))
                        if power is None or age is None or age > max_age_minutes or power > 5:
                            plant_failed = True
                            break
                    if plant_failed:
                        break
                if plant_failed:
                    excluded["boiler_or_pump_active_or_unavailable"] += 1
                    continue
                mean_temp = (temp0 + temp1) / 2
                mean_outside = (outside0 + outside1) / 2
                slope_k_per_hour = (temp1 - temp0) / (minutes / 60)
                residual_w = capacity * slope_k_per_hour + envelope * (mean_temp - mean_outside)
                residual_range = None
                if capacity_low is not None and capacity_high is not None:
                    range_values = (
                        capacity_low * slope_k_per_hour + envelope * (mean_temp - mean_outside),
                        capacity_high * slope_k_per_hour + envelope * (mean_temp - mean_outside),
                    )
                    residual_range = {
                        "lower_w": round(min(range_values), 2),
                        "upper_w": round(max(range_values), 2),
                    }
                channels1 = second.get("channels") or {}
                solar_values = []
                solar_diagnostics = {"valid_endpoint_count": 0, "missing_or_stale_endpoint_count": 0, "unsupported_unit_endpoint_count": 0}
                solar_scales = {"w/m2": 1.0, "w/m²": 1.0, "kw/m2": 1000.0, "kw/m²": 1000.0, "mw/m2": 0.001, "mw/m²": 0.001}
                for solar_channels in (channels0, channels1):
                    raw_solar = _number(solar_channels.get("solar_radiation"))
                    solar_age = _number(solar_channels.get("solar_radiation_age_minutes"))
                    solar_unit = str(solar_channels.get("solar_radiation_unit") or "").strip().lower().replace(" ", "")
                    solar_unit = solar_unit.replace("^", "").replace("²", "2")
                    if raw_solar is None or raw_solar < 0 or (solar_age is not None and solar_age > max_age_minutes):
                        solar_diagnostics["missing_or_stale_endpoint_count"] += 1
                        continue
                    if solar_unit not in solar_scales:
                        solar_diagnostics["unsupported_unit_endpoint_count"] += 1
                        continue
                    solar_values.append(raw_solar * solar_scales[solar_unit])
                    solar_diagnostics["valid_endpoint_count"] += 1
                solar = sum(solar_values) / len(solar_values) if solar_values else None
                eligible.append({
                    "timestamp": t0.isoformat(),
                    "net_unattributed_residual_w": round(residual_w, 2),
                    "net_unattributed_gain_w": round(residual_w, 2),
                    "capacity_basis": capacity_basis,
                    "capacity_sensitivity_residual_range_w": residual_range,
                    "solar_irradiance_w_m2": solar,
                    "solar_valid_endpoint_count": solar_diagnostics["valid_endpoint_count"],
                    "solar_missing_or_stale_endpoint_count": solar_diagnostics["missing_or_stale_endpoint_count"],
                    "solar_unsupported_unit_endpoint_count": solar_diagnostics["unsupported_unit_endpoint_count"],
                    "room_temperature_c": round(mean_temp, 3),
                    "outdoor_temperature_c": round(mean_outside, 3),
                    "interval_minutes": round(minutes, 2),
                })
        values = [item["net_unattributed_residual_w"] for item in eligible]
        solar_pairs = [item for item in eligible if item["solar_irradiance_w_m2"] is not None]
        solar_missing_endpoints = sum(item["solar_missing_or_stale_endpoint_count"] for item in eligible)
        solar_unsupported_endpoints = sum(item["solar_unsupported_unit_endpoint_count"] for item in eligible)
        solar_zero_intervals = sum(item["solar_irradiance_w_m2"] == 0 for item in solar_pairs)
        median_solar = median(item["solar_irradiance_w_m2"] for item in solar_pairs) if solar_pairs else None
        median_gain = median(values) if values else None
        residual_ranges = [item["capacity_sensitivity_residual_range_w"] for item in eligible
                           if item.get("capacity_sensitivity_residual_range_w") is not None]
        median_range = (
            {
                "lower_w": round(median(item["lower_w"] for item in residual_ranges), 2),
                "upper_w": round(median(item["upper_w"] for item in residual_ranges), 2),
            }
            if residual_ranges else None
        )
        diagnostic_available = len(values) >= minimum_intervals
        promotion_ready = slab_transfer_identified and capacity_validated and not exploratory_capacity
        results[room_id] = {
            "status": (
                "validated_residual_evidence_available"
                if diagnostic_available and promotion_ready else
                "exploratory_residual_evidence_available"
                if diagnostic_available and exploratory_capacity else
                "provisional_residual_evidence_available"
                if diagnostic_available else
                "withheld_missing_provisional_capacity_or_envelope_anchor"
                if capacity is None or capacity <= 0 or envelope is None or envelope <= 0 else
                "insufficient_gated_coasting_intervals"
            ),
            "residual_confidence": "validated" if promotion_ready else "exploratory" if exploratory_capacity else "provisional",
            "capacity_basis": capacity_basis,
            "capacity_sensitivity_range_wh_per_k": capacity_range if capacity_low is not None else None,
            "median_capacity_sensitivity_residual_range_w": median_range,
            "capacity_validation_status": capacity_fit.get("capacity_validation_status", "not_validated"),
            "capacity_validation_passed": capacity_validated,
            "slab_transfer_identified": slab_transfer_identified,
            "evidence_basis": (
                "persistence_validated_capacity_and_identified_stage5_transfer"
                if promotion_ready else
                "exploratory_air_only_capacity_and_geometric_sensitivity;_not_physical_gain_evidence"
                if exploratory_capacity else
                "provisional_anchored_capacity_and_configured_outdoor_envelope;_stage5_transfer_not_independently_identified"
            ),
            "candidate_intervals": candidate_interval_counts.get(room_id, 0),
            "native_room_temperature_events": sum(
                1 for _stamp, sample in parsed
                if ((sample.get("rooms") or {}).get(room_id) or {}).get("temperature_is_event") is True
            ),
            "eligible_intervals": len(values),
            "minimum_intervals_required": minimum_intervals,
            "median_net_unattributed_residual_w": round(median_gain, 2) if median_gain is not None else None,
            "median_net_unattributed_gain_w": round(median_gain, 2) if median_gain is not None else None,
            "p10_net_unattributed_gain_w": round(sorted(values)[max(0, int((len(values)-1)*0.1))], 2) if values else None,
            "p90_net_unattributed_gain_w": round(sorted(values)[min(len(values)-1, int((len(values)-1)*0.9))], 2) if values else None,
            "solar_irradiance_coverage_intervals": len(solar_pairs),
            "solar_irradiance_coverage_percent": round(100 * len(solar_pairs) / len(eligible), 1) if eligible else 0.0,
            "solar_missing_or_stale_endpoint_count": solar_missing_endpoints,
            "solar_unsupported_unit_endpoint_count": solar_unsupported_endpoints,
            "solar_zero_irradiance_intervals": solar_zero_intervals,
            "median_solar_irradiance_w_m2": round(median_solar, 2) if median_solar is not None else None,
            "coasting_residual_samples": eligible[-96:],
            "excluded_intervals": excluded,
            "solar_gain_w": None,
            "internal_gain_w": None,
            "solver_gain_input_w": None,
            "solver_input_enabled": False,
            "room_learning_adjustment_enabled": False,
            "interpretation": (
                "Net residual heat input after the configured outdoor-envelope term. "
                "Solar gain, internal gain, UFH slab release, inter-room transfer and model error "
                "are not separable with the current measurements."
            ),
        }
    supported = [key for key, value in results.items() if value["eligible_intervals"] >= minimum_intervals]
    validated = [key for key in supported if results[key]["residual_confidence"] == "validated"]
    exploratory = [key for key in supported if results[key]["residual_confidence"] == "exploratory"]
    return {
        "status": (
            "stage6_validated_residual_evidence_available" if validated else
            "stage6_exploratory_residual_evidence_available" if exploratory else
            "stage6_provisional_residual_evidence_available" if supported else
            "stage6_collecting_gated_coasting_data"
        ),
        "stage": 6,
        "method": "room_air_energy_balance_residual_during_demand_off_window_closed_coasting",
        "rooms_with_sufficient_evidence": supported,
        "rooms_with_validated_evidence": validated,
        "rooms_with_exploratory_evidence": exploratory,
        "native_event_samples_received": len(samples or []),
        "timestamped_samples": len(parsed),
        "rooms_with_capacity_and_envelope_anchor": rooms_with_capacity_and_anchor,
        "candidate_intervals_by_room": candidate_interval_counts,
        "rooms": results,
        "solar_internal_gains_separately_identified": False,
        "slab_transfer_identified": slab_transfer_identified,
        "capacity_validation_required_for_diagnostic": False,
        "capacity_validation_required_for_solver_promotion": True,
        "independent_slab_transfer_required_for_diagnostic": False,
        "independent_slab_transfer_required_for_solver_promotion": True,
        "solver_input_enabled": False,
        "room_learning_adjustment_enabled": False,
        "limitations": [
            "Diagnostic residuals use an anchored capacity when available, otherwise an explicitly labelled air-only lower bound; geometric sensitivity bounds are propagated but are not confidence intervals. Persistence validation and independent Stage 5 transfer identification remain promotion gates.",
            "Net residual includes solar and internal gains plus UFH slab release, inter-room transfer, unmodelled paths and sensor/model error; it is not a measured heat input or separately identified gain.",
            "Solar irradiance is retained as a covariate only; global irradiance is not converted to façade irradiance.",
            "CO2 and humidity remain indirect occupancy evidence, not heat measurements.",
            "No gain watts are fed back into parameter learning or the live solver.",
        ],
    }
