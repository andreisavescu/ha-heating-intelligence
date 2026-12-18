"""Tests for the offline Heating Intelligence model builder."""
import importlib.util
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "hi_offline_builder",
    ROOT / "tools" / "heating_intelligence_model_builder.py",
)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


def test_builder_creates_versioned_artifact_from_export(tmp_path):
    export_path = tmp_path / "export.zip"
    config = {
        "options": {
            "rooms": [{"id": "living", "name": "Living", "area_m2": 30}],
            "envelope_surfaces": [],
            "windows": [],
            "house_assessment": {"room_connections": []},
        },
        "rooms_for_identification": [
            {"id": "living", "name": "Living", "area_m2": 30,
             "temperature_entity": "sensor.living_temperature",
             "demand_entity": "binary_sensor.living_demand",
             "window_entity": None},
        ],
        "channels": {},
    }
    manifest = {
        "format": "heating_intelligence_model_export",
        "format_version": 1,
        "created_at": "2026-12-01T00:00:00+00:00",
        "history_start": "2026-11-01T00:00:00+00:00",
        "history_end": "2026-12-01T00:00:00+00:00",
        "history_days": 30,
        "entity_count": 2,
        "sample_count": 0,
    }
    with zipfile.ZipFile(export_path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("configuration.json", json.dumps(config))
        archive.writestr("recorder_history.json", json.dumps({}))

    result = BUILDER.build(
        export_path,
        ROOT / "custom_components" / "heating_intelligence",
    )
    assert result["format"] == "heating_intelligence_calibrated_model"
    assert result["format_version"] == 1
    assert result["identification"]["multizone_response"]["status"] in {
        "insufficient_zones", "insufficient_history", "insufficient_data",
        "insufficient_clean_cooling_history", "insufficient_excitation",
        "insufficient_train_or_holdout_history",
    } or result["identification"]["multizone_response"].get("rooms") == {}
    assert "room_parameters" in result["runtime_parameters"]
    assert result["validated_learning"]["physical_simulation_eligible"] is False
    assert result["validated_learning"]["accepted_room_count"] == 0


def test_builder_rejects_unrecognized_export(tmp_path):
    export_path = tmp_path / "bad.zip"
    with zipfile.ZipFile(export_path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": "other"}))
        archive.writestr("configuration.json", "{}")
        archive.writestr("recorder_history.json", "{}")
    try:
        BUILDER.build(export_path, ROOT / "custom_components" / "heating_intelligence")
    except ValueError as err:
        assert "Unsupported export" in str(err)
    else:
        raise AssertionError("Expected unsupported export to be rejected")
