"""Heating Intelligence integration."""
from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlsplit

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass, config: dict) -> bool:
    """Set up from YAML (not used)."""
    return True


async def async_setup_entry(hass, entry) -> bool:
    """Set up Heating Intelligence from a config entry.

    Home Assistant imports are intentionally local to setup. This keeps pure
    analysis modules importable by lightweight unit tests and offline tooling
    without installing the full Home Assistant runtime.
    """
    from homeassistant.components.http import StaticPathConfig
    from homeassistant.components.lovelace import LOVELACE_DATA, MODE_STORAGE
    from homeassistant.loader import async_get_loaded_integration
    from homeassistant.components import websocket_api

    from .const import CARD_FILENAME, CARD_URL, DOMAIN, PLATFORMS
    from .floor_finish_defaults import default_floor_finish_zones
    from .coordinator import HeatingIntelligenceCoordinator
    from .devices import async_repair_entity_device_associations
    from homeassistant.helpers import entity_registry as er

    static_url = f"{CARD_URL}/{CARD_FILENAME}"
    static_file = Path(__file__).parent / "www" / CARD_FILENAME
    try:
        await hass.http.async_register_static_paths([
            StaticPathConfig(static_url, str(static_file), False)
        ])
    except RuntimeError:
        # The path is already registered, for example after an options reload.
        pass

    await _async_register_card_resource(
        hass, lovelace_data_key=LOVELACE_DATA, storage_mode=MODE_STORAGE,
        get_loaded_integration=async_get_loaded_integration,
    )

    # Existing v0.24.1 entries predate persisted finish zones. Seed one
    # editable full-room material prior per room exactly once. An explicitly
    # present empty list is respected as a user opt-out.
    if "floor_finish_zones" not in entry.options:
        migrated_options = dict(entry.options)
        migrated_options["floor_finish_zones"] = default_floor_finish_zones(
            migrated_options.get("rooms", [])
        )
        hass.config_entries.async_update_entry(entry, options=migrated_options)

    _async_register_dashboard_websocket(hass, websocket_api)
    _async_register_model_export_view(hass)

    coordinator = HeatingIntelligenceCoordinator(hass, entry)
    await coordinator.async_load_history()
    coordinator.async_start_window_tracking()
    await coordinator.async_refresh()
    # Subscribe after the initial snapshot so startup cannot queue a duplicate
    # event-driven refresh while the first coordinator update is running.
    coordinator.async_start_state_tracking()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    registry = er.async_get(hass)
    # Remove only obsolete diagnostic payload chunk entries from this config
    # entry. Their platform entities were retired in v0.28.15; leaving them
    # registered creates hundreds of permanently unavailable rows.
    retired_payload_sources = (
        "overview",
        "physical_model_experiments",
        "physical_model_experiments_diagnostics",
        "stage3_thermal_capacity",
        "stage5_ufh_slab_model",
        "physical_model_experiments_multizone_part_2",
        "physical_model_simulation_audit",
        "stage6_gain_model",
    )
    retired_prefixes = tuple(
        f"{DOMAIN}_{source}_payload_part_"
        for source in retired_payload_sources
    )
    for entity in list(registry.entities.values()):
        if (
            entity.config_entry_id == entry.entry_id
            and entity.platform == DOMAIN
            and entity.unique_id.startswith(retired_prefixes)
        ):
            registry.async_remove(entity.entity_id)

    # Retire physical-identification entities that no longer have a live
    # Recorder pipeline. The offline Model Builder owns those diagnostics.
    retired_diagnostic_unique_ids = (
        f"{DOMAIN}_physical_model_summary",
        f"{DOMAIN}_physical_model_experiments",
        f"{DOMAIN}_physical_model_experiments_multizone",
        f"{DOMAIN}_physical_model_experiments_multizone_part_2",
        f"{DOMAIN}_physical_model_experiments_diagnostics",
        f"{DOMAIN}_physical_model_experiments_dataset",
        f"{DOMAIN}_physical_model_experiments_exclusions",
        f"{DOMAIN}_physical_model_simulation_audit",
        f"{DOMAIN}_stage3_thermal_capacity",
        f"{DOMAIN}_stage6_gain_model",
    )
    for unique_id in retired_diagnostic_unique_ids:
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        if entity_id:
            registry.async_remove(entity_id)

    for room in entry.options.get("rooms", []):
        room_id = room.get("id")
        if not room_id:
            continue
        for period in ("daily", "weekly", "monthly", "total", "season"):
            stale_unique_id = f"{DOMAIN}_{room_id}_modulation_estimated_heat_{period}"
            stale_entity_id = registry.async_get_entity_id("sensor", DOMAIN, stale_unique_id)
            if stale_entity_id:
                registry.async_remove(stale_entity_id)
        stale_experiment_id = registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_{room_id}_boiler_experiment_energy")
        if stale_experiment_id:
            registry.async_remove(stale_experiment_id)
        stale_lifetime_id = registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_{room_id}_thermal_energy_total_kwh")
        if stale_lifetime_id:
            registry.async_remove(stale_lifetime_id)
    stale_boiler_total = registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_boiler_modulation_estimated_heat_total")
    if stale_boiler_total:
        registry.async_remove(stale_boiler_total)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await coordinator.async_shutdown()
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        raise
    async_repair_entity_device_associations(hass, coordinator)
    # Recorder history identification is intentionally not scheduled in HA.
    # Run it with tools/heating_intelligence_model_builder.py using an export.
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_register_card_resource(
    hass,
    *,
    lovelace_data_key,
    storage_mode,
    get_loaded_integration,
) -> None:
    """Create or update the Lovelace resource with the installed integration version."""
    from .const import CARD_FILENAME, CARD_URL, DOMAIN

    version = get_loaded_integration(hass, DOMAIN).version
    lovelace = hass.data.get(lovelace_data_key)
    if lovelace is None:
        _LOGGER.warning("Lovelace is not available; cannot update the card resource")
        return

    # YAML-managed resources are intentionally left under the user's control.
    if lovelace.resource_mode != storage_mode:
        _LOGGER.info(
            "Lovelace resources are YAML-managed; update the Heating Intelligence "
            "resource URL to %s/%s?v=%s",
            CARD_URL,
            CARD_FILENAME,
            version,
        )
        return

    resources = lovelace.resources
    # Ensure the storage collection has loaded before inspecting or modifying it.
    await resources.async_get_info()

    resource_path = f"{CARD_URL}/{CARD_FILENAME}"
    versioned_url = f"{resource_path}?v={version}"
    existing = [
        item for item in resources.async_items()
        if urlsplit(item.get("url", "")).path == resource_path
    ]

    if existing:
        resource = existing[0]
        if resource.get("url") != versioned_url or resource.get("res_type") != "module":
            await resources.async_update_item(
                resource["id"],
                {"url": versioned_url, "res_type": "module"},
            )
            _LOGGER.info(
                "Updated Heating Intelligence Lovelace resource to version %s",
                version,
            )
        for duplicate in existing[1:]:
            await resources.async_delete_item(duplicate["id"])
            _LOGGER.warning(
                "Removed duplicate Heating Intelligence Lovelace resource %s",
                duplicate["id"],
            )
        return

    await resources.async_create_item(
        {"res_type": "module", "url": versioned_url}
    )
    _LOGGER.info(
        "Registered Heating Intelligence Lovelace resource version %s",
        version,
    )


async def _async_options_updated(hass, entry) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry) -> bool:
    """Unload an entry."""
    from .const import DOMAIN, PLATFORMS

    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        if coordinator is not None:
            await coordinator.async_shutdown()
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok



def _async_register_dashboard_websocket(hass, websocket_api) -> None:
    """Register an on-demand dashboard data endpoint (no Recorder entities)."""
    from .const import DOMAIN

    if hass.data.get(f"_{DOMAIN}_dashboard_ws_registered"):
        return

    @websocket_api.websocket_command(
        {
            "type": f"{DOMAIN}/get_dashboard_data",
            "entity_id": str,
        }
    )
    @websocket_api.async_response
    async def websocket_get_dashboard_data(hass, connection, msg):
        """Return the live coordinator snapshot for the configured overview entity."""
        from homeassistant.helpers import entity_registry as er

        entity = er.async_get(hass).async_get(msg["entity_id"])
        if entity is None or entity.platform != DOMAIN or not entity.config_entry_id:
            connection.send_error(msg["id"], "not_found", "Heating Intelligence overview entity not found")
            return

        coordinator = hass.data.get(DOMAIN, {}).get(entity.config_entry_id)
        if coordinator is None or not coordinator.data:
            connection.send_error(msg["id"], "not_ready", "Heating Intelligence data is not ready")
            return

        # The coordinator materializes this once per event-driven snapshot.
        # Avoid copying/rebuilding the large overview contract for each card
        # request on Home Assistant's event loop.
        snapshot = getattr(coordinator, "_dashboard_data_cache", None)
        if not snapshot:
            connection.send_error(msg["id"], "not_ready", "Heating Intelligence dashboard data is not ready")
            return
        # The card uses this ID to build its authenticated model-export URL.
        # It belongs to the config entry, not the cached coordinator payload.
        response = dict(snapshot)
        response["entry_id"] = entity.config_entry_id
        connection.send_result(msg["id"], response)

    websocket_api.async_register_command(hass, websocket_get_dashboard_data)
    hass.data[f"_{DOMAIN}_dashboard_ws_registered"] = True



def _async_register_model_export_view(hass) -> None:
    """Register an authenticated download endpoint for offline model exports."""
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    from .const import DOMAIN

    if hass.data.get(f"_{DOMAIN}_model_export_view_registered"):
        return

    class HeatingIntelligenceModelExportView(HomeAssistantView):
        url = "/api/heating_intelligence/export/{entry_id}"
        name = "api:heating_intelligence:model_export"
        requires_auth = True

        async def get(self, request, entry_id):
            coordinator = hass.data.get(DOMAIN, {}).get(entry_id)
            if coordinator is None:
                return web.Response(status=404, text="Heating Intelligence entry not found")

            try:
                from .model_export import async_create_model_export

                archive = await async_create_model_export(hass, coordinator)
            except Exception as err:
                _LOGGER.exception(
                    "Unable to create Heating Intelligence model export (entry=%s, type=%s)",
                    entry_id,
                    type(err).__name__,
                )
                return web.Response(
                    status=500,
                    text=f"Unable to create model export ({type(err).__name__}); check the Home Assistant log",
                )

            filename = f"heating-intelligence-{entry_id}-model-export.zip"
            return web.Response(
                body=archive,
                content_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "Cache-Control": "no-store",
                },
            )

        async def post(self, request, entry_id):
            """Import a calibrated JSON artifact as validation-gated candidate learning."""
            coordinator = hass.data.get(DOMAIN, {}).get(entry_id)
            if coordinator is None:
                return web.Response(status=404, text="Heating Intelligence entry not found")
            if request.content_type != "application/json":
                return web.Response(status=415, text="Upload a calibrated model as application/json")

            try:
                from .model_import import MAX_CALIBRATED_MODEL_BYTES, validate_calibrated_model_payload
                from .validated_learning import validated_learning_diagnostics

                # Read at most one byte over the hard limit; never buffer an
                # unbounded upload into Home Assistant memory.
                payload = await request.content.read(MAX_CALIBRATED_MODEL_BYTES + 1)
                learning = validate_calibrated_model_payload(
                    payload,
                    {
                        str(room.get("id"))
                        for room in coordinator.entry.options.get("rooms", [])
                        if room.get("id")
                    },
                    previous=coordinator._history.get("validated_calibration_learning"),
                )
            except ValueError as err:
                return web.Response(status=400, text=str(err))
            except Exception as err:
                _LOGGER.exception(
                    "Unable to import Heating Intelligence model (entry=%s, type=%s)",
                    entry_id,
                    type(err).__name__,
                )
                return web.Response(
                    status=500,
                    text=f"Unable to import model ({type(err).__name__}); check the Home Assistant log",
                )

            coordinator._history["validated_calibration_learning"] = learning
            await coordinator._store.async_save(coordinator._history)

            # Publish diagnostics only. Imported normalized G/C coefficients
            # are retained as validated candidates and are not promoted into
            # physical solver parameters or absolute conductances.
            current = dict(coordinator.data or {})
            thermal_model = dict(current.get("thermal_model") or {})
            thermal_model["validated_learning"] = validated_learning_diagnostics(learning)
            current["thermal_model"] = thermal_model
            coordinator.async_set_updated_data(current)

            return web.json_response({
                "status": "imported",
                "accepted_rooms": sorted((learning.get("accepted") or {}).keys()),
                "model_version": learning.get("version", 0),
                "physical_simulation_eligible": False,
                "solver_parameter_promotion": "withheld_pending_independent_physical_validation",
            })

    hass.http.register_view(HeatingIntelligenceModelExportView())
    hass.data[f"_{DOMAIN}_model_export_view_registered"] = True
