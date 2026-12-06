"""Regression tests for options-flow navigation integrity."""
import ast
from pathlib import Path


CONFIG_FLOW = (
    Path(__file__).parents[1]
    / "custom_components"
    / "heating_intelligence"
    / "config_flow.py"
)


def test_all_options_menu_entries_resolve_to_step_methods():
    tree = ast.parse(CONFIG_FLOW.read_text(encoding="utf-8"))
    options_flow = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "HeatingIntelligenceOptionsFlow"
    )
    methods = {
        node.name for node in options_flow.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    missing = []
    for node in ast.walk(options_flow):
        if not isinstance(node, ast.Call):
            continue
        if not (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "async_show_menu"
        ):
            continue
        for keyword in node.keywords:
            if keyword.arg != "menu_options" or not isinstance(keyword.value, ast.List):
                continue
            for item in keyword.value.elts:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    target = f"async_step_{item.value}"
                    if target not in methods:
                        missing.append((item.value, target))
    assert not missing, f"Options menu entries point to missing steps: {missing}"


def test_options_flow_step_transitions_resolve_to_existing_methods():
    tree = ast.parse(CONFIG_FLOW.read_text(encoding="utf-8"))
    options_flow = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name == "HeatingIntelligenceOptionsFlow"
    )
    methods = {
        node.name for node in options_flow.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    missing = sorted({
        node.func.attr
        for node in ast.walk(options_flow)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr.startswith("async_step_")
        and node.func.attr not in methods
    })
    assert not missing, f"Options flow transitions target missing steps: {missing}"


def test_envelope_surface_form_uses_dedicated_material_layer_flow():
    source = CONFIG_FLOW.read_text(encoding="utf-8")
    surface_method = source.split(
        "async def async_step_envelope_surface_details", 1
    )[1].split("async def async_step_envelope_layers", 1)[0]
    assert '"thermal_mass_material"' not in surface_method
    assert '"material_thickness_mm"' not in surface_method
    assert '"material_density_kg_m3"' not in surface_method
    assert '"material_specific_heat_j_kgk"' not in surface_method
    assert "Envelope Layers flow" in surface_method
    assert "**existing" in surface_method



def test_room_occupancy_flow_configures_only_binary_presence_and_sensible_gain():
    source = CONFIG_FLOW.read_text(encoding="utf-8")
    assert '"room_occupancy"' in source
    assert "async_step_room_occupancy_config" in source
    occupancy_method = source.split(
        "async def async_step_room_occupancy_config", 1
    )[1].split("async def async_step_room_air_quality", 1)[0]
    assert 'domain="binary_sensor"' in occupancy_method
    assert "CONF_OCCUPANCY_GAIN_W" in occupancy_method
    assert 'domain="light"' not in occupancy_method


def test_envelope_material_selection_preloads_selected_preset_values():
    source = CONFIG_FLOW.read_text(encoding="utf-8")
    material_method = source.split(
        "async def async_step_envelope_layer_material", 1
    )[1].split("async def async_step_envelope_layer_details", 1)[0]
    details_method = source.split(
        "async def async_step_envelope_layer_details", 1
    )[1].split("async def async_step_internal_walls", 1)[0]

    assert "self._envelope_layer_selected_material = material" in material_method
    assert "return await self.async_step_envelope_layer_details()" in material_method
    assert '"eps_80": {"label": "EPS 80 (lambda 0.038)", "thickness": 150.0, "density": 20.0, "specific_heat": 1450.0, "conductivity": 0.038}' in details_method
    assert '"cemacon_evoceramic_24_lm": {"label": "Cemacon Evoceramic 24 LM", "thickness": 240.0, "density": 740.0, "specific_heat": 840.0, "conductivity": 0.30}' in details_method
    assert 'same_material = existing.get("material") == material' in details_method
    assert 'vol.Required("material", default=material)' not in details_method
    assert "existing.get(key, default) if same_material else default" in details_method


def test_ufh_segment_length_fields_are_rendered_for_empty_optional_segments():
    source = CONFIG_FLOW.read_text(encoding="utf-8")
    schema_method = source.split(
        "def _ufh_circuit_schema", 1
    )[1].split("async def async_step_edit_rooms", 1)[0]
    details_method = source.split(
        "async def async_step_ufh_circuit_details", 1
    )[1].split("@staticmethod", 1)[0]

    assert 'else 0.0' in schema_method
    assert 'NumberSelectorConfig(min=0.0, max=250, step=0.1' in schema_method
    assert 'length_value in (None, "") or float(length_value) <= 0' in details_method
    assert 'if segment_length <= 0:' in details_method


def test_ufh_unused_segment_room_selector_accepts_empty_value():
    source = CONFIG_FLOW.read_text(encoding="utf-8")
    schema_method = source.split(
        "def _ufh_circuit_schema", 1
    )[1].split("async def async_step_edit_rooms", 1)[0]
    details_method = source.split(
        "async def async_step_ufh_circuit_details", 1
    )[1].split("@staticmethod", 1)[0]

    assert 'vol.In({"": "Not used", **room_options})' in schema_method
    assert 'room_id in (None, "")' in details_method
    assert 'float(length_value) <= 0' in details_method
    assert "continue" in details_method


def test_inter_room_connection_flow_supports_add_edit_remove():
    source = CONFIG_FLOW.read_text(encoding="utf-8")
    topology = source.split(
        "async def async_step_thermal_topology", 1
    )[1].split("async def async_step_house_assessment", 1)[0]
    assert '"add": "Add a connection"' in topology
    assert '"edit": "Edit a connection"' in topology
    assert '"remove": "Remove a connection"' in topology
    assert "async_step_thermal_connection_details" in topology
    assert "room_connections" in topology
    assert "conductance_w_per_k" in topology
    assert "unit_of_measurement=\"W/K\"" in topology
    assert "if {item.get(\"from_room\"), item.get(\"to_room\")} == pair" in topology


def test_inter_room_connections_are_present_in_configuration_snapshot():
    source = (
        Path(__file__).parents[1]
        / "custom_components"
        / "heating_intelligence"
        / "house_assessment.py"
    ).read_text(encoding="utf-8")
    assert '"inter_room_connections"' in source
    assert '"name": item.get("name")' in source
    assert '"conductance_w_per_k": item.get("conductance_w_per_k")' in source
