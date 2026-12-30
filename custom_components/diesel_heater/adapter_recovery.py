"""Recover the recorded connection source without guessing another adapter."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

_COOLDOWN = 300
_ADVERTISEMENT_MAX_AGE = 60
_RECOVERIES_KEY = "diesel_heater_adapter_recoveries"


def connection_source(client) -> str | None:
    """Read the device selected by the actual Bleak backend."""
    backend = getattr(client, "_backend", None)
    device = getattr(backend, "_ble_device", None)
    details = getattr(device, "details", None)
    if isinstance(details, dict):
        source = details.get("source")
        if isinstance(source, str) and source:
            return source.upper()
    device_info = getattr(backend, "_device_info", None)
    adapter_path = device_info.get("Adapter") if isinstance(device_info, dict) else None
    adapter = adapter_path.rsplit("/", 1)[-1] if isinstance(adapter_path, str) else getattr(backend, "_adapter", None)
    if isinstance(adapter, str) and adapter.startswith("hci") and adapter[3:].isdigit():
        return adapter.upper()
    return None


def scanner_display_name(hass, source: str | None) -> str | None:
    """Return the public Bluetooth scanner name for a recorded source."""
    if not source:
        return None
    try:
        scanner = bluetooth.async_scanner_by_source(hass, source)
    except Exception:  # pragma: no cover - defensive HA lookup
        return source
    name = getattr(scanner, "name", None) if scanner is not None else None
    return str(name) if name else source


def esphome_device_for_source(hass, source: str) -> Any | None:
    """Return the ESPHome device that owns the Bluetooth scanner for source."""
    if not source:
        return None
    registry = dr.async_get(hass)
    connection_type = dr.CONNECTION_BLUETOOTH
    if not isinstance(connection_type, str):
        connection_type = "bluetooth"
    scanner = registry.async_get_device(
        connections={(connection_type, source.upper())}
    )
    via_device_id = getattr(scanner, "via_device_id", None) if scanner else None
    if not via_device_id:
        return None
    parent = registry.async_get(via_device_id)
    if parent is None:
        return None
    for entry_id in getattr(parent, "config_entries", ()) or ():
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and getattr(entry, "domain", None) == "esphome":
            return parent
    return None


def matching_esphome_entries(hass, source: str) -> list[Any]:
    """Return ESPHome entries linked to the recorded Bluetooth source."""
    device = esphome_device_for_source(hass, source)
    if device is None:
        return []
    entries = []
    for entry_id in getattr(device, "config_entries", ()) or ():
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and getattr(entry, "domain", None) == "esphome":
            entries.append(entry)
    return entries


async def recover_proxy(hass, source: str) -> bool:
    """Restart only the matching ESPHome device through its restart entity."""
    device = esphome_device_for_source(hass, source)
    if device is None:
        return False
    registry = er.async_get(hass)
    candidates = [
        entity
        for entity in er.async_entries_for_device(registry, device.id)
        if entity.domain == "button"
        and entity.platform == "esphome"
        and entity.disabled_by is None
        and (entity.device_class or entity.original_device_class) == "restart"
        and getattr(entity, "original_icon", None) == "mdi:restart"
        and (state := hass.states.get(entity.entity_id)) is not None
        and state.state != "unavailable"
    ]
    if len(candidates) != 1:
        return False
    if not claim_recovery(hass, source):
        return False
    await hass.services.async_call("button", "press", {"entity_id": candidates[0].entity_id}, blocking=True)
    return True


def claim_recovery(hass, source: str) -> bool:
    """Share a cooldown across all heaters using one adapter."""
    data = getattr(hass, "data", None)
    if not isinstance(data, dict):
        return True
    recoveries = data.setdefault(_RECOVERIES_KEY, {})
    now = time.monotonic()
    if source in recoveries and now - recoveries[source] < _COOLDOWN:
        return False
    recoveries[source] = now
    return True


def recent_advertisement(hass, address: str) -> bool:
    """Return True when Home Assistant still recently heard this heater."""
    try:
        info = bluetooth.async_last_service_info(hass, address, connectable=True)
    except Exception:
        return False
    if info is None:
        return False
    try:
        age = time.monotonic() - float(info.time)
    except (TypeError, ValueError, AttributeError):
        return False
    return 0 <= age <= _ADVERTISEMENT_MAX_AGE


def resolve_local_hci(adapters: dict, source: str | None) -> tuple[int, str] | None:
    """Return the local HCI adapter that matches the recorded connection source."""
    if not source:
        return None
    source = source.upper()
    for name, details in adapters.items():
        if not name.startswith("hci"):
            continue
        adapter_mac = (details.get("address") or "").upper()
        if adapter_mac and (adapter_mac == source or name.upper() == source):
            try:
                return int(name[3:]), adapter_mac
            except ValueError:
                return None
    return None


async def recover_recorded_source(
    hass,
    logger,
    address: str,
    source: str | None,
    consecutive_failures: int,
    cleanup: Callable[[], Awaitable[None]],
) -> bool:
    """Recover the recorded local adapter or ESPHome proxy for one heater."""
    if not source:
        await cleanup()
        return False
    if not recent_advertisement(hass, address):
        await cleanup()
        return False
    if matching_esphome_entries(hass, source):
        await cleanup()
        try:
            recovered = await recover_proxy(hass, source)
        except Exception:
            logger.exception("ESPHome recovery failed for %s", source)
            return False
        if recovered:
            hass.bus.async_fire(
                "diesel_heater_bluetooth_recovered",
                {
                    "source": "coordinator_auto_recovery",
                    "address": address,
                    "adapter": source,
                    "consecutive_failures": consecutive_failures,
                },
            )
        return recovered

    try:
        from bluetooth_adapters import get_adapters as _get_adapters
        from bluetooth_auto_recovery import recover_adapter
    except ImportError as err:
        logger.warning(
            "bluetooth_auto_recovery unavailable; cannot auto-recover BT: %s",
            err,
        )
        await cleanup()
        return False

    try:
        adapters_mgr = _get_adapters()
        await adapters_mgr.refresh()
        adapters = adapters_mgr.adapters
    except asyncio.CancelledError:
        await cleanup()
        raise
    except Exception as err:  # pragma: no cover - defensive
        logger.warning("Could not enumerate Bluetooth adapters for auto-recovery: %s", err)
        await cleanup()
        return False

    target = resolve_local_hci(adapters, source)
    if target is None:
        logger.info(
            "Skipping kernel BT recovery for %s: recorded source %s is not a local HCI adapter",
            address,
            source,
        )
        await cleanup()
        return False

    hci_idx, mac = target
    if not claim_recovery(hass, mac):
        await cleanup()
        return False
    logger.info(
        "Auto-recovering BT adapter hci%d (mac=%s) after %d consecutive failures on heater %s",
        hci_idx,
        mac,
        consecutive_failures,
        address,
    )
    recovered = False
    try:
        recovered = bool(await recover_adapter(hci_idx, mac, True))
    except Exception as err:
        logger.exception("Adapter recovery raised for hci%d (%s): %s", hci_idx, mac, err)

    finally:
        await cleanup()

    if recovered:
        hass.bus.async_fire(
            "diesel_heater_bluetooth_recovered",
            {
                "source": "coordinator_auto_recovery",
                "address": address,
                "adapter": f"hci{hci_idx}",
                "adapter_mac": mac,
                "consecutive_failures": consecutive_failures,
            },
        )
    return recovered
