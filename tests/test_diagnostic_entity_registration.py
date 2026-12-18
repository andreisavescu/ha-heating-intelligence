"""Tests that obsolete Recorder-heavy diagnostic entities stay retired."""
import ast
from pathlib import Path

ROOT = Path(__file__).parents[1]
SENSOR = ROOT / "custom_components" / "heating_intelligence" / "sensor.py"
INIT = ROOT / "custom_components" / "heating_intelligence" / "__init__.py"


def test_live_entity_setup_excludes_offline_identification_payload_sensors():
    tree = ast.parse(SENSOR.read_text(encoding="utf-8"))
    setup = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_setup_entry"
    )
    assignment = next(
        node for node in setup.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "entities" for target in node.targets)
    )
    registered = {
        node.func.id for node in assignment.value.elts
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    retired = {
        "PhysicalModelSummarySensor",
        "PhysicalModelExperimentsSensor",
        "PhysicalModelExperimentsMultizoneSensor",
        "PhysicalModelExperimentsMultizonePart2Sensor",
        "PhysicalModelExperimentsDiagnosticsSensor",
        "PhysicalModelExperimentsDatasetSensor",
        "PhysicalModelExperimentsExclusionsSensor",
        "PhysicalModelSimulationAuditSensor",
        "Stage3ThermalCapacitySensor",
        "Stage6GainModelSensor",
    }
    assert registered.isdisjoint(retired)
    assert "Stage5UfhSlabModelSensor" in registered


def test_setup_removes_previously_registered_retired_entity_ids():
    source = INIT.read_text(encoding="utf-8")
    for unique_id in (
        "physical_model_summary",
        "physical_model_experiments",
        "physical_model_experiments_multizone",
        "physical_model_experiments_multizone_part_2",
        "physical_model_experiments_diagnostics",
        "physical_model_experiments_dataset",
        "physical_model_experiments_exclusions",
        "physical_model_simulation_audit",
        "stage3_thermal_capacity",
        "stage6_gain_model",
    ):
        assert f'"{ "{DOMAIN}" }_{unique_id}"' in source or f'{{DOMAIN}}_{unique_id}' in source
