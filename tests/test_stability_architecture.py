"""Regression guards for the live/offline Heating Intelligence boundary."""
import ast
from pathlib import Path

ROOT = Path(__file__).parents[1]
COORDINATOR = ROOT / "custom_components" / "heating_intelligence" / "coordinator.py"
SENSOR = ROOT / "custom_components" / "heating_intelligence" / "sensor.py"
INTEGRATION = ROOT / "custom_components" / "heating_intelligence" / "__init__.py"
OFFLINE_BUILDER = ROOT / "tools" / "heating_intelligence_model_builder.py"


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _class_method(tree: ast.Module, class_name: str, method_name: str):
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    return next(
        node for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == method_name
    )


def _module_function(tree: ast.Module, name: str):
    return next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [
        child for child in ast.walk(node)
        if isinstance(child, ast.Call) and ast.unparse(child.func).endswith(name)
    ]


def test_live_coordinator_has_no_recorder_history_or_physical_identification_pipeline():
    tree = _tree(COORDINATOR)
    coordinator = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "HeatingIntelligenceCoordinator")
    methods = {
        node.name for node in coordinator.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "_async_recorder_history_summary" not in methods
    assert "_apply_physical_model_experiments" not in methods
    assert "_async_refresh_historical_validation" not in methods
    source = COORDINATOR.read_text(encoding="utf-8")
    assert "get_significant_states" not in source
    assert "build_multizone_response_identification" not in source
    live_update = _class_method(tree, "HeatingIntelligenceCoordinator", "_async_update_data")
    assert "offline_identification_required" in ast.unparse(live_update)


def test_offline_builder_owns_multizone_and_gain_identification():
    tree = _tree(OFFLINE_BUILDER)
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert any(name.endswith("build_multizone_response_identification") for name in calls)
    assert any(name.endswith("build_stage6_gain_model") for name in calls)


def test_static_envelope_inventory_remains_cached_for_live_heat_loss():
    tree = _tree(COORDINATOR)
    method = _class_method(tree, "HeatingIntelligenceCoordinator", "_get_envelope_inventory")
    assert any(
        isinstance(node, ast.If) and "_envelope_inventory_cache" in ast.unparse(node.test)
        for node in ast.walk(method)
    )


def test_live_history_storage_is_throttled_but_transition_saves_remain_immediate():
    tree = _tree(COORDINATOR)
    method = _class_method(tree, "HeatingIntelligenceCoordinator", "_async_update_data")
    guarded = [
        node for node in ast.walk(method)
        if isinstance(node, ast.If) and "save_due" in ast.unparse(node.test) and "changed" in ast.unparse(node.test)
    ]
    assert guarded
    assert _calls(guarded[0], "async_save")


def test_unload_and_failed_platform_setup_release_coordinator_listeners():
    tree = _tree(INTEGRATION)
    setup = _module_function(tree, "async_setup_entry")
    unload = _module_function(tree, "async_unload_entry")
    assert _calls(setup, "async_shutdown")
    assert _calls(unload, "async_shutdown")
    shutdown = _class_method(_tree(COORDINATOR), "HeatingIntelligenceCoordinator", "async_shutdown")
    assert "_window_unsubscribe" in ast.unparse(shutdown)
    assert "_historical_validation_task" not in ast.unparse(shutdown)


def test_large_diagnostic_payload_entities_remain_disabled():
    tree = _tree(SENSOR)
    setup = _module_function(tree, "async_setup_entry")
    source = ast.unparse(setup)
    assert "DiagnosticPayloadPartSensor" not in source
    assert "DIAGNOSTIC_PAYLOAD_SOURCES" not in source


def test_dashboard_uses_on_demand_websocket_instead_of_recorder_payload_entities():
    integration = _tree(INTEGRATION)
    register = _module_function(integration, "_async_register_dashboard_websocket")
    source = ast.unparse(register)
    assert "websocket_api.async_register_command" in source
    assert "_dashboard_data_cache" in source
    assert "dict(snapshot)" in source
    assert "_build_overview_attributes" not in source
    assert "connection.send_result" in source

    card = (ROOT / "custom_components" / "heating_intelligence" / "www" / "heating-intelligence-card.js").read_text(encoding="utf-8")
    assert 'type: "heating_intelligence/get_dashboard_data"' in card
    assert "this._dashboardData = data" in card


def test_room_modulation_sensor_profiles_its_own_property_cost():
    tree = _tree(SENSOR)
    for method_name in ("native_value", "extra_state_attributes"):
        method = _class_method(tree, "RoomModulationPowerSensor", method_name)
        source = ast.unparse(method)
        assert "time.perf_counter" in source
        assert "_log_slow_property" in source
    sensor_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "RoomModulationPowerSensor")
    class_source = ast.unparse(sensor_class)
    assert "_SLOW_PROPERTY_THRESHOLD_SECONDS = 0.1" in class_source
    assert "Room modulation sensor property %s took %.3f s" in class_source
