from custom_components.heating_intelligence.envelope_conductance import build_envelope_conductance


def test_surface_conductance_is_area_times_u_value_and_boundary_separated():
    result = build_envelope_conductance({
        "rooms": [{"id": "bedroom"}],
        "envelope_surfaces": [
            {"id": "wall", "name": "External wall", "room_id": "bedroom",
             "boundary": "outdoor", "area_m2": 10, "u_value_w_m2k": 0.2},
            {"id": "ceiling", "name": "Attic floor", "room_id": "bedroom",
             "boundary": "attic", "area_m2": 12, "u_value_w_m2k": 0.18},
        ],
    })
    room = result["rooms"]["bedroom"]
    assert room["conductance_by_boundary_w_per_k"]["outdoor"] == 2.0
    assert room["conductance_by_boundary_w_per_k"]["attic"] == 2.16
    assert room["known_conductance_w_per_k"] == 4.16


def test_window_requires_frame_area_and_whole_window_uw():
    result = build_envelope_conductance({
        "rooms": [{"id": "living"}],
        "windows": [{"id": "w", "room_id": "living", "glass_area_m2": 2,
                     "frame_area_m2": 0.4, "whole_window_u_value_w_m2k": 0.9}],
    })
    assert result["rooms"]["living"]["conductance_by_boundary_w_per_k"]["outdoor"] == 2.16
    missing = build_envelope_conductance({
        "rooms": [{"id": "living"}],
        "windows": [{"id": "w", "room_id": "living", "glass_area_m2": 2,
                     "whole_window_u_value_w_m2k": 0.9}],
    })
    assert missing["known_surface_count"] == 0
    assert missing["windows"] == []
    assert missing["incomplete_records"] == ["w"]


def test_unknown_u_value_is_not_inferred_and_adjacent_space_is_separate():
    result = build_envelope_conductance({
        "rooms": [{"id": "room"}],
        "envelope_surfaces": [
            {"id": "unknown", "name": "Unknown wall", "room_id": "room",
             "boundary": "outdoor", "area_m2": 10},
            {"id": "shared", "name": "Shared wall", "room_id": "room",
             "boundary": "adjacent_heated", "area_m2": 8, "u_value_w_m2k": 0.5},
        ],
    })
    assert result["rooms"]["room"]["conductance_by_boundary_w_per_k"]["outdoor"] is None
    assert result["rooms"]["room"]["conductance_by_boundary_w_per_k"]["adjacent_heated"] == 4.0
    assert result["incomplete_records"] == ["Unknown wall"]


def test_building_scale_surface_assigned_to_small_room_is_flagged_and_excluded():
    result = build_envelope_conductance({
        "rooms": [{"id": "bedroom", "area_m2": 11.2}],
        "envelope_surfaces": [{
            "id": "whole_house_walls", "name": "Exterior walls",
            "room_id": "bedroom", "boundary": "outdoor",
            "area_m2": 173.21, "u_value_w_m2k": 0.196,
        }],
    })
    assert result["status"] == "review_required"
    assert result["rooms"]["bedroom"]["conductance_by_boundary_w_per_k"]["outdoor"] is None
    assert result["suspect_records"][0]["status"] == "likely_building_level_surface_assigned_to_room"



def test_building_level_attic_surface_can_be_intentionally_allocated_to_room():
    result = build_envelope_conductance({
        "rooms": [{"id": "baie_cada", "area_m2": 8.97}],
        "envelope_surfaces": [{
            "id": "attic_hall_stairs", "name": "Hallway and staircase attic ceiling",
            "room_id": "baie_cada", "boundary": "attic", "area_m2": 15.1,
            "u_value_w_m2k": 0.183, "allocation_scope": "building_level",
        }],
    })
    room = result["rooms"]["baie_cada"]
    assert room["conductance_by_boundary_w_per_k"]["attic"] == 2.7633
    assert result["suspect_records"] == []
    assert result["surfaces"][0]["allocation_scope"] == "building_level"



def test_absolute_anchor_includes_complete_window_only_outdoor_ua():
    from custom_components.heating_intelligence.envelope_conductance import (
        build_absolute_anchor_rooms,
    )

    inventory = build_envelope_conductance({
        "rooms": [{"id": "living"}],
        "windows": [{
            "id": "living_window", "room_id": "living",
            "glass_area_m2": 2.0, "frame_area_m2": 0.4,
            "whole_window_u_value_w_m2k": 0.9,
        }],
    })
    anchored = build_absolute_anchor_rooms(
        [{"id": "living", "name": "Living"}], inventory,
    )
    assert anchored[0]["envelope_conductance_w_per_k"] == 2.16
    assert anchored[0]["envelope_anchor_source"] == (
        "explicit_outdoor_opaque_surfaces_and_or_complete_windows"
    )


def test_absolute_anchor_excludes_non_outdoor_and_incomplete_records():
    from custom_components.heating_intelligence.envelope_conductance import (
        build_absolute_anchor_rooms,
    )

    inventory = build_envelope_conductance({
        "rooms": [{"id": "room"}],
        "envelope_surfaces": [{
            "id": "attic", "room_id": "room", "boundary": "attic",
            "area_m2": 10, "u_value_w_m2k": 0.2,
        }],
        "windows": [{
            "id": "incomplete_window", "room_id": "room",
            "glass_area_m2": 2, "whole_window_u_value_w_m2k": 0.9,
        }],
    })
    anchored = build_absolute_anchor_rooms([{"id": "room"}], inventory)
    assert anchored[0]["envelope_conductance_w_per_k"] is None
    assert anchored[0]["envelope_anchor_source"] == "withheld_no_complete_outdoor_UA"


def test_partial_outdoor_surface_inventory_cannot_be_used_as_absolute_anchor():
    from custom_components.heating_intelligence.envelope_conductance import (
        build_absolute_anchor_rooms,
    )

    inventory = build_envelope_conductance({
        "rooms": [{"id": "bedroom", "area_m2": 12.0}],
        "envelope_surfaces": [
            {"id": "valid_wall", "room_id": "bedroom", "boundary": "outdoor",
             "area_m2": 10.0, "u_value_w_m2k": 0.2},
            {"id": "missing_u_wall", "room_id": "bedroom", "boundary": "outdoor",
             "area_m2": 4.0},
        ],
    })
    room_inventory = inventory["rooms"]["bedroom"]
    assert room_inventory["conductance_by_boundary_w_per_k"]["outdoor"] == 2.0
    assert room_inventory["anchor_complete"] is False
    anchored = build_absolute_anchor_rooms([{"id": "bedroom"}], inventory)
    assert anchored[0]["envelope_conductance_w_per_k"] is None
    assert anchored[0]["envelope_anchor_source"] == "withheld_incomplete_outdoor_surface_inventory"


def test_legacy_hol_etaj_staircase_attic_ceiling_is_intentionally_allocated():
    result = build_envelope_conductance({
        "rooms": [{"id": "hol_etaj", "area_m2": 4.17}],
        "envelope_surfaces": [{
            "id": "tavan_hol_cs", "name": "Tavan hol+CS",
            "room_id": "hol_etaj", "boundary": "attic",
            "area_m2": 10.30, "u_value_w_m2k": 0.183,
        }],
    })
    room = result["rooms"]["hol_etaj"]
    assert room["conductance_by_boundary_w_per_k"]["attic"] == 1.8849
    assert room["boundary_surface_counts"]["attic"] == 1
    assert result["suspect_records"] == []
    assert result["surfaces"][0]["allocation_scope"] == "building_level"
    assert result["surfaces"][0]["allocation_scope_source"] == "user_confirmed_legacy_override"
    assert result["intentional_allocation_overrides"] == [{
        "id": "tavan_hol_cs", "room_id": "hol_etaj", "boundary": "attic",
        "allocation_scope": "building_level", "source": "user_confirmed_legacy_override",
    }]


def test_legacy_hol_etaj_override_takes_precedence_over_saved_room_scope_and_reaches_heat_flow():
    from custom_components.heating_intelligence.room_heat_loss import (
        build_room_boundary_heat_loss,
    )

    inventory = build_envelope_conductance({
        "rooms": [{"id": "hol_etaj", "area_m2": 4.17}],
        "envelope_surfaces": [{
            "id": "tavan_hol_cs", "name": "Tavan hol+CS",
            "room_id": "hol_etaj", "boundary": "attic",
            "area_m2": 10.30, "u_value_w_m2k": 0.183,
            # This is the persisted value from older installations.
            "allocation_scope": "room",
        }],
    })

    surface = inventory["surfaces"][0]
    assert surface["allocation_scope"] == "building_level"
    assert surface["allocation_scope_source"] == "user_confirmed_legacy_override"
    assert surface["conductance_w_per_k"] == 1.8849
    assert inventory["rooms"]["hol_etaj"]["conductance_by_boundary_w_per_k"]["attic"] == 1.8849
    assert inventory["suspect_records"] == []

    heat_flow = build_room_boundary_heat_loss(
        rooms={
            "hol_etaj": {
                "name": "Hol Etaj", "floor": "upstairs", "temperature": 22.0,
            },
        },
        envelope_audit=inventory,
        outdoor_temperature_c=5.0,
        attic_temperature_c=15.0,
        ground_temperature_model={"status": "unavailable_missing_ground_temperature_sensor"},
    )
    assert heat_flow["rooms"]["hol_etaj"]["attic"]["conductance_w_per_k"] == 1.8849
    assert heat_flow["rooms"]["hol_etaj"]["attic"]["heat_flow_w"] == 13.19



def test_baie_cada_and_hol_etaj_have_separate_attic_ceiling_allocations():
    """The hallway/staircase ceiling must not be double-counted in Baie Cada."""
    result = build_envelope_conductance({
        "rooms": [
            {"id": "baie_cada", "area_m2": 8.97},
            {"id": "hol_etaj", "area_m2": 4.17},
        ],
        "envelope_surfaces": [
            {
                "id": "tavan_baie_cada_cs", "name": "Baie Cada attic ceiling",
                "room_id": "baie_cada", "boundary": "attic",
                "area_m2": 4.80, "u_value_w_m2k": 0.183,
                # Existing installations may still persist the old default.
                "allocation_scope": "room",
            },
            {
                "id": "tavan_hol_cs", "name": "Upstairs hall + staircase attic ceiling",
                "room_id": "hol_etaj", "boundary": "attic",
                "area_m2": 10.30, "u_value_w_m2k": 0.183,
                "allocation_scope": "room",
            },
        ],
    })

    baie_cada = result["rooms"]["baie_cada"]
    hol_etaj = result["rooms"]["hol_etaj"]
    assert baie_cada["conductance_by_boundary_w_per_k"]["attic"] == 0.8784
    assert hol_etaj["conductance_by_boundary_w_per_k"]["attic"] == 1.8849
    assert baie_cada["boundary_surface_counts"]["attic"] == 1
    assert hol_etaj["boundary_surface_counts"]["attic"] == 1
    assert {surface["id"]: surface["room_id"] for surface in result["surfaces"]} == {
        "tavan_baie_cada_cs": "baie_cada",
        "tavan_hol_cs": "hol_etaj",
    }
    assert result["suspect_records"] == []
    assert [
        (surface["id"], surface["area_m2"], surface["allocation_scope_source"])
        for surface in result["surfaces"]
    ] == [
        ("tavan_baie_cada_cs", 4.80, "configured"),
        ("tavan_hol_cs", 10.30, "user_confirmed_legacy_override"),
    ]



def test_complete_material_layers_derive_surface_u_value_and_override_manual_value():
    result = build_envelope_conductance({
        "rooms": [{"id": "bedroom", "area_m2": 12}],
        "envelope_surfaces": [{
            "id": "external_wall", "name": "External wall", "room_id": "bedroom",
            "boundary": "outdoor", "area_m2": 10, "u_value_w_m2k": 0.196,
        }],
        "envelope_layers": [
            {"id": "brick", "surface_id": "external_wall", "material": "cemacon_evoceramic_24_lm",
             "thickness_mm": 250, "conductivity_w_mk": 0.30,
             "density_kg_m3": 740, "specific_heat_j_kgk": 840},
            {"id": "eps", "surface_id": "external_wall", "material": "eps_80",
             "thickness_mm": 150, "conductivity_w_mk": 0.038,
             "density_kg_m3": 20, "specific_heat_j_kgk": 1450},
        ],
    })
    surface = result["surfaces"][0]
    expected_u = round(1 / (0.13 + 0.04 + 0.25 / 0.30 + 0.15 / 0.038), 5)
    assert surface["u_value_w_m2k"] == expected_u
    assert surface["manual_u_value_w_m2k"] == 0.196
    assert surface["u_value_source"] == "material_layer_assembly"
    assert surface["conductance_w_per_k"] == round(10 * expected_u, 4)
    assert result["rooms"]["bedroom"]["conductance_by_boundary_w_per_k"]["outdoor"] == round(10 * expected_u, 4)


def test_incomplete_material_stack_falls_back_to_explicit_manual_u_value():
    result = build_envelope_conductance({
        "rooms": [{"id": "room"}],
        "envelope_surfaces": [{
            "id": "wall", "room_id": "room", "boundary": "outdoor",
            "area_m2": 10, "u_value_w_m2k": 0.196,
        }],
        "envelope_layers": [{
            "id": "eps", "surface_id": "wall",
            "thickness_mm": 150, "density_kg_m3": 20,
            "specific_heat_j_kgk": 1450,
        }],
    })
    surface = result["surfaces"][0]
    assert surface["u_value_w_m2k"] == 0.196
    assert surface["calculated_u_value_w_m2k"] is None
    assert surface["u_value_source"] == "manual_surface_value"
