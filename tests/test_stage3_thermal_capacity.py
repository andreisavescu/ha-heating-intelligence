"""Tests for Stage 3 effective room and UFH screed capacity estimates."""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parents[1]
PACKAGE = "_heating_intelligence_stage3_test"
package = types.ModuleType(PACKAGE)
package.__path__ = []
sys.modules[PACKAGE] = package

for module_name in ("absolute_thermal_identification", "stage3_thermal_capacity"):
    spec = importlib.util.spec_from_file_location(
        f"{PACKAGE}.{module_name}",
        ROOT / "custom_components" / "heating_intelligence" / f"{module_name}.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

MODULE = sys.modules[f"{PACKAGE}.stage3_thermal_capacity"]


def test_stage3_uses_per_room_screed_thickness_and_computes_material_prior():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "living", "name": "Living", "area_m2": 35.66,
          "volume_m3": 94.5, "ufh_screed_thickness_cm": 6.0}],
    )
    slab = result["rooms"]["living"]["ufh_screed"]
    sensitivity = result["rooms"]["living"]["exploratory_capacity_sensitivity"]
    assert sensitivity["status"] == "geometric_scenario_bounds_not_statistical_confidence_interval"
    assert sensitivity["capacity_range_wh_per_k"]["lower"] > 0
    assert sensitivity["capacity_range_wh_per_k"]["upper"] > sensitivity["capacity_range_wh_per_k"]["lower"]
    assert slab["thickness_cm"] == 6.0
    assert slab["thickness_source"] == "configured_per_room"
    assert slab["screed_volume_m3"] == 2.1396
    assert slab["estimated_capacity_wh_per_k"] == 1176.8
    assert slab["estimated_capacity_range_wh_per_k"] == {
        "lower": 962.8, "upper": 1390.7,
    }


def test_stage3_defaults_missing_room_screed_thickness_to_4_5_cm():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "bedroom", "name": "Bedroom", "area_m2": 11.2}],
    )
    slab = result["rooms"]["bedroom"]["ufh_screed"]
    assert MODULE.DEFAULT_UFH_SCREED_THICKNESS_CM == 4.5
    assert slab["thickness_cm"] == 4.5
    assert slab["thickness_source"] == "default_4.5_cm"
    assert slab["estimated_capacity_wh_per_k"] == 277.2


def test_stage3_uses_explicit_outdoor_ua_not_other_boundaries_as_anchor():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "room", "area_m2": 10, "envelope_conductance_w_per_k": 9.0}],
        {"rooms": {"room": {
            "conductance_by_boundary_w_per_k": {
                "outdoor": 4.0, "attic": 3.0, "ground": 2.0,
                "adjacent_heated": 1.0,
            },
            "opaque_surface_counts": {"outdoor": 1},
        }}},
    )
    assert result["rooms"]["room"]["envelope_anchor_source"] == (
        "explicit_outdoor_surface_ventilation_not_configured"
    )
    assert result["rooms"]["room"]["effective_room_capacity"]["envelope_anchor_w_per_k"] == 4.0


def test_stage3_withholds_screed_capacity_without_room_area():
    result = MODULE.build_stage3_thermal_capacity({}, [{"id": "unknown"}])
    slab = result["rooms"]["unknown"]["ufh_screed"]
    assert slab["status"] == "withheld_missing_room_area"
    assert slab["estimated_capacity_wh_per_k"] is None


def test_stage3_accepts_complete_window_only_surface_inventory():
    result = MODULE.build_stage3_thermal_capacity(
        {"rooms": {"room": {"normalized_rates_per_hour": {"envelope": 0.1}}}},
        [{"id": "room", "area_m2": 10, "envelope_conductance_w_per_k": 8.0}],
        {"rooms": {"room": {
            "conductance_by_boundary_w_per_k": {"outdoor": 2.0},
            "opaque_surface_counts": {"outdoor": 0},
            "window_record_count": 1,
        }}},
    )
    room = result["rooms"]["room"]
    assert room["envelope_anchor_source"] == (
        "explicit_outdoor_surface_ventilation_not_configured"
    )
    assert room["effective_room_capacity"]["envelope_anchor_w_per_k"] == 2.0



def test_stage3_keeps_downstairs_incomplete_surface_inventory_withheld():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "living", "area_m2": 35.66,
          "envelope_conductance_w_per_k": 7.42}],
        {"rooms": {"living": {
            "conductance_by_boundary_w_per_k": {"outdoor": 9.6945},
            "opaque_surface_counts": {"outdoor": 0},
            "window_record_count": 4,
            "anchor_complete": False,
            "incomplete_outdoor_record_count": 1,
        }}},
    )
    room = result["rooms"]["living"]
    assert room["effective_room_capacity"]["envelope_anchor_w_per_k"] is None
    assert room["envelope_anchor_source"] == (
        "withheld_incomplete_surface_inventory_missing_complete_outdoor_surface"
    )
    assert room["envelope_anchor_status"] == "withheld_incomplete_surface_inventory"


def test_stage3_does_not_require_persistence_win_to_estimate_provisional_capacity():
    response = {"rooms": {"bedroom": {
        "normalized_rates_per_hour": {"envelope": 0.08},
        "coefficient_uncertainty": {"envelope": {
            "lower_90_percentile_1_per_hour": 0.06,
            "upper_90_percentile_1_per_hour": 0.10,
            "successful_replicates": 60,
        }},
        "training_intervals": 30,
        "holdout_intervals": 12,
        "holdout_mae_c": 0.03,
        "persistence_baseline_mae_c": 0.02,
    }}}
    result = MODULE.build_stage3_thermal_capacity(
        response, [{"id": "bedroom", "area_m2": 12.0,
                    "envelope_conductance_w_per_k": 4.8}],
    )
    capacity = result["rooms"]["bedroom"]["effective_room_capacity"]
    assert capacity["effective_room_capacity_wh_per_k"] == 60.0
    assert capacity["status"] == "anchored_absolute_estimate_provisional_unvalidated"
    assert capacity["gates"]["capacity_estimate_available"] is True
    assert capacity["gates"]["capacity_validation_passed"] is False
    assert capacity["effective_room_capacity_source"] == (
        "explicit_outdoor_surface_plus_configured_ventilation_anchor_times_bootstrapped_normalized_G_over_C_rate"
    )
    assert capacity["capacity_validation_status"] == "provisional_not_validated"



def test_stage3_uses_low_confidence_historical_rate_when_bootstrap_gates_are_missing():
    response = {"rooms": {"bedroom": {
        "normalized_rates_per_hour": {"envelope": 0.08},
        "training_intervals": 5,
        "holdout_intervals": 1,
    }}}
    result = MODULE.build_stage3_thermal_capacity(
        response, [{"id": "bedroom", "area_m2": 12.0,
                    "envelope_conductance_w_per_k": 4.8}],
    )
    capacity = result["rooms"]["bedroom"]["effective_room_capacity"]
    assert capacity["effective_room_capacity_wh_per_k"] == 60.0
    assert capacity["effective_room_capacity_range_wh_per_k"] == {
        "lower": 30.0, "upper": 120.0,
    }
    assert capacity["effective_room_capacity_source"] == (
        "low_confidence_historical_envelope_g_over_c_exploratory_estimate"
    )
    assert capacity["capacity_estimate_quality"] == "low_confidence_exploratory"
    assert capacity["capacity_validation_status"] == "exploratory_low_confidence_not_validated"
    assert capacity["gates"]["capacity_estimate_available"] is False
    assert capacity["gates"]["capacity_validation_passed"] is False
    assert capacity["status"] == "anchored_absolute_estimate_provisional_unvalidated"



def test_stage3_calculates_mixed_floor_finish_zones_independently():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{
            "id": "hallway", "area_m2": 12.0,
            "floor_finish_zones": [
                {"id": "bathroom_tiles", "name": "Bathroom tiles", "material": "ceramic_tile",
                 "area_m2": 4.8, "thickness_mm": 10, "conductivity_w_mk": 1.3,
                 "density_kg_m3": 2300, "specific_heat_j_kgk": 840},
                {"id": "hallway_parquet", "name": "Hallway parquet", "material": "wood_parquet",
                 "area_m2": 7.2, "thickness_mm": 10, "conductivity_w_mk": 0.15,
                 "density_kg_m3": 700, "specific_heat_j_kgk": 1600},
            ],
        }],
    )
    finish = result["rooms"]["hallway"]["floor_finish"]
    assert finish["configured_area_m2"] == 12.0
    assert finish["equivalent_parallel_resistance_m2k_w"] == 0.01639
    assert finish["zones"][0]["thermal_resistance_m2k_w"] == 0.00769
    assert finish["zones"][1]["thermal_resistance_m2k_w"] == 0.06667
    assert finish["zones"][0]["thermal_capacity_wh_per_k"] == 25.76
    assert finish["zones"][1]["thermal_capacity_wh_per_k"] == 22.4
    assert finish["total_finish_capacity_wh_per_k"] == 48.16


def test_stage3_reports_floor_finish_unconfigured_without_inventing_values():
    result = MODULE.build_stage3_thermal_capacity({}, [{"id": "room", "area_m2": 10}])
    finish = result["rooms"]["room"]["floor_finish"]
    assert finish["status"] == "not_configured"
    assert finish["equivalent_parallel_resistance_m2k_w"] is None
    assert finish["total_finish_capacity_wh_per_k"] is None



def test_stage3_anchor_audit_reports_complete_outdoor_boundary_independently():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "bedroom", "area_m2": 12.0}],
        {"rooms": {"bedroom": {
            "conductance_by_boundary_w_per_k": {"outdoor": 5.2, "attic": 1.4},
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 1,
        }}},
    )
    room = result["rooms"]["bedroom"]
    assert room["envelope_anchor_status"] == "available"
    assert room["envelope_anchor_audit"]["outdoor_opaque_surface_count"] == 1
    assert room["envelope_anchor_audit"]["outdoor_surface_ua_w_per_k"] == 5.2
    assert room["envelope_anchor_audit"]["withheld_reason"] is None


def test_stage3_keeps_each_rooms_outdoor_anchor_and_audit_metadata_isolated():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [
            {"id": "bedroom_a", "area_m2": 12.0},
            {"id": "bedroom_b", "area_m2": 14.0},
            {"id": "window_only", "area_m2": 8.0, "envelope_conductance_w_per_k": 9.0},
        ],
        {"rooms": {
            "bedroom_a": {"conductance_by_boundary_w_per_k": {"outdoor": 5.2}, "opaque_surface_counts": {"outdoor": 1}, "configured_surface_count": 1, "window_record_count": 1},
            "bedroom_b": {"conductance_by_boundary_w_per_k": {"outdoor": 7.4}, "opaque_surface_counts": {"outdoor": 2}, "configured_surface_count": 2, "window_record_count": 0},
            "window_only": {"conductance_by_boundary_w_per_k": {"outdoor": 0.9158}, "opaque_surface_counts": {"outdoor": 0}, "configured_surface_count": 1, "window_record_count": 1},
        }},
    )
    rooms = result["rooms"]
    assert rooms["bedroom_a"]["envelope_anchor_audit"]["outdoor_surface_ua_w_per_k"] == 5.2
    assert rooms["bedroom_a"]["envelope_anchor_audit"]["anchor_used_w_per_k"] == 5.2
    assert rooms["bedroom_b"]["envelope_anchor_audit"]["outdoor_surface_ua_w_per_k"] == 7.4
    assert rooms["bedroom_b"]["envelope_anchor_audit"]["anchor_used_w_per_k"] == 7.4
    assert rooms["window_only"]["envelope_anchor_audit"]["outdoor_surface_ua_w_per_k"] == 0.9158
    assert rooms["window_only"]["envelope_anchor_audit"]["anchor_used_w_per_k"] == 0.9158
    assert rooms["window_only"]["envelope_anchor_status"] == "available"


def test_stage3_includes_configured_ventilation_in_outdoor_absolute_anchor():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "bedroom", "area_m2": 12.0, "volume_m3": 30.0,
          "air_changes_per_hour": 0.5}],
        {"rooms": {"bedroom": {
            "conductance_by_boundary_w_per_k": {"outdoor": 4.0},
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 0,
            "anchor_complete": True,
        }}},
    )
    room = result["rooms"]["bedroom"]
    assert room["effective_room_capacity"]["envelope_anchor_w_per_k"] == 9.025
    assert room["envelope_anchor_audit"]["outdoor_surface_ua_w_per_k"] == 4.0
    assert room["envelope_anchor_audit"]["ventilation_conductance_w_per_k"] == 5.025
    assert room["envelope_anchor_audit"]["ventilation_source"] == "configured_room_volume_and_ach"


def test_zero_envelope_nnls_boundary_is_reported_as_non_identifiable_not_zero_heat_loss():
    result = MODULE.build_stage3_thermal_capacity(
        {"rooms": {"bedroom": {
            "normalized_rates_per_hour": {"envelope": 0.0},
            "coefficient_uncertainty": {"envelope": {
                "lower_90_percentile_1_per_hour": 0.0,
                "median_1_per_hour": 0.0,
                "upper_90_percentile_1_per_hour": 0.0,
                "successful_replicates": 80,
            }},
            "training_intervals": 40,
            "holdout_intervals": 12,
        }}},
        [{"id": "bedroom", "area_m2": 12.0, "envelope_conductance_w_per_k": 5.0}],
    )
    capacity = result["rooms"]["bedroom"]["effective_room_capacity"]
    assert capacity["status"] == "absolute_parameters_withheld_zero_boundary_solution"
    assert capacity["effective_room_capacity_wh_per_k"] is None
    assert capacity["gates"]["envelope_rate_boundary_solution"] is True


def test_stage3_exposes_air_only_capacity_as_exploratory_room_model_input():
    result = MODULE.build_stage3_thermal_capacity(
        {}, [{"id": "living", "area_m2": 20.0, "volume_m3": 60.0}],
    )
    room = result["rooms"]["living"]
    assert room["exploratory_air_only_capacity"]["capacity_wh_per_k"] == (
        1.2 * 1005.0 / 3600.0 * 60.0
    )
    assert room["exploratory_air_only_capacity"]["status"].startswith("exploratory_lower_bound")
    assert result["rooms_with_experimental_air_only_capacity"] == 1
    assert result["rooms_with_exploratory_room_capacity"] == 1
    assert result["rooms_with_provisional_effective_capacity"] == 0



def test_stage3_calculates_static_opaque_envelope_material_capacity():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "living", "name": "Living", "area_m2": 35.0, "volume_m3": 90.0}],
        {"rooms": {"living": {"conductance_by_boundary_w_per_k": {"outdoor": 5.0}}},
         "surfaces": [{
             "id": "external_wall", "name": "External wall", "room_id": "living",
             "boundary": "outdoor", "area_m2": 10.0,
             "thermal_mass_material": "cemacon_evoceramic_24_lm",
             "material_thickness_mm": 240.0,
             "material_density_kg_m3": 740.0,
             "material_specific_heat_j_kgk": 840.0,
         }]},
    )
    mass = result["rooms"]["living"]["opaque_envelope_thermal_mass"]
    assert mass["status"] == "configured_static_material_prior"
    assert mass["total_mass_kg"] == 1776.0
    assert mass["total_capacity_wh_per_k"] == 414.4
    assert mass["layers"][0]["material"] == "cemacon_evoceramic_24_lm"
    assert "learned separately" in mass["interpretation"]


def test_stage3_withholds_opaque_capacity_when_material_properties_are_incomplete():
    result = MODULE.build_stage3_thermal_capacity(
        {}, [{"id": "room", "area_m2": 12.0}],
        {"surfaces": [{
            "id": "wall", "room_id": "room", "area_m2": 8.0,
            "material_thickness_mm": 240.0, "material_density_kg_m3": 740.0,
        }]},
    )
    mass = result["rooms"]["room"]["opaque_envelope_thermal_mass"]
    assert mass["status"] == "not_configured"
    assert mass["total_capacity_wh_per_k"] is None
    assert mass["layers"][0]["status"] == "thermal_mass_not_configured"



def test_stage3_calculates_multilayer_external_wall_mass_without_changing_u_value_inventory():
    result = MODULE.build_stage3_thermal_capacity(
        {}, [{"id": "living", "area_m2": 30}],
        {"surfaces": [{
            "id": "external", "room_id": "living", "boundary": "outdoor", "area_m2": 10,
        }], "material_layers": [
            {"id": "brick", "surface_id": "external", "material": "cemacon_evoceramic_24_lm",
             "thickness_mm": 250, "density_kg_m3": 740, "specific_heat_j_kgk": 840},
            {"id": "eps", "surface_id": "external", "material": "eps_80",
             "thickness_mm": 150, "density_kg_m3": 20, "specific_heat_j_kgk": 1450},
        ]},
    )
    mass = result["rooms"]["living"]["opaque_envelope_thermal_mass"]
    assert len(mass["layers"]) == 2
    assert mass["total_mass_kg"] == 1880.0
    assert mass["total_capacity_wh_per_k"] == 443.75


def test_stage3_allocates_shared_internal_wall_mass_half_to_each_room_and_subtracts_openings():
    result = MODULE.build_stage3_thermal_capacity(
        {}, [{"id": "a", "area_m2": 12}, {"id": "b", "area_m2": 12}],
        {"internal_walls": [{
            "id": "shared", "name": "A-B", "room_a_id": "a", "room_b_id": "b",
            "length_m": 3.0, "height_m": 2.6, "thickness_mm": 120,
            "opening_area_m2": 1.8, "density_kg_m3": 740,
            "specific_heat_j_kgk": 840, "plaster_a_thickness_mm": 15,
            "plaster_b_thickness_mm": 15, "plaster_density_kg_m3": 1600,
            "plaster_specific_heat_j_kgk": 840,
        }]},
    )
    a = result["rooms"]["a"]["internal_wall_thermal_mass"]
    b = result["rooms"]["b"]["internal_wall_thermal_mass"]
    assert a["walls"][0]["net_area_m2"] == 6.0
    assert a["walls"][0]["total_wall_mass_kg"] == 820.8
    assert a["total_allocated_mass_kg"] == b["total_allocated_mass_kg"] == 410.4
    assert a["total_allocated_capacity_wh_per_k"] == b["total_allocated_capacity_wh_per_k"]
    assert a["inter_room_conductance_priors"] == []


def test_stage3_withholds_internal_wall_when_room_reference_is_invalid():
    result = MODULE.build_stage3_thermal_capacity(
        {}, [{"id": "a", "area_m2": 12}],
        {"internal_walls": [{
            "id": "bad", "room_a_id": "a", "room_b_id": "missing",
            "length_m": 3, "height_m": 2.6, "thickness_mm": 120,
            "density_kg_m3": 740, "specific_heat_j_kgk": 840,
        }]},
    )
    wall = result["rooms"]["a"]["internal_wall_thermal_mass"]["walls"][0]
    assert wall["status"] == "incomplete_or_invalid_wall_record"
    assert result["rooms"]["a"]["internal_wall_thermal_mass"]["total_allocated_capacity_wh_per_k"] is None


def test_stage3_ignores_malformed_persisted_envelope_layer_records():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{"id": "living", "area_m2": 30.0}],
        {
            "surfaces": [{
                "id": "external_wall", "room_id": "living",
                "boundary": "outdoor", "area_m2": 10.0,
            }],
            "material_layers": [
                None,
                "invalid",
                {"id": "brick", "surface_id": "external_wall",
                 "thickness_mm": 240, "density_kg_m3": 740,
                 "specific_heat_j_kgk": 840, "conductivity_w_mk": 0.30},
            ],
        },
    )
    mass = result["rooms"]["living"]["opaque_envelope_thermal_mass"]
    assert mass["total_mass_kg"] == 1776.0
    assert mass["total_capacity_wh_per_k"] == 414.4
    assert len(mass["layers"]) == 1



def test_room_capacity_budget_keeps_air_floor_walls_and_furniture_separate():
    result = MODULE.build_stage3_thermal_capacity(
        {},
        [{
            "id": "living",
            "area_m2": 20.0,
            "volume_m3": 50.0,
            "ufh_screed_thickness_cm": 5.0,
            "furniture_thermal_capacity_wh_per_k": 125.0,
            "floor_finish_zones": [{
                "id": "tile", "area_m2": 20.0, "thickness_mm": 10.0,
                "conductivity_w_mk": 1.3, "density_kg_m3": 2300.0,
                "specific_heat_j_kgk": 840.0,
            }],
        }],
    )
    budget = result["rooms"]["living"]["thermal_capacity_budget"]
    components = budget["components_wh_per_k"]
    assert components["room_air_wh_per_k"] == 16.75
    assert components["ufh_screed_wh_per_k"] == 550.0
    assert components["furniture_wh_per_k"] == 125.0
    assert components["floor_finish_wh_per_k"] > 0
    assert budget["known_component_count"] == 4
    assert budget["status"] == "partial_static_inventory"
