import ast
from pathlib import Path


SENSOR_PATH = (
    Path(__file__).parents[1]
    / "custom_components"
    / "heating_intelligence"
    / "sensor.py"
)


def test_room_modulation_power_sensor_uses_shared_segment_weighted_allocation():
    tree = ast.parse(SENSOR_PATH.read_text(encoding="utf-8"))
    definitions = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        and node.name == "RoomModulationPowerSensor"
    ]
    assert len(definitions) == 1

    native_value = next(
        node for node in definitions[0].body
        if isinstance(node, ast.FunctionDef) and node.name == "native_value"
    )
    source = ast.get_source_segment(SENSOR_PATH.read_text(encoding="utf-8"), native_value)

    assert "boiler_modulation_room_interval_diagnostics" in source
    assert "allocation_share" in source
    assert "served_rooms" not in source
    assert "len(served)" not in source
