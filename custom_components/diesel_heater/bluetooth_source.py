"""Resolve a heater BLE device through Auto or one chosen Bluetooth source."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components import bluetooth

AUTO_BLUETOOTH_SOURCE = "auto"


def preferred_bluetooth_source(data: Mapping[str, Any] | None) -> str | None:
    """Return a pinned scanner source, or None when Auto should choose."""
    if not isinstance(data, Mapping):
        return None
    value = data.get("bluetooth_source", AUTO_BLUETOOTH_SOURCE)
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or value.lower() == AUTO_BLUETOOTH_SOURCE:
        return None
    return value.upper()


def ble_device_for_address(hass, address: str, preferred_source: str | None = None):
    """Return the connectable BLE device for Auto or one pinned source."""
    if not address:
        return None
    if not preferred_source:
        return bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    wanted = preferred_source.upper()
    try:
        scanner_devices = bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)
    except Exception:
        return None
    for item in scanner_devices or ():
        scanner = getattr(item, "scanner", None)
        source = getattr(scanner, "source", None)
        if isinstance(source, str) and source.upper() == wanted:
            return getattr(item, "ble_device", None)
    return None


def ble_device_for_entry(hass, entry, address: str):
    """Return the BLE device allowed by this heater's saved source option."""
    data = getattr(entry, "data", None)
    return ble_device_for_address(hass, address, preferred_bluetooth_source(data))


def _string_label(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _model_label(value: Any) -> str | None:
    """Return a readable model name, without a trailing USB ID suffix."""
    label = _string_label(value)
    if not label:
        return None
    if label.endswith(")") and " (" in label:
        head, tail = label.rsplit(" (", 1)
        ident = tail[:-1]
        if ":" in ident and all(part.isalnum() for part in ident.split(":")):
            label = head.strip() or label
    if label.lower().endswith(" adapter"):
        stripped = label[: -len(" adapter")].strip()
        if stripped:
            return stripped
    return label


def _hci_name(value: str | None) -> bool:
    if not value:
        return False
    lowered = value.strip().lower()
    return lowered.startswith("hci") and (len(lowered) == 4 or lowered[3:4].isdigit() or lowered[3:4] == " ")


def _devices_for_source(registry, connection_type: str, source: str) -> list:
    connection = (connection_type, source)
    getter = getattr(registry, "async_get_devices", None)
    if callable(getter):
        try:
            devices = getter(connections={connection})
        except TypeError:
            devices = None
        if isinstance(devices, list) and devices:
            return devices
    devices = []
    device = None
    async_get_device = getattr(registry, "async_get_device", None)
    if callable(async_get_device):
        device = async_get_device(connections={connection})
        if device is not None:
            devices.append(device)
    registry_devices = getattr(registry, "devices", None)
    values = getattr(registry_devices, "values", None)
    if callable(values):
        for item in values():
            connections = getattr(item, "connections", None) or ()
            if connection in connections and item not in devices:
                devices.append(item)
    return devices


def _registry_candidates(hass, source: str) -> tuple[list, list]:
    """Return parent devices and matching registry devices for one source."""
    if hass is None:
        return [], []
    try:
        from homeassistant.helpers import device_registry as dr

        registry = dr.async_get(hass)
        connection_type = getattr(dr, "CONNECTION_BLUETOOTH", "bluetooth")
        if not isinstance(connection_type, str):
            connection_type = "bluetooth"
        devices = _devices_for_source(registry, connection_type, source)
        parents = []
        async_get = getattr(registry, "async_get", None)
        for device in devices:
            via_device_id = getattr(device, "via_device_id", None)
            if isinstance(via_device_id, str) and via_device_id and callable(async_get):
                parent = async_get(via_device_id)
                if parent is not None:
                    parents.append(parent)
        return parents, devices
    except Exception:
        return [], []


def _adapter_name(parents: list, devices: list, scanner_name: str | None, source: str) -> str:
    """Prefer a user-set name, then a local adapter model name."""
    for candidate in (*parents, *devices):
        label = _string_label(getattr(candidate, "name_by_user", None))
        if label:
            return label
    for device in devices:
        if getattr(device, "via_device_id", None):
            continue
        model = _model_label(getattr(device, "model", None))
        if model:
            return model
    for candidate in (*parents, *devices):
        label = _string_label(getattr(candidate, "name", None))
        if label and not _hci_name(label):
            return label
    fallback = _string_label(scanner_name)
    if fallback and not _hci_name(fallback):
        return fallback
    return source


def _area_name(hass, parents: list, devices: list) -> str | None:
    """Return the Home Assistant area for the adapter or its parent device."""
    if hass is None:
        return None
    try:
        from homeassistant.helpers import area_registry as ar

        registry = ar.async_get(hass)
        getter = getattr(registry, "async_get_area", None)
        if not callable(getter):
            return None
        for candidate in (*parents, *devices):
            area_id = getattr(candidate, "area_id", None)
            if not isinstance(area_id, str) or not area_id:
                continue
            area = getter(area_id)
            label = _string_label(getattr(area, "name", None) if area is not None else None)
            if label:
                return label
    except Exception:
        return None
    return None


def _base_adapter_label(hass, source: str, scanner_name: str | None = None) -> str:
    """Return the adapter name, with its area when Home Assistant has one."""
    parents, devices = _registry_candidates(hass, source)
    name = _adapter_name(parents, devices, scanner_name, source)
    area = _area_name(hass, parents, devices)
    if area:
        return f"{name} ({area})"
    return name


def _known_scanner_sources(hass, extra_source: str | None = None) -> list[str]:
    """Return every Bluetooth scanner source Home Assistant currently knows."""
    sources: list[str] = []
    seen: set[str] = set()
    scanners: Any = ()
    if hass is not None:
        try:
            current_scanners = getattr(bluetooth, "async_current_scanners", None)
            scanners = (current_scanners(hass) or ()) if callable(current_scanners) else ()
        except Exception:
            scanners = ()
    iterator: list[Any]
    try:
        iterator = list(scanners)
    except Exception:
        iterator = []
    for scanner in iterator:
        source = getattr(scanner, "source", None)
        if not isinstance(source, str) or not source:
            continue
        value = source.upper()
        if value not in seen:
            sources.append(value)
            seen.add(value)
    if extra_source and extra_source not in seen:
        sources.append(extra_source)
    return sources


def _labels_for_sources(hass, sources: list[str], scanner_names: dict[str, str] | None = None) -> dict[str, str]:
    """Build unique labels, numbering adapters that share a name and area."""
    names = scanner_names or {}
    bases = {source: _base_adapter_label(hass, source, names.get(source)) for source in sources}
    groups: dict[str, list[str]] = {}
    for source, base in bases.items():
        groups.setdefault(base, []).append(source)
    labels: dict[str, str] = {}
    for base, members in groups.items():
        ordered = sorted(members)
        if len(ordered) == 1:
            labels[ordered[0]] = base
            continue
        for index, source in enumerate(ordered, start=1):
            labels[source] = f"{base} {index}"
    return labels


def adapter_label_for_source(hass, source: str, scanner_name: str | None = None) -> str:
    """Return the adapter name and area, numbering same-name same-area duplicates."""
    source = source.upper()
    scanner_names = {source: scanner_name} if scanner_name else None
    labels = _labels_for_sources(hass, _known_scanner_sources(hass, source), scanner_names)
    return labels.get(source) or _base_adapter_label(hass, source, scanner_name)


def bluetooth_source_choices(hass, address: str | None, current: str | None = None) -> list[dict[str, str]]:
    """Build Auto plus every source that currently sees this heater."""
    choices = [{"value": AUTO_BLUETOOTH_SOURCE, "label": "Auto"}]
    seen = {AUTO_BLUETOOTH_SOURCE}
    scanner_names: dict[str, str] = {}
    seeing: list[str] = []
    if hass is not None and address:
        scanner_devices: Any
        try:
            scanner_devices = bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)
        except Exception:
            scanner_devices = ()
        for item in scanner_devices or ():
            scanner = getattr(item, "scanner", None)
            source = getattr(scanner, "source", None)
            if not isinstance(source, str) or not source:
                continue
            value = source.upper()
            if value in seen:
                continue
            seeing.append(value)
            seen.add(value)
            name = getattr(scanner, "name", None)
            if isinstance(name, str) and name:
                scanner_names[value] = name
    missing = None
    if isinstance(current, str) and current.strip():
        pinned = current.strip()
        if pinned.lower() != AUTO_BLUETOOTH_SOURCE:
            pinned = pinned.upper()
            if pinned not in seen:
                missing = pinned
    label_sources = _known_scanner_sources(hass)
    for candidate in (*seeing, missing):
        if candidate and candidate not in label_sources:
            label_sources.append(candidate)
    labels = _labels_for_sources(hass, label_sources, scanner_names)
    for value in seeing:
        choices.append(
            {
                "value": value,
                "label": labels.get(value) or adapter_label_for_source(hass, value, scanner_names.get(value)),
            }
        )
    if missing:
        label = labels.get(missing) or adapter_label_for_source(hass, missing)
        if label == missing:
            label = f"{missing} (not currently seeing this heater)"
        choices.append({"value": missing, "label": label})
    return choices
