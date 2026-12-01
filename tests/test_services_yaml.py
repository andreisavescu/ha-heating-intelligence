"""Regression tests ensuring the optional learning-question service is disabled."""

from pathlib import Path


ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "heating_intelligence"


def test_learning_question_service_is_not_registered_or_exposed():
    source = (INTEGRATION / "__init__.py").read_text()
    assert "answer_learning_question" not in source
    assert not (INTEGRATION / "services.yaml").exists()
