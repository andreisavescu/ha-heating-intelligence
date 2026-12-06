"""Tests for Stage 5 UFH slab capacity and inferred manifold return temperatures."""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parents[1]
PACKAGE = "_heating_intelligence_stage5_test"
package = types.ModuleType(PACKAGE)
package.__path__ = []
sys.modules[PACKAGE] = package
spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.stage5_ufh_slab_model",
    ROOT / "custom_components" / "heating_intelligence" / "stage5_ufh_slab_model.py",
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
MODULE = module


def test_stage5_builds_separate_floor_screed_nodes_and_estimates_manifold_returns():
    rooms = [
        {"id": "living", "floor": "ground_floor", "area_m2": 30, "ufh_screed_thickness_cm": 6},
        {"id": "bedroom", "floor": "upstairs", "area_m2": 12},
    ]
    circuits = [
        {"id": "circuit_01", "floor": "ground_floor", "name": "Living loop", "pipe_length_m": 90, "served_rooms": ["living"]},
        {"id": "circuit_02", "floor": "upstairs", "name": "Bedroom loop", "pipe_length_m": 80, "served_rooms": ["bedroom"]},
    ]
    hydraulics = {"circuits": {
        "circuit_01": {"active_configured_flow_l_min": 2.0, "circulation_confirmed": True},
        "circuit_02": {"active_configured_flow_l_min": 1.0, "circulation_confirmed": True},
    }}
    boiler = {
        "last_modulation_interval_calibrated_output_kw": 6.0,
        "last_modulation_room_diagnostics": {
            "living": {"allocation_share": 0.6},
            "bedroom": {"allocation_share": 0.4},
        },
    }
    result = MODULE.build_stage5_ufh_slab_model(rooms, circuits, hydraulics, boiler, 40.0)
    ground = result["floors"]["ground_floor"]
    upstairs = result["floors"]["upstairs"]
    assert ground["screed_capacity_wh_per_k"] == 990.0
    assert upstairs["screed_capacity_wh_per_k"] == 297.0
    assert ground["allocated_useful_heat_power_w"] == 3600.0
    assert upstairs["allocated_useful_heat_power_w"] == 2400.0
    assert ground["estimated_return_temperature_c"] < 40.0
    assert upstairs["estimated_return_temperature_c"] < 40.0
    assert ground["estimated_return_temperature_source"] == "calibrated_modulation_room_allocation_and_active_configured_flow"
    assert ground["estimated_return_temperature_is_independent_measurement"] is False
    assert ground["derived_water_side_heat_output_w"] == 3600.0
    assert result["estimated_water_side_output"]["independent_measurement"] is False
    assert ground["slab_temperature_c"] is None
    assert ground["slab_to_room_conductance_w_per_k"] is None


def test_stage5_withholds_return_when_no_confirmed_flow_or_modulation_allocation():
    result = MODULE.build_stage5_ufh_slab_model(
        [{"id": "room", "floor": "ground_floor", "area_m2": 10}],
        [{"id": "loop", "floor": "ground_floor", "pipe_length_m": 80}],
        {"circuits": {"loop": {"active_configured_flow_l_min": 0, "circulation_confirmed": False}}},
        {"last_modulation_interval_calibrated_output_kw": 5.0,
         "last_modulation_room_diagnostics": {}},
        35.0,
    )
    floor = result["floors"]["ground_floor"]
    assert floor["estimated_return_temperature_c"] is None
    assert floor["status"] == "awaiting_valid_flow_and_power"


def test_stage5_reports_missing_room_area_without_fabricating_capacity():
    result = MODULE.build_stage5_ufh_slab_model(
        [{"id": "unknown", "floor": "upstairs"}],
        [],
        {},
        {},
        None,
    )
    floor = result["floors"]["upstairs"]
    assert floor["screed_capacity_wh_per_k"] is None
    assert floor["room_screed_capacity"]["unknown"]["status"] == "withheld_missing_area"



def test_stage5_preserves_manual_configured_flow_when_pump_is_stopped():
    result = MODULE.build_stage5_ufh_slab_model(
        [{"id": "living", "floor": "ground_floor", "area_m2": 30}],
        [{"id": "loop", "floor": "ground_floor", "pipe_length_m": 90}],
        {"circuits": {"loop": {
            "configured_flow_l_min": 2.5,
            "active_configured_flow_l_min": 0.0,
            "flow_is_manual_input": True,
            "circulation_confirmed": False,
        }}},
        {"last_modulation_interval_calibrated_output_kw": 5.0,
         "last_modulation_room_diagnostics": {"living": {"allocation_share": 1.0}}},
        40.0,
    )
    floor = result["floors"]["ground_floor"]
    circuit = floor["circuits"][0]
    assert floor["configured_total_flow_l_min"] == 2.5
    assert floor["active_total_flow_l_min"] == 0.0
    assert circuit["configured_flow_l_min"] == 2.5
    assert circuit["active_flow_l_min"] == 0.0
    assert circuit["flow_is_manual_input"] is True
    assert floor["estimated_return_temperature_c"] is None



def test_stage5_creates_independent_room_level_slab_nodes_and_keeps_finish_storage_separate():
    result = MODULE.build_stage5_ufh_slab_model(
        [
            {"id": "bedroom", "name": "Bedroom", "floor": "upstairs", "area_m2": 12.0,
             "floor_finish_zones": [{
                 "id": "parquet", "material": "wood_parquet", "area_m2": 12.0,
                 "thickness_mm": 10, "conductivity_w_mk": 0.15,
                 "density_kg_m3": 700, "specific_heat_j_kgk": 1600,
             }]},
            {"id": "bathroom", "name": "Bathroom", "floor": "upstairs", "area_m2": 5.0,
             "floor_finish_zones": [{
                 "id": "tiles", "material": "ceramic_tile", "area_m2": 5.0,
                 "thickness_mm": 10, "conductivity_w_mk": 1.3,
                 "density_kg_m3": 2300, "specific_heat_j_kgk": 840,
             }]},
        ],
        [],
        {},
        {},
        None,
    )
    assert result["slab_representation"] == "one_latent_ufh_slab_node_per_room"
    assert set(result["rooms"]) == {"bedroom", "bathroom"}
    assert result["rooms"]["bedroom"]["slab_node"] == "one_latent_ufh_slab_node_per_room"
    assert result["rooms"]["bedroom"]["floor_finish"]["capacity_wh_per_k"] > 0
    assert result["rooms"]["bathroom"]["floor_finish"]["capacity_wh_per_k"] > 0
    assert result["floors"]["upstairs"]["slab_node"] == "room_level_nodes_aggregated_for_floor_reporting"
    assert result["floors"]["upstairs"]["finish_capacity_wh_per_k"] > 0
    assert result["rooms"]["bedroom"]["slab_temperature_c"] is None



def test_stage5_exposes_measured_system_water_input_without_inventing_room_transfer():
    result = MODULE.build_stage5_ufh_slab_model(
        [{"id": "living", "floor": "ground_floor", "area_m2": 30.0}],
        [],
        {},
        {},
        35.0,
        {
            "status": "system_water_side_output_available",
            "valid_samples": 24,
            "median_thermal_output_w": 1250.0,
            "integrated_water_side_energy_kwh": 3.2,
            "flow_units_observed": ["l/min"],
        },
    )
    assert result["measured_water_side_input"]["available"] is True
    assert result["measured_water_side_input"]["median_thermal_output_w"] == 1250.0
    assert result["measured_water_side_input"]["integrated_valid_intervals"] == 0
    assert result["transfer_identification_status"] == "measured_water_side_input_available_room_transfer_still_withheld"
    assert result["rooms"]["living"]["slab_to_room_conductance_w_per_k"] is None
    assert result["rooms"]["living"]["screed"]["capacity_wh_per_k"] is not None
    assert result["rooms"]["living"]["floor_finish"]["capacity_wh_per_k"] == 0.0

def test_stage5_allocates_measured_system_water_output_to_rooms_by_served_circuit_flow():
    result = MODULE.build_stage5_ufh_slab_model(
        [
            {"id": "living", "floor": "ground_floor", "area_m2": 30.0},
            {"id": "kitchen", "floor": "ground_floor", "area_m2": 12.0},
        ],
        [
            {"id": "living_loop", "floor": "ground_floor", "pipe_length_m": 90,
             "served_rooms": ["living"]},
            {"id": "shared_loop", "floor": "ground_floor", "pipe_length_m": 70,
             "served_rooms": ["living", "kitchen"]},
            {"id": "kitchen_loop", "floor": "ground_floor", "pipe_length_m": 60,
             "served_rooms": ["kitchen"]},
        ],
        {"circuits": {
            "living_loop": {"configured_flow_l_min": 2.0, "active_configured_flow_l_min": 2.0},
            "shared_loop": {"configured_flow_l_min": 1.0, "active_configured_flow_l_min": 1.0},
            "kitchen_loop": {"configured_flow_l_min": 1.0, "active_configured_flow_l_min": 1.0},
        }},
        {},
        40.0,
        {
            "status": "system_water_side_output_available",
            "valid_samples": 12,
            "median_thermal_output_w": 1200.0,
            "integrated_water_side_energy_kwh": 3.0,
            "integrated_valid_intervals": 12,
        },
    )
    allocation = result["measured_water_side_room_allocation"]
    # The shared 1.0 L/min circuit has no physical segments and two recipients, so it remains unallocated.
    assert allocation["status"] == "system_water_side_output_allocated_by_circuit_flow_weights"
    assert allocation["rooms"]["living"]["flow_weight_l_min"] == 2.0
    assert allocation["rooms"]["kitchen"]["flow_weight_l_min"] == 1.0
    assert allocation["rooms"]["living"]["allocated_heat_power_w"] == 600.0
    assert allocation["rooms"]["kitchen"]["allocated_heat_power_w"] == 300.0
    assert allocation["rooms"]["living"]["allocated_energy_kwh"] == 1.5
    assert allocation["rooms"]["kitchen"]["allocated_energy_kwh"] == 0.75
    assert allocation["solver_input_enabled"] is False
    assert allocation["rooms"]["living"]["room_level_heat_delivery_measured"] is False
    assert result["rooms"]["living"]["allocated_measured_water_side_heat_power_w"] == 600.0


def test_stage5_does_not_allocate_measured_system_output_without_room_flow_weights():
    result = MODULE.build_stage5_ufh_slab_model(
        [{"id": "living", "floor": "ground_floor", "area_m2": 30.0}],
        [{"id": "loop", "floor": "ground_floor", "pipe_length_m": 90,
          "served_rooms": ["living"]}],
        {"circuits": {"loop": {"active_configured_flow_l_min": 0.0}}},
        {},
        40.0,
        {
            "status": "system_water_side_output_available",
            "valid_samples": 12,
            "median_thermal_output_w": 1200.0,
            "integrated_water_side_energy_kwh": 3.0,
        },
    )
    allocation = result["measured_water_side_room_allocation"]
    assert allocation["status"] == "withheld_missing_measured_system_output_or_room_flow_weights"
    assert allocation["rooms"]["living"]["allocated_heat_power_w"] is None



def test_stage5_allocates_circuit_flow_by_heat_delivering_segment_lengths():
    result = MODULE.build_stage5_ufh_slab_model(
        [
            {"id": "hallway", "floor": "upstairs", "area_m2": 6.0},
            {"id": "bedroom", "floor": "upstairs", "area_m2": 12.0},
            {"id": "bathroom", "floor": "upstairs", "area_m2": 5.0},
        ],
        [{
            "id": "shared", "floor": "upstairs", "pipe_length_m": 107.0,
            "served_rooms": ["bathroom"],
            "segments": [
                {"room_id": "hallway", "length_m": 30.0, "heat_transfer": True},
                {"room_id": "bedroom", "length_m": 75.5, "heat_transfer": True},
                {"room_id": "bedroom", "length_m": 1.5, "heat_transfer": False},
            ],
        }],
        {"circuits": {"shared": {
            "configured_flow_l_min": 2.4,
            "active_configured_flow_l_min": 2.4,
        }}},
        {},
        None,
        {
            "status": "system_water_side_output_available",
            "valid_samples": 10,
            "median_thermal_output_w": 1000.0,
            "integrated_water_side_energy_kwh": 1.0,
        },
    )
    rooms = result["rooms"]
    assert rooms["hallway"]["circuits"] == ["shared"]
    assert rooms["bedroom"]["circuits"] == ["shared"]
    assert rooms["bathroom"]["circuits"] == []
    assert rooms["hallway"]["configured_flow_l_min"] == 0.682
    assert rooms["bedroom"]["configured_flow_l_min"] == 1.718
    assert rooms["hallway"]["measured_water_side_allocation_share"] == 0.28436
    assert rooms["bedroom"]["measured_water_side_allocation_share"] == 0.71564
