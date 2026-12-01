"""Tests for the physics-based multi-zone thermal network core."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "multizone_thermal_model",
    ROOT / "custom_components" / "heating_intelligence" / "multizone_thermal_model.py",
)
MODEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODEL)


def test_two_connected_zones_exchange_heat_and_approach_equilibrium():
    result = MODEL.simulate_thermal_step(
        {
            "living": {"temperature_c": 22, "capacity_wh_per_k": 500},
            "hall": {"temperature_c": 16, "capacity_wh_per_k": 500},
        },
        [{"from": "living", "to": "hall", "conductance_w_per_k": 20}],
        3600,
    )
    temps = result["temperatures_c"]
    assert temps["living"] < 22
    assert temps["hall"] > 16
    assert temps["living"] > temps["hall"]
    assert result["connections"][0]["heat_flow_w"] > 0


def test_fixed_outdoor_boundary_cools_a_room():
    result = MODEL.simulate_thermal_step(
        {
            "room": {"temperature_c": 21, "capacity_wh_per_k": 1000},
            "outdoors": {"fixed_temperature_c": 5},
        },
        [{"from": "room", "to": "outdoors", "conductance_w_per_k": 10}],
        3600,
    )
    assert result["temperatures_c"]["room"] < 21
    assert result["temperatures_c"]["outdoors"] == 5
    assert result["connections"][0]["heat_flow_w"] > 0


def test_internal_and_solar_gains_raise_node_temperature():
    result = MODEL.simulate_thermal_step(
        {"room": {"temperature_c": 20, "capacity_wh_per_k": 1000, "gains_w": 500}},
        [],
        3600,
    )
    assert result["temperatures_c"]["room"] == 20.5


def test_connected_network_conserves_energy_without_gains_or_boundaries():
    result = MODEL.simulate_thermal_step(
        {
            "a": {"temperature_c": 24, "capacity_wh_per_k": 300},
            "b": {"temperature_c": 18, "capacity_wh_per_k": 700},
        },
        [{"from": "a", "to": "b", "conductance_w_per_k": 15}],
        1800,
    )
    final = result["temperatures_c"]
    initial_energy = 300 * 24 + 700 * 18
    final_energy = 300 * final["a"] + 700 * final["b"]
    assert abs(final_energy - initial_energy) < 0.1


def test_rejects_invalid_capacity_and_connection():
    try:
        MODEL.simulate_thermal_step(
            {"room": {"temperature_c": 20, "capacity_wh_per_k": 0}}, [], 60
        )
    except ValueError:
        pass
    else:
        raise AssertionError("zero thermal capacity must be rejected")

    try:
        MODEL.simulate_thermal_step(
            {"room": {"temperature_c": 20, "capacity_wh_per_k": 100}},
            [{"from": "room", "to": "missing", "conductance_w_per_k": 1}],
            60,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("unknown connection endpoint must be rejected")



def test_simulation_readiness_lists_unidentified_room_parameters_and_links():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {"temperature": 21.0, "volume_m3": 100.0, "air_changes_per_hour": 0.5},
            "bedroom": {"temperature": 20.0, "volume_m3": 50.0, "air_changes_per_hour": 0.6},
        },
        weather={"outdoor_temperature": {"value": 5.0}},
    )
    readiness = result["simulation_readiness"]
    assert readiness["status"] == "withheld_missing_physical_parameters"
    assert "effective_thermal_capacity_missing" in readiness["blockers"]
    assert "interzone_conductances_not_identified" in readiness["blockers"]
    assert len(readiness["unidentified_interzone_pairs"]) == 1
    assert readiness["rooms"]["room:living"]["capacity_status"] == "air_only_capacity_only"
    assert readiness["rooms"]["room:living"]["effective_room_capacity_wh_per_k"] is None


def test_room_volume_provides_air_only_capacity_and_ventilation_conductance():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {
                "name": "Living room",
                "temperature": 21.0,
                "volume_m3": 100.0,
                "air_changes_per_hour": 0.5,
            },
            "bedroom": {
                "name": "Bedroom",
                "temperature": 20.0,
                "volume_m3": 50.0,
                "air_changes_per_hour": 0.8,
            },
        },
        weather={"outdoor_temperature": {"value": 5.0}},
    )
    living = result["nodes"]["room:living"]
    assert living["air_thermal_capacity_wh_per_k"] == 33.5
    assert len(result["ventilation_paths"]) == 2
    living_path = next(
        item for item in result["ventilation_paths"] if item["from"] == "room:living"
    )
    assert living_path["conductance_w_per_k"] == 16.75
    assert living_path["sensitivity_ach_minus_10_percent_w_per_k"] == 15.075
    assert living_path["sensitivity_ach_plus_10_percent_w_per_k"] == 18.425
    assert "not a measured uncertainty" in living_path["sensitivity_note"]
    inventory = result["air_only_thermal_inventory"]
    assert inventory["status"] == "available"
    assert inventory["rooms_with_volume"] == 2
    assert inventory["total_configured_room_volume_m3"] == 150.0
    assert inventory["air_only_capacity_wh_per_k"] == 50.25
    assert inventory["known_ventilation_conductance_w_per_k"] == 30.15
    assert "excludes walls" in inventory["interpretation"]


def test_air_only_capacity_inventory_marks_partial_volume_coverage():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {"temperature": 21.0, "volume_m3": 100.0},
            "bedroom": {"temperature": 20.0},
        },
        weather={"outdoor_temperature": {"value": 5.0}},
    )
    inventory = result["air_only_thermal_inventory"]
    assert inventory["status"] == "partial_configured_volume"
    assert inventory["rooms_with_volume"] == 1
    assert inventory["volume_coverage_percent"] == 50
    assert inventory["air_only_capacity_wh_per_k"] == 33.5



def test_ventilation_conductance_is_available_without_outdoor_temperature():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {
                "temperature": 21.0,
                "volume_m3": 100.0,
                "air_changes_per_hour": 0.5,
            }
        }
    )
    assert result["ventilation_paths"][0]["conductance_w_per_k"] == 16.75
    assert result["nodes"]["boundary:outdoors"]["temperature_c"] is None
    assert result["nodes"]["boundary:outdoors"]["status"] == "temperature_unavailable"


def test_house_loss_decomposition_requires_complete_ventilation_coverage():
    rooms = {
        "living": {"temperature": 21.0, "volume_m3": 100.0, "air_changes_per_hour": 0.5},
        "bedroom": {"temperature": 20.0},
    }
    result = MODEL.build_multizone_observation_model(
        rooms, profile={"house_heat_loss_coefficient_w_k": 100.0}
    )
    decomposition = result["house_heat_loss_decomposition"]
    assert decomposition["status"] == "withheld_incomplete_ventilation_coverage"
    assert decomposition["residual_envelope_heat_loss_coefficient_w_k"] is None


def test_house_loss_decomposition_subtracts_ventilation_only_with_full_coverage():
    rooms = {
        "living": {"temperature": 21.0, "volume_m3": 100.0, "air_changes_per_hour": 0.5},
        "bedroom": {"temperature": 20.0, "volume_m3": 50.0, "air_changes_per_hour": 0.8},
    }
    result = MODEL.build_multizone_observation_model(
        rooms, profile={"house_heat_loss_coefficient_w_k": 100.0}
    )
    decomposition = result["house_heat_loss_decomposition"]
    assert decomposition["status"] == "conditional_residual_available"
    assert decomposition["ventilation_heat_loss_coefficient_w_k"] == 30.15
    assert decomposition["residual_envelope_heat_loss_coefficient_w_k"] == 69.85


def test_house_loss_decomposition_withholds_nonphysical_negative_residual():
    result = MODEL.build_multizone_observation_model(
        {"living": {"volume_m3": 100.0, "air_changes_per_hour": 5.0}},
        profile={"house_heat_loss_coefficient_w_k": 100.0},
    )
    decomposition = result["house_heat_loss_decomposition"]
    assert decomposition["status"] == "withheld_ventilation_not_below_total"
    assert decomposition["residual_envelope_heat_loss_coefficient_w_k"] is None



def test_aggregate_capacity_budget_reports_non_air_remainder_without_room_allocation():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {"temperature": 21.0, "volume_m3": 100.0},
            "bedroom": {"temperature": 20.0, "volume_m3": 50.0},
        },
        profile={
            "house_effective_rc_calibration": {
                "effective_building_thermal_capacity_wh_per_k": 10000.0
            }
        },
    )
    budget = result["aggregate_capacity_budget"]
    assert budget["status"] == "aggregate_non_air_capacity_available"
    assert budget["configured_air_only_capacity_wh_per_k"] == 50.25
    assert budget["implied_non_air_capacity_wh_per_k"] == 9949.75
    assert budget["room_capacity_allocation"] is None


def test_aggregate_capacity_budget_withholds_partial_volume_coverage():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {"volume_m3": 100.0},
            "bedroom": {"temperature": 20.0},
        },
        profile={
            "effective_building_thermal_capacity_wh_per_k": 10000.0
        },
    )
    budget = result["aggregate_capacity_budget"]
    assert budget["status"] == "withheld_incomplete_room_volume_coverage"
    assert budget["implied_non_air_capacity_wh_per_k"] is None


def test_aggregate_capacity_budget_flags_capacity_below_air_only_minimum():
    result = MODEL.build_multizone_observation_model(
        {"living": {"volume_m3": 100.0}},
        profile={"effective_building_thermal_capacity_wh_per_k": 10.0},
    )
    budget = result["aggregate_capacity_budget"]
    assert budget["status"] == "inconsistent_effective_capacity_below_air_only"
    assert budget["implied_non_air_capacity_wh_per_k"] is None


def test_energy_accounting_balances_internal_gains_and_fixed_boundary_exchange():
    result = MODEL.simulate_thermal_step(
        {
            "room": {"temperature_c": 20.0, "capacity_wh_per_k": 1000.0, "gains_w": 100.0},
            "outdoors": {"fixed_temperature_c": 5.0},
        },
        [{"from": "room", "to": "outdoors", "conductance_w_per_k": 5.0}],
        1800,
    )
    balance = result["energy_balance"]
    assert balance["status"] == "balanced_within_numerical_precision"
    assert abs(balance["error_wh"]) < 0.01
    assert balance["applied_gains_wh"] == 50.0
    assert balance["boundary_heat_exchange_wh"] < 0


def test_solver_rejects_pathological_substep_count():
    try:
        MODEL.simulate_thermal_step(
            {
                "room": {"temperature_c": 20.0, "capacity_wh_per_k": 0.000001},
                "outside": {"fixed_temperature_c": 0.0},
            },
            [{"from": "room", "to": "outside", "conductance_w_per_k": 1000.0}],
            3600,
        )
    except ValueError as error:
        assert "maximum is 100000" in str(error)
    else:
        raise AssertionError("pathological integration step count must be rejected")


def test_room_outdoor_conductance_ignores_legacy_value_and_uses_surface_inventory():
    result = MODEL.build_multizone_observation_model(
        {
            "bathroom": {
                "name": "Bathroom",
                "floor": "upstairs",
                "temperature": 21.0,
                "envelope_conductance_w_per_k": 1.388,
            }
        },
        weather={"outdoor_temperature": {"value": 5.0}},
        envelope_audit={
            "rooms": {
                "bathroom": {
                    "conductance_by_boundary_w_per_k": {"outdoor": 1.126, "attic": None},
                    "opaque_surface_counts": {"outdoor": 1, "ground": 0, "attic": 0, "adjacent_heated": 0},
                    "window_record_count": 0,
                }
            }
        },
    )
    path = result["room_envelope_paths"][0]
    assert path["conductance_w_per_k"] == 1.126
    diagnostic = result["envelope_conductance_reconciliation"]["bathroom"]
    assert diagnostic["status"] == "surface_inventory_authoritative"
    assert diagnostic["model_source"] == "per_room_surface_inventory_including_windows"


def test_room_outdoor_conductance_does_not_fall_back_to_legacy_value():
    result = MODEL.build_multizone_observation_model(
        {"bedroom": {"temperature": 20.0, "envelope_conductance_w_per_k": 4.5}},
        envelope_audit={"rooms": {}},
    )
    diagnostic = result["envelope_conductance_reconciliation"]["bedroom"]
    assert diagnostic["status"] == "no_outdoor_surface_records"
    assert diagnostic["model_source"] == "none"
    assert result["room_envelope_paths"] == []


def test_room_surface_inventory_replaces_legacy_outdoor_conductance_and_includes_windows_once():
    result = MODEL.build_multizone_observation_model(
        {
            "bathroom": {
                "name": "Bathroom",
                "floor": "upstairs",
                "temperature": 21.0,
                "envelope_conductance_w_per_k": 2.5,
            }
        },
        envelope_audit={
            "rooms": {
                "bathroom": {
                    "conductance_by_boundary_w_per_k": {"outdoor": 1.388, "attic": None},
                    "opaque_surface_counts": {"outdoor": 1, "ground": 0, "attic": 0, "adjacent_heated": 0},
                }
            }
        },
    )
    path = result["room_envelope_paths"][0]
    assert path["conductance_w_per_k"] == 1.388
    assert path["source"] == "per_room_surface_inventory_including_windows"
    assert result["envelope_conductance_reconciliation"]["bathroom"]["status"] == "surface_inventory_authoritative"


def test_per_room_attic_surface_replaces_legacy_attic_share():
    result = MODEL.build_multizone_observation_model(
        {"bathroom": {"floor": "upstairs", "temperature": 21.0}},
        attic={"attic_temperature": 10.0},
        profile={"attic_floor_room_conductances_w_per_k": {"bathroom": 0.88}},
        envelope_audit={
            "rooms": {
                "bathroom": {
                    "conductance_by_boundary_w_per_k": {"outdoor": None, "attic": 0.74},
                    "opaque_surface_counts": {"outdoor": 0, "ground": 0, "attic": 1, "adjacent_heated": 0},
                }
            }
        },
    )
    path = next(item for item in result["attic_floor_paths"] if item["to"] == "room:bathroom")
    assert path["conductance_w_per_k"] == 0.74
    assert path["source"] == "per_room_surface_inventory"


def test_legacy_attic_share_is_ignored_without_attic_surface_record():
    result = MODEL.build_multizone_observation_model(
        {"bedroom": {"floor": "upstairs", "temperature": 21.0}},
        attic={"attic_temperature": 10.0},
        profile={"attic_floor_room_conductances_w_per_k": {"bedroom": 0.88}},
        envelope_audit={"rooms": {"bedroom": {
            "conductance_by_boundary_w_per_k": {"outdoor": None, "attic": None},
            "opaque_surface_counts": {"outdoor": 0, "ground": 0, "attic": 0, "adjacent_heated": 0},
        }}},
    )
    assert result["attic_floor_paths"] == []
    assert result["attic_thermal_diagnostics"]["rooms_missing_attic_conductance"] == ["bedroom"]


def test_per_room_ground_surface_creates_separate_ground_boundary_path():
    result = MODEL.build_multizone_observation_model(
        {"living": {"floor": "ground_floor", "temperature": 21.0}},
        plant={"ground": {"ground_temperature_c": 12.5, "temperature_entity": "input_number.ground_temperature"}},
        envelope_audit={
            "rooms": {
                "living": {
                    "conductance_by_boundary_w_per_k": {"outdoor": None, "ground": 10.0},
                    "opaque_surface_counts": {"outdoor": 0, "ground": 1, "attic": 0, "adjacent_heated": 0},
                }
            }
        },
    )
    assert result["ground_paths"][0]["conductance_w_per_k"] == 10.0
    assert result["ground_paths"][0]["to"] == "boundary:ground"
    assert result["nodes"]["boundary:ground"]["temperature_c"] == 12.5
    assert result["nodes"]["boundary:ground"]["temperature_entity"] == "input_number.ground_temperature"



def test_observation_model_uses_one_ufh_slab_node_per_room_not_one_per_floor():
    result = MODEL.build_multizone_observation_model(
        {
            "bedroom": {"name": "Bedroom", "floor": "upstairs", "temperature": 20.5},
            "bathroom": {"name": "Bathroom", "floor": "upstairs", "temperature": 21.0},
            "living": {"name": "Living", "floor": "ground_floor", "temperature": 21.5},
        },
        plant={
            "stage5_ufh_slab_model": {
                "rooms": {
                    "bedroom": {
                        "screed": {"capacity_wh_per_k": 318.0},
                        "floor_finish": {"capacity_wh_per_k": 22.4,
                                         "equivalent_parallel_resistance_m2k_w": 0.06667},
                        "combined_screed_and_finish_capacity_wh_per_k": 340.4,
                        "circuits": ["circuit_09", "circuit_10"],
                        "active_flow_l_min": 0.0,
                        "allocated_useful_heat_power_w": None,
                    },
                    "bathroom": {
                        "screed": {"capacity_wh_per_k": 222.0},
                        "floor_finish": {"capacity_wh_per_k": 9.0},
                        "combined_screed_and_finish_capacity_wh_per_k": 231.0,
                        "circuits": ["circuit_14"],
                    },
                    "living": {
                        "screed": {"capacity_wh_per_k": 882.6},
                        "floor_finish": {"capacity_wh_per_k": 72.0},
                        "combined_screed_and_finish_capacity_wh_per_k": 954.6,
                        "circuits": ["circuit_03"],
                    },
                }
            }
        },
        circuits=[
            {"id": "circuit_09", "floor": "upstairs", "served_rooms": ["bedroom"]},
            {"id": "circuit_10", "floor": "upstairs", "served_rooms": ["bedroom"]},
            {"id": "circuit_14", "floor": "upstairs", "served_rooms": ["bathroom"]},
            {"id": "circuit_03", "floor": "ground_floor", "served_rooms": ["living"]},
        ],
    )
    assert "slab:bedroom" in result["nodes"]
    assert "slab:bathroom" in result["nodes"]
    assert "slab:living" in result["nodes"]
    assert "floor:upstairs" not in result["nodes"]
    assert result["nodes"]["slab:bedroom"]["screed_capacity_prior_wh_per_k"] == 318.0
    assert result["nodes"]["slab:bedroom"]["finish_capacity_prior_wh_per_k"] == 22.4
    assert result["nodes"]["slab:bedroom"]["thermal_capacity_wh_per_k"] is None
    assert result["floor_nodes"]["upstairs"] == ["slab:bedroom", "slab:bathroom"]
    assert result["room_slab_nodes"] == {
        "bedroom": "slab:bedroom",
        "bathroom": "slab:bathroom",
        "living": "slab:living",
    }
    assert result["coverage"]["ufh_room_slab_nodes"] == 3

def test_multizone_slab_nodes_expose_measured_water_side_room_allocation_as_estimate():
    stage5 = {
        "rooms": {
            "living": {
                "screed": {"capacity_wh_per_k": 900.0},
                "floor_finish": {"capacity_wh_per_k": 100.0},
                "combined_screed_and_finish_capacity_wh_per_k": 1000.0,
                "allocated_measured_water_side_heat_power_w": 750.0,
                "allocated_measured_water_side_energy_kwh": 1.875,
                "measured_water_side_allocation_share": 0.625,
                "measured_water_side_allocation_basis": "configured_circuit_flow_split_equally_across_served_rooms",
            }
        },
        "measured_water_side_room_allocation": {
            "status": "system_water_side_output_allocated_by_circuit_flow_weights",
            "solver_input_enabled": False,
        },
    }
    result = MODEL.build_multizone_observation_model(
        {"living": {"temperature": 21.0, "floor": "ground_floor"}},
        plant={"stage5_ufh_slab_model": stage5},
    )
    slab = result["nodes"]["slab:living"]
    assert slab["combined_material_capacity_prior_wh_per_k"] == 1000.0
    assert slab["allocated_measured_water_side_heat_power_w"] == 750.0
    assert slab["allocated_measured_water_side_energy_kwh"] == 1.875
    assert slab["measured_water_side_allocation_share"] == 0.625
    assert slab["room_level_heat_delivery_measured"] is False
    assert slab["water_side_heat_input_solver_enabled"] is False
    assert result["measured_water_side_room_allocation"]["solver_input_enabled"] is False
    assert slab["thermal_capacity_wh_per_k"] is None
    assert slab["slab_to_room_conductance_w_per_k"] is None




def test_internal_wall_material_creates_latent_mass_and_half_resistance_links():
    result = MODEL._build_internal_wall_network(
        {
            "living": {"name": "Living"},
            "hall": {"name": "Hall"},
        },
        [{
            "id": "living_hall", "name": "Living-Hall partition",
            "room_a_id": "living", "room_b_id": "hall",
            "length_m": 4.0, "height_m": 2.6, "thickness_mm": 120.0,
            "opening_area_m2": 2.0, "density_kg_m3": 740.0,
            "specific_heat_j_kgk": 840.0, "conductivity_w_mk": 0.3,
            "plaster_a_thickness_mm": 10.0, "plaster_b_thickness_mm": 10.0,
            "plaster_density_kg_m3": 1600.0, "plaster_specific_heat_j_kgk": 840.0,
        }],
    )
    wall = result["nodes"]["internal_wall:living_hall"]
    assert wall["net_area_m2"] == 8.4
    assert wall["temperature_c"] is None
    assert wall["thermal_capacity_wh_per_k"] > 170
    assert len(result["connections"]) == 2
    assert all(item["conductance_w_per_k"] == 42.0 for item in result["connections"])
    allocated = result["room_allocated_capacity_wh_per_k"]
    assert allocated["living"] == allocated["hall"]
    assert result["linked_room_pairs"] == [["hall", "living"]]


def test_internal_wall_mass_remains_available_when_conductivity_is_missing():
    result = MODEL._build_internal_wall_network(
        {"a": {}, "b": {}},
        [{
            "id": "partition", "room_a_id": "a", "room_b_id": "b",
            "length_m": 3.0, "height_m": 2.5, "thickness_mm": 120.0,
            "density_kg_m3": 740.0, "specific_heat_j_kgk": 840.0,
        }],
    )
    assert "internal_wall:partition" in result["nodes"]
    assert result["nodes"]["internal_wall:partition"]["thermal_capacity_wh_per_k"] > 0
    assert result["connections"] == []
    assert result["diagnostics"][0]["status"] == "mass_prior_available_conductance_missing"


def test_multizone_model_includes_internal_wall_topology_from_envelope_inventory():
    result = MODEL.build_multizone_observation_model(
        {
            "living": {"name": "Living", "temperature": 21.0, "volume_m3": 90.0},
            "hall": {"name": "Hall", "temperature": 20.0, "volume_m3": 25.0},
        },
        envelope_audit={
            "internal_walls": [{
                "id": "living_hall", "room_a_id": "living", "room_b_id": "hall",
                "length_m": 3.0, "height_m": 2.5, "thickness_mm": 120.0,
                "density_kg_m3": 740.0, "specific_heat_j_kgk": 840.0,
                "conductivity_w_mk": 0.3,
            }]
        },
    )
    assert "internal_wall:living_hall" in result["nodes"]
    assert len(result["internal_wall_paths"]) == 2
    assert result["internal_wall_network"]["status"] == "available"
    pair = result["simulation_readiness"]["unidentified_interzone_pairs"][0]
    assert pair["status"] == "configured_through_internal_wall_node"
    assert result["simulation_readiness"]["blockers"].count("interzone_conductances_not_identified") == 0
