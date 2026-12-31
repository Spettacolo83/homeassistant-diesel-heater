"""Binary sensor platform for Vevor Diesel Heater."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .const import DOMAIN, ERROR_NONE, RUNNING_MODE_TEMPERATURE, RUNNING_STATE_ON
from .coordinator import VevorHeaterCoordinator

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater binary sensors.

    Entities are created conditionally based on the detected BLE protocol.
    """
    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        return
    capabilities = controller_capabilities(coordinator)

    # Core binary sensors (all protocols)
    entities: list[BinarySensorEntity] = [
        VevorHeaterActiveSensor(coordinator),
        VevorHeaterConnectedSensor(coordinator),
    ]

    if capabilities["non_cronus"]:
        entities.extend(
            [
                VevorHeaterProblemSensor(coordinator),
                VevorBurnoffActiveSensor(coordinator),
                VevorBurnoffPendingSensor(coordinator),
            ]
        )

    if capabilities["cronus"]:
        entities.extend(
            [
                VevorCronusContinuousRunSensor(coordinator),
                VevorCronusInterlockSensor(coordinator),
            ]
        )

    # Auto Start/Stop binary sensor (AA66Encrypted, ABBA, CBFF)
    if capabilities["auto_start_stop_sensor"]:
        entities.append(VevorAutoStartStopSensor(coordinator))

    # HeatGenie reports individual component bits in its register status byte.
    if capabilities["heatgenie"]:
        entities.extend(
            [
                VevorComponentActiveSensor(coordinator, "pump_active"),
                VevorComponentActiveSensor(coordinator, "fan_active"),
                VevorComponentActiveSensor(coordinator, "glow_plug_active"),
            ]
        )
    async_add_entities(entities)


class VevorHeaterActiveSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Vevor Heater active binary sensor."""

    _attr_has_entity_name = True
    _attr_translation_key = "active"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_active"
        self._attr_device_info = (
            {
                "identifiers": {(DOMAIN, coordinator.address)},
                "name": "Webasto Cronus",
                "manufacturer": "Webasto",
                "model": "Cronus Smart",
            }
            if coordinator.protocol_mode == 9
            else {
                "identifiers": {(DOMAIN, coordinator.address)},
                "name": "Vevor Diesel Heater",
                "manufacturer": "Vevor",
                "model": "Diesel Heater",
            }
        )

    @property
    def is_on(self) -> bool:
        """Return true if heater is running."""
        return self.coordinator.data.get("running_state") == RUNNING_STATE_ON

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterProblemSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Vevor Heater problem binary sensor."""

    _attr_has_entity_name = True
    _attr_translation_key = "problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_problem"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def is_on(self) -> bool | None:
        """Distinguish unknown fault telemetry from an actual reported fault."""
        error = self.coordinator.data.get("error_code")
        if not isinstance(error, int) or isinstance(error, bool) or error < 0:
            return None
        return error != ERROR_NONE or (
            self.coordinator.protocol_mode == 7 and self.coordinator.data.get("hcalory_status") == 15
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterConnectedSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Vevor Heater connected binary sensor."""

    _attr_has_entity_name = True
    _attr_translation_key = "connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_registry_enabled_default = False  # Disabled by default

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_connected"
        self._attr_device_info = (
            {
                "identifiers": {(DOMAIN, coordinator.address)},
                "name": "Webasto Cronus",
                "manufacturer": "Webasto",
                "model": "Cronus Smart",
            }
            if coordinator.protocol_mode == 9
            else {
                "identifiers": {(DOMAIN, coordinator.address)},
                "name": "Vevor Diesel Heater",
                "manufacturer": "Vevor",
                "model": "Diesel Heater",
            }
        )

    @property
    def is_on(self) -> bool:
        """Return true if connected."""
        return self.coordinator.data.get("connected", False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorComponentActiveSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """An independently reported heater component state."""

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator, key: str) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return whether this protocol has reported the component state."""
        return self.coordinator.last_update_success and self.coordinator.data.get(self._key) is not None

    @property
    def is_on(self) -> bool:
        """Return the independently reported component state."""
        return bool(self.coordinator.data.get(self._key))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorCronusContinuousRunSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Continuous-run status reported by ThermoConnect."""

    _attr_has_entity_name = True
    _attr_translation_key = "cronus_continuous_run"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the controller-specific status entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_cronus_continuous_run"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Webasto Cronus",
            "manufacturer": "Webasto",
            "model": "Cronus Smart",
        }

    @property
    def is_on(self) -> bool | None:
        """Return the app-reported continuous-run flag."""
        value = self.coordinator.data.get("cronus_nonstop")
        return bool(value) if value is not None else None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Refresh the entity after the record cache changes."""
        self.async_write_ha_state()


class VevorCronusInterlockSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Interlock status reported by ThermoConnect."""

    _attr_has_entity_name = True
    _attr_translation_key = "cronus_interlock"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the controller-specific diagnostic entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_cronus_interlock"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Webasto Cronus",
            "manufacturer": "Webasto",
            "model": "Cronus Smart",
        }

    @property
    def is_on(self) -> bool | None:
        """Return the app-reported interlock flag."""
        value = self.coordinator.data.get("cronus_interlock")
        return bool(value) if value is not None else None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Refresh the entity after the record cache changes."""
        self.async_write_ha_state()


class VevorAutoStartStopSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Vevor Heater Auto Start/Stop binary sensor.

    Shows whether Auto Start/Stop is enabled. When enabled in Temperature mode,
    the heater will completely stop when the room temperature reaches 2°C above
    the target, and restart when it drops 2°C below the target.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "auto_start_stop_sensor"
    _attr_icon = "mdi:thermostat-auto"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_auto_start_stop_sensor"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available.

        Auto Start/Stop is only relevant in Temperature mode.
        """
        if not self.coordinator.data.get("connected", False):
            return False
        return (
            self.coordinator.data.get("running_mode") == RUNNING_MODE_TEMPERATURE
            and self.coordinator.data.get("auto_start_stop") is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Return true if Auto Start/Stop is enabled."""
        return self.coordinator.data.get("auto_start_stop")

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBurnoffActiveSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Whether a max-power burn-off cycle is currently running."""

    _attr_has_entity_name = True
    _attr_translation_key = "burnoff_active"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:fire-alert"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_burnoff_active"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def is_on(self) -> bool:
        """Return true if burn-off is in progress."""
        return self.coordinator.burnoff_active

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBurnoffPendingSensor(CoordinatorEntity[VevorHeaterCoordinator], BinarySensorEntity):
    """Whether in-run burn-off will start on the next RUNNING step."""

    _attr_has_entity_name = True
    _attr_translation_key = "burnoff_pending"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:timer-alert-outline"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_burnoff_pending"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def is_on(self) -> bool:
        """Return true if burn-off is deferred until the next RUNNING start."""
        return self.coordinator.burnoff_pending

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
