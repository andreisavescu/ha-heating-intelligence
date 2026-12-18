"""Tests for bounded offline calibrated-model payload parsing."""
import json

import pytest

from custom_components.heating_intelligence.model_import import (
    MAX_CALIBRATED_MODEL_BYTES,
    validate_calibrated_model_payload,
)


def fit(status="holdout_better_than_persistence", stability="relatively_stable"):
    return {
        "status": status,
        "normalized_rates_per_hour": {"envelope": 0.012, "room:hall": 0.004},
        "coefficient_uncertainty": {
            "envelope": {"stability": stability, "median_1_per_hour": 0.011},
            "room:hall": {"stability": stability, "median_1_per_hour": 0.004},
        },
        "predictor_matrix_rank": 2,
        "predictor_condition_number": 4.2,
        "intercept_c_per_hour": 0.001,
        "training_r_squared": 0.72,
        "holdout_mae_c": 0.08,
        "persistence_baseline_mae_c": 0.11,
        "training_intervals": 60,
        "holdout_intervals": 25,
    }


def artifact():
    return {
        "format": "heating_intelligence_calibrated_model",
        "format_version": 1,
        "created_at": "2026-12-18T10:00:00+00:00",
        "identification": {
            "multizone_response": {
                "rooms": {"living": fit(), "unconfigured": fit()},
            },
        },
    }


def test_import_accepts_only_configured_validated_room_fits():
    state = validate_calibrated_model_payload(
        json.dumps(artifact()).encode(), {"living"}
    )
    assert state["source"] == "offline_calibrated_model_artifact"
    assert list(state["accepted"]) == ["living"]
    assert state["physical_simulation_eligible"] is False


@pytest.mark.parametrize("payload", [b"", b"not-json", b"[]"])
def test_import_rejects_empty_malformed_or_non_object_payload(payload):
    with pytest.raises(ValueError):
        validate_calibrated_model_payload(payload, {"living"})


def test_import_rejects_payload_over_size_limit():
    with pytest.raises(ValueError, match="5 MiB"):
        validate_calibrated_model_payload(
            b" " * (MAX_CALIBRATED_MODEL_BYTES + 1), {"living"}
        )


def test_import_preserves_previous_accepted_learning():
    previous = validate_calibrated_model_payload(
        json.dumps(artifact()).encode(), {"living"}
    )
    updated_artifact = artifact()
    updated_artifact["identification"]["multizone_response"]["rooms"]["living"][
        "status"
    ] = "holdout_not_better_than_persistence"
    imported = validate_calibrated_model_payload(
        json.dumps(updated_artifact).encode(),
        {"living"},
        previous=previous,
    )
    assert imported["accepted"] == previous["accepted"]
    assert imported["version"] == previous["version"]
    assert imported["last_rejected_rooms"]["living"] == [
        "chronological_holdout_not_better_than_persistence"
    ]
