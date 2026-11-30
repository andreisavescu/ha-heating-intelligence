from custom_components.heating_intelligence.occupancy_gain_learning import build_occupancy_gain_model


def _answer(event_id, room_id, timestamp, answer):
    return {
        "answer": answer,
        "event": {"event_id": event_id, "room_id": room_id, "timestamp": timestamp},
    }


def test_occupancy_gain_compares_confirmed_occupied_and_empty_residuals():
    answers = {}
    residuals = []
    for index in range(3):
        occupied_time = f"2026-11-20T{10 + index:02d}:00:00+00:00"
        empty_time = f"2026-11-21T{10 + index:02d}:00:00+00:00"
        answers[f"o{index}"] = _answer(f"o{index}", "living", occupied_time, "occupied")
        answers[f"e{index}"] = _answer(f"e{index}", "living", empty_time, "unoccupied")
        residuals.extend([
            {"timestamp": occupied_time, "net_unattributed_residual_w": 110 + index, "solar_irradiance_w_m2": 0},
            {"timestamp": empty_time, "net_unattributed_residual_w": 35 + index, "solar_irradiance_w_m2": 0},
        ])

    result = build_occupancy_gain_model(
        answers,
        {"rooms": {"living": {"coasting_residual_samples": residuals}}},
    )
    room = result["rooms"]["living"]
    assert room["status"] == "exploratory_occupancy_association_available"
    assert room["occupied_comparison_count"] == 3
    assert room["unoccupied_comparison_count"] == 3
    assert room["occupancy_associated_residual_difference_w"] == 75
    assert room["estimated_human_heat_w_per_person"] is None
    assert result["solver_input_enabled"] is False


def test_occupancy_gain_waits_for_both_classes():
    answers = {
        "o1": _answer("o1", "bedroom", "2026-11-20T10:00:00+00:00", "occupied"),
    }
    result = build_occupancy_gain_model(answers, {"rooms": {}})
    room = result["rooms"]["bedroom"]
    assert room["occupancy_associated_residual_difference_w"] is None
    assert room["status"] == "collecting_confirmed_occupied_and_empty_comparisons"


def test_occupancy_gain_ignores_unsure_labels_and_unmatched_residuals():
    answers = {
        "u1": _answer("u1", "living", "2026-11-20T10:00:00+00:00", "unsure"),
        "o1": _answer("o1", "living", "2026-11-20T14:00:00+00:00", "occupied"),
    }
    result = build_occupancy_gain_model(answers, {"rooms": {"living": {"coasting_residual_samples": [
        {"timestamp": "2026-11-20T10:00:00+00:00", "net_unattributed_residual_w": 50},
    ]}}})
    room = result["rooms"]["living"]
    assert room["occupied_comparison_count"] == 0
    assert room["unoccupied_comparison_count"] == 0
    assert result["human_heat_w_per_person_identified"] is False
