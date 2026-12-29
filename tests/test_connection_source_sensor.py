"""Bluetooth connection source sensor uses the user-set adapter name."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.diesel_heater.connection_source_sensor import (
    ConnectionSourceSensor,
)

from . import conftest  # noqa: F401


def test_connection_source_sensor_uses_user_set_adapter_name(monkeypatch):
    parent = SimpleNamespace(name="Buttons 4b8d48", name_by_user="Buttons")
    scanner_device = SimpleNamespace(
        name="Buttons 4b8d48 (A0:B7:65:4B:8D:4A)",
        name_by_user=None,
        via_device_id="parent-buttons",
    )
    registry = SimpleNamespace(
        async_get_device=lambda connections=None, identifiers=None: scanner_device,
        async_get=lambda device_id: parent if device_id == "parent-buttons" else None,
    )
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)

    coordinator = SimpleNamespace(
        address="DC:32:62:1D:93:42",
        _recovery_connection_source="A0:B7:65:4B:8D:4A",
        _client=None,
        session=None,
        last_update_success=True,
    )
    sensor = ConnectionSourceSensor(coordinator)
    sensor.hass = MagicMock()
    assert sensor.native_value == "Buttons"
    assert sensor.extra_state_attributes["source"] == "A0:B7:65:4B:8D:4A"


def test_connection_source_sensor_uses_usb_adapter_model_name(monkeypatch):
    adapter = SimpleNamespace(
        name="hci0 (E8:48:B8:C8:20:00)",
        name_by_user=None,
        model="TP-Link UB500 Adapter (2357:0604)",
        via_device_id=None,
    )
    registry = SimpleNamespace(
        async_get_device=lambda connections=None, identifiers=None: adapter,
        async_get=lambda device_id: None,
    )
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)

    coordinator = SimpleNamespace(
        address="DC:32:62:1D:93:42",
        _recovery_connection_source="E8:48:B8:C8:20:00",
        _client=None,
        session=None,
        last_update_success=True,
    )
    sensor = ConnectionSourceSensor(coordinator)
    sensor.hass = MagicMock()
    assert sensor.native_value == "TP-Link UB500"


def test_connection_source_sensor_includes_the_adapter_area(monkeypatch):
    parent = SimpleNamespace(
        name="Buttons 4b8d48",
        name_by_user="Buttons",
        area_id="garage",
    )
    scanner_device = SimpleNamespace(
        name="Buttons 4b8d48 (A0:B7:65:4B:8D:4A)",
        name_by_user=None,
        via_device_id="parent-buttons",
        area_id="garage",
    )
    registry = SimpleNamespace(
        async_get_device=lambda connections=None, identifiers=None: scanner_device,
        async_get=lambda device_id: parent if device_id == "parent-buttons" else None,
    )
    area_registry = SimpleNamespace(
        async_get_area=lambda area_id: SimpleNamespace(name="Garage") if area_id == "garage" else None,
    )
    import homeassistant.helpers.area_registry as area_registry_mod
    import homeassistant.helpers.device_registry as device_registry

    import custom_components.diesel_heater.bluetooth_source as bluetooth_source

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    monkeypatch.setattr(area_registry_mod, "async_get", lambda hass: area_registry)
    monkeypatch.setattr(
        bluetooth_source.bluetooth,
        "async_current_scanners",
        lambda hass: [SimpleNamespace(source="A0:B7:65:4B:8D:4A")],
    )

    coordinator = SimpleNamespace(
        address="DC:32:62:1D:93:42",
        _recovery_connection_source="A0:B7:65:4B:8D:4A",
        _client=None,
        session=None,
        last_update_success=True,
    )
    sensor = ConnectionSourceSensor(coordinator)
    sensor.hass = MagicMock()
    assert sensor.native_value == "Buttons (Garage)"
    assert sensor.extra_state_attributes["source"] == "A0:B7:65:4B:8D:4A"


def test_connection_source_sensor_numbers_same_name_and_area(monkeypatch):
    adapters = {
        "AA:BB:CC:DD:EE:01": SimpleNamespace(
            name="hci0 (AA:BB:CC:DD:EE:01)",
            name_by_user=None,
            model="TP-Link UB500 Adapter (2357:0604)",
            via_device_id=None,
            area_id="basement",
        ),
        "AA:BB:CC:DD:EE:02": SimpleNamespace(
            name="hci1 (AA:BB:CC:DD:EE:02)",
            name_by_user=None,
            model="TP-Link UB500 Adapter (2357:0604)",
            via_device_id=None,
            area_id="basement",
        ),
    }
    registry = SimpleNamespace(
        async_get_device=lambda connections=None, identifiers=None: adapters[next(iter(connections))[1]],
        async_get=lambda device_id: None,
    )
    area_registry = SimpleNamespace(
        async_get_area=lambda area_id: SimpleNamespace(name="Basement") if area_id == "basement" else None,
    )
    import homeassistant.helpers.area_registry as area_registry_mod
    import homeassistant.helpers.device_registry as device_registry

    import custom_components.diesel_heater.bluetooth_source as bluetooth_source

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    monkeypatch.setattr(area_registry_mod, "async_get", lambda hass: area_registry)
    monkeypatch.setattr(
        bluetooth_source.bluetooth,
        "async_current_scanners",
        lambda hass: [SimpleNamespace(source=source) for source in adapters],
    )

    coordinator = SimpleNamespace(
        address="DC:32:62:1D:93:42",
        _recovery_connection_source="AA:BB:CC:DD:EE:02",
        _client=None,
        session=None,
        last_update_success=True,
    )
    sensor = ConnectionSourceSensor(coordinator)
    sensor.hass = MagicMock()
    assert sensor.native_value == "TP-Link UB500 (Basement) 2"
