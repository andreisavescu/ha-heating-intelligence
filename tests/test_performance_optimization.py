"""Regression tests for the incremental analytics changes."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from custom_components.heating_intelligence.system_history import (
    MAX_SAMPLES,
    RETENTION_DAYS,
    SAMPLE_INTERVAL_SECONDS,
    record_system_sample,
)
from custom_components.heating_intelligence.thermal_analytics import (
    parse_temperature_samples,
    room_thermal_sample_cache_key,
    thermal_statistics,
)
from custom_components.heating_intelligence.thermal_learning import (
    build_room_thermal_modes,
)
from custom_components.heating_intelligence.boiler_energy_model import (
    modulation_output_kw,
)


class TestIncrementalThermalAnalytics(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
        self.room = {"temperature_samples": [
            {
                "time": (self.now - timedelta(minutes=60 - index * 10)).isoformat(),
                "temperature": 20.0 + index * 0.1,
                "demand": index >= 2,
                "window_open": False,
                "external_heating": False,
                "window_state_known": True,
                "demand_state_known": True,
            }
            for index in range(7)
        ]}

    def test_parsed_statistics_match_direct_statistics(self) -> None:
        parsed = parse_temperature_samples(self.room)
        self.assertEqual(
            thermal_statistics(self.room, self.now),
            thermal_statistics(self.room, self.now, parsed_samples=parsed),
        )

    def test_parsed_learning_matches_direct_learning(self) -> None:
        parsed = parse_temperature_samples(self.room)
        samples = self.room["temperature_samples"]
        self.assertEqual(
            build_room_thermal_modes(samples, self.now),
            build_room_thermal_modes(samples, self.now, parsed_samples=parsed),
        )

    def test_sample_signature_changes_after_append(self) -> None:
        before = room_thermal_sample_cache_key(self.room)
        self.room["temperature_samples"].append({
            "time": (self.now + timedelta(minutes=10)).isoformat(),
            "temperature": 21.0,
            "demand": False,
            "window_open": False,
        })
        self.assertNotEqual(before, room_thermal_sample_cache_key(self.room))


class TestModulationOutputCacheFunction(unittest.TestCase):
    def test_modulation_to_output_mapping(self) -> None:
        self.assertIsNone(modulation_output_kw(None))
        self.assertEqual(modulation_output_kw(0), 0.0)
        self.assertEqual(modulation_output_kw(10), 3.2)
        self.assertEqual(modulation_output_kw(40), 10.0)
        self.assertEqual(modulation_output_kw(120), 25.0)


class TestBoundedSystemHistory(unittest.TestCase):
    def test_five_minute_retention_capacity(self) -> None:
        self.assertEqual(SAMPLE_INTERVAL_SECONDS, 300)
        self.assertEqual(MAX_SAMPLES, RETENTION_DAYS * 24 * 60 // 5)

    def test_append_prunes_only_oldest_samples_and_preserves_other_history(self) -> None:
        now = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
        start = now - timedelta(seconds=(MAX_SAMPLES - 1) * SAMPLE_INTERVAL_SECONDS)
        samples = [
            {"time": (start + timedelta(seconds=index * SAMPLE_INTERVAL_SECONDS)).isoformat()}
            for index in range(MAX_SAMPLES)
        ]
        history = {"system_samples": samples, "other_history": {"keep": True}}
        result = record_system_sample(history, now, {})
        self.assertEqual(len(result), MAX_SAMPLES)
        self.assertTrue(history["other_history"]["keep"])
        self.assertEqual(result[-1]["time"], now.isoformat())
        self.assertGreater(
            datetime.fromisoformat(result[0]["time"]),
            start,
        )


if __name__ == "__main__":
    unittest.main()


class TestConfiguredEntityIdPattern(unittest.TestCase):
    def test_entity_id_pattern_matches_home_assistant_ids(self) -> None:
        import re
        pattern = re.compile(r"[a-z_][a-z0-9_]*\\.[a-z0-9_]+")
        self.assertTrue(pattern.fullmatch("sensor.boiler_modulation"))
        self.assertTrue(pattern.fullmatch("binary_sensor.heating_demand"))
        self.assertFalse(pattern.fullmatch("not_an_entity"))
