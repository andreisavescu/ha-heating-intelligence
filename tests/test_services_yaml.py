"""Regression tests for the Heating Intelligence service descriptions."""
from pathlib import Path

import yaml


ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "heating_intelligence"


def test_answer_learning_question_service_description_matches_registered_fields():
    services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
    assert set(services) == {"answer_learning_question"}

    service = services["answer_learning_question"]
    assert service["name"] == "Answer learning question"
    assert service["fields"].keys() == {"entry_id", "event_id", "answer", "notes"}

    for field in ("entry_id", "event_id", "answer"):
        definition = service["fields"][field]
        assert definition["required"] is True
        assert definition["selector"] == {"text": {}}
        assert definition["description"]

    notes = service["fields"]["notes"]
    assert notes["required"] is False
    assert notes["selector"] == {"text": {}}
    assert notes["description"]


def test_registered_learning_question_service_accepts_the_documented_fields():
    source = (INTEGRATION / "__init__.py").read_text()
    assert 'hass.services.async_register(' in source
    assert '"answer_learning_question"' in source
    for field in ('"entry_id"', '"event_id"', '"answer"', '"notes"'):
        assert field in source
