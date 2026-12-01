"""Regression tests for the on-demand dashboard data transport."""
import ast
from pathlib import Path

ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "heating_intelligence" / "__init__.py"
CARD = ROOT / "custom_components" / "heating_intelligence" / "www" / "heating-intelligence-card.js"
SENSOR = ROOT / "custom_components" / "heating_intelligence" / "sensor.py"

def test_retired_payload_entities_are_removed_without_touching_live_entities():
    tree = ast.parse(INTEGRATION.read_text(encoding="utf-8"))
    setup = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_setup_entry")
    source = ast.unparse(setup)
    assert "retired_payload_sources" in source
    assert "entity.config_entry_id == entry.entry_id" in source
    assert "entity.platform == DOMAIN" in source
    assert "entity.unique_id.startswith(retired_prefixes)" in source
    assert "registry.async_remove(entity.entity_id)" in source

def test_dashboard_websocket_returns_full_overview_data_on_demand():
    tree = ast.parse(INTEGRATION.read_text(encoding="utf-8"))
    register = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_async_register_dashboard_websocket")
    source = ast.unparse(register)
    assert "websocket_api.websocket_command" in source
    assert "get_dashboard_data" in source
    assert "_dashboard_data_cache" in source
    assert "connection.send_result" in source
    assert "_build_overview_attributes" not in source
    assert "connection.send_result" in source

def test_overview_card_uses_websocket_data_before_legacy_payload_chunks():
    source = CARD.read_text(encoding="utf-8")
    assert "_requestDashboardData()" in source
    assert "heating_intelligence/get_dashboard_data" in source
    assert "this._dashboardData" in source
    assert "sourceUpdatedAt !== this._dashboardSourceUpdatedAt" in source
    assert "now - (this._dashboardLastRequestAt || 0) < 10000" in source
    assert "if (this._dashboardData && typeof this._dashboardData === \"object\") return this._dashboardData;" in source

def test_websocket_snapshot_uses_the_same_complete_overview_contract():
    tree = ast.parse(SENSOR.read_text(encoding="utf-8"))
    builder = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_build_overview_attributes")
    source = ast.unparse(builder)
    assert "'rooms': rooms" in source
    assert "learning_questions" in source
    assert "ufh_hydraulics" in source
    assert "predictions" in source


def test_coordinator_materializes_dashboard_snapshot_once_and_profiles_update_duration():
    tree = ast.parse((ROOT / "custom_components" / "heating_intelligence" / "coordinator.py").read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "HeatingIntelligenceCoordinator")
    method = next(node for node in cls.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "_async_update_data")
    source = ast.unparse(method)
    assert "_build_overview_attributes" in source
    assert "self._dashboard_data_cache = dashboard_snapshot" in source
    assert "update_started = time.perf_counter()" in source
    assert "Heating Intelligence coordinator update took" in source
