"""Last advertisement signal strength from Home Assistant's Bluetooth manager."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothCallbackMatcher
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback

# Bleak and habluetooth use -127 when an advertisement has no usable RSSI.
MISSING_RSSI = -127


@dataclass(frozen=True)
class AdvertisementSignal:
    """One usable last-advertisement signal reading."""

    rssi: int
    adapter: str | None
    last_seen: str | None


def _usable_rssi(rssi: Any) -> int | None:
    """Return a usable advertisement RSSI, or None when the value is missing."""
    if rssi is None:
        return None
    try:
        value = int(rssi)
    except (TypeError, ValueError):
        return None
    if value >= 0 or value <= MISSING_RSSI:
        return None
    return value


def _adapter_name(hass: HomeAssistant, source: str | None) -> str | None:
    """Return the scanner name for an advertisement source when HA still has it."""
    if not source:
        return None
    try:
        scanner = bluetooth.async_scanner_by_source(hass, source)
    except Exception:  # pragma: no cover - defensive HA lookup
        return source
    name = getattr(scanner, "name", None) if scanner is not None else None
    return str(name) if name else source


def _last_seen_iso(monotonic_time: Any) -> str | None:
    """Convert a Bluetooth manager monotonic timestamp to UTC ISO time."""
    if monotonic_time is None:
        return None
    try:
        age = max(0.0, time.monotonic() - float(monotonic_time))
    except (TypeError, ValueError):
        return None
    seen = datetime.now(UTC) - timedelta(seconds=age)
    return seen.replace(microsecond=0).isoformat()


def last_advertisement_signal(hass: HomeAssistant | None, address: str | None) -> AdvertisementSignal | None:
    """Return the last advertisement RSSI Home Assistant still holds for this heater."""
    if hass is None or not address:
        return None

    info = None
    for connectable in (True, False):
        try:
            info = bluetooth.async_last_service_info(hass, address, connectable=connectable)
        except Exception:  # pragma: no cover - defensive HA lookup
            info = None
        if info is not None:
            break
    if info is None:
        return None

    rssi = _usable_rssi(getattr(info, "rssi", None))
    if rssi is None:
        return None
    return AdvertisementSignal(
        rssi=rssi,
        adapter=_adapter_name(hass, getattr(info, "source", None)),
        last_seen=_last_seen_iso(getattr(info, "time", None)),
    )


class SignalStrengthSensorMixin:
    """Shared diagnostic state for a heater's last advertisement signal."""

    _attr_device_class: SensorDeviceClass | None = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class: SensorStateClass | str | None = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement: str | None = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category: EntityCategory | None = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_translation_key: str | None = "signal_strength"

    if TYPE_CHECKING:
        # Provided by the Entity/CoordinatorEntity classes this mixin pairs with.
        coordinator: Any
        hass: HomeAssistant

        def async_on_remove(self, func: CALLBACK_TYPE) -> None: ...

        def async_write_ha_state(self) -> None: ...

    def _signal(self) -> AdvertisementSignal | None:
        hass = getattr(self, "hass", None) or getattr(self.coordinator, "hass", None)
        return last_advertisement_signal(hass, getattr(self.coordinator, "address", None))

    @property
    def native_value(self) -> int | None:
        """Return the last advertisement RSSI in dBm."""
        signal = self._signal()
        return None if signal is None else signal.rssi

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Return the adapter and last-seen time for the advertisement."""
        signal = self._signal()
        if signal is None:
            return {}
        attributes: dict[str, str] = {}
        if signal.adapter:
            attributes["adapter"] = signal.adapter
        if signal.last_seen:
            attributes["last_seen"] = signal.last_seen
        return attributes

    @property
    def available(self) -> bool:
        """Stay available from advertisement history even if the heater poll failed."""
        return self.native_value is not None

    async def async_added_to_hass(self) -> None:
        """Refresh when Home Assistant hears a new advertisement."""
        await super().async_added_to_hass()  # type: ignore[misc]
        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                self._async_advertisement,
                BluetoothCallbackMatcher(address=self.coordinator.address, connectable=False),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )

    @callback
    def _async_advertisement(self, _service_info: Any, _change: Any) -> None:
        """Write the latest advertisement signal."""
        self.async_write_ha_state()
