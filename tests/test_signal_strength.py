"""Tests for the last-advertisement signal strength sensor."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.diesel_heater.connection_source_sensor import ConnectionSourceSensor
from custom_components.diesel_heater.sensor import (
    VevorSignalStrengthSensor,
    async_setup_entry,
)
from custom_components.diesel_heater.signal_strength import last_advertisement_signal

from . import conftest  # noqa: F401


def _coordinator(*, last_update_success: bool = True) -> MagicMock:
    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.hass = MagicMock()
    coordinator.last_update_success = last_update_success
    coordinator.protocol_mode = 1
    coordinator.data = {}
    return coordinator


def _advertisement(*, rssi: int = -67, source: str = "esp32-shed", age: float = 12.0):
    import time

    return SimpleNamespace(rssi=rssi, source=source, time=time.monotonic() - age)


def test_last_advertisement_signal_reads_rssi_adapter_and_time():
    hass = MagicMock()
    advertisement = _advertisement()
    scanner = SimpleNamespace(name="Shed Proxy")

    with (
        patch(
            "custom_components.diesel_heater.signal_strength.bluetooth.async_last_service_info",
            return_value=advertisement,
        ),
        patch(
            "custom_components.diesel_heater.signal_strength.bluetooth.async_scanner_by_source",
            return_value=scanner,
        ),
    ):
        signal = last_advertisement_signal(hass, "AA:BB:CC:DD:EE:FF")

    assert signal is not None
    assert signal.rssi == -67
    assert signal.adapter == "Shed Proxy"
    assert signal.last_seen is not None
    assert "T" in signal.last_seen


def test_last_advertisement_signal_ignores_missing_rssi():
    hass = MagicMock()
    with patch(
        "custom_components.diesel_heater.signal_strength.bluetooth.async_last_service_info",
        return_value=SimpleNamespace(rssi=-127, source="hci0", time=1.0),
    ):
        assert last_advertisement_signal(hass, "AA:BB:CC:DD:EE:FF") is None


def test_signal_sensor_reports_last_advertisement_when_poll_failed():
    coordinator = _coordinator(last_update_success=False)
    sensor = VevorSignalStrengthSensor(coordinator)
    advertisement = _advertisement(rssi=-81, source="hci0")

    with (
        patch(
            "custom_components.diesel_heater.signal_strength.bluetooth.async_last_service_info",
            return_value=advertisement,
        ),
        patch(
            "custom_components.diesel_heater.signal_strength.bluetooth.async_scanner_by_source",
            return_value=SimpleNamespace(name="hci0"),
        ),
    ):
        assert sensor.native_value == -81
        assert sensor.available is True
        assert sensor.extra_state_attributes["adapter"] == "hci0"
        assert "last_seen" in sensor.extra_state_attributes
        assert sensor._attr_entity_registry_enabled_default is False


def test_signal_sensor_unavailable_without_advertisement():
    coordinator = _coordinator()
    sensor = VevorSignalStrengthSensor(coordinator)

    with patch(
        "custom_components.diesel_heater.signal_strength.bluetooth.async_last_service_info",
        return_value=None,
    ):
        assert sensor.native_value is None
        assert sensor.available is False
        assert sensor.extra_state_attributes == {}


@pytest.mark.asyncio
async def test_setup_adds_disabled_signal_sensor():
    coordinator = _coordinator()
    coordinator.protocol_mode = 1
    coordinator.is_dz06_neo = False
    coordinator.is_warm_drive_controller = False
    coordinator.has_cronus_fuel_estimate = False
    entry = MagicMock()
    entry.runtime_data = coordinator
    entry.data = {}
    add = MagicMock()

    await async_setup_entry(MagicMock(), entry, add)

    sensors = add.call_args[0][0]
    signal = [entity for entity in sensors if isinstance(entity, VevorSignalStrengthSensor)]
    assert len(signal) == 1
    assert signal[0]._attr_entity_registry_enabled_default is False
    source = [entity for entity in sensors if isinstance(entity, ConnectionSourceSensor)]
    assert len(source) == 1
