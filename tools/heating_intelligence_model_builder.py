#!/usr/bin/env python3
"""Offline Heating Intelligence model builder.

Usage:
  python tools/heating_intelligence_model_builder.py export.zip --output calibrated_model.json

This tool deliberately runs outside Home Assistant. It consumes an export,
performs historical identification and writes a versioned parameter artifact.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path


# Independent semantic versions: JSON shape, identification model, and builder.
# Increment model version when identification assumptions/parameter semantics change.
OFFLINE_MODEL_VERSION = "0.1.0"
OFFLINE_BUILDER_VERSION = "0.1.0"


def _load_package(package_dir: Path):
    """Load pure integration modules without importing Home Assistant setup."""
    package_name = "heating_intelligence_offline"
    spec = importlib.util.spec_from_file_location(
        package_name,
        package_dir / "__init__.py",
        submodule_search_locations=[str(package_dir)],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = module
    # The integration __init__ imports Home Assistant; use a namespace package
    # instead so the pure numerical modules can be loaded on a normal computer.
    module.__path__ = [str(package_dir)]
    module.__package__ = package_name
    sys.modules[package_name] = module
    return package_name


def _number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _last_numeric(history, entity_id):
    if not entity_id:
        return None
    rows = history.get(entity_id, [])
    for row in reversed(rows):
        value = _number(row.get("state"))
        if value is not None:
            return value
    return None


def build(export_path: Path, package_dir: Path) -> dict:
    package = _load_package(package_dir)
    with zipfile.ZipFile(export_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        config = json.loads(archive.read("configuration.json"))
        history = json.loads(archive.read("recorder_history.json"))
        assessment = (
            json.loads(archive.read("assessment_model.json"))
            if "assessment_model.json" in archive.namelist() else {}
        )

    if manifest.get("format") != "heating_intelligence_model_export":
        raise ValueError("Unsupported export archive format")
    options = config.get("options") or {}
    rooms = config.get("rooms_for_identification") or options.get("rooms") or []
    channels = config.get("channels") or {}
    if not rooms:
        raise ValueError("The export contains no configured rooms")

    hv = __import__(package + ".history_validation", fromlist=["x"])
    envelope_module = __import__(package + ".envelope_conductance", fromlist=["x"])
    absolute_module = __import__(package + ".absolute_thermal_identification", fromlist=["x"])
    capacity_module = __import__(package + ".stage3_thermal_capacity", fromlist=["x"])
    gain_module = __import__(package + ".stage6_gain_model", fromlist=["x"])

    start = datetime.fromisoformat(manifest["history_start"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(manifest["history_end"].replace("Z", "+00:00"))
    dataset = hv.build_recorder_event_calibration_dataset(
        history, rooms, channels, start, end, max_age_minutes=90, include_samples=True
    )
    samples = dataset.pop("samples", [])
    envelope = envelope_module.build_envelope_conductance(options)
    anchors = envelope_module.build_absolute_anchor_rooms(rooms, envelope)
    ground_temp = _last_numeric(history, channels.get("ground_temperature"))
    if ground_temp is None:
        ground_temp = _last_numeric(history, channels.get("attic_temperature"))
    if ground_temp is None:
        ground_temp = 12.0

    response = hv.build_multizone_response_identification(
        samples,
        rooms,
        interval_minutes=30,
        train_fraction=0.7,
        require_ac_power=bool(channels.get("ac_power")),
        require_boiler_burner_off=False,
        require_boiler_modulation_zero=False,
        max_age_minutes=90,
        max_interval_minutes=120,
        room_connections=(options.get("house_assessment") or {}).get("room_connections", []),
        post_demand_off_holdoff_hours=6.0,
        ground_temperature_c=ground_temp,
        boundary_conductances_by_room={
            room_id: room.get("conductance_by_boundary_w_per_k") or {}
            for room_id, room in (envelope.get("rooms") or {}).items()
        },
    )
    absolute = absolute_module.identify_absolute_room_parameters(response, anchors)
    capacity = capacity_module.build_stage3_thermal_capacity(response, anchors, envelope)
    live_snapshot = (assessment.get("snapshot") or {})
    live_stage5 = live_snapshot.get("stage5_ufh_slab_model") or {}
    # Stage 6 is recalculated offline from the exported historical samples.
    # The live Stage 5 slab model is retained as its physical-prior/heat-delivery
    # context; its estimated values are not promoted to measurements.
    gain = gain_module.build_stage6_gain_model(
        samples,
        anchors,
        absolute,
        stage5_model=live_stage5,
        require_ac_power=bool(channels.get("ac_power")),
        max_age_minutes=90.0,
        require_boiler_burner_off=False,
        require_boiler_modulation_zero=False,
    )

    return {
        "format": "heating_intelligence_calibrated_model",
        "format_version": 1,
        "model_version": OFFLINE_MODEL_VERSION,
        "builder_version": OFFLINE_BUILDER_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_export": {
            "format_version": manifest.get("format_version"),
            "created_at": manifest.get("created_at"),
            "history_start": manifest.get("history_start"),
            "history_end": manifest.get("history_end"),
            "history_days": manifest.get("history_days"),
            "entity_count": manifest.get("entity_count"),
            "sample_count": manifest.get("sample_count"),
        },
        "identification": {
            "dataset": dataset,
            "multizone_response": response,
            "absolute_room_parameters": absolute,
            "room_thermal_capacity": capacity,
            "envelope_conductance": envelope,
            "ufh_slab_model_live_snapshot": live_stage5,
            "gain_model_offline_identification": gain,
        },
        "runtime_parameters": {
            "room_parameters": absolute.get("rooms", {}),
            "room_capacity": capacity.get("rooms", {}),
            "envelope_rooms": envelope.get("rooms", {}),
            "ufh_slab_rooms": live_stage5.get("rooms", {}),
            "ufh_slab_floors": live_stage5.get("floors", {}),
            "gain_model_rooms": gain.get("rooms", {}),
        },
        "limitations": [
            "Normalized response coefficients are not independently measured conductances.",
            "Absolute room capacities remain conditional on the configured envelope anchors and fit quality.",
            "Stage 6 residual gains are recalculated offline; residual heat is not uniquely attributable to solar or internal gains.",
            "The Stage 5 slab model is exported as a live physical-prior/diagnostic snapshot; it is not independently re-fitted by this builder.",
            "UFH room heat delivery still requires independent heat-output measurement for physical calibration.",
            "Review the identification status and per-room quality before importing this artifact.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="Heating Intelligence model-export ZIP")
    parser.add_argument("--output", type=Path, default=Path("calibrated_model.json"))
    parser.add_argument(
        "--integration-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "custom_components" / "heating_intelligence",
    )
    args = parser.parse_args()
    result = build(args.export, args.integration_dir)
    args.output.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output),
        "model_version": result["model_version"],
        "builder_version": result["builder_version"],
        "status": result["identification"]["multizone_response"].get("status"),
        "rooms_identified": result["identification"]["absolute_room_parameters"].get("rooms_identified"),
        "rooms_configured": len(result["runtime_parameters"]["room_parameters"]),
    }, indent=2))


if __name__ == "__main__":
    main()
