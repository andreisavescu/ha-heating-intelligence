"""Tests for observational ventilation and heat-loss estimates."""
import importlib.util
from pathlib import Path
import sys
import types

ROOT = Path(__file__).parents[1]
PACKAGE = "heating_intelligence_ventilation_test"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "custom_components" / "heating_intelligence")]
sys.modules.setdefault(PACKAGE, package)
spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.ventilation_learning",
    ROOT / "custom_components" / "heating_intelligence" / "ventilation_learning.py",
)
MODULE = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = MODULE
spec.loader.exec_module(MODULE)


def test_co2_decay_estimates_ach_only_while_window_is_open():
    samples = [
        {"timestamp": "2026-11-01T10:00:00+00:00", "rooms": {"living": {"window": "on", "co2": 1200, "temperature": 22, "humidity": 50}}},
        {"timestamp": "2026-11-01T11:00:00+00:00", "rooms": {"living": {"window": "on", "co2": 398 + (1200-398) / 2, "temperature": 21, "humidity": 48}}},
    ]
    result = MODULE.build_ventilation_learning(
        samples, [{"id": "living", "volume_m3": 90}],
        outdoor_temperature_c=5, outdoor_humidity_percent=80,
        current_room_temperatures={"living": 21},
    )
    room = result["rooms"]["living"]
    assert room["ach_estimate"] == 0.693
    assert room["sensible_ventilation_heat_loss_w"] == 332.4
    assert result["outdoor_co2_background_ppm"] == 398.0
    assert result["outdoor_co2_background_range_ppm"] == [395.0, 400.0]
    assert room["co2_candidates"][0]["ach_sensitivity_range_for_outdoor_co2_ppm"] is not None


def test_closed_or_unknown_window_does_not_promote_co2_decay_to_ach():
    samples = [
        {"timestamp": "2026-11-01T10:00:00+00:00", "rooms": {"bedroom": {"window": "off", "co2": 1200, "temperature": 21}}},
        {"timestamp": "2026-11-01T11:00:00+00:00", "rooms": {"bedroom": {"window": "off", "co2": 700, "temperature": 20}}},
    ]
    result = MODULE.build_ventilation_learning(samples, [{"id": "bedroom", "volume_m3": 30}], 5, 80, {"bedroom": 20})
    assert result["rooms"]["bedroom"]["ach_estimate"] is None
    assert result["rooms"]["bedroom"]["sensible_ventilation_heat_loss_w"] is None


def test_humidity_is_never_used_as_solo_ach_promotion():
    samples = [
        {"timestamp": "2026-11-01T10:00:00+00:00", "rooms": {"bedroom": {"window": "on", "temperature": 22, "humidity": 60}}},
        {"timestamp": "2026-11-01T11:00:00+00:00", "rooms": {"bedroom": {"window": "on", "temperature": 21, "humidity": 50}}},
    ]
    result = MODULE.build_ventilation_learning(samples, [{"id": "bedroom", "volume_m3": 30}], 5, 80, {"bedroom": 21})
    assert result["rooms"]["bedroom"]["ach_estimate"] is None
    assert result["rooms"]["bedroom"]["humidity_is_corroboration_only"] is True
