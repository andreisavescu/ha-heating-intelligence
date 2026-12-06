"""Regression guards for event-loop-safe Heating Intelligence analysis."""

import ast
from pathlib import Path


ROOT = Path(__file__).parents[1]
COORDINATOR = ROOT / "custom_components" / "heating_intelligence" / "coordinator.py"
SENSOR = ROOT / "custom_components" / "heating_intelligence" / "sensor.py"
INTEGRATION = ROOT / "custom_components" / "heating_intelligence" / "__init__.py"


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _class_method(tree: ast.Module, class_name: str, method_name: str):
    cls = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    return next(
        node for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == method_name
    )


def _module_function(tree: ast.Module, name: str):
    return next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    )


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    return [
        child for child in ast.walk(node)
        if isinstance(child, ast.Call) and ast.unparse(child.func).endswith(name)
    ]


def test_recorder_history_analysis_runs_in_executor_without_ha_api_access():
    tree = _tree(COORDINATOR)
    method = _class_method(tree, "HeatingIntelligenceCoordinator", "_async_recorder_history_summary")
    dispatches = [
        call for call in _calls(method, "async_add_executor_job")
        if call.args and isinstance(call.args[0], ast.Name)
        and call.args[0].id == "_process_history"
    ]
    assert dispatches, "Recorder processing must be dispatched to the executor"

    worker = next(
        node for node in ast.walk(method)
        if isinstance(node, ast.FunctionDef) and node.name == "_process_history"
    )
    assert _calls(worker, "build_recorder_history_summary")
    assert not any(
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and node.attr in {"hass", "entry"}
        for node in ast.walk(worker)
    ), "The worker must consume captured plain data, not HA APIs or ConfigEntry objects"


def test_physical_model_pipeline_is_offloaded_and_serialized():
    tree = _tree(COORDINATOR)
    helper = _class_method(
        tree, "HeatingIntelligenceCoordinator", "_async_apply_physical_model_experiments"
    )
    assert any(
        isinstance(node, ast.AsyncWith)
        and "_physical_analysis_lock" in ast.unparse(node.items[0].context_expr)
        for node in ast.walk(helper)
    )
    assert _calls(helper, "async_add_executor_job")

    for method_name in ("_async_update_data", "_async_refresh_historical_validation"):
        method = _class_method(tree, "HeatingIntelligenceCoordinator", method_name)
        assert not _calls(method, "_async_apply_physical_model_experiments")

    worker = _class_method(
        tree, "HeatingIntelligenceCoordinator", "_apply_physical_model_experiments"
    )
    forbidden = {"hass", "entry", "_history", "learning_answers", "_identification_dataset_samples"}
    assert not any(
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and node.attr in forbidden
        for node in ast.walk(worker)
    ), "The worker must consume captured options/state rather than Coordinator/HA objects"
    assert not any(
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "dt_util"
        for node in ast.walk(worker)
    ), "The worker must use a timestamp captured on the event loop"

    live_update = _class_method(
        tree, "HeatingIntelligenceCoordinator", "_async_update_data"
    )
    assert not _calls(live_update, "build_multizone_observation_model")


def test_coupled_validation_is_cached_until_its_inputs_change():
    tree = _tree(COORDINATOR)
    method = _class_method(
        tree, "HeatingIntelligenceCoordinator", "_apply_physical_model_experiments"
    )
    guarded = [
        node for node in ast.walk(method)
        if isinstance(node, ast.If)
        and "_coupled_validation_cache_key" in ast.unparse(node.test)
    ]
    assert guarded
    assert any(_calls(node, "build_coupled_network_validation") for node in guarded)


def test_static_envelope_and_stage3_capacity_are_cached():
    tree = _tree(COORDINATOR)
    envelope = _class_method(tree, "HeatingIntelligenceCoordinator", "_get_envelope_inventory")
    assert any(
        isinstance(node, ast.If) and "_envelope_inventory_cache" in ast.unparse(node.test)
        for node in ast.walk(envelope)
    )
    experiments = _class_method(
        tree, "HeatingIntelligenceCoordinator", "_apply_physical_model_experiments"
    )
    guarded = [
        node for node in ast.walk(experiments)
        if isinstance(node, ast.If) and "stage3_cache_key" in ast.unparse(node.test)
    ]
    assert guarded
    assert any(_calls(node, "build_stage3_thermal_capacity") for node in guarded)


def test_diagnostic_payload_is_serialized_once_per_source_and_snapshot():
    tree = _tree(SENSOR)
    helper = _module_function(tree, "_diagnostic_payload_chunk")
    assert "_diagnostic_payload_cache" in ast.unparse(helper)
    assert _calls(helper, "serialize_payload_chunks")
    assert "coordinator._diagnostic_payload_cache" in ast.unparse(helper)
    assert "_diagnostic_payload_cache" in ast.unparse(helper)

    for class_name in (
        "Stage3ThermalCapacitySensor",
        "Stage5UfhSlabModelSensor",
        "Stage6GainModelSensor",
        "PhysicalModelSummarySensor",
    ):
        method = _class_method(tree, class_name, "extra_state_attributes")
        assert not _calls(method, "_diagnostic_payload_chunk")
        assert not _calls(method, "json.dumps")
        assert "payload_parts_entity_prefix" not in ast.unparse(method)


def test_live_history_storage_is_throttled_but_transition_saves_remain_immediate():
    tree = _tree(COORDINATOR)
    method = _class_method(tree, "HeatingIntelligenceCoordinator", "_async_update_data")
    guarded = [
        node for node in ast.walk(method)
        if isinstance(node, ast.If)
        and "save_due" in ast.unparse(node.test)
        and "changed" in ast.unparse(node.test)
    ]
    assert guarded
    assert _calls(guarded[0], "async_save")


def test_unload_and_failed_platform_setup_cancel_historical_task():
    tree = _tree(INTEGRATION)
    setup = _module_function(tree, "async_setup_entry")
    unload = _module_function(tree, "async_unload_entry")
    assert _calls(setup, "async_shutdown")
    assert _calls(unload, "async_shutdown")



def test_recorder_identification_is_not_scheduled_in_home_assistant():
    coordinator = _tree(COORDINATOR)
    live_update = _class_method(
        coordinator, "HeatingIntelligenceCoordinator", "_async_update_data"
    )
    assert not _calls(live_update, "_schedule_historical_validation")
    assert not _calls(live_update, "_async_refresh_historical_validation")

    integration = _tree(INTEGRATION)
    setup = _module_function(integration, "async_setup_entry")
    setup_source = ast.unparse(setup)
    assert "async_start_historical_validation" not in setup_source
    assert "async_listen_once" not in setup_source


def test_large_diagnostic_payload_generation_and_entities_are_disabled():
    coordinator = _tree(COORDINATOR)
    coordinator_class = next(
        node for node in coordinator.body
        if isinstance(node, ast.ClassDef)
        and node.name == "HeatingIntelligenceCoordinator"
    )
    method_names = {
        node.name for node in coordinator_class.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "_async_prepare_diagnostic_payloads" not in method_names
    assert "DIAGNOSTIC_PAYLOAD_REFRESH_SECONDS" not in ast.unparse(coordinator)

    for method_name in ("_async_update_data", "_async_refresh_historical_validation"):
        method = _class_method(coordinator, "HeatingIntelligenceCoordinator", method_name)
        assert not _calls(method, "_async_prepare_diagnostic_payloads")

    sensors = _tree(SENSOR)
    setup = _module_function(sensors, "async_setup_entry")
    setup_source = ast.unparse(setup)
    assert "DiagnosticPayloadPartSensor" not in setup_source
    assert "DIAGNOSTIC_PAYLOAD_SOURCES" not in setup_source


def test_oversized_audit_sensors_publish_chunk_references_not_full_attributes():
    tree = _tree(SENSOR)
    for class_name in (
        "PhysicalModelExperimentsMultizonePart2Sensor",
        "PhysicalModelSimulationAuditSensor",
        "Stage6GainModelSensor",
    ):
        method = _class_method(tree, class_name, "extra_state_attributes")
        source = ast.unparse(method)
        assert not _calls(method, "_diagnostic_payload_chunk")
        assert "payload_parts_entity_prefix" not in source
        assert "json.dumps" not in source
        assert "return audit" not in source


def test_diagnostic_payload_entities_write_only_when_precomputed_cache_changes():
    tree = _tree(SENSOR)
    method = _class_method(tree, "DiagnosticPayloadPartSensor", "_handle_coordinator_update")
    assert "_last_payload_cache" in ast.unparse(method)
    assert "super()._handle_coordinator_update()" in ast.unparse(method)


def test_live_multizone_identification_is_offloaded_from_home_assistant():
    tree = _tree(COORDINATOR)
    live_update = _class_method(
        tree, "HeatingIntelligenceCoordinator", "_async_update_data"
    )
    assert not _calls(live_update, "build_multizone_observation_model")
    source = ast.unparse(live_update)
    assert "offline_identification_required" in source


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
    assert "if (this._dashboardData && typeof this._dashboardData === \"object\") return this._dashboardData" in card



def test_room_modulation_sensor_profiles_its_own_property_cost():
    tree = _tree(SENSOR)
    for method_name in ("native_value", "extra_state_attributes"):
        method = _class_method(
            tree, "RoomModulationPowerSensor", method_name
        )
        source = ast.unparse(method)
        assert "time.perf_counter" in source
        assert "_log_slow_property" in source
    sensor_class = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "RoomModulationPowerSensor"
    )
    class_source = ast.unparse(sensor_class)
    assert "_SLOW_PROPERTY_THRESHOLD_SECONDS = 0.1" in class_source
    assert "Room modulation sensor property %s took %.3f s" in class_source
