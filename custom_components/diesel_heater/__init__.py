"""The Diesel Heater integration.

Supports Vevor, BYD, HeaterCC, Sunster and other Chinese diesel heaters via BLE.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .capabilities import async_remove_unsupported_entities
from .const import DOMAIN, OLD_DOMAIN, PROTOCOL_MODE_FDIK
from .mxr_protocol import MXR_CONFIG

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
from .coordinator import VevorHeaterCoordinator

def _normalize_heater_id(value: str) -> str:
    """Return a colon-free uppercase heater identifier."""
    return value.replace("-", "").replace(":", "").upper()


def _eligible_service_heaters(
    hass: HomeAssistant, *, timer_only: bool = False
) -> list[VevorHeaterCoordinator]:
    """Return loaded heaters that a domain service may target."""
    heaters: list[VevorHeaterCoordinator] = []
    for config_entry in hass.config_entries.async_entries(DOMAIN):
        coord = getattr(config_entry, "runtime_data", None)
        if not isinstance(coord, VevorHeaterCoordinator):
            continue
        if timer_only and coord.protocol_mode not in (2, 4):
            continue
        heaters.append(coord)
    return heaters


def _select_service_heaters(
    hass: HomeAssistant,
    device_id: str | None,
    *,
    timer_only: bool = False,
    missing_key: str = "no_heater_found",
) -> list[VevorHeaterCoordinator]:
    """Return the single heater a service call is allowed to target."""
    heaters = _eligible_service_heaters(hass, timer_only=timer_only)
    if device_id:
        needle = _normalize_heater_id(device_id)
        exact = [
            coord
            for coord in heaters
            if _normalize_heater_id(coord.address) == needle
        ]
        matches = exact or [
            coord
            for coord in heaters
            if needle and _normalize_heater_id(coord.address).endswith(needle)
        ]
        if len(matches) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="heater_target_ambiguous",
                translation_placeholders={"device_id": device_id},
            )
        if not matches:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=missing_key,
                translation_placeholders={"device_id": device_id},
            )
        return matches
    if len(heaters) == 1:
        return heaters
    if not heaters:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=missing_key,
            translation_placeholders={"device_id": "all"},
        )
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="heater_target_required",
        translation_placeholders={"count": str(len(heaters))},
    )



DieselHeaterConfigEntry = ConfigEntry[VevorHeaterCoordinator]
# Backwards compatibility alias for existing platform modules
VevorHeaterConfigEntry = DieselHeaterConfigEntry

_LOGGER = logging.getLogger(__name__)

# Entity unique_id suffix migrations: old_suffix -> new_suffix
# These preserve entity history when unique_ids are renamed across versions.
_UNIQUE_ID_MIGRATIONS: dict[str, str] = {
    # v1.0.27-beta.19: renamed fuel sensors with "est" prefix
    "_hourly_fuel_consumption": "_est_hourly_fuel_consumption",
    "_daily_fuel_consumed": "_est_daily_fuel_consumed",
    "_total_fuel_consumed": "_est_total_fuel_consumed",
    "_daily_fuel_history": "_est_daily_fuel_history",
    # v1.0.27-beta.19: renamed fuel reset button
    "_reset_fuel_level": "_reset_est_fuel_remaining",
}

# Entity unique_id suffixes to remove (replaced by entities on a different platform)
_UNIQUE_IDS_TO_REMOVE: set[str] = {
    # v1.0.27-beta.20: backlight number entity replaced by backlight select entity
    "_backlight",
}

# Service constants
SERVICE_SEND_COMMAND = "send_command"
SERVICE_SET_TIMER = "set_timer"
SERVICE_RECOVER_BLUETOOTH = "recover_bluetooth"
ATTR_COMMAND = "command"
ATTR_ARGUMENT = "argument"
ATTR_DEVICE_ID = "device_id"
ATTR_START_TIME = "start_time"
ATTR_DURATION = "duration"
ATTR_ADAPTER = "adapter"

SERVICE_SEND_COMMAND_SCHEMA = vol.Schema({
    vol.Optional(ATTR_DEVICE_ID): cv.string,
    vol.Required(ATTR_COMMAND): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
    vol.Required(ATTR_ARGUMENT): vol.All(vol.Coerce(int), vol.Range(min=-128, max=127)),
})

SERVICE_SET_TIMER_SCHEMA = vol.Schema({
    vol.Optional(ATTR_DEVICE_ID): cv.string,
    vol.Required(ATTR_START_TIME): cv.string,  # Format "HH:MM"
    vol.Required(ATTR_DURATION): vol.All(vol.Coerce(int), vol.Range(min=0, max=65535)),  # Minutes
})

SERVICE_RECOVER_BLUETOOTH_SCHEMA = vol.Schema({
    vol.Required(ATTR_ADAPTER): cv.string,
})

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.FAN,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


def _platforms_for(coordinator: VevorHeaterCoordinator) -> list[Platform]:
    """Return platforms with verified capabilities for the controller."""
    if coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
        return [Platform.SENSOR, Platform.SWITCH, Platform.BUTTON]
    return PLATFORMS


async def async_migrate_from_old_domain(hass: HomeAssistant) -> None:
    """Migrate from old vevor_heater domain to diesel_heater.

    This function handles:
    1. Migrating persistent data files (including per-device files)
    2. Entity registry updates happen automatically via unique_id
    """
    await hass.async_add_executor_job(
        _migrate_old_storage_files, hass.config.path(".storage"),
    )


def _migrate_old_storage_files(storage_dir: str) -> None:
    """Inspect and copy legacy storage files entirely in the executor."""
    if not os.path.exists(storage_dir):
        return
    for filename in os.listdir(storage_dir):
        if not filename.startswith(OLD_DOMAIN):
            continue
        old_path = os.path.join(storage_dir, filename)
        if not os.path.isfile(old_path):
            continue
        new_filename = filename.replace(OLD_DOMAIN, DOMAIN, 1)
        new_path = os.path.join(storage_dir, new_filename)
        if os.path.exists(new_path):
            continue
        _LOGGER.info("Migrating storage file: %s -> %s", filename, new_filename)
        try:
            shutil.copy2(old_path, new_path)
        except Exception as err:
            _LOGGER.warning("Failed to migrate storage file %s: %s", filename, err)


def _safe_update_unique_id(
    registry: er.EntityRegistry,
    entity_id: str,
    old_uid: str,
    new_uid: str,
) -> bool:
    """Safely update entity unique_id, removing duplicates if necessary.

    Returns True if the entity was updated or removed, False if skipped.
    """
    current = registry.async_get(entity_id)
    current_domain = (
        current.domain
        if current is not None and isinstance(getattr(current, "domain", None), str)
        else entity_id.split(".", 1)[0]
    )
    current_platform = (
        current.platform
        if current is not None and isinstance(getattr(current, "platform", None), str)
        else DOMAIN
    )
    # Unique IDs are unique per platform, not across the whole registry.
    for existing in registry.entities.values():
        if existing.unique_id != new_uid or existing.entity_id == entity_id:
            continue
        existing_domain = (
            existing.domain
            if isinstance(getattr(existing, "domain", None), str)
            else existing.entity_id.split(".", 1)[0]
        )
        existing_platform = (
            existing.platform
            if isinstance(getattr(existing, "platform", None), str)
            else None
        )
        if existing_domain != current_domain:
            continue
        if existing_platform not in (None, current_platform):
            continue
        # Target unique_id already exists — remove the corrupted entity
        _LOGGER.info(
            "Removing duplicate entity %s (unique_id %s conflicts with %s)",
            entity_id,
            old_uid,
            existing.entity_id,
        )
        registry.async_remove(entity_id)
        return True

    # Safe to update
    try:
        registry.async_update_entity(entity_id, new_unique_id=new_uid)
        return True
    except ValueError as err:
        # Shouldn't happen after our check, but handle gracefully
        _LOGGER.warning(
            "Failed to migrate %s unique_id %s -> %s: %s",
            entity_id,
            old_uid,
            new_uid,
            err,
        )
        return False


def _migrate_entity_unique_ids(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> None:
    """Migrate entity unique_ids from older versions to preserve history."""
    registry = er.async_get(hass)

    # Build list first to avoid modifying during iteration
    entities = list(er.async_entries_for_config_entry(registry, entry.entry_id))

    for entity in entities:
        # Skip if entity was already removed
        if entity.entity_id not in registry.entities:
            continue

        uid = entity.unique_id

        # Fix corrupted unique_ids from the beta.19-beta.21 migration bug
        # where repeated _est_ prefixes were added (e.g. _est_est_est_daily_fuel_consumed)
        for new_suffix in _UNIQUE_ID_MIGRATIONS.values():
            # Strip the leading _ to get e.g. "est_daily_fuel_consumed"
            bare = new_suffix.lstrip("_")
            # Check for repeated "est_" prefix pattern
            corrupted = "_est_" + bare
            while corrupted in uid and uid.endswith(corrupted):
                # Strip one extra "est_" layer: _est_est_X -> _est_X
                fixed_uid = uid[: -len(corrupted)] + new_suffix
                if fixed_uid != uid:
                    _LOGGER.info(
                        "Fixing corrupted unique_id %s -> %s",
                        uid,
                        fixed_uid,
                    )
                    if _safe_update_unique_id(registry, entity.entity_id, uid, fixed_uid):
                        uid = fixed_uid
                    else:
                        break
                else:
                    break

        # Skip if entity was removed during corruption fix
        if entity.entity_id not in registry.entities:
            continue

        # Migrate renamed unique_ids (same platform)
        # Guard: skip if already migrated (new_suffix is a substring of old_suffix)
        for old_suffix, new_suffix in _UNIQUE_ID_MIGRATIONS.items():
            if uid.endswith(old_suffix) and not uid.endswith(new_suffix):
                new_unique_id = uid[: -len(old_suffix)] + new_suffix
                _LOGGER.info(
                    "Migrating entity %s unique_id: %s -> %s",
                    entity.entity_id,
                    uid,
                    new_unique_id,
                )
                _safe_update_unique_id(registry, entity.entity_id, uid, new_unique_id)
                break

        # Skip if entity was removed during migration
        if entity.entity_id not in registry.entities:
            continue

        # Remove entities that were replaced by a different platform entity
        for suffix in _UNIQUE_IDS_TO_REMOVE:
            if uid.endswith(suffix):
                _LOGGER.info(
                    "Removing deprecated entity %s (unique_id: %s, "
                    "replaced by new entity on different platform)",
                    entity.entity_id,
                    uid,
                )
                registry.async_remove(entity.entity_id)
                break


def _async_register_heater_services(hass: HomeAssistant) -> None:
    """Register heater services even when setup is still retrying."""
    # Register debug service (only once)
    if not hass.services.has_service(DOMAIN, SERVICE_SEND_COMMAND):
        async def async_send_command(call: ServiceCall) -> None:
            """Handle send_command service call for debugging."""
            command = call.data[ATTR_COMMAND]
            argument = call.data[ATTR_ARGUMENT]
            device_id = call.data.get(ATTR_DEVICE_ID)

            _LOGGER.info(
                "Service %s.%s called: command=%d, argument=%d, device_id=%s",
                DOMAIN, SERVICE_SEND_COMMAND, command, argument, device_id
            )

            target_coords = _select_service_heaters(hass, device_id)

            failures = []
            for coord in target_coords:
                _LOGGER.info("Sending command to heater: %s", coord.address)
                try:
                    if not await coord.async_send_raw_command(command, argument):
                        failures.append(f"{coord.address}: command not confirmed")
                except Exception as err:
                    failures.append(f"{coord.address}: {err}")
            if failures:
                raise HomeAssistantError(
                    "Command failed for " + ", ".join(failures)
                    + f" ({len(target_coords) - len(failures)} confirmed)"
                )

        async_register_admin_service(
            hass,
            DOMAIN,
            SERVICE_SEND_COMMAND,
            async_send_command,
            schema=SERVICE_SEND_COMMAND_SCHEMA,
        )
        _LOGGER.debug("Registered debug service: %s.%s", DOMAIN, SERVICE_SEND_COMMAND)

    # Register set_timer service (only once, issue #48)
    if not hass.services.has_service(DOMAIN, SERVICE_SET_TIMER):
        async def async_set_timer(call: ServiceCall) -> None:
            """Handle set_timer service call (AA55/AA66 encrypted only)."""
            start_time_str = call.data[ATTR_START_TIME]
            duration = call.data[ATTR_DURATION]
            device_id = call.data.get(ATTR_DEVICE_ID)

            # Parse start_time "HH:MM" to minutes from midnight
            try:
                parts = start_time_str.split(":")
                if len(parts) != 2:
                    raise ValueError("Invalid time format")
                hours = int(parts[0])
                minutes = int(parts[1])
                if not (0 <= hours < 24 and 0 <= minutes < 60):
                    raise ValueError("Hours must be 0-23, minutes 0-59")
                start_minutes = hours * 60 + minutes
            except (ValueError, IndexError) as err:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_time_format",
                    translation_placeholders={"time": start_time_str},
                ) from err

            _LOGGER.info(
                "Service %s.%s called: start=%s (%d min), duration=%d min, device_id=%s",
                DOMAIN, SERVICE_SET_TIMER, start_time_str, start_minutes, duration, device_id
            )

            target_coords = _select_service_heaters(
                hass,
                device_id,
                timer_only=True,
                missing_key="no_timer_heater_found",
            )

            for coord in target_coords:
                _LOGGER.info("Setting timer on heater: %s", coord.address)
                try:
                    async with coord.ble_operation():
                        if not await coord.async_set_timer_start(start_minutes):
                            raise HomeAssistantError("The timer start time was not confirmed")
                        if not await coord.async_set_timer_duration(duration):
                            raise HomeAssistantError("Start time accepted, but duration was not confirmed")
                except Exception as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="timer_set_failed",
                        translation_placeholders={
                            "address": coord.address,
                            "error": str(err),
                        },
                    ) from err

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_TIMER,
            async_set_timer,
            schema=SERVICE_SET_TIMER_SCHEMA,
        )
        _LOGGER.debug("Registered timer service: %s.%s", DOMAIN, SERVICE_SET_TIMER)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Diesel Heater integration."""
    # Migrate storage files from old domain if they exist
    await async_migrate_from_old_domain(hass)

    # ------------------------------------------------------------------
    # Bluetooth recovery service — registered at component level (not
    # per-entry) so it is callable even when the config entry is in
    # setup_retry because the heater is unreachable. Classic
    # chicken-and-egg: user needs the service to recover the BT adapter
    # so the entry can finish setup, but service register inside
    # async_setup_entry only runs after a successful entry setup.
    # ------------------------------------------------------------------
    if not hass.services.has_service(DOMAIN, SERVICE_RECOVER_BLUETOOTH):
        async def async_recover_bluetooth(call: ServiceCall) -> dict[str, Any]:
            """Reset one named local Bluetooth adapter at kernel level."""
            try:
                from bluetooth_adapters import get_adapters as _get_adapters
                from bluetooth_auto_recovery import recover_adapter
            except ImportError as err:
                raise HomeAssistantError(
                    "bluetooth_auto_recovery / bluetooth_adapters not available; "
                    "cannot recover the Bluetooth adapter from the integration"
                ) from err

            requested_adapter = call.data[ATTR_ADAPTER]
            try:
                adapters_mgr = _get_adapters()
                await adapters_mgr.refresh()
                adapters = adapters_mgr.adapters
            except Exception as err:
                raise HomeAssistantError(
                    f"Could not enumerate Bluetooth adapters: {err}"
                ) from err

            results: list[dict[str, Any]] = []
            for adapter_name, details in adapters.items():
                if not adapter_name.startswith("hci"):
                    continue
                if adapter_name != requested_adapter:
                    continue
                try:
                    hci_idx = int(adapter_name[3:])
                except ValueError:
                    _LOGGER.warning(
                        "Skipping adapter %s: cannot parse hci index", adapter_name
                    )
                    continue
                mac = (details.get("address") or "").upper()
                _LOGGER.info(
                    "Attempting Bluetooth adapter recovery: %s (mac=%s)",
                    adapter_name,
                    mac,
                )
                try:
                    ok = await recover_adapter(hci_idx, mac, True)
                    results.append(
                        {"adapter": adapter_name, "mac": mac, "recovered": bool(ok)}
                    )
                    _LOGGER.info(
                        "Bluetooth adapter recovery result for %s: %s",
                        adapter_name,
                        ok,
                    )
                except Exception as err:
                    _LOGGER.exception(
                        "Bluetooth adapter recovery failed for %s", adapter_name
                    )
                    results.append(
                        {"adapter": adapter_name, "mac": mac, "error": str(err)}
                    )

            if not results:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="adapter_not_found",
                    translation_placeholders={"adapter": requested_adapter},
                )

            hass.bus.async_fire(
                f"{DOMAIN}_bluetooth_recovered", {"adapters": results}
            )
            return {"adapters": results}

        async_register_admin_service(
            hass,
            DOMAIN,
            SERVICE_RECOVER_BLUETOOTH,
            async_recover_bluetooth,
            schema=SERVICE_RECOVER_BLUETOOTH_SCHEMA,
            supports_response=True,
        )
        _LOGGER.debug(
            "Registered bluetooth recovery service: %s.%s",
            DOMAIN,
            SERVICE_RECOVER_BLUETOOTH,
        )

    _async_register_heater_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DieselHeaterConfigEntry) -> bool:
    """Set up Diesel Heater from a config entry."""
    if entry.data.get(MXR_CONFIG) is True:
        from .mxr import async_setup_entry as async_setup_mxr

        return await async_setup_mxr(hass, entry)
    address: str = entry.data[CONF_ADDRESS].replace("-", ":").upper()

    _LOGGER.debug("Setting up Diesel Heater with address: %s", address)

    # Migrate entity unique_ids from older versions (preserves history)
    _migrate_entity_unique_ids(hass, entry)

    # Get BLE device from Home Assistant's bluetooth integration
    ble_device = bluetooth.async_ble_device_from_address(
        hass, address, connectable=True
    )

    if not ble_device:
        raise ConfigEntryNotReady(
            f"Could not find Diesel Heater with address {address}"
        )

    # Create coordinator
    coordinator = VevorHeaterCoordinator(hass, ble_device, entry)

    initial_timeout = 90.0 if coordinator.is_cronus_device else 30.0
    try:
        await coordinator.async_load_data()
        await asyncio.wait_for(
            coordinator.async_config_entry_first_refresh(), timeout=initial_timeout
        )
        if not coordinator.data.get("connected") or (
            coordinator.protocol_mode == 0 and not coordinator.is_dz06_neo
        ) or (
            coordinator.protocol_mode == 9
            and coordinator.data.get("cronus_controller_type") not in ("air", "water")
        ):
            raise ConfigEntryNotReady("Waiting for a validated heater protocol and capabilities")
    except asyncio.CancelledError:
        await coordinator.async_shutdown()
        raise
    except ConfigEntryNotReady:
        await coordinator.async_shutdown()
        raise
    except Exception as err:
        await coordinator.async_shutdown()
        raise ConfigEntryNotReady(
            f"Waiting for a validated heater status (startup budget {initial_timeout:g}s)"
        ) from err

    # Keep protocol-specific options gated while a future setup is retrying.
    # This value comes only from the validated coordinator, never the entry title.
    if (
        entry.data.get("validated_protocol_mode") != coordinator.protocol_mode
        or entry.data.get("validated_neo_transport") != coordinator.is_dz06_neo
    ):
        hass.config_entries.async_update_entry(
            entry, data={
                **entry.data,
                "validated_protocol_mode": coordinator.protocol_mode,
                "validated_neo_transport": coordinator.is_dz06_neo,
            }
        )
    entry.runtime_data = coordinator
    platforms = _platforms_for(coordinator)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, platforms)
        async_remove_unsupported_entities(hass, entry, coordinator)
    except (Exception, asyncio.CancelledError):
        try:
            await hass.config_entries.async_unload_platforms(entry, platforms)
        except Exception:
            _LOGGER.exception("Failed to unload platforms after setup failed")
        finally:
            del entry.runtime_data
            await coordinator.async_shutdown()
        raise

    _async_register_heater_services(hass)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: DieselHeaterConfigEntry) -> bool:
    """Unload a config entry."""
    if entry.data.get(MXR_CONFIG) is True:
        from .mxr import async_unload_entry as async_unload_mxr

        return await async_unload_mxr(hass, entry)
    coordinator: VevorHeaterCoordinator = entry.runtime_data
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, _platforms_for(coordinator)):
        # Save fuel data before shutdown
        await coordinator.async_save_data()
        await coordinator.async_shutdown()

    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: DieselHeaterConfigEntry) -> None:
    """Remove private Bluetooth credentials when the user removes the heater."""
    if entry.data.get(MXR_CONFIG) is True:
        from .mxr import credential_store

        await credential_store(hass, entry.data[CONF_ADDRESS]).async_remove()
