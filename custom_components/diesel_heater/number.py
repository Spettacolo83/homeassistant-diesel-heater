"""Number platform for Vevor Diesel Heater."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime, UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .const import (
    ABBA_MAX_LEVEL,
    DOMAIN,
    MAX_BURNOFF_AFTER_CYCLES,
    MAX_BURNOFF_AFTER_HOURS,
    MAX_BURNOFF_DURATION,
    MAX_HEATER_OFFSET,
    MAX_LEVEL,
    MAX_TEMP_CELSIUS,
    MIN_BURNOFF_AFTER_CYCLES,
    MIN_BURNOFF_AFTER_HOURS,
    MIN_BURNOFF_DURATION,
    MIN_HEATER_OFFSET,
    MIN_LEVEL,
    MIN_TEMP_CELSIUS,
    heater_max_level,
)
from .coordinator import VevorHeaterCoordinator
from .temperature import NativeTemperatureMixin, temperature_bounds

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater number entities.

    Entities are created conditionally based on the detected BLE protocol.
    """
    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        from .blf_entities import entities_for

        async_add_entities(entities_for("number", coordinator))
        return
    capabilities = controller_capabilities(coordinator)

    entities: list[NumberEntity] = []
    if capabilities["level_number"]:
        entities.append(VevorHeaterLevelNumber(coordinator))
    if capabilities["target_temperature"]:
        entities.append(VevorHeaterTemperatureNumber(coordinator))
    if capabilities["fuel"]:
        entities.extend(
            [
                VevorTankCapacityNumber(coordinator),
                VevorCurrentFuelLevelNumber(coordinator),
            ]
        )
    if capabilities["burnoff"]:
        entities.extend(
            [
                VevorBurnoffDurationNumber(coordinator),
                VevorBurnoffAfterCyclesNumber(coordinator),
                VevorBurnoffAfterHoursNumber(coordinator),
            ]
        )
    if capabilities["heater_offset"]:
        entities.append(VevorHeaterOffsetNumber(coordinator))

    async_add_entities(entities)


class VevorHeaterLevelNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Vevor Heater level number entity.

    Beta.36: Most protocols support levels 1-10 (@Xev, issue #46)
    The beta.33 assumption that Hcalory only supports 1-6 was wrong -
    decompiled APK data was incorrect. Confirmed by @smaj100: levels go 1-9, HH10.

    Beta.40: Level entity is UNAVAILABLE in Temperature mode (@Xev, issue #43)
    This prevents sending Level commands when heater is in Temperature mode,
    which would be ignored by the heater but cause coordinator state mismatch.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "level"
    _attr_icon = "mdi:gauge"
    _attr_native_min_value = MIN_LEVEL
    _attr_native_max_value = MAX_LEVEL
    _attr_native_step = 1

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_level"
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
        if coordinator.protocol_mode == 9:
            self._attr_native_max_value = 4
        elif coordinator.protocol_mode == 5:
            self._attr_native_max_value = ABBA_MAX_LEVEL

    @property
    def native_max_value(self) -> float:
        if self.coordinator.protocol_mode == 7:
            return heater_max_level(7, self.coordinator.data)
        return self._attr_native_max_value

    @property
    def available(self) -> bool:
        """Return True if entity is available.

        Level entity is only available when NOT in Temperature mode (mode 1).
        In Temperature mode, level commands are ignored by the heater.
        Locked while burn-off is active: set_level is snapshotted at start
        and restored afterwards.
        """
        # First check coordinator availability
        if not super().available:
            return False

        if self.coordinator.burnoff_active:
            return False

        if self.coordinator.protocol_mode == 9:
            return (
                self.coordinator.data.get("cronus_controller_type") == "air"
                and self.coordinator.data.get("cronus_mode") == "ventilation"
            )

        # Check if in Temperature mode (RUNNING_MODE_TEMPERATURE = 1)
        from .const import RUNNING_MODE_MAX_HEAT, RUNNING_MODE_TEMPERATURE

        running_mode = self.coordinator.data.get("running_mode")
        return running_mode not in (RUNNING_MODE_TEMPERATURE, RUNNING_MODE_MAX_HEAT)

    @property
    def native_value(self) -> float:
        """Return the current value."""
        return self.coordinator.data.get("set_level", MIN_LEVEL)

    async def async_set_native_value(self, value: float) -> None:
        """Set new value."""
        await self.coordinator.async_set_level(int(value))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterTemperatureNumber(NativeTemperatureMixin, CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Vevor Heater temperature number entity.

    Beta.37 fix for issue #43 (@Xev's analysis):
    - Use NumberDeviceClass.TEMPERATURE so HA handles unit conversions
    - Set native_unit_of_measurement dynamically based on heater's native unit
    - This fixes the 97°F bug where entity declared °C but received °F values

    Beta.40: Temperature entity is UNAVAILABLE in Level mode (@Xev, issue #43)
    This prevents sending Temperature commands when heater is in Level mode,
    which would be ignored by the heater but cause coordinator state mismatch.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "target_temp"
    _attr_icon = "mdi:thermometer"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_step = 1

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity.

        Set temperature unit and range statically at init based on heater's native unit.
        This approach is more reliable than dynamic properties (@Xev, issue #43).
        """
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_target_temp"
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

        # Set unit and range based on the controller's native protocol limits.
        is_hcalory = coordinator.protocol_mode == 7
        is_heatgenie = coordinator.protocol_mode == 8
        if coordinator._heater_uses_fahrenheit:
            self._attr_native_unit_of_measurement = UnitOfTemperature.FAHRENHEIT
            self._attr_native_min_value = 50 if is_heatgenie else 32
            self._attr_native_max_value = 104
        elif coordinator.protocol_mode == 9:
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_native_min_value = 5
            self._attr_native_max_value = 35
        elif is_hcalory:
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_native_min_value = 0
            self._attr_native_max_value = 40
        elif is_heatgenie:
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_native_min_value = 10
            self._attr_native_max_value = 40
        else:
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_native_min_value = MIN_TEMP_CELSIUS
            self._attr_native_max_value = MAX_TEMP_CELSIUS

    @property
    def native_min_value(self):
        return temperature_bounds(self.coordinator)[0]

    @property
    def native_max_value(self):
        return temperature_bounds(self.coordinator)[1]

    @property
    def available(self) -> bool:
        """Return True if entity is available.

        Temperature entity is only available when NOT in Level mode (mode 2).
        In Level mode, temperature commands are ignored by the heater.
        Locked while burn-off is active: set_temp is snapshotted at start
        and restored afterwards.
        """
        # First check coordinator availability
        if not super().available:
            return False

        if self.coordinator.burnoff_active:
            return False

        if self.coordinator.protocol_mode == 9:
            return (
                self.coordinator.data.get("cronus_controller_type") == "air"
                and self.coordinator.data.get("cronus_mode") != "ventilation"
            )

        from .const import RUNNING_MODE_TEMPERATURE, RUNNING_STEP_VENTILATION

        return (
            self.coordinator.data.get("running_mode") == RUNNING_MODE_TEMPERATURE
            and self.coordinator.data.get("running_step") != RUNNING_STEP_VENTILATION
        )

    @property
    def native_value(self) -> float | None:
        """Return the current value in heater's native unit."""
        temp = self.coordinator.data.get("set_temp")
        if temp is not None:
            return temp
        # Fallback: return min value in correct unit
        return self.native_min_value

    async def async_set_native_value(self, value: float) -> None:
        """Set new value (no conversion needed - already in native unit)."""
        await self.coordinator.async_set_temperature(value)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterOffsetNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Vevor Heater temperature offset number entity.

    This allows manual control of the temperature offset sent to the heater
    via BLE command 20. The heater uses this offset to adjust its internal
    temperature sensor reading for auto-start/stop logic.

    Both positive and negative offsets (-10 to +10) are supported.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "heater_offset"
    _attr_icon = "mdi:thermometer-plus"
    _attr_native_unit_of_measurement = "°C"
    _attr_native_min_value = MIN_HEATER_OFFSET
    _attr_native_max_value = MAX_HEATER_OFFSET
    _attr_native_step = 1
    _attr_entity_category = None  # Show in main controls, not configuration

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_heater_offset"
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
    def available(self) -> bool:
        """Return if entity is available.

        Not available for Hcalory (mode 7) - no offset support.
        """
        if not self.coordinator.data.get("connected", False):
            return False
        # Hcalory doesn't support temperature offset commands (@Xev, issue #34)
        return self.coordinator.protocol_mode != 7

    @property
    def native_value(self) -> float:
        """Return the current value."""
        return self.coordinator.data.get("heater_offset") or 0

    async def async_set_native_value(self, value: float) -> None:
        """Set new value."""
        await self.coordinator.async_set_heater_offset(int(value))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorTankCapacityNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Tank capacity number entity for estimated fuel tracking.

    Allows the user to set their actual tank capacity in liters (1-100L).
    This is independent from the heater's BLE Tank Volume setting and is
    used locally to calculate the estimated fuel remaining.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "tank_capacity"
    _attr_icon = "mdi:gas-station"
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_tank_capacity"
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
    def native_value(self) -> float | None:
        """Return the current value."""
        return self.coordinator.data.get("tank_capacity")

    async def async_set_native_value(self, value: float) -> None:
        """Set new value."""
        await self.coordinator.async_set_tank_capacity(int(value))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorCurrentFuelLevelNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Current fuel level number entity for manual fuel level input.

    Allows the user to manually set the current fuel level in the tank.
    Useful for partial refills (e.g., adding 5L without filling completely).

    When set, updates the internal fuel consumed counter:
    new_consumed = capacity - manual_level

    Feature requested by @Wheemer in issue #38.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "current_fuel_level"
    _attr_icon = "mdi:fuel"
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_native_min_value = 0
    _attr_native_step = 0.1  # Allow 0.1L precision (@Wheemer, issue #38)
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_current_fuel_level"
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
    def native_max_value(self) -> float:
        """Return the dynamic max value based on tank capacity."""
        capacity = self.coordinator.data.get("tank_capacity") or 0
        return max(1, capacity)  # Ensure at least 1L as max

    @property
    def native_value(self) -> float | None:
        """Return the current estimated fuel remaining."""
        # Beta.29 fix: Field name is fuel_remaining, not estimated_fuel_remaining (issue #38)
        estimated = self.coordinator.data.get("fuel_remaining")
        if estimated is not None:
            return estimated
        # If no fuel tracking data yet, assume tank is full
        capacity = self.coordinator.data.get("tank_capacity") or 0
        return capacity if capacity > 0 else None

    async def async_set_native_value(self, value: float) -> None:
        """Set new current fuel level (updates consumed counter)."""
        await self.coordinator.async_set_current_fuel_level(value)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBurnoffDurationNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Length of a max-power burn-off cycle, in minutes."""

    _attr_has_entity_name = True
    _attr_translation_key = "burnoff_duration"
    _attr_icon = "mdi:timer-sand"
    _attr_native_min_value = MIN_BURNOFF_DURATION
    _attr_native_max_value = MAX_BURNOFF_DURATION
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_burnoff_duration"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def native_value(self) -> float:
        """Return the configured burn-off duration."""
        return self.coordinator.burnoff_duration_minutes

    async def async_set_native_value(self, value: float) -> None:
        """Set burn-off duration in minutes."""
        await self.coordinator.async_set_burnoff_duration(int(value))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBurnoffAfterCyclesNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """Controller heat cycles after which in-run burn-off starts (0 = off)."""

    _attr_has_entity_name = True
    _attr_translation_key = "burnoff_after_cycles"
    _attr_icon = "mdi:counter"
    _attr_native_min_value = MIN_BURNOFF_AFTER_CYCLES
    _attr_native_max_value = MAX_BURNOFF_AFTER_CYCLES
    _attr_native_step = 1
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_burnoff_after_cycles"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def native_value(self) -> float:
        """Return the configured cycle threshold."""
        return self.coordinator.burnoff_after_cycles

    async def async_set_native_value(self, value: float) -> None:
        """Set the cycle threshold."""
        await self.coordinator.async_set_burnoff_after_cycles(int(value))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBurnoffAfterHoursNumber(CoordinatorEntity[VevorHeaterCoordinator], NumberEntity):
    """RUNNING hours after which in-run burn-off starts (0 = off)."""

    _attr_has_entity_name = True
    _attr_translation_key = "burnoff_after_hours"
    _attr_icon = "mdi:timer-outline"
    _attr_native_min_value = MIN_BURNOFF_AFTER_HOURS
    _attr_native_max_value = MAX_BURNOFF_AFTER_HOURS
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_burnoff_after_hours"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def native_value(self) -> float:
        """Return the configured hours threshold."""
        return self.coordinator.burnoff_after_hours

    async def async_set_native_value(self, value: float) -> None:
        """Set the hours threshold."""
        await self.coordinator.async_set_burnoff_after_hours(int(value))

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
