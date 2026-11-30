"""Tests for contextual learning event prompts."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import sys
import types

ROOT = Path(__file__).parents[1]
PACKAGE = "heating_intelligence_learning_events_test"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "heating_intelligence")]
sys.modules.setdefault(PACKAGE, package)
spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.learning_events",
    ROOT / "custom_components" / "heating_intelligence" / "learning_events.py",
)
MODULE = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = MODULE
spec.loader.exec_module(MODULE)


def test_co2_rise_creates_occupancy_question_and_stable_id():
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-11-30T11:00:00+00:00", "rooms": {"living": {"co2": 500, "humidity": 45, "temperature": 21}}},
        {"timestamp": "2026-11-30T11:30:00+00:00", "rooms": {"living": {"co2": 760, "humidity": 46, "temperature": 21.2}}},
    ]
    args = (samples, [{"id": "living", "name": "Living"}])
    first = MODULE.build_learning_questions(*args, now=now)
    second = MODULE.build_learning_questions(*args, now=now)
    assert first["pending_count"] == 1
    question = first["pending"][0]
    assert question["question"] == "Was someone in this room around this time?"
    assert question["event_id"] == second["pending"][0]["event_id"]
    assert question["signals"][0]["delta"] == 260


def test_humidity_event_creates_moisture_context_question():
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-11-30T11:00:00+00:00", "rooms": {"bathroom": {"humidity": 45, "temperature": 21}}},
        {"timestamp": "2026-11-30T11:20:00+00:00", "rooms": {"bathroom": {"humidity": 56, "temperature": 21}}},
    ]
    result = MODULE.build_learning_questions(samples, [{"id": "bathroom"}], now=now)
    assert result["pending_count"] == 1
    assert "moisture-producing" in result["pending"][0]["question"]
    assert "shower" in result["pending"][0]["answer_options"]


def test_answered_context_is_not_pending_and_is_retained():
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-11-30T11:00:00+00:00", "rooms": {"office": {"co2": 500}}},
        {"timestamp": "2026-11-30T11:30:00+00:00", "rooms": {"office": {"co2": 800}}},
    ]
    room = [{"id": "office"}]
    pending = MODULE.build_learning_questions(samples, room, now=now)["pending"][0]
    answers = {pending["event_id"]: {"answer": "occupied", "answered_at": now.isoformat()}}
    result = MODULE.build_learning_questions(samples, room, answers, now=now)
    assert result["pending_count"] == 0
    assert result["recent_questions"][0]["answer"]["answer"] == "occupied"

def test_temperature_rise_alone_does_not_create_question():
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-11-30T11:00:00+00:00", "rooms": {"office": {"temperature": 21.0}}},
        {"timestamp": "2026-11-30T11:30:00+00:00", "rooms": {"office": {"temperature": 21.4}}},
    ]
    result = MODULE.build_learning_questions(samples, [{"id": "office"}], now=now)
    assert result["pending_count"] == 0


def test_window_open_transition_creates_window_context_question():
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-11-30T11:00:00+00:00", "rooms": {"bedroom": {"window": "off"}}},
        {"timestamp": "2026-11-30T11:15:00+00:00", "rooms": {"bedroom": {"window": "on"}}},
    ]
    result = MODULE.build_learning_questions(samples, [{"id": "bedroom"}], now=now)
    assert result["pending_count"] == 1
    assert "window opened" in result["pending"][0]["question"]
    assert "window_opened" in result["pending"][0]["answer_options"]


def test_same_signal_events_are_deduplicated_only_within_30_minutes():
    now = datetime(2026, 11, 30, 13, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-11-30T11:00:00+00:00", "rooms": {"living": {"co2": 500}}},
        {"timestamp": "2026-11-30T11:20:00+00:00", "rooms": {"living": {"co2": 750}}},
        {"timestamp": "2026-11-30T11:40:00+00:00", "rooms": {"living": {"co2": 500}}},
        {"timestamp": "2026-11-30T12:00:00+00:00", "rooms": {"living": {"co2": 760}}},
    ]
    result = MODULE.build_learning_questions(samples, [{"id": "living"}], now=now)
    assert result["pending_count"] == 2
    assert len({item["event_id"] for item in result["pending"]}) == 2


def test_window_open_question_is_created_even_when_contact_transitions_are_seconds_apart():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    samples = [
        {"timestamp": "2026-12-01T11:00:00+00:00", "rooms": {"bedroom": {
            "window": "off", "window_timestamp": "2026-12-01T11:00:00+00:00"}}},
        {"timestamp": "2026-12-01T11:00:10+00:00", "rooms": {"bedroom": {
            "window": "on", "window_timestamp": "2026-12-01T11:00:10+00:00"}}},
        {"timestamp": "2026-12-01T11:05:10+00:00", "rooms": {"bedroom": {
            "window": "on", "window_timestamp": "2026-12-01T11:00:10+00:00"}}},
        {"timestamp": "2026-12-01T11:05:20+00:00", "rooms": {"bedroom": {
            "window": "off", "window_timestamp": "2026-12-01T11:05:20+00:00"}}},
    ]
    result = MODULE.build_learning_questions(samples, [{"id": "bedroom"}], now=now)
    assert result["pending_count"] == 1
    assert result["pending"][0]["duration_minutes"] == 5.2
    assert result["pending"][0]["signals"][0]["kind"] == "window_opened"
