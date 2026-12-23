"""Fan platform for Vevor Diesel Heater."""
from __future__ import annotations

import logging
import math
from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.percentage import (
    ordered_list_item_to_percentage,
    percentage_to_ordered_list_item,
)

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .const import (
    ABBA_MAX_LEVEL,
    DOMAIN,
    MAX_LEVEL,
    MIN_LEVEL,
    RUNNING_MODE_LEVEL,
    heater_max_level,
)
from .coordinator import VevorHeaterCoordinator

PARALLEL_UPDATES = 1

_LOGGER = logging.getLogger(__name__)

# Ordered list of levels for percentage conversion
ORDERED_LEVELS = [str(level) for level in range(MIN_LEVEL, MAX_LEVEL + 1)]
ABBA_ORDERED_LEVELS = [str(level) for level in range(MIN_LEVEL, ABBA_MAX_LEVEL + 1)]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater fan from config entry."""
    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        return
    capabilities = controller_capabilities(coordinator)
    if capabilities["level_fan"]:
        async_add_entities([VevorHeaterFan(coordinator)])


class VevorHeaterFan(FanEntity):
    """Fan entity for Vevor Heater level control."""

    _attr_has_entity_name = True
    _attr_name = "Heater Level"
    _attr_icon = "mdi:fire"
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    _attr_speed_count = MAX_LEVEL

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the fan entity."""
        self.coordinator = coordinator
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }
        self._attr_unique_id = f"{coordinator.address}_heater_level"
        self._attr_speed_count = self.speed_count

    @property
    def speed_count(self) -> int:
        """Use controller metadata even when it arrives after initial setup."""
        return heater_max_level(self.coordinator.protocol_mode, self.coordinator.data)

    @property
    def _ordered_levels(self) -> list[str]:
        """Return the controller's app-backed level range."""
        return ORDERED_LEVELS[:self.speed_count]

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        # Only available when connected and in Level mode
        # Manual mode only allows Start/Stop, not level control
        # Locked while burn-off is active: fan writes the snapshotted set_level
        if self.coordinator.burnoff_active:
            return False
        if not self.coordinator.data.get("connected", False):
            return False

        running_mode = self.coordinator.data.get("running_mode")
        return running_mode == RUNNING_MODE_LEVEL or (
            self.coordinator.protocol_mode == 8
            and self.coordinator.data.get("heatgenie_raw_state") == 8
        )

    @property
    def is_on(self) -> bool:
        """Return if the heater is on."""
        return self.coordinator.data.get("running_state", 0) == 1 or (
            self.coordinator.protocol_mode == 8
            and self.coordinator.data.get("heatgenie_raw_state") == 8
        )

    @property
    def percentage(self) -> int | None:
        """Return the current speed percentage."""
        level = self.coordinator.data.get("set_level")
        if level is None:
            return None

        if str(level) not in self._ordered_levels:
            # Never let an out-of-range report break the entity state write.
            return None
        return ordered_list_item_to_percentage(self._ordered_levels, str(level))

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the speed percentage."""
        if percentage == 0:
            # Turn off if percentage is 0
            await self.coordinator.async_turn_off()
            return

        level_str = percentage_to_ordered_list_item(self._ordered_levels, percentage)
        level = int(level_str)

        _LOGGER.info("Setting heater level to %d (from %d%%)", level, percentage)
        await self.coordinator.async_set_level(level)

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn on the heater."""
        if percentage is not None:
            await self.async_set_percentage(percentage)
        else:
            # Turn on with current level
            await self.coordinator.async_turn_on()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the heater."""
        await self.coordinator.async_turn_off()

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
