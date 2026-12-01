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


def test_historical_validation_scheduler_is_home_assistant_callback():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(tree, "_schedule_historical_validation_on_loop")
    assert any(
        isinstance(decorator, ast.Name) and decorator.id == "callback"
        for decorator in method.decorator_list
    )


def test_historical_validation_scheduler_starts_task_only_after_cache_check():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(tree, "_schedule_historical_validation_on_loop")
    source = ast.unparse(method)
    assert "self.hass.async_create_task" in source
    assert "self._historical_validation_armed" in source
    assert "not fresh" in source
    assert "self._historical_validation_task is None" in source


def test_coordinator_logs_named_stage_durations_for_slow_updates():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(tree, "_async_update_data")
    source = ast.unparse(method)
    expected_stages = {
        "room_snapshots_and_room_models",
        "weather_and_floor_analysis",
        "thermal_learning_and_house_assessment",
        "envelope_audits_and_energy_history",
        "advanced_diagnostics_and_predictions",
        "boiler_energy_and_ufh_slab_model",
        "multi_zone_model",
        "audits_and_energy_allocation",
        "physical_model_experiments",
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
    assert any(
        call.args and isinstance(call.args[0], ast.Name)
        and call.args[0].id == "_build_room_analytics"
        for call in dispatches
    )
    assert any(
        call.args and isinstance(call.args[0], ast.Name)
        and call.args[0].id == "_build_overview_attributes"
        for call in dispatches
    )
    for function_name in (
        "room_statistics", "thermal_statistics", "build_room_thermal_model",
        "_build_overview_attributes",
    ):
        assert not any(
            isinstance(node, ast.Call)
            and ast.unparse(node.func).endswith(function_name)
            for node in ast.walk(live_update)
        ), f"{function_name} must not run synchronously in the coordinator"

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


def test_physical_model_experiments_copy_config_entry_options_safely():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    coordinator = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "HeatingIntelligenceCoordinator"
    )
    method = next(
        node for node in coordinator.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "_async_apply_physical_model_experiments"
    )
    source = ast.unparse(method)
    assert "options = dict(self.entry.options)" in source
    assert "copy.deepcopy(self.entry.options)" not in source
