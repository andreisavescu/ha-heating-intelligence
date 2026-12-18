"""Regression tests for the offline-only historical identification boundary."""
import ast
from pathlib import Path

ROOT = Path(__file__).parents[1]
COORDINATOR = ROOT / "custom_components" / "heating_intelligence" / "coordinator.py"
BUILDER = ROOT / "tools" / "heating_intelligence_model_builder.py"


def test_recorder_backed_identification_is_not_cached_or_built_by_live_coordinator():
    source = COORDINATOR.read_text(encoding="utf-8")
    for retired_runtime_symbol in (
        "build_ventilation_learning",
        "build_retrospective_ventilation_learning",
        "build_stage6_gain_model",
        "_recorder_learning_cache_key",
        "_retrospective_ventilation_cache_key",
        "_stage6_gain_cache_key",
        "_async_recorder_history_summary",
    ):
        assert retired_runtime_symbol not in source


def test_offline_builder_keeps_multizone_and_gain_identification():
    tree = ast.parse(BUILDER.read_text(encoding="utf-8"))
    calls = {
        ast.unparse(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert any(name.endswith("build_multizone_response_identification") for name in calls)
    assert any(name.endswith("build_stage6_gain_model") for name in calls)
