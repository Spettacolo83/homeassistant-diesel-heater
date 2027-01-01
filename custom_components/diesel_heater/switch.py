"""Switch platform for Vevor Diesel Heater."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .const import (
    CONF_EXTERNAL_TEMP_SENSOR,
    DOMAIN,
    PROTOCOL_MODE_FDIK,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_STATE_ON,
)
from .coordinator import VevorHeaterCoordinator

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater switch.

    Entities are created conditionally based on the detected BLE protocol.
    """
    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        from .blf_entities import entities_for

        async_add_entities(entities_for("switch", coordinator))
        return
    capabilities = controller_capabilities(coordinator)

    # Core switches (all protocols)
    entities: list[SwitchEntity] = [
        VevorHeaterPowerSwitch(coordinator),
    ]
    if coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
        async_add_entities(entities)
        return
    if capabilities["non_cronus"]:
        entities.append(VevorBurnoffSwitch(coordinator))

    # Auto Temperature Offset (not available for Hcalory - @Xev, issue #34)
    if capabilities["auto_offset"]:
        entities.append(VevorAutoOffsetSwitch(coordinator))

    # Auto Start/Stop (AA66Encrypted, ABBA, CBFF, Hcalory)
    if capabilities["auto_start_stop"]:
        entities.append(VevorAutoStartStopSwitch(coordinator))
    if capabilities["warm_drive"]:
        entities.append(VevorWarmDriveMaxHeatSwitch(coordinator))

    # Temperature unit (AA66Encrypted, ABBA, CBFF, Hcalory)
    if capabilities["temp_unit"]:
        entities.append(VevorTempUnitSwitch(coordinator))

    # Altitude unit (AA66Encrypted, ABBA, CBFF only - NOT Hcalory)
    # @Xev confirmed Hcalory has no altitude sensor (issue #34)
    if capabilities["altitude_unit"]:
        entities.append(VevorAltitudeUnitSwitch(coordinator))

    # High altitude (ABBA only)
    if capabilities["abba"]:
        entities.append(VevorHighAltitudeSwitch(coordinator))

    # Timer (AA55/AA66 encrypted only - issue #48)
    if capabilities["timer"]:
        entities.append(VevorTimerSwitch(coordinator))

    async_add_entities(entities)


class VevorHeaterPowerSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater power switch."""

    _attr_has_entity_name = True
    _attr_translation_key = "power"
    _attr_icon = "mdi:power"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_power"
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
                "name": "FDIK Diesel Heater",
                "manufacturer": "FDIK",
                "model": "A5.0 protocol",
            }
            if coordinator.protocol_mode == PROTOCOL_MODE_FDIK
            else {
                "identifiers": {(DOMAIN, coordinator.address)},
                "name": "Vevor Diesel Heater",
                "manufacturer": "Vevor",
                "model": "Diesel Heater",
            }
        )

    @property
    def available(self) -> bool:
        """Require known FDIK power state in addition to coordinator availability."""
        return super().available and (
            self.coordinator.protocol_mode != PROTOCOL_MODE_FDIK
            or self.coordinator.data.get("running_state") is not None
        )

    @property
    def is_on(self) -> bool:
        """Return true if heater is on."""
        return self.coordinator.data.get("running_state") == RUNNING_STATE_ON

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the heater on."""
        if self.coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
            if not await self.coordinator.async_fdik_control(3, 1):
                raise HomeAssistantError("FDIK did not confirm power on")
            return
        if await self.coordinator.async_turn_on() is False:
            raise HomeAssistantError("Heater did not confirm power on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the heater off."""
        if self.coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
            if not await self.coordinator.async_fdik_control(3, 0):
                raise HomeAssistantError("FDIK did not confirm power off")
            return
        if await self.coordinator.async_turn_off() is False:
            raise HomeAssistantError("Heater did not confirm power off")

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBurnoffSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Enable automatic soot burn-off (in-run thresholds and dirty HA Off)."""

    _attr_has_entity_name = True
    _attr_translation_key = "automatic_burnoff"
    _attr_icon = "mdi:fire"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_automatic_burnoff"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def is_on(self) -> bool:
        """Return true if automatic burn-off is enabled."""
        return self.coordinator.burnoff_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable automatic burn-off."""
        await self.coordinator.async_set_burnoff_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable automatic burn-off."""
        await self.coordinator.async_set_burnoff_enabled(False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorAutoStartStopSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater Auto Start/Stop switch.

    When enabled in Temperature mode, the heater will completely stop
    when the room temperature reaches 2°C above the target, and restart
    when it drops 2°C below the target.

    Without this, the heater only reduces power to level 1 but keeps running.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "auto_start_stop"
    _attr_icon = "mdi:thermostat-auto"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_auto_start_stop"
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
        # The native app exposes this setting only in temperature mode, and
        # FEAA uses 255 to report that the controller does not implement it.
        return (
            self.coordinator.data.get("running_mode") == RUNNING_MODE_TEMPERATURE
            and self.coordinator.data.get("auto_start_stop") is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Return true if auto start/stop is enabled."""
        return self.coordinator.data.get("auto_start_stop")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable auto start/stop."""
        await self.coordinator.async_set_auto_start_stop(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable auto start/stop."""
        await self.coordinator.async_set_auto_start_stop(False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorWarmDriveMaxHeatSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Warm Drive Max Heat switch backed by its 0x26 configuration field."""

    _attr_has_entity_name = True
    _attr_translation_key = "warm_drive_max_heat"
    _attr_icon = "mdi:fire"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_warm_drive_max_heat"

    @property
    def available(self) -> bool:
        """Return whether the controller has reported its configuration."""
        return (
            self.coordinator.data.get("connected", False)
            and self.coordinator.data.get("warm_drive_max_heat") is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Return the cached app-backed Max Heat state."""
        return self.coordinator.data.get("warm_drive_max_heat")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable Max Heat."""
        await self.coordinator.async_set_warm_drive_max_heat(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable Max Heat."""
        await self.coordinator.async_set_warm_drive_max_heat(False)


class VevorAutoOffsetSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater Auto Temperature Offset switch.

    When enabled, the integration automatically calculates and sends temperature
    offset commands to the heater based on an external temperature sensor.
    This makes the heater's control board use a more accurate temperature
    for its auto-start/stop logic.

    Requires an external temperature sensor to be configured in the integration
    options.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "auto_offset"
    _attr_icon = "mdi:thermometer-auto"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_auto_offset"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available.

        Auto offset only works when an external sensor is configured.
        """
        if not self.coordinator.data.get("connected", False):
            return False
        # Only show as available if external sensor is configured
        external_sensor = self.coordinator.config_entry.data.get(CONF_EXTERNAL_TEMP_SENSOR, "")
        return bool(external_sensor)

    @property
    def is_on(self) -> bool | None:
        """Return true if auto offset is enabled."""
        return self.coordinator.data.get("auto_offset_enabled", False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable auto offset."""
        await self.coordinator.async_set_auto_offset_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable auto offset."""
        await self.coordinator.async_set_auto_offset_enabled(False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorTempUnitSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater Temperature Unit switch.

    When ON: Fahrenheit
    When OFF: Celsius
    """

    _attr_has_entity_name = True
    _attr_translation_key = "temp_unit"
    _attr_icon = "mdi:temperature-fahrenheit"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_temp_unit"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def is_on(self) -> bool | None:
        """Return true if using Fahrenheit."""
        temp_unit = self.coordinator.data.get("temp_unit")
        if temp_unit is not None:
            return temp_unit == 1  # 1 = Fahrenheit
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch to Fahrenheit."""
        await self.coordinator.async_set_temp_unit(use_fahrenheit=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch to Celsius."""
        await self.coordinator.async_set_temp_unit(use_fahrenheit=False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorAltitudeUnitSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater Altitude Unit switch.

    When ON: Feet
    When OFF: Meters
    """

    _attr_has_entity_name = True
    _attr_translation_key = "altitude_unit"
    _attr_icon = "mdi:altimeter"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_altitude_unit"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def is_on(self) -> bool | None:
        """Return true if using Feet."""
        altitude_unit = self.coordinator.data.get("altitude_unit")
        if altitude_unit is not None:
            return altitude_unit == 1  # 1 = Feet
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch to Feet."""
        await self.coordinator.async_set_altitude_unit(use_feet=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch to Meters."""
        await self.coordinator.async_set_altitude_unit(use_feet=False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHighAltitudeSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater High Altitude Mode switch (ABBA/HeaterCC only).

    Enables high altitude compensation for heaters operating at
    high elevations where air density is lower.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "high_altitude"
    _attr_icon = "mdi:image-filter-hdr"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_high_altitude"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available (ABBA devices only)."""
        if not self.coordinator.data.get("connected", False):
            return False
        return self.coordinator._is_abba_device

    @property
    def is_on(self) -> bool | None:
        """Return true if high altitude mode is enabled."""
        high_alt = self.coordinator.data.get("high_altitude")
        if high_alt is not None:
            return high_alt == 1
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable high altitude mode."""
        await self.coordinator.async_set_high_altitude(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable high altitude mode."""
        await self.coordinator.async_set_high_altitude(False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorTimerSwitch(CoordinatorEntity[VevorHeaterCoordinator], SwitchEntity):
    """Vevor Heater Timer Switch (AA55/AA66 encrypted only, issue #48).

    This entity controls the single timer slot available on AAXX encrypted protocols.
    Timer parameters (start time, duration) are exposed as entity attributes and
    can be modified using the diesel_heater.set_timer service.

    Timer operation:
    - Start time: When heater should turn on daily (HH:MM format, stored as minutes from midnight)
    - Duration: How long heater runs (minutes, 65535 = infinite)
    - Enabled: Timer on/off switch

    Feature requested by @Xev (issue #48) to prevent accidental timer activations
    that cause unexpected heater behavior.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "timer"
    _attr_icon = "mdi:timer"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_timer"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available (AA55/AA66 encrypted only)."""
        if not self.coordinator.data.get("connected", False):
            return False
        # Only AA55/AA66 encrypted support timer
        return self.coordinator.protocol_mode in (2, 4)

    @property
    def is_on(self) -> bool | None:
        """Return true if timer is enabled."""
        timer_enabled = self.coordinator.data.get("timer_enabled")
        if timer_enabled is not None:
            return timer_enabled
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return timer configuration as entity attributes."""
        attrs = {}

        # Timer start time (HH:MM format)
        if "device_time" in self.coordinator.data:
            attrs["device_time"] = self.coordinator.data["device_time"]

        # Timer configuration
        if "timer" in self.coordinator.data:
            attrs["timer_summary"] = self.coordinator.data["timer"]

        if "timer_start_minutes" in self.coordinator.data:
            start_min = self.coordinator.data["timer_start_minutes"]
            h = start_min // 60
            m = start_min % 60
            attrs["start_time"] = f"{h:02d}:{m:02d}"
            attrs["start_minutes"] = start_min

        if "timer_duration_minutes" in self.coordinator.data:
            duration = self.coordinator.data["timer_duration_minutes"]
            if duration == 65535:
                attrs["duration"] = "infinite"
            else:
                attrs["duration_minutes"] = duration
                attrs["duration"] = f"{duration} min"

        return attrs

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable timer."""
        await self.coordinator.async_set_timer_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable timer."""
        await self.coordinator.async_set_timer_enabled(False)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
