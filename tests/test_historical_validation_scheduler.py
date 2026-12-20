"""Regression tests for coordinator scheduling and performance diagnostics."""

import ast
from pathlib import Path


COORDINATOR = (
    Path(__file__).parents[1]
    / "custom_components"
    / "heating_intelligence"
    / "coordinator.py"
)


def _method(tree, method_name):
    coordinator = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "HeatingIntelligenceCoordinator"
    )
    return next(
        node for node in coordinator.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == method_name
    )


def test_recorder_history_is_not_scheduled_by_live_coordinator():
    tree = ast.parse(COORDINATOR.read_text(encoding='utf-8'))
    method = _method(tree, '_async_update_data')
    source = ast.unparse(method)
    assert '_schedule_historical_validation' not in source
    assert '_async_refresh_historical_validation' not in source

def test_recorder_refresh_remains_manual_offline_work_only():
    tree = ast.parse(COORDINATOR.read_text(encoding='utf-8'))
    method = _method(tree, '_async_update_data')
    assert not any(
        isinstance(node, ast.Call)
        and ast.unparse(node.func).endswith('get_significant_states')
        for node in ast.walk(method)
    )

def test_coordinator_logs_named_stage_durations_for_slow_updates():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(tree, "_async_update_data")
    source = ast.unparse(method)
    expected_stages = {
        "room_snapshots_and_room_models",
        "weather_and_floor_analysis",
        "thermal_learning_and_house_assessment",
        "envelope_audits_and_energy_history",
        "advanced_diagnostics",
        "boiler_energy_and_ufh_slab_model",
        
        "audits_and_energy_allocation",
        "dashboard_snapshot_materialization",
    }
    assert expected_stages <= set(
        node.value
        for node in ast.walk(method)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
    )
    assert "slow_stages[:5]" in source
    assert "stages=%s" in source


def test_room_analytics_and_dashboard_materialization_run_in_executor():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    live_update = _method(tree, "_async_update_data")
    dispatches = [
        call for call in ast.walk(live_update)
        if isinstance(call, ast.Call)
        and ast.unparse(call.func).endswith("async_add_executor_job")
    ]
    # Both jobs are wrapped so executor queue wait and worker time can
    # be measured independently. The wrapped callable is the second argument.
    assert any(
        len(call.args) >= 2 and isinstance(call.args[0], ast.Name)
        and call.args[0].id == "_run_timed_executor_call"
        and isinstance(call.args[1], ast.Name)
        and call.args[1].id == "_build_room_analytics"
        for call in dispatches
    )
    assert any(
        len(call.args) >= 2 and isinstance(call.args[0], ast.Name)
        and call.args[0].id == "_run_timed_executor_call"
        and isinstance(call.args[1], ast.Name)
        and call.args[1].id == "_build_overview_attributes"
        for call in dispatches
    )

    worker = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_build_room_analytics"
    )
    for function_name in ("room_statistics", "thermal_statistics", "build_room_thermal_model"):
        assert any(
            isinstance(node, ast.Call)
            and ast.unparse(node.func).endswith(function_name)
            for node in ast.walk(worker)
        )


def test_historical_recorder_identification_is_not_part_of_live_coordinator():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    coordinator = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "HeatingIntelligenceCoordinator"
    )
    method_names = {
        node.name for node in coordinator.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "_async_recorder_history_summary" not in method_names
    assert "_apply_physical_model_experiments" not in method_names
    assert "_async_refresh_historical_validation" not in method_names

    live_update = _method(tree, "_async_update_data")
    source = ast.unparse(live_update)
    assert "offline_identification_required" in source
    assert "build_validated_learning_state" not in source
