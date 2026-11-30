"""Tests for physical validation, forecasting and isolated what-if scenarios."""
import importlib.util
from pathlib import Path
import sys
import types

ROOT = Path(__file__).parents[1]
PACKAGE = "heating_intelligence_test_package"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "heating_intelligence")]
sys.modules.setdefault(PACKAGE, package)

def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"{PACKAGE}.{name}", ROOT / "custom_components" / "heating_intelligence" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

_load("multizone_thermal_model")
MODULE = _load("thermal_experiments")

def test_validation_withholds_without_accepted_absolute_parameters():
    result = MODULE.build_physical_model_validation(
        [], [{"id": "living", "envelope_conductance_w_per_k": 7.4}], {"rooms": {}})
    assert result["status"] == "awaiting_parameters_and_history"
    assert result["rooms"]["living"]["mae_c"] is None

def test_bathroom_temperatures_are_scenario_assumptions_only():
    rooms = [
        {"id": "baie_matr", "envelope_conductance_w_per_k": 2.5},
        {"id": "baie_parter", "envelope_conductance_w_per_k": 1.2},
    ]
    params = {"rooms": {
        "baie_matr": {"effective_room_capacity_wh_per_k": 1200},
        "baie_parter": {"effective_room_capacity_wh_per_k": 900},
    }}
    forecast = MODULE.build_predictive_forecast({}, rooms, params, 5.0)
    assert forecast["rooms"]["baie_matr"]["initial_temperature_c"] == 22.0
    assert forecast["rooms"]["baie_matr"]["initial_temperature_source"] == "fixed_scenario_assumption"
    assert forecast["rooms"]["baie_parter"]["initial_temperature_c"] == 20.5
    scenarios = MODULE.build_what_if_simulator({}, rooms, params, 5.0)
    assert scenarios["isolation"].startswith("read_only")
    assert scenarios["scenarios"]["baseline"]["rooms"]["baie_matr"]["initial_temperature_source"] == "fixed_scenario_assumption"

def test_validation_scores_only_measured_room_temperatures():
    samples = []
    for index, temp in enumerate((21.0, 20.9, 20.8, 20.7, 20.6)):
        samples.append({
            "timestamp": f"2026-11-01T{index:02d}:00:00+00:00",
            "channels": {"outdoor_temperature": 5.0},
            "rooms": {"living": {"temperature": temp}},
        })
    result = MODULE.build_physical_model_validation(
        samples, [{"id": "living", "envelope_conductance_w_per_k": 5.0}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 1000}}})
    assert result["rooms"]["living"]["valid_intervals"] == 4
    assert result["rooms"]["living"]["status"] == "scored_envelope_only_one_step_validation"


def test_simulation_audit_reports_room_readiness_and_keeps_validation_separate():
    rooms = [
        {"id": "living", "envelope_conductance_w_per_k": 7.4},
        {"id": "baie_matr", "envelope_conductance_w_per_k": 2.5},
    ]
    audit = MODULE.build_simulation_audit(
        rooms,
        {"living": {"temperature": 21.0}},
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 1200}}},
        {"rooms": {"living": {"valid_intervals": 0, "mae_c": None}}},
        {"outdoor_temperature_c": 5.0, "rooms": {
            "living": {"status": "forecast_available_experimental", "initial_temperature_source": "live_room_sensor", "forecast": [{"hours": 1, "temperature_c": 20.8}]},
            "baie_matr": {"status": "withheld_missing_temperature_weather_or_accepted_parameters", "initial_temperature_source": "fixed_scenario_assumption", "forecast": []},
        }},
        {"status": "aligned_dataset_available", "aligned_sample_count": 100,
         "core_eligible_sample_count": 12, "complete_room_state_sample_count": 0},
        {"rooms": {}},
    )
    assert audit["rooms_configured"] == 2
    assert audit["rooms_simulated"] == 1
    assert audit["rooms_validated"] == 0
    assert audit["rooms_with_experimental_forecast"] == 1
    assert audit["rooms"]["living"]["experimental_forecast_status"] == "available"
    assert audit["rooms"]["living"]["live_simulation_execution_status"] == "executed"
    assert audit["rooms"]["living"]["physical_model_validation_status"] == "not_validated"
    assert audit["rooms"]["living"]["validation_intervals"] == 0
    assert "one_step_prediction_not_evaluated" in audit["rooms"]["living"]["blockers"]
    assert audit["rooms"]["baie_matr"]["temperature_source"] == "fixed_scenario_assumption_only"
    assert audit["complete_room_state_samples"] == 0



def test_simulation_audit_counts_native_event_dataset_samples():
    audit = MODULE.build_simulation_audit(
        [],
        {},
        {"rooms": {}},
        {"rooms": {}},
        {"rooms": {}, "outdoor_temperature_c": None},
        {
            "status": "event_dataset_available",
            "event_sample_count": 29132,
        },
        {"rooms": {}},
    )
    assert audit["dataset_status"] == "event_dataset_available"
    assert audit["dataset_samples"] == 29132


def test_coupled_forecast_uses_inter_room_and_ventilation_paths_and_reports_unobserved_rooms():
    rooms = [
        {"id": "living", "floor": "ground_floor", "envelope_conductance_w_per_k": 5.0},
        {"id": "birou", "floor": "ground_floor", "envelope_conductance_w_per_k": 4.0},
        {"id": "baie_matr", "floor": "upstairs", "envelope_conductance_w_per_k": 2.0},
    ]
    params = {"rooms": {
        "living": {"effective_room_capacity_wh_per_k": 1200},
        "birou": {"effective_room_capacity_wh_per_k": 900},
        "baie_matr": {"effective_room_capacity_wh_per_k": 700},
    }}
    network = {
        "configured_connections": [
            {"from": "room:living", "to": "room:birou",
             "conductance_w_per_k": 8.0, "path": "inter_room"},
            {"from": "room:living", "to": "boundary:outdoors",
             "conductance_w_per_k": 5.0, "path": "room_envelope"},
            {"from": "room:birou", "to": "boundary:outdoors",
             "conductance_w_per_k": 4.0, "path": "room_envelope"},
        ],
        "ventilation_paths": [
            {"from": "room:living", "conductance_w_per_k": 1.0},
        ],
    }
    result = MODULE.build_coupled_network_forecast(
        {"living": {"temperature": 21.0}, "birou": {"temperature": 19.0}},
        rooms, params, 5.0, network, {"living": 100.0}, horizons_hours=(1,),
    )
    assert result["rooms_simulated"] == 2
    assert result["method"] == "coupled_multi_zone_rc_with_exploratory_room_level_ufh_slab_nodes"
    assert result["rooms"]["living"]["heat_input_w"] == 100.0
    assert result["rooms"]["baie_matr"]["status"] == "withheld_missing_live_room_temperature"
    assert result["network_paths_used"] == 4
    assert result["energy_balance_checks"][0]["status"] == "balanced_within_numerical_precision"


def test_coupled_validation_scores_measured_rooms_and_reports_missing_sensor_reason():
    rooms = [
        {"id": "living", "envelope_conductance_w_per_k": 5.0},
        {"id": "baie_matr", "envelope_conductance_w_per_k": 2.0},
    ]
    params = {"rooms": {
        "living": {"effective_room_capacity_wh_per_k": 1000},
        "baie_matr": {"effective_room_capacity_wh_per_k": 800},
    }}
    samples = [
        {"timestamp": "2026-11-01T00:00:00+00:00",
         "channels": {"outdoor_temperature": 5.0},
         "rooms": {"living": {"temperature": 21.0}}},
        {"timestamp": "2026-11-01T01:00:00+00:00",
         "channels": {"outdoor_temperature": 5.0},
         "rooms": {"living": {"temperature": 20.9}}},
    ]
    network = {"configured_connections": [
        {"from": "room:living", "to": "boundary:outdoors",
         "conductance_w_per_k": 5.0, "path": "room_envelope"},
    ]}
    result = MODULE.build_coupled_network_validation(samples, rooms, params, network)
    assert result["rooms_scored"] == 1
    assert result["rooms"]["living"]["status"] == "chronological_holdout_one_step_evaluated"
    assert result["rooms"]["living"]["validation_scope"] == "final_30_percent_chronological_holdout"
    assert result["rooms"]["living"]["persistence_mae_c"] is not None
    assert isinstance(result["rooms"]["living"]["beats_persistence"], bool)
    assert result["rooms"]["baie_matr"]["valid_intervals"] == 0
    assert result["rooms"]["baie_matr"]["rejected_intervals"]["room_temperature_unobserved"] == 1


def test_coupled_forecast_selection_never_creates_a_recursive_mapping():
    import json

    coupled = {
        "status": "coupled_forecast_available",
        "rooms_simulated": 2,
        "rooms": {"living": {"forecast": []}},
    }
    fallback = {"status": "legacy_fallback", "rooms": {}}

    selected = MODULE.select_predictive_forecast(coupled, fallback)

    assert selected is coupled
    assert "coupled_network_attempt" not in selected
    json.dumps(selected)


def test_air_only_capacity_withholding_does_not_fall_back_to_legacy_forecast():
    coupled = {
        "status": "coupled_forecast_withheld_air_only_capacity",
        "rooms_simulated": 0,
        "rooms_withheld": 9,
        "rooms": {"bedroom": {
            "status": "withheld_effective_room_capacity_not_identified_air_only_lower_bound",
            "initial_temperature_c": 21.8,
            "forecast": [],
        }},
    }
    fallback = {"status": "legacy_forecast_available", "rooms": {"bedroom": {"forecast": [
        {"hours": 1, "temperature_c": 17.0},
    ]}}}

    selected = MODULE.select_predictive_forecast(coupled, fallback)

    assert selected is coupled
    assert selected["rooms"]["bedroom"]["initial_temperature_c"] == 21.8
    assert selected["rooms"]["bedroom"]["forecast"] == []


def test_legacy_fallback_retains_coupled_attempt_without_a_cycle():
    import json

    coupled = {
        "status": "coupled_forecast_withheld",
        "rooms_simulated": 0,
        "rooms_withheld": 2,
    }
    fallback = {"status": "legacy_forecast_available", "rooms": {}}

    selected = MODULE.select_predictive_forecast(coupled, fallback)

    assert selected is not coupled
    assert selected["coupled_network_attempt"] is coupled
    json.dumps(selected)



def test_simulation_audit_keeps_evaluation_forecast_parameters_and_validation_separate():
    audit = MODULE.build_simulation_audit(
        [{"id": "bedroom", "envelope_conductance_w_per_k": 5.0}],
        {"bedroom": {"temperature": 21.0}},
        {"rooms": {"bedroom": {"effective_room_capacity_wh_per_k": 500.0,
                               "status": "anchored_absolute_estimate_provisional_unvalidated"}}},
        {"rooms": {"bedroom": {"valid_intervals": 12, "mae_c": 0.1,
                               "persistence_mae_c": 0.12, "beats_persistence": True}}},
        {"outdoor_temperature_c": 5.0, "rooms": {
            "bedroom": {"status": "coupled_forecast_available_experimental",
                        "initial_temperature_source": "live_room_sensor",
                        "forecast": [{"hours": 1, "temperature_c": 20.9}]}}},
        {"status": "event_dataset_available", "event_sample_count": 20,
         "room_temperature_event_counts": {"bedroom": 18},
         "room_temperature_synchronized_sample_counts": {"bedroom": 15},
         "room_core_eligible_sample_counts": {"bedroom": 12},
         "core_eligible_sample_count": 12, "complete_room_state_sample_count": 4},
        {"rooms": {"bedroom": {"status": "identified"}}},
    )
    room = audit["rooms"]["bedroom"]
    assert room["one_step_prediction_evaluation_status"] == "evaluated"
    assert room["experimental_forecast_status"] == "available"
    assert room["parameter_state"] == "provisional"
    assert room["physical_model_validation_status"] == "not_validated"
    assert room["envelope_conductance_configured"] is True
    assert room["effective_capacity_source"] is None
    assert room["envelope_anchor_source"] is None
    assert room["native_temperature_event_count"] == 18
    assert room["synchronized_temperature_sample_count"] == 15
    assert room["core_eligible_sample_count"] == 12
    assert audit["core_eligible_samples"] == 12
    assert audit["complete_room_state_samples"] == 4
    assert audit["room_temperature_synchronized_sample_counts"] == {"bedroom": 15}
    assert audit["room_core_eligible_sample_counts"] == {"bedroom": 12}
    assert room["live_simulation_execution_status"] == "executed"
    assert audit["rooms_simulated"] == 1
    assert audit["rooms_validated"] == 0



def test_coupled_validation_uses_native_room_events_and_requires_all_rooms_and_heat_delivery():
    from datetime import datetime, timedelta, timezone

    simulator = sys.modules[f"{PACKAGE}.multizone_thermal_model"].simulate_thermal_step
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    rooms = [
        {"id": "living", "envelope_conductance_w_per_k": 5.0,
         "demand_entity": "binary_sensor.living_demand",
         "window_entity": "binary_sensor.living_window"},
        {"id": "bedroom", "envelope_conductance_w_per_k": 5.0,
         "demand_entity": "binary_sensor.bedroom_demand",
         "window_entity": "binary_sensor.bedroom_window"},
    ]
    params = {"rooms": {
        "living": {"effective_room_capacity_wh_per_k": 1000.0,
                   "capacity_validation_status": "chronological_holdout_beats_persistence",
                   "bootstrap_successful_replicates": 50},
        "bedroom": {"effective_room_capacity_wh_per_k": 1000.0,
                    "capacity_validation_status": "chronological_holdout_beats_persistence",
                    "bootstrap_successful_replicates": 50},
    }}
    temperatures = {"living": 21.0, "bedroom": 20.0}
    samples = []
    elapsed = 0
    for index in range(41):
        stamp = start + timedelta(minutes=elapsed)
        samples.append({
            "timestamp": stamp.isoformat(),
            "channels": {"outdoor_temperature": 5.0, "outdoor_temperature_age_minutes": 0},
            "rooms": {
                rid: {"temperature": value, "temperature_age_minutes": 0,
                      "temperature_is_event": True, "demand": "off", "window": "off"}
                for rid, value in temperatures.items()
            },
        })
        if index < 40:
            duration = (23, 31, 28, 34)[index % 4]
            for rid in temperatures:
                temperatures[rid] = simulator(
                    {
                        "room": {"temperature_c": temperatures[rid], "capacity_wh_per_k": 1000.0},
                        "outdoors": {"fixed_temperature_c": 5.0},
                    },
                    [{"from": "room", "to": "outdoors", "conductance_w_per_k": 5.0}],
                    duration * 60,
                )["temperatures_c"]["room"]
            elapsed += duration
    network = {"configured_connections": [
        {"from": "room:living", "to": "boundary:outdoors", "conductance_w_per_k": 5.0},
        {"from": "room:bedroom", "to": "boundary:outdoors", "conductance_w_per_k": 5.0},
    ]}
    result = MODULE.build_coupled_network_validation(
        samples, rooms, params, network,
        stage5_model={"transfer_identification_status": "identified"},
        water_side_output={"status": "system_water_side_output_available", "valid_samples": 20},
    )
    assert result["method"] == "event_driven_coupled_multizone_rc_one_step_holdout_with_room_specific_targets"
    assert result["rooms_scored"] == 2
    assert result["all_configured_rooms_beat_persistence"] is True
    assert result["all_room_capacities_validated"] is True
    assert result["independent_heat_delivery_check"]["passed"] is True
    assert result["physical_model_validated"] is True
    assert all(item["confidence"] == "low" for item in result["rooms"].values())


def test_coupled_event_validation_does_not_promote_without_independent_heat_delivery():
    samples = []
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    for index in range(20):
        stamp = start + timedelta(minutes=30 * index)
        samples.append({
            "timestamp": stamp.isoformat(),
            "channels": {"outdoor_temperature": 5.0, "outdoor_temperature_age_minutes": 0},
            "rooms": {"living": {
                "temperature": 21.0 - 0.02 * index, "temperature_age_minutes": 0,
                "temperature_is_event": True, "demand": "off", "window": "off",
            }},
        })
    result = MODULE.build_coupled_network_validation(
        samples,
        [{"id": "living", "envelope_conductance_w_per_k": 5.0,
          "demand_entity": "binary_sensor.demand"}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 1000.0}}},
        {"configured_connections": [
            {"from": "room:living", "to": "boundary:outdoors", "conductance_w_per_k": 5.0},
        ]},
        stage5_model={"transfer_identification_status": "not_identified"},
        water_side_output={"status": "system_water_side_output_available", "valid_samples": 10},
    )
    assert result["rooms_scored"] == 1
    assert result["independent_heat_delivery_check"]["passed"] is False
    assert result["physical_model_validated"] is False
    assert result["rooms"]["living"]["physical_model_validation_status"] == "experimental_only"



def test_event_coupled_validation_rejects_unknown_solar_units_when_configured():
    from datetime import datetime, timedelta, timezone

    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    samples = []
    for index in range(24):
        samples.append({
            "timestamp": (start + timedelta(minutes=30 * index)).isoformat(),
            "channels": {
                "outdoor_temperature": 5.0,
                "outdoor_temperature_age_minutes": 0,
                "solar_radiation": 0.2,
                "solar_radiation_unit": "lx",
                "solar_radiation_age_minutes": 0,
            },
            "rooms": {"living": {
                "temperature": 21.0 - 0.01 * index,
                "temperature_age_minutes": 0,
                "temperature_is_event": True,
                "demand": "off",
                "window": "off",
            }},
        })
    result = MODULE.build_coupled_network_validation(
        samples,
        [{"id": "living", "envelope_conductance_w_per_k": 5.0,
          "demand_entity": "binary_sensor.demand"}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 1000.0}}},
        {"configured_connections": [
            {"from": "room:living", "to": "boundary:outdoors", "conductance_w_per_k": 5.0},
        ]},
        require_solar_radiation=True,
    )
    assert result["rooms_scored"] == 0
    assert result["rooms"]["living"]["rejected_intervals"]["solar_missing_stale_unsupported_or_high"] > 0


def test_coupled_forecast_uses_measured_attic_and_configured_ground_boundaries():
    rooms = [{"id": "living", "floor": "ground_floor", "envelope_conductance_w_per_k": 5.0}]
    params = {"rooms": {"living": {"effective_room_capacity_wh_per_k": 1000.0}}}
    network = {
        "nodes": {
            "attic:air": {"temperature_c": 12.0},
            "boundary:ground": {"temperature_c": 11.5},
        },
        "configured_connections": [
            {"from": "room:living", "to": "boundary:outdoors",
             "conductance_w_per_k": 5.0, "path": "room_envelope"},
            {"from": "room:living", "to": "attic:air",
             "conductance_w_per_k": 2.0, "path": "attic_floor"},
            {"from": "room:living", "to": "boundary:ground",
             "conductance_w_per_k": 3.0, "path": "ground"},
        ],
    }
    result = MODULE.build_coupled_network_forecast(
        {"living": {"temperature": 21.0}}, rooms, params, 5.0,
        network, {}, horizons_hours=(1,),
    )
    assert result["rooms_simulated"] == 1
    assert result["network_paths_used"] == 3
    assert result["boundary_temperatures_c"]["attic:air"] == 12.0
    assert result["boundary_temperatures_c"]["boundary:ground"] == 11.5


def test_coupled_forecast_does_not_add_duplicate_ventilation_path():
    rooms = [{"id": "living", "envelope_conductance_w_per_k": 5.0}]
    params = {"rooms": {"living": {"effective_room_capacity_wh_per_k": 1000.0}}}
    ventilation = {"from": "room:living", "to": "boundary:outdoors",
                   "conductance_w_per_k": 1.5, "path": "ventilation"}
    network = {
        "configured_connections": [ventilation],
        "ventilation_paths": [ventilation],
    }
    result = MODULE.build_coupled_network_forecast(
        {"living": {"temperature": 21.0}}, rooms, params, 5.0,
        network, {}, horizons_hours=(1,),
    )
    assert result["network_paths_used"] == 1



def test_low_confidence_historical_capacity_is_used_only_by_exploratory_forecast():
    rooms = [{"id": "bedroom", "volume_m3": 36.0,
              "envelope_conductance_w_per_k": 4.8}]
    parameters = {"rooms": {"bedroom": {
        "effective_room_capacity_wh_per_k": 60.0,
        "effective_room_capacity_range_wh_per_k": {"lower": 30.0, "upper": 120.0},
        "capacity_estimate_quality": "low_confidence_exploratory",
        "capacity_validation_status": "exploratory_low_confidence_not_validated",
        "envelope_anchor_w_per_k": 4.8,
    }}}
    forecast = MODULE.build_predictive_forecast(
        {"bedroom": {"temperature": 21.0}}, rooms, parameters, 5.0,
        horizons_hours=(1,),
    )
    assert forecast["rooms"]["bedroom"]["status"] == "forecast_available_experimental"
    assert forecast["rooms"]["bedroom"]["capacity_basis"] == (
        "exploratory_low_confidence_historical_response_capacity"
    )

    validation = MODULE.build_physical_model_validation([], rooms, parameters)
    assert validation["rooms"]["bedroom"]["valid_intervals"] == 0
    assert validation["rooms"]["bedroom"]["mae_c"] is None



def test_air_only_capacity_enables_labelled_exploratory_forecast_but_not_validation():
    rooms = [{
        "id": "living",
        "volume_m3": 90.0,
        "envelope_conductance_w_per_k": 7.0,
    }]
    parameters = {"rooms": {"living": {
        "effective_room_capacity_wh_per_k": None,
        "experimental_room_capacity_wh_per_k": 1.2 * 1005.0 / 3600.0 * 90.0,
        "experimental_capacity_source": "air_only_sensible_capacity_lower_bound_from_configured_room_volume",
        "envelope_anchor_w_per_k": 7.0,
    }}}
    forecast = MODULE.build_predictive_forecast(
        {"living": {"temperature": 21.0}}, rooms, parameters, 5.0,
        horizons_hours=(1,),
    )
    assert forecast["rooms"]["living"]["status"] == "forecast_available_experimental"
    assert forecast["rooms"]["living"]["capacity_basis"] == "exploratory_air_only_sensible_capacity_lower_bound"
    assert forecast["rooms"]["living"]["capacity_sensitivity"] == []

    validation = MODULE.build_physical_model_validation(
        [], rooms, parameters,
    )
    assert validation["rooms"]["living"]["status"] == "withheld_missing_accepted_absolute_parameters_or_history"
    assert validation["rooms"]["living"]["mae_c"] is None


def test_coupled_forecast_withholds_air_only_capacity_instead_of_predicting_rapid_cooling():
    rooms = [{
        "id": "living", "volume_m3": 90.0,
        "envelope_conductance_w_per_k": 7.0,
    }]
    capacity = 1.2 * 1005.0 / 3600.0 * 90.0
    parameters = {"rooms": {"living": {
        "experimental_room_capacity_wh_per_k": capacity,
        "envelope_anchor_w_per_k": 7.0,
    }}}
    network = {"configured_connections": [{
        "from": "room:living", "to": "boundary:outdoors",
        "conductance_w_per_k": 7.0, "path": "room_envelope",
    }]}
    result = MODULE.build_coupled_network_forecast(
        {"living": {"temperature": 21.7}}, rooms, parameters, 5.0,
        network, {}, horizons_hours=(1,),
    )
    assert result["rooms_simulated"] == 0
    assert result["status"] == "coupled_forecast_withheld_air_only_capacity"
    assert result["rooms"]["living"]["initial_temperature_c"] == 21.7
    assert result["rooms"]["living"]["initial_temperature_source"] == "live_room_sensor"
    assert result["rooms"]["living"]["status"] == (
        "withheld_effective_room_capacity_not_identified_air_only_lower_bound"
    )


def test_stage3_nested_room_capacity_and_geometric_sensitivity_feed_forecast():
    rooms = [{"id": "living", "volume_m3": 90.0, "envelope_conductance_w_per_k": 7.0}]
    parameters = {"rooms": {"living": {
        "effective_room_capacity": {
            "effective_room_capacity_wh_per_k": None,
            "experimental_room_capacity_wh_per_k": 30.15,
            "envelope_anchor_w_per_k": 7.0,
        },
        "exploratory_capacity_sensitivity": {
            "capacity_range_wh_per_k": {"lower": 30.15, "upper": 1200.0},
        },
    }}}
    forecast = MODULE.build_predictive_forecast(
        {"living": {"temperature": 21.0}}, rooms, parameters, 5.0,
        horizons_hours=(1, 6),
    )
    room = forecast["rooms"]["living"]
    assert room["status"] == "forecast_available_experimental"
    assert len(room["capacity_sensitivity"]) == 2
    assert room["capacity_sensitivity"][0]["lower_temperature_c"] < room["capacity_sensitivity"][0]["upper_temperature_c"]
    assert "not a statistical confidence interval" in room["capacity_sensitivity_interpretation"]


def test_coupled_forecast_derives_air_only_capacity_from_configured_room_volume():
    rooms = [{"id": "living", "area_m2": 20.0, "volume_m3": 60.0,
              "envelope_conductance_w_per_k": 7.0}]
    network = {"configured_connections": [{
        "from": "room:living", "to": "boundary:outdoors",
        "conductance_w_per_k": 7.0, "path": "room_envelope",
    }]}
    result = MODULE.build_coupled_network_forecast(
        {"living": {"temperature": 21.0}}, rooms,
        {"rooms": {"living": {}}}, 5.0, network, {}, horizons_hours=(1,),
    )
    assert result["rooms_simulated"] == 0
    assert result["rooms"]["living"]["initial_temperature_c"] == 21.0
    assert result["rooms"]["living"]["status"] == (
        "withheld_effective_room_capacity_not_identified_air_only_lower_bound"
    )


def test_coupled_forecast_simulates_room_level_ufh_slab_as_exploratory_state():
    rooms = [{"id": "living", "area_m2": 20.0, "volume_m3": 60.0,
              "envelope_conductance_w_per_k": 7.0}]
    parameters = {"rooms": {"living": {
        "effective_room_capacity_wh_per_k": 900.0,
        "envelope_anchor_w_per_k": 7.0,
    }}}
    network = {
        "nodes": {"slab:living": {
            "screed_capacity_prior_wh_per_k": 400.0,
            "combined_material_capacity_prior_wh_per_k": 500.0,
            "finish_resistance_m2k_w": 0.02,
            "slab_temperature_c": None,
        }},
        "configured_connections": [{
            "from": "room:living", "to": "boundary:outdoors",
            "conductance_w_per_k": 7.0, "path": "room_envelope",
        }],
    }
    result = MODULE.build_coupled_network_forecast(
        {"living": {"temperature": 21.0}}, rooms, parameters, 5.0,
        network, {"living": 200.0}, horizons_hours=(1,),
    )
    room = result["rooms"]["living"]
    assert result["rooms_simulated"] == 1
    assert result["slab_nodes_simulated"] == 1
    assert room["ufh_slab"]["capacity_wh_per_k"] == 500.0
    assert room["ufh_slab"]["conductance_w_per_k"] == 20.0 / 0.19
    assert room["ufh_slab"]["initial_temperature_source"] == (
        "room_air_temperature_initialisation_assumption"
    )
    assert room["ufh_slab"]["heat_input_w"] == 200.0
    assert room["initial_temperature_c"] == 21.0
    assert room["initial_temperature_source"] == "live_room_sensor"
    assert room["ufh_slab"]["forecast"][0]["temperature_c"] > 21.0
    assert room["ufh_slab"]["lower_boundary_path"] == "omitted_not_independently_configured"
    assert result["ufh_slab_assumptions"]["solver_parameter_promotion"] is False
    assert result["energy_balance_checks"][0]["status"] == "balanced_within_numerical_precision"
