"""Regression tests for Recorder-backed learning cache placement."""

import ast
from pathlib import Path


COORDINATOR = (
    Path(__file__).parents[1]
    / "custom_components"
    / "heating_intelligence"
    / "coordinator.py"
)


def _method(tree, class_name, method_name):
    cls = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    return next(
        node for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == method_name
    )


def _call_name(node):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id
    return None


def test_recorder_learning_analyses_are_built_only_inside_cache_miss_branch():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(
        tree, "HeatingIntelligenceCoordinator",
        "_apply_physical_model_experiments",
    )
    guarded_calls = set()
    for node in ast.walk(method):
        if not isinstance(node, ast.If):
            continue
        test_source = ast.unparse(node.test)
        if (
            "recorder_learning_cache_key" in test_source
            and "_recorder_learning_cache_key" in test_source
        ):
            guarded_calls.update(
                name for child in ast.walk(node)
                if (name := _call_name(child)) is not None
            )

    expected = {
        "build_ventilation_learning",
        "build_learning_questions",
        "build_occupancy_gain_model",
    }
    assert expected <= guarded_calls


def test_retrospective_ventilation_rebuild_is_guarded_by_its_cache_key():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(
        tree, "HeatingIntelligenceCoordinator",
        "_apply_physical_model_experiments",
    )
    guarded = False
    for node in ast.walk(method):
        if not isinstance(node, ast.If):
            continue
        if "retrospective_cache_key" in ast.unparse(node.test):
            guarded = any(
                _call_name(child) == "build_retrospective_ventilation_learning"
                for child in ast.walk(node)
            )
    assert guarded


def test_saving_a_learning_answer_invalidates_cached_learning_diagnostics():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(
        tree, "HeatingIntelligenceCoordinator",
        "async_answer_learning_question",
    )
    assert any(
        isinstance(node, ast.AugAssign)
        and isinstance(node.target, ast.Attribute)
        and node.target.attr == "_learning_answers_revision"
        and isinstance(node.op, ast.Add)
        and isinstance(node.value, ast.Constant)
        and node.value.value == 1
        for node in ast.walk(method)
    )



def test_stage6_recorder_residual_analysis_is_cached_by_its_own_input_key():
    tree = ast.parse(COORDINATOR.read_text(encoding="utf-8"))
    method = _method(
        tree, "HeatingIntelligenceCoordinator",
        "_apply_physical_model_experiments",
    )
    guarded = False
    for node in ast.walk(method):
        if not isinstance(node, ast.If):
            continue
        if "stage6_cache_key" in ast.unparse(node.test):
            guarded = any(
                _call_name(child) == "build_stage6_gain_model"
                for child in ast.walk(node)
            )
    assert guarded
