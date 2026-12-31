"""Auto remains the default Bluetooth path unless a source is pinned."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.diesel_heater.bluetooth_source import (
    ble_device_for_address,
    bluetooth_source_choices,
    preferred_bluetooth_source,
)

from . import conftest  # noqa: F401


def test_missing_or_auto_source_means_auto():
    assert preferred_bluetooth_source({}) is None
    assert preferred_bluetooth_source({"bluetooth_source": "auto"}) is None
    assert preferred_bluetooth_source({"bluetooth_source": "AUTO"}) is None
    assert preferred_bluetooth_source({"bluetooth_source": "b0:a7:32:81:ed:da"}) == "B0:A7:32:81:ED:DA"


def test_auto_uses_home_assistant_path_choice():
    hass = MagicMock()
    device = object()
    with patch(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_ble_device_from_address",
        return_value=device,
    ) as lookup:
        assert ble_device_for_address(hass, "DC:32:62:1D:93:42") is device
    lookup.assert_called_once_with(hass, "DC:32:62:1D:93:42", connectable=True)


def test_pinned_source_uses_only_that_scanner():
    hass = MagicMock()
    wanted = SimpleNamespace(
        scanner=SimpleNamespace(source="B0:A7:32:81:ED:DA", name="Garage"),
        ble_device="garage-device",
    )
    other = SimpleNamespace(
        scanner=SimpleNamespace(source="A0:B7:65:4B:8D:48", name="Buttons 4b8d48"),
        ble_device="buttons-device",
    )
    with (
        patch(
            "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
            return_value=[other, wanted],
        ),
        patch(
            "custom_components.diesel_heater.bluetooth_source.bluetooth.async_ble_device_from_address",
        ) as auto_lookup,
    ):
        assert ble_device_for_address(hass, "DC:32:62:1D:93:42", "B0:A7:32:81:ED:DA") == "garage-device"
    auto_lookup.assert_not_called()


def test_pinned_source_does_not_fall_back_to_auto():
    hass = MagicMock()
    other = SimpleNamespace(
        scanner=SimpleNamespace(source="A0:B7:65:4B:8D:48", name="Buttons 4b8d48"),
        ble_device="buttons-device",
    )
    with patch(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        return_value=[other],
    ):
        assert ble_device_for_address(hass, "DC:32:62:1D:93:42", "B0:A7:32:81:ED:DA") is None


def test_choices_default_to_auto_and_keep_a_missing_saved_source():
    hass = MagicMock()
    seen = SimpleNamespace(
        scanner=SimpleNamespace(source="A0:B7:65:4B:8D:48", name="Buttons 4b8d48"),
        ble_device="buttons-device",
    )
    with patch(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        return_value=[seen],
    ):
        choices = bluetooth_source_choices(hass, "DC:32:62:1D:93:42", "B0:A7:32:81:ED:DA")
    assert choices[0] == {"value": "auto", "label": "Auto"}
    assert {
        "value": "A0:B7:65:4B:8D:48",
        "label": "Buttons 4b8d48",
    } in choices
    assert choices[-1]["value"] == "B0:A7:32:81:ED:DA"


def test_choices_do_not_repeat_a_mac_already_in_the_scanner_name(monkeypatch):
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        lambda hass, address, connectable=True: [
            SimpleNamespace(
                scanner=SimpleNamespace(
                    source="A0:B7:65:4B:8D:4A",
                    name="buttons-4b8d48 (A0:B7:65:4B:8D:4A)",
                ),
                ble_device=object(),
            )
        ],
    )
    choices = bluetooth_source_choices(object(), "DC:32:62:1D:93:42")
    assert {
        "value": "A0:B7:65:4B:8D:4A",
        "label": "buttons-4b8d48 (A0:B7:65:4B:8D:4A)",
    } in choices


def test_choices_use_the_user_set_parent_device_name(monkeypatch):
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
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        lambda hass, address, connectable=True: [
            SimpleNamespace(
                scanner=SimpleNamespace(
                    source="A0:B7:65:4B:8D:4A",
                    name="buttons-4b8d48 (A0:B7:65:4B:8D:4A)",
                ),
                ble_device=object(),
            )
        ],
    )
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    choices = bluetooth_source_choices(object(), "DC:32:62:1D:93:42")
    assert {"value": "A0:B7:65:4B:8D:4A", "label": "Buttons"} in choices


def test_choices_use_usb_adapter_model_name(monkeypatch):
    sparse = SimpleNamespace(
        name="hci0 (E8:48:B8:C8:20:00)",
        name_by_user=None,
        model=None,
        via_device_id=None,
        connections={("bluetooth", "E8:48:B8:C8:20:00")},
    )
    adapter = SimpleNamespace(
        name="hci0 (E8:48:B8:C8:20:00)",
        name_by_user=None,
        model="TP-Link UB500 Adapter (2357:0604)",
        via_device_id=None,
        connections={("bluetooth", "E8:48:B8:C8:20:00")},
    )
    registry = SimpleNamespace(
        async_get_device=lambda connections=None, identifiers=None: sparse,
        async_get_devices=lambda connections=None, identifiers=None, config_entry_id=None: [
            sparse,
            adapter,
        ],
        async_get=lambda device_id: None,
    )
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        lambda hass, address, connectable=True: [
            SimpleNamespace(
                scanner=SimpleNamespace(
                    source="E8:48:B8:C8:20:00",
                    name="hci0 (E8:48:B8:C8:20:00)",
                ),
                ble_device=object(),
            )
        ],
    )
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    choices = bluetooth_source_choices(object(), "DC:32:62:1D:93:42")
    assert {"value": "E8:48:B8:C8:20:00", "label": "TP-Link UB500"} in choices


def test_choices_include_the_adapter_area(monkeypatch):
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
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        lambda hass, address, connectable=True: [
            SimpleNamespace(
                scanner=SimpleNamespace(
                    source="A0:B7:65:4B:8D:4A",
                    name="buttons-4b8d48 (A0:B7:65:4B:8D:4A)",
                ),
                ble_device=object(),
            )
        ],
    )
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_current_scanners",
        lambda hass: [
            SimpleNamespace(source="A0:B7:65:4B:8D:4A", name="Buttons"),
        ],
    )
    import homeassistant.helpers.area_registry as area_registry_mod
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    monkeypatch.setattr(area_registry_mod, "async_get", lambda hass: area_registry)
    choices = bluetooth_source_choices(object(), "DC:32:62:1D:93:42")
    assert {"value": "A0:B7:65:4B:8D:4A", "label": "Buttons (Garage)"} in choices


def test_choices_use_usb_model_name_and_area(monkeypatch):
    adapter = SimpleNamespace(
        name="hci0 (E8:48:B8:C8:20:00)",
        name_by_user=None,
        model="TP-Link UB500 Adapter (2357:0604)",
        via_device_id=None,
        area_id="basement",
        connections={("bluetooth", "E8:48:B8:C8:20:00")},
    )
    registry = SimpleNamespace(
        async_get_device=lambda connections=None, identifiers=None: adapter,
        async_get_devices=lambda connections=None, identifiers=None, config_entry_id=None: [
            adapter,
        ],
        async_get=lambda device_id: None,
    )
    area_registry = SimpleNamespace(
        async_get_area=lambda area_id: SimpleNamespace(name="Basement") if area_id == "basement" else None,
    )
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        lambda hass, address, connectable=True: [
            SimpleNamespace(
                scanner=SimpleNamespace(
                    source="E8:48:B8:C8:20:00",
                    name="hci0 (E8:48:B8:C8:20:00)",
                ),
                ble_device=object(),
            )
        ],
    )
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_current_scanners",
        lambda hass: [
            SimpleNamespace(source="E8:48:B8:C8:20:00", name="hci0"),
        ],
    )
    import homeassistant.helpers.area_registry as area_registry_mod
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    monkeypatch.setattr(area_registry_mod, "async_get", lambda hass: area_registry)
    choices = bluetooth_source_choices(object(), "DC:32:62:1D:93:42")
    assert {
        "value": "E8:48:B8:C8:20:00",
        "label": "TP-Link UB500 (Basement)",
    } in choices


def test_same_name_and_area_adapters_are_numbered(monkeypatch):
    adapters = {
        "AA:BB:CC:DD:EE:01": SimpleNamespace(
            name="hci0 (AA:BB:CC:DD:EE:01)",
            name_by_user=None,
            model="TP-Link UB500 Adapter (2357:0604)",
            via_device_id=None,
            area_id="basement",
            connections={("bluetooth", "AA:BB:CC:DD:EE:01")},
        ),
        "AA:BB:CC:DD:EE:02": SimpleNamespace(
            name="hci1 (AA:BB:CC:DD:EE:02)",
            name_by_user=None,
            model="TP-Link UB500 Adapter (2357:0604)",
            via_device_id=None,
            area_id="basement",
            connections={("bluetooth", "AA:BB:CC:DD:EE:02")},
        ),
    }

    def async_get_device(connections=None, identifiers=None):
        source = next(iter(connections))[1]
        return adapters[source]

    def async_get_devices(connections=None, identifiers=None, config_entry_id=None):
        source = next(iter(connections))[1]
        return [adapters[source]]

    registry = SimpleNamespace(
        async_get_device=async_get_device,
        async_get_devices=async_get_devices,
        async_get=lambda device_id: None,
    )
    area_registry = SimpleNamespace(
        async_get_area=lambda area_id: SimpleNamespace(name="Basement") if area_id == "basement" else None,
    )
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_scanner_devices_by_address",
        lambda hass, address, connectable=True: [
            SimpleNamespace(
                scanner=SimpleNamespace(source=source, name=f"hci ({source})"),
                ble_device=object(),
            )
            for source in adapters
        ],
    )
    monkeypatch.setattr(
        "custom_components.diesel_heater.bluetooth_source.bluetooth.async_current_scanners",
        lambda hass: [SimpleNamespace(source=source) for source in adapters],
    )
    import homeassistant.helpers.area_registry as area_registry_mod
    import homeassistant.helpers.device_registry as device_registry

    monkeypatch.setattr(device_registry, "async_get", lambda hass: registry)
    monkeypatch.setattr(area_registry_mod, "async_get", lambda hass: area_registry)
    choices = bluetooth_source_choices(object(), "DC:32:62:1D:93:42")
    assert {
        "value": "AA:BB:CC:DD:EE:01",
        "label": "TP-Link UB500 (Basement) 1",
    } in choices
    assert {
        "value": "AA:BB:CC:DD:EE:02",
        "label": "TP-Link UB500 (Basement) 2",
    } in choices
