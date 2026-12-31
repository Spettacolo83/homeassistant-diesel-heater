"""Button platform for Vevor Diesel Heater."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .const import DOMAIN, PROTOCOL_MODE_FDIK, RUNNING_MODE_LEVEL, RUNNING_MODE_TEMPERATURE
from .coordinator import VevorHeaterCoordinator

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater buttons."""
    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        from .blf_entities import entities_for

        async_add_entities(entities_for("button", coordinator))
        return
    if coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
        async_add_entities(
            [
                FDIKControlButton(coordinator, "level_up", "Level Up", 5, 1),
                FDIKControlButton(coordinator, "level_down", "Level Down", 5, -1),
                FDIKControlButton(coordinator, "level_mode", "Select Level Mode", 2, RUNNING_MODE_LEVEL),
                FDIKControlButton(
                    coordinator, "temperature_mode", "Select Temperature Mode", 2, RUNNING_MODE_TEMPERATURE
                ),
            ]
        )
        return
    capabilities = controller_capabilities(coordinator)
    entities: list[ButtonEntity] = []
    if capabilities["time_sync"]:
        entities.append(VevorTimeSyncButton(coordinator))
    if capabilities["fuel"]:
        entities.append(VevorResetFuelLevelButton(coordinator))
    if capabilities["burnoff"]:
        entities.extend(
            [
                VevorPowerOffNowButton(coordinator),
                VevorRunBurnoffButton(coordinator),
            ]
        )
    if coordinator.supports_fuel_priming is True:
        entities.extend(
            [
                VevorFuelPrimingButton(coordinator, start=True),
                VevorFuelPrimingButton(coordinator, start=False),
            ]
        )
    if entities:
        async_add_entities(entities)


class FDIKControlButton(CoordinatorEntity[VevorHeaterCoordinator], ButtonEntity):
    """Expose an app button when the selected mode or target cannot be read back."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: VevorHeaterCoordinator, key: str, name: str, command: int, argument: int) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.address}_fdik_{key}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "FDIK Diesel Heater",
            "manufacturer": "FDIK",
            "model": "A5.0 protocol",
        }
        self._command = command
        self._argument = argument

    async def async_press(self) -> None:
        """Send the corresponding app command once."""
        if not await self.coordinator.async_fdik_control(self._command, self._argument):
            raise HomeAssistantError(f"Could not send {self.name} to FDIK heater")


class VevorTimeSyncButton(CoordinatorEntity[VevorHeaterCoordinator], ButtonEntity):
    """Button to sync heater time with Home Assistant.

    Many heaters have a clock that drifts over time. This button allows
    syncing the heater's internal clock with Home Assistant's time.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "sync_time"
    _attr_icon = "mdi:timer-sync"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_sync_time"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.supports_time_sync and self.coordinator.data.get("connected", False)

    async def async_press(self) -> None:
        """Handle the button press."""
        await self.coordinator.async_sync_time()


class VevorResetFuelLevelButton(CoordinatorEntity[VevorHeaterCoordinator], ButtonEntity):
    """Button to reset estimated fuel remaining after refueling.

    Resets the fuel consumed counter so the estimated fuel remaining
    sensor starts counting down from the full tank capacity again.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "reset_est_fuel_remaining"
    _attr_icon = "mdi:gas-station"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_reset_est_fuel_remaining"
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

    async def async_press(self) -> None:
        """Handle the button press."""
        await self.coordinator.async_reset_fuel_level()


class VevorPowerOffNowButton(CoordinatorEntity[VevorHeaterCoordinator], ButtonEntity):
    """Skip burn-off and power the heater off immediately."""

    _attr_has_entity_name = True
    _attr_translation_key = "power_off_now"
    _attr_icon = "mdi:power-off"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_power_off_now"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("connected", False)

    async def async_press(self) -> None:
        """Handle the button press."""
        await self.coordinator.async_power_off_now()


class VevorRunBurnoffButton(CoordinatorEntity[VevorHeaterCoordinator], ButtonEntity):
    """Run max-power burn-off without shutting down afterwards."""

    _attr_has_entity_name = True
    _attr_translation_key = "run_burnoff"
    _attr_icon = "mdi:fire"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_run_burnoff"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Diesel Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("connected", False)

    async def async_press(self) -> None:
        """Handle the button press."""
        await self.coordinator.async_run_burnoff()


class VevorFuelPrimingButton(CoordinatorEntity[VevorHeaterCoordinator], ButtonEntity):
    """Operate the controller's built-in timed maintenance cycle."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:fuel"

    def __init__(self, coordinator: VevorHeaterCoordinator, *, start: bool) -> None:
        """Initialize the press action for this heater."""
        super().__init__(coordinator)
        self._start = start
        self._attr_translation_key = "start_fuel_priming" if start else "Stop Fuel Priming"
        self._attr_unique_id = f"{coordinator.address}_{'start' if start else 'stop'}_fuel_priming"
        self._attr_device_info = {"identifiers": {(DOMAIN, coordinator.address)}}

    @property
    def available(self) -> bool:
        """Only offer actions in the controller's relevant reported state."""
        return self.coordinator.fuel_priming_ready if self._start else self.coordinator.fuel_priming_mode

    async def async_press(self) -> None:
        """Request the selected action and surface missing confirmation."""
        if not await self.coordinator.async_set_fuel_priming(start=self._start):
            raise HomeAssistantError("The heater did not confirm the requested fuel priming action")
