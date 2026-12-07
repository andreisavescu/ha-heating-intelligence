"""Tests for surface-derived room boundary heat-flow estimates."""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parents[1]
PACKAGE = "_heating_intelligence_room_heat_loss_test"
package = types.ModuleType(PACKAGE)
package.__path__ = []
sys.modules[PACKAGE] = package
spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.room_heat_loss",
    ROOT / "custom_components" / "heating_intelligence" / "room_heat_loss.py",
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
MODULE = module


def test_heat_loss_uses_surface_ua_and_separates_outdoor_attic_and_ground():
    result = MODULE.build_room_boundary_heat_loss(
        {"bedroom": {"name": "Bedroom", "floor": "upstairs", "temperature": 22.0}},
        {"rooms": {"bedroom": {
            "conductance_by_boundary_w_per_k": {
                "outdoor": 4.0, "attic": 2.0, "ground": None,
            },
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 1,
        }}},
        2.0,
        10.0,
        {"estimated_ground_boundary_temperature_c": 8.0, "status": "provisional"},
    )
    room = result["rooms"]["bedroom"]
    assert room["outdoor"]["heat_flow_w"] == 80.0
    assert room["attic"]["heat_flow_w"] == 24.0
    assert room["ground"]["heat_flow_w"] is None
    assert room["known_boundary_heat_flow_w"] == 104.0
    assert room["known_boundary_heat_flow_is_complete"] is True
    assert "ground_surface_ua" not in room["missing_or_incomplete_boundaries"]


def test_window_only_outdoor_ua_is_reported_as_partial_not_total_wall_loss():
    result = MODULE.build_room_boundary_heat_loss(
        {"living": {"name": "Living", "floor": "ground_floor", "temperature": 22.0}},
        {"rooms": {"living": {
            "conductance_by_boundary_w_per_k": {"outdoor": 3.5, "attic": None, "ground": None},
            "opaque_surface_counts": {"outdoor": 0},
            "window_record_count": 2,
        }}},
        2.0, None,
        {"estimated_ground_boundary_temperature_c": 8.0, "status": "warming_up"},
    )
    room = result["rooms"]["living"]
    assert room["outdoor"]["heat_flow_w"] == 70.0
    assert room["outdoor"]["status"] == "partial_surface_inventory"
    assert room["known_boundary_heat_flow_is_complete"] is False


def test_ground_temperature_model_uses_direct_sensor_without_outdoor_proxy():
    state, model = MODULE.update_ground_temperature_model(12.5, None, 3600.0, entity_id="input_number.ground_temperature")
    assert model["ground_temperature_c"] == 12.5
    assert model["estimated_ground_boundary_temperature_c"] == 12.5
    assert model["status"] == "observed_ground_temperature_sensor"
    assert model["temperature_entity"] == "input_number.ground_temperature"
    assert "no outdoor-temperature proxy" in model["method"]


def test_ground_heat_flow_requires_configured_ground_temperature_sensor():
    result = MODULE.build_room_boundary_heat_loss(
        {"living": {"name": "Living", "floor": "ground_floor", "temperature": 22.0}},
        {"rooms": {"living": {
            "conductance_by_boundary_w_per_k": {"outdoor": 4.0, "ground": 3.0},
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 1,
        }}},
        2.0, None,
        {"estimated_ground_boundary_temperature_c": None,
         "status": "unavailable_missing_ground_temperature_sensor"},
    )
    assert result["rooms"]["living"]["ground"]["heat_flow_w"] is None
    assert result["rooms"]["living"]["ground"]["status"] == "unavailable_ground_temperature_sensor"


def _room(room_id, name, floor):
    return {room_id: {"name": name, "floor": floor, "temperature": 19.0}}


def _audit(room_id, outdoor=2.0, attic=3.0, ground=4.0):
    return {"rooms": {room_id: {
        "conductance_by_boundary_w_per_k": {
            "outdoor": outdoor, "attic": attic, "ground": ground,
        },
        "opaque_surface_counts": {"outdoor": 1},
        "window_record_count": 1,
    }}}


def _model():
    return {"estimated_ground_boundary_temperature_c": 8.0,
            "status": "observed_ground_temperature_sensor"}


def test_upstairs_requires_outdoor_and_attic_not_ground():
    room = MODULE.build_room_boundary_heat_loss(
        _room("bedroom", "Bedroom", "upstairs"),
        _audit("bedroom", ground=None), 2.0, 10.0, _model()
    )["rooms"]["bedroom"]
    assert room["known_boundary_heat_flow_is_complete"] is True
    assert room["attic"]["status"] == "calculated"
    assert room["ground"]["heat_flow_w"] is None
    assert "ground_surface_ua" not in room["missing_or_incomplete_boundaries"]


def test_downstairs_requires_outdoor_and_ground_not_attic():
    room = MODULE.build_room_boundary_heat_loss(
        _room("living", "Living", "ground_floor"),
        _audit("living", attic=None), 2.0, None, _model()
    )["rooms"]["living"]
    assert room["known_boundary_heat_flow_is_complete"] is True
    assert room["attic"]["status"] == "not_applicable"
    assert room["ground"]["status"] == "calculated"


def test_kitchen_requires_outdoor_ground_and_attic():
    room = MODULE.build_room_boundary_heat_loss(
        _room("bucatarie", "Bucătărie", "ground_floor"),
        _audit("bucatarie"), 2.0, 10.0, _model()
    )["rooms"]["bucatarie"]
    assert room["known_boundary_heat_flow_is_complete"] is True
    assert room["attic"]["status"] == "calculated"
    assert room["ground"]["status"] == "calculated"


def test_heat_flow_uses_actual_measured_room_temperature_for_every_room():
    rooms = {
        "baie_matr": {"name": "Baie Matr", "floor": "upstairs", "temperature": 19.0},
        "baie_cada": {"name": "Baie Parter", "floor": "ground_floor", "temperature": 19.0},
    }
    audit = {"rooms": {
        room_id: {
            "conductance_by_boundary_w_per_k": {"outdoor": 2.0, "attic": 1.0, "ground": 1.0},
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 0,
        } for room_id in rooms
    }}
    result = MODULE.build_room_boundary_heat_loss(rooms, audit, 0.0, 10.0, _model())["rooms"]
    assert result["baie_matr"]["room_temperature_c"] == 19.0
    assert result["baie_matr"]["measured_room_temperature_c"] == 19.0
    assert result["baie_matr"]["outdoor"]["heat_flow_w"] == 38.0
    assert result["baie_cada"]["room_temperature_c"] == 19.0
    assert result["baie_cada"]["measured_room_temperature_c"] == 19.0
    assert result["baie_cada"]["outdoor"]["heat_flow_w"] == 38.0


def test_heat_flow_is_unavailable_without_a_measured_room_temperature():
    result = MODULE.build_room_boundary_heat_loss(
        {"bathroom": {"name": "Bathroom", "floor": "upstairs", "temperature": None}},
        {"rooms": {"bathroom": {
            "conductance_by_boundary_w_per_k": {"outdoor": 2.0, "attic": 1.0},
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 0,
        }}},
        0.0, 10.0, _model(),
    )["rooms"]["bathroom"]
    assert result["outdoor"]["heat_flow_w"] is None
    assert result["attic"]["heat_flow_w"] is None
    assert result["known_boundary_heat_flow_w"] is None



def test_daily_room_heat_loss_integrates_only_positive_outward_flow_and_tracks_boundaries():
    room_heat_loss = {"rooms": {"living": {
        "outdoor": {"heat_flow_w": 100.0}, "attic": {"heat_flow_w": -20.0},
        "ground": {"heat_flow_w": 50.0}, "known_boundary_heat_flow_is_complete": False,
        "missing_or_incomplete_boundaries": ["ground_temperature"],
    }}}
    history = {}
    result = MODULE.update_daily_room_heat_loss(room_heat_loss, history, "2026-11-29", 10.0)
    daily = result["rooms"]["living"]["daily_envelope_heat_loss"]
    assert daily["outdoor_kwh"] == round(100 * 10 / 3_600_000, 6)
    assert daily["attic_kwh"] == 0.0
    assert daily["ground_kwh"] == round(50 * 10 / 3_600_000, 6)
    assert daily["coverage_complete"] is False
    assert daily["missing_or_incomplete_boundaries"] == ["ground_temperature"]


def test_daily_room_heat_loss_resets_on_local_date_change_and_skips_zero_elapsed():
    history = {"room_envelope_heat_loss_daily": {"date": "2026-11-28",
        "rooms": {"living": {"outdoor_kwh": 5.0}}}}
    room_heat_loss = {"rooms": {"living": {
        "outdoor": {"heat_flow_w": 100.0}, "attic": {"heat_flow_w": None},
        "ground": {"heat_flow_w": None}, "known_boundary_heat_flow_is_complete": False,
        "missing_or_incomplete_boundaries": ["attic", "ground"],
    }}}
    result = MODULE.update_daily_room_heat_loss(room_heat_loss, history, "2026-11-29", 0.0)
    assert result["rooms"]["living"]["daily_envelope_heat_loss"]["total_kwh"] == 0.0
    assert history["room_envelope_heat_loss_daily"]["date"] == "2026-11-29"



def test_boundary_coverage_requires_available_temperature_not_just_configured_ua():
    result = MODULE.build_room_boundary_heat_loss(
        {"hol_etaj": {"name": "Hol Etaj", "floor": "upstairs", "temperature": 22.0}},
        {"rooms": {"hol_etaj": {
            "conductance_by_boundary_w_per_k": {"outdoor": 2.0, "attic": 1.8849},
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 0,
        }}},
        5.0, None,
        {"status": "unavailable_missing_ground_temperature_sensor"},
    )["rooms"]["hol_etaj"]
    assert result["outdoor"]["heat_flow_w"] == 34.0
    assert result["attic"]["heat_flow_w"] is None
    assert result["known_boundary_heat_flow_w"] == 34.0
    assert result["known_boundary_heat_flow_is_complete"] is False
    assert result["missing_or_incomplete_boundaries"] == [
        "attic_temperature_or_room_temperature",
    ]


def test_room_heat_loss_exposes_per_surface_contributions_and_reconciles_total():
    inventory = {
        "rooms": {"baie_cada": {
            "conductance_by_boundary_w_per_k": {
                "outdoor": 2.9, "attic": 0.8784, "ground": 1.0,
            },
            "opaque_surface_counts": {"outdoor": 1},
            "window_record_count": 0,
        }},
        "surfaces": [
            {"id": "wall_a", "name": "External wall", "room_id": "baie_cada",
             "boundary": "outdoor", "area_m2": 10.0, "u_value_w_m2k": 0.2,
             "conductance_w_per_k": 2.0},
            {"id": "tavan_baie_cada_cs", "name": "Baie Cada attic ceiling",
             "room_id": "baie_cada", "boundary": "attic", "area_m2": 4.8,
             "u_value_w_m2k": 0.183, "conductance_w_per_k": 0.8784},
            {"id": "floor", "name": "Ground floor", "room_id": "baie_cada",
             "boundary": "ground", "area_m2": 10.0, "u_value_w_m2k": 0.1,
             "conductance_w_per_k": 1.0},
        ],
        "windows": [{
            "id": "window", "name": "Bathroom window", "room_id": "baie_cada",
            "gross_area_m2": 1.0, "whole_window_u_value_w_m2k": 0.9,
            "conductance_w_per_k": 0.9,
        }],
    }
    result = MODULE.build_room_boundary_heat_loss(
        {"baie_cada": {"name": "Baie Cada", "floor": "ground_floor", "temperature": 22.0}},
        inventory, 5.0, 15.0,
        {"status": "observed_ground_temperature_sensor",
         "estimated_ground_boundary_temperature_c": 12.0},
    )["rooms"]["baie_cada"]
    assert result["attic"]["heat_flow_w"] == 6.15
    assert result["surface_contribution_count"] == 4
    by_id = {item["id"]: item for item in result["surface_contributions"]}
    assert by_id["tavan_baie_cada_cs"]["area_m2"] == 4.8
    assert by_id["tavan_baie_cada_cs"]["conductance_w_per_k"] == 0.8784
    assert by_id["tavan_baie_cada_cs"]["temperature_difference_k"] == 7.0
    assert by_id["tavan_baie_cada_cs"]["heat_flow_w"] == 6.15
    assert result["surface_contribution_heat_flow_sum_w"] == 65.45


def test_house_envelope_heat_loss_aggregates_daily_weekly_monthly_and_season():
    history = {}
    room_heat_loss = {"rooms": {
        "living": {
            "outdoor": {"heat_flow_w": 100.0}, "attic": {"heat_flow_w": 0.0},
            "ground": {"heat_flow_w": 0.0}, "known_boundary_heat_flow_is_complete": True,
            "missing_or_incomplete_boundaries": [],
        },
        "bedroom": {
            "outdoor": {"heat_flow_w": 200.0}, "attic": {"heat_flow_w": 0.0},
            "ground": {"heat_flow_w": 0.0}, "known_boundary_heat_flow_is_complete": True,
            "missing_or_incomplete_boundaries": [],
        },
    }}
    # Each day integrates 300 W for one hour = 0.3 kWh house-wide.
    for day in ("2026-12-01", "2026-12-02", "2026-12-06"):
        MODULE.update_daily_room_heat_loss(room_heat_loss, history, day, 3600.0)
    house = room_heat_loss["house_total"]
    assert abs(house["periods"]["daily"]["total_kwh"] - 0.3) < 1e-6
    assert abs(house["periods"]["weekly"]["total_kwh"] - 0.9) < 1e-6
    assert abs(house["periods"]["monthly"]["total_kwh"] - 0.9) < 1e-6
    assert abs(house["periods"]["season"]["total_kwh"] - 0.9) < 1e-6
    assert abs(house["periods"]["daily"]["outdoor_kwh"] - 0.3) < 1e-6
    assert house["coverage"]["rooms_with_data"] == 2
    assert house["coverage"]["configured_rooms"] == 2


def test_house_total_includes_additional_building_level_heat_loss_without_room_double_counting():
    history = {}
    room_heat_loss = {"rooms": {"living": {
        "outdoor": {"heat_flow_w": 100.0},
        "attic": {"heat_flow_w": 0.0},
        "ground": {"heat_flow_w": 0.0},
        "known_boundary_heat_flow_is_complete": True,
        "missing_or_incomplete_boundaries": [],
    }}}
    additional = {"floors": {
        "ground_floor": {"surfaces": {
            "ground": {"heat_flow_w": 200.0},
            "outdoor": {"heat_flow_w": -50.0},
        }},
        "upstairs": {"surfaces": {
            "attic": {"heat_flow_w": 0.0},
        }},
    }}
    result = MODULE.update_daily_room_heat_loss(
        room_heat_loss, history, "2026-12-07", 3600.0, additional
    )
    period = result["house_total"]["periods"]["daily"]
    assert abs(period["room_total_kwh"] - 0.1) < 1e-6
    assert abs(period["building_level_kwh"] - 0.2) < 1e-6
    assert abs(period["total_kwh"] - 0.3) < 1e-6
    assert abs(period["building_level_ground_kwh"] - 0.2) < 1e-6
    assert period["building_level_outdoor_kwh"] == 0.0
    assert abs(period["ground_kwh"] - 0.2) < 1e-6
    assert abs(period["outdoor_kwh"] - 0.1) < 1e-6
    assert abs(additional["daily_heat_loss"]["total_kwh"] - 0.2) < 1e-6
