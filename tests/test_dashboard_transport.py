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
    assert "HeatingOverviewSensor" not in source

def test_dashboard_websocket_returns_full_overview_data_on_demand():
    tree = ast.parse(INTEGRATION.read_text(encoding="utf-8"))
    register = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_async_register_dashboard_websocket")
    source = ast.unparse(register)
    assert "websocket_api.websocket_command" in source
    assert "heating_intelligence/get_dashboard_data" in source
    assert "_build_overview_attributes" in source
    assert "snapshot.update(_build_overview_attributes(snapshot))" in source
    assert "connection.send_result" in source

def test_overview_card_uses_websocket_data_before_legacy_payload_chunks():
    source = CARD.read_text(encoding="utf-8")
    assert "_requestDashboardData()" in source
    assert "heating_intelligence/get_dashboard_data" in source
    assert "this._dashboardData" in source
    assert "if (this._dashboardData && typeof this._dashboardData === \"object\") return this._dashboardData;" in source

def test_websocket_snapshot_uses_the_same_complete_overview_contract():
    tree = ast.parse(SENSOR.read_text(encoding="utf-8"))
    builder = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_build_overview_attributes")
    source = ast.unparse(builder)
    assert '"rooms": rooms' in source
    assert "learning_questions" in source
    assert "ufh_hydraulics" in source
    assert "predictions" in source
