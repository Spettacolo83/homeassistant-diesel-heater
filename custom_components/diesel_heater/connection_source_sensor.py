"""Diagnostic source used by the last established heater BLE connection."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


class ConnectionSourceSensor(CoordinatorEntity, SensorEntity):
    """Retain the last confirmed transport while polling releases its link."""

    _attr_has_entity_name = True
    _attr_name = "Bluetooth connection source"
    _attr_translation_key = "bluetooth_connection_source"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:bluetooth-connect"

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._key = "bluetooth_connection_source"
        self._attr_unique_id = f"{coordinator.address}_bluetooth_connection_source"
        self._attr_device_info = {"identifiers": {(DOMAIN, coordinator.address)}}

    @property
    def available(self):
        return bool(getattr(self.coordinator, "_recovery_connection_source", None))

    @property
    def native_value(self):
        source = getattr(self.coordinator, "_recovery_connection_source", None)
        if not source:
            return source
        from .bluetooth_source import adapter_label_for_source

        return adapter_label_for_source(self.hass, source)

    @property
    def extra_state_attributes(self):
        coordinator = self.coordinator
        client = getattr(coordinator, "_client", None)
        session = getattr(coordinator, "session", None)
        if session is not None:
            client = session.client
        return {
            "source": getattr(coordinator, "_recovery_connection_source", None),
            "connected": bool(client is not None and client.is_connected),
            "source_is_last_connection": True,
        }
