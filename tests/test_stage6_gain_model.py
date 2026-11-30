"""Tests for Stage 6 gain-aware residual diagnostics."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "stage6_gain_model",
    ROOT / "custom_components" / "heating_intelligence" / "stage6_gain_model.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _sample(timestamp, temperature, demand=False, window=False, outdoor=10.0, solar=0.0):
    return {
        "timestamp": timestamp,
        "channels": {
            "outdoor_temperature": outdoor,
            "solar_radiation": solar,
            "solar_radiation_unit": "W/m2",
            "ac_power": 0.0,
            "ac_power_unit": "W",
            "ac_power_age_minutes": 0,
        },
        "rooms": {
            "living": {
                "temperature": temperature,
                "demand": demand,
                "window": window,
            }
        },
    }


def test_stage6_estimates_net_residual_but_never_splits_or_feeds_gains():
    samples = [
        _sample("2026-01-01T00:00:00+00:00", 20.0),
        _sample("2026-01-01T00:30:00+00:00", 20.5),
        _sample("2026-01-01T01:00:00+00:00", 21.0),
    ]
    result = MODULE.build_stage6_gain_model(
        samples,
        [{"id": "living", "window_entity": "binary_sensor.living_window",
          "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 100.0,
                               "capacity_validation_status": "chronological_holdout_beats_persistence"}}},
        minimum_intervals=2,
        stage5_model={"transfer_identification_status": "identified"},
    )
    room = result["rooms"]["living"]
    assert room["eligible_intervals"] == 2
    assert room["median_net_unattributed_gain_w"] == 205.0
    assert room["solar_gain_w"] is None
    assert room["internal_gain_w"] is None
    assert room["solver_gain_input_w"] is None
    assert result["solver_input_enabled"] is False


def test_stage6_excludes_heating_demand_and_open_windows():
    samples = [
        _sample("2026-01-01T00:00:00+00:00", 20.0),
        _sample("2026-01-01T00:30:00+00:00", 20.2, demand=True),
        _sample("2026-01-01T01:00:00+00:00", 20.4),
        _sample("2026-01-01T01:30:00+00:00", 20.6, window=True),
    ]
    result = MODULE.build_stage6_gain_model(
        samples,
        [{"id": "living", "window_entity": "binary_sensor.living_window",
          "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 100.0,
                               "capacity_validation_status": "chronological_holdout_beats_persistence"}}},
        minimum_intervals=1,
        stage5_model={"transfer_identification_status": "identified"},
    )
    room = result["rooms"]["living"]
    assert room["eligible_intervals"] == 0
    assert room["excluded_intervals"]["demand_not_confirmed_off"] == 2
    assert room["excluded_intervals"]["window_not_confirmed_closed"] == 1


def test_stage6_requires_known_ac_when_ac_sensor_is_configured():
    samples = [
        _sample("2026-01-01T00:00:00+00:00", 20.0),
        _sample("2026-01-01T00:30:00+00:00", 20.5),
    ]
    samples[0]["channels"].pop("ac_power")
    samples[1]["channels"].pop("ac_power")
    result = MODULE.build_stage6_gain_model(
        samples,
        [{"id": "living", "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 100.0,
                               "capacity_validation_status": "chronological_holdout_beats_persistence"}}},
        minimum_intervals=1,
        stage5_model={"transfer_identification_status": "identified"},
        require_ac_power=True,
    )
    assert result["rooms"]["living"]["eligible_intervals"] == 0
    assert result["rooms"]["living"]["excluded_intervals"]["ac_active_or_unknown"] == 1


def test_stage6_withholds_when_absolute_room_parameters_are_missing():
    result = MODULE.build_stage6_gain_model(
        [
            _sample("2026-01-01T00:00:00+00:00", 20.0),
            _sample("2026-01-01T00:30:00+00:00", 20.5),
        ],
        [{"id": "living", "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {}},
    )
    assert result["rooms"]["living"]["status"] == "withheld_missing_provisional_capacity_or_envelope_anchor"
    assert result["rooms"]["living"]["excluded_intervals"]["missing_absolute_parameters"] == 1



def test_stage6_normalizes_both_solar_endpoints_and_reports_coverage():
    samples = [
        _sample("2026-01-01T00:00:00+00:00", 20.0, solar=0.1),
        _sample("2026-01-01T00:30:00+00:00", 20.2, solar=0.2),
    ]
    for sample in samples:
        sample["channels"]["solar_radiation_unit"] = "kW/m²"
    result = MODULE.build_stage6_gain_model(
        samples,
        [{"id": "living", "window_entity": "binary_sensor.living_window",
          "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 100.0,
                               "capacity_validation_status": "chronological_holdout_beats_persistence"}}},
        minimum_intervals=1,
        stage5_model={"transfer_identification_status": "identified"},
    )
    room = result["rooms"]["living"]
    assert room["solar_irradiance_coverage_intervals"] == 1
    assert room["median_solar_irradiance_w_m2"] == 150.0
    assert room["solar_irradiance_coverage_percent"] == 100.0



def test_stage6_reports_provisional_residuals_without_capacity_or_slab_promotion():
    result = MODULE.build_stage6_gain_model(
        [
            _sample("2026-01-01T00:00:00+00:00", 20.0),
            _sample("2026-01-01T00:30:00+00:00", 20.2),
        ],
        [{"id": "living", "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {"living": {"effective_room_capacity_wh_per_k": 100.0,
                              "capacity_validation_status": "provisional_not_validated"}}},
        minimum_intervals=1,
    )
    room = result["rooms"]["living"]
    assert room["status"] == "provisional_residual_evidence_available"
    assert room["residual_confidence"] == "provisional"
    assert room["eligible_intervals"] == 1
    assert room["median_net_unattributed_residual_w"] is not None
    assert room["solver_input_enabled"] is False
    assert result["solver_input_enabled"] is False
    assert result["capacity_validation_required_for_diagnostic"] is False
    assert result["capacity_validation_required_for_solver_promotion"] is True

def test_stage6_uses_exploratory_capacity_and_propagates_geometric_range_without_promotion():
    samples = [
        _sample("2026-01-01T00:00:00+00:00", 20.0, solar=100.0),
        _sample("2026-01-01T00:30:00+00:00", 20.2, solar=200.0),
    ]
    result = MODULE.build_stage6_gain_model(
        samples,
        [{"id": "living", "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {"living": {
            "effective_room_capacity": {
                "effective_room_capacity_wh_per_k": None,
                "experimental_room_capacity_wh_per_k": 30.15,
                "capacity_validation_status": "not_validated",
            },
            "exploratory_capacity_sensitivity": {
                "capacity_range_wh_per_k": {"lower": 30.15, "upper": 1200.0},
            },
        }}},
        minimum_intervals=1,
    )
    room = result["rooms"]["living"]
    assert room["status"] == "exploratory_residual_evidence_available"
    assert room["residual_confidence"] == "exploratory"
    assert room["capacity_basis"] == "exploratory_air_only_sensible_capacity_lower_bound"
    sample_range = room["coasting_residual_samples"][0]["capacity_sensitivity_residual_range_w"]
    assert sample_range["lower_w"] < sample_range["upper_w"]
    assert room["median_capacity_sensitivity_residual_range_w"] is not None
    assert room["solar_irradiance_coverage_intervals"] == 1
    assert room["solar_gain_w"] is None
    assert room["internal_gain_w"] is None
    assert room["solver_gain_input_w"] is None
    assert room["solver_input_enabled"] is False
    assert result["rooms_with_exploratory_evidence"] == ["living"]
    assert result["solver_input_enabled"] is False
    assert result["capacity_validation_required_for_solver_promotion"] is True



def test_stage6_counts_candidate_intervals_even_when_capacity_is_missing():
    samples = [
        _sample("2026-01-01T00:00:00+00:00", 20.0),
        _sample("2026-01-01T00:30:00+00:00", 20.1),
        _sample("2026-01-01T01:00:00+00:00", 20.2),
        _sample("2026-01-01T01:30:00+00:00", 20.3),
    ]
    result = MODULE.build_stage6_gain_model(
        samples, [{"id": "living", "envelope_conductance_w_per_k": 10.0}],
        {"rooms": {}}, minimum_intervals=1,
    )
    room = result["rooms"]["living"]
    assert room["candidate_intervals"] == 3
    assert room["excluded_intervals"]["missing_absolute_parameters"] == 3
    assert room["eligible_intervals"] == 0
    assert result["native_event_samples_received"] == 4
    assert result["timestamped_samples"] == 4
    assert result["candidate_intervals_by_room"] == {"living": 3}
