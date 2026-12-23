"""Select platform for Vevor Diesel Heater."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .backlight import backlight_options
from .const import (
    CBFF_LANGUAGE_OPTIONS,
    DOMAIN,
    HIGH_ALTITUDE_MODE_OPTIONS,
    LANGUAGE_OPTIONS,
    PUMP_TYPE_OPTIONS,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_MAX_HEAT,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_MODE_VENTILATION,
    AA_MAX_HEAT_MODE,
    AA_MAX_HEAT_NAME,
    RUNNING_MODE_NAMES,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
    TANK_VOLUME_OPTIONS,
    WARM_DRIVE_PUMP_FLOW_OPTIONS,
    WARM_DRIVE_TANK_VOLUME_OPTIONS,
)
from .coordinator import VevorHeaterCoordinator
from .operating_state import reported_running_mode

PARALLEL_UPDATES = 1

PARALLEL_UPDATES = 1

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater select from config entry.

    Entities are created conditionally based on the detected BLE protocol.
    """
    from . import mxr_protocol as wire

    if entry.data.get(wire.MXR_CONFIG) is True:
        from .mxr_entities import MXRSelect

        async_add_entities([
            MXRSelect(entry.runtime_data, wire.MODE, "mxr_mode", ["smart", "auto"]),
            MXRSelect(entry.runtime_data, wire.LEVEL, "mxr_level", ["1", "2", "3"]),
        ])
        return

    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        from .blf_entities import entities_for

        async_add_entities(entities_for("select", coordinator))
        return
    capabilities = controller_capabilities(coordinator)

    if capabilities["cronus"]:
        # ThermoConnect makes the four-mode control editable only for air.
        # Water mode is exposed as read-only telemetry instead.
        entities: list[SelectEntity] = (
            [CronusModeSelect(coordinator)]
            if capabilities["cronus_air"]
            else []
        )
    else:
        entities = [VevorHeaterModeSelect(coordinator)]

    if capabilities["language"]:
        entities.append(VevorHeaterLanguageSelect(coordinator))
    if capabilities["pump_type"]:
        entities.append(VevorHeaterPumpTypeSelect(coordinator))
    if capabilities["tank_volume"]:
        entities.append(VevorHeaterTankVolumeSelect(coordinator))
    if capabilities["backlight"]:
        entities.append(VevorBacklightSelect(coordinator))
    if capabilities["hcalory_altitude"]:
        entities.append(VevorHighAltitudeModeSelect(coordinator))

    async_add_entities(entities)


class CronusModeSelect(SelectEntity):
    """ThermoConnect controller mode selector."""

    _attr_has_entity_name = True
    _attr_name = "Mode"
    _attr_icon = "mdi:hvac"
    _attr_options = ["Heating", "Ventilation", "Boost", "Eco"]

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the ThermoConnect mode selector."""
        self.coordinator = coordinator
        self._attr_unique_id = f"{coordinator.address}_cronus_mode"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Webasto Cronus",
            "manufacturer": "Webasto",
            "model": "Cronus Smart",
        }

    @property
    def available(self) -> bool:
        """Return whether ThermoConnect has identified this controller."""
        return (
            self.coordinator.data.get("connected", False)
            and self.coordinator.data.get("cronus_controller_type") == "air"
        )

    @property
    def current_option(self) -> str | None:
        """Return the mode name supplied by ThermoConnect."""
        mode = self.coordinator.data.get("cronus_mode")
        return mode.capitalize() if mode else None

    async def async_select_option(self, option: str) -> None:
        """Write the app's corresponding controller-mode record."""
        await self.coordinator.async_set_cronus_mode(option.lower())

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator state changes."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Refresh the entity after the record cache changes."""
        self.async_write_ha_state()

class VevorHeaterModeSelect(SelectEntity):
    """Select entity for Vevor Heater running mode.

    Includes a "Ventilation" option only when the connected controller
    explicitly advertises fan-only support.
    """

    _attr_has_entity_name = True
    _attr_name = "Running Mode"
    _attr_icon = "mdi:cog"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }
        self._attr_unique_id = f"{coordinator.address}_running_mode"

    @property
    def options(self) -> list[str]:
        """Include the displayed state so Home Assistant can render it."""
        options = self._writable_options()
        if (reported := self.current_option) is not None and reported not in options:
            options.append(reported)
        return options

    def _writable_options(self) -> list[str]:
        """Return available running mode options.

        ABBA exposes fan-only only from standby. AA66 controllers expose it
        only when their app-advertised motherboard capability says it exists.
        """
        base_options = [
            RUNNING_MODE_NAMES[RUNNING_MODE_LEVEL],
            RUNNING_MODE_NAMES[RUNNING_MODE_TEMPERATURE],
        ]

        # ABBA uses a dedicated ventilation command available from standby.
        if self.coordinator.protocol_mode == 5:  # ABBA protocol
            running_step = self.coordinator.data.get("running_step")
            if running_step in (RUNNING_STEP_STANDBY, RUNNING_STEP_VENTILATION):
                base_options.append(RUNNING_MODE_NAMES[RUNNING_MODE_VENTILATION])

        # Sunster's AA66 app only exposes ventilation for explicitly
        # advertised controller revisions; do not make it a generic AA66 mode.
        elif (
            self.coordinator.protocol_mode in (2, 4)
            and self.coordinator.supports_aa66_ventilation
        ) or (
            self.coordinator.protocol_mode == 6
            and self.coordinator.supports_cbff_ventilation
        ):
            base_options.append(RUNNING_MODE_NAMES[RUNNING_MODE_VENTILATION])

        if (
            self.coordinator.protocol_mode == 8
            and self.coordinator.data.get("heatgenie_raw_state") in (5, 8)
            and self.coordinator.data.get(
                "heatgenie_error_raw", self.coordinator.data.get("error_code")
            ) in (0, 128, 512)
        ):
            base_options.append(RUNNING_MODE_NAMES[RUNNING_MODE_VENTILATION])

        if self.coordinator.protocol_mode == 6 and self.coordinator.supports_cbff_max_heat:
            base_options.append(RUNNING_MODE_NAMES[RUNNING_MODE_MAX_HEAT])
        if self.coordinator.supports_aa_max_heat is True:
            base_options.append(AA_MAX_HEAT_NAME)
        return base_options

    @property
    def available(self) -> bool:
        """Return if entity is available.

        Locked while burn-off is active: running mode is snapshotted at start
        and restored afterwards.
        """
        if self.coordinator.burnoff_active:
            return False
        return self.coordinator.data.get("connected", False)

    @property
    def current_option(self) -> str | None:
        """Return the reported control mode or a known operating state."""
        if not self.coordinator.data.get("connected"):
            return None
        return reported_running_mode(self.coordinator)

    async def async_select_option(self, option: str) -> None:
        """Send a mode change only for controller-supported controls."""
        if option not in self._writable_options():
            # Display-only states may appear as options, including after a
            # state transition that removed them from the current list.
            return
        if option == AA_MAX_HEAT_NAME:
            await self.coordinator.async_set_mode(AA_MAX_HEAT_MODE)
            return
        for mode, name in RUNNING_MODE_NAMES.items():
            if name == option:
                _LOGGER.info("Changing running mode to: %s (value: %d)", option, mode)
                await self.coordinator.async_set_mode(mode)
                return

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterLanguageSelect(SelectEntity):
    """Select entity for Vevor Heater voice notification language."""

    _attr_has_entity_name = True
    _attr_name = "Language"
    _attr_icon = "mdi:translate"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(LANGUAGE_OPTIONS.values())

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }
        self._attr_unique_id = f"{coordinator.address}_language"

    @property
    def options(self) -> list[str]:
        """Return the family-specific, currently supported language choices."""
        if self.coordinator.protocol_mode != 6:
            return list(LANGUAGE_OPTIONS.values())
        mask = self.coordinator.data.get("cbff_language_mask")
        if type(mask) is int and 0 <= mask <= 0xFFFF:
            return [
                name for code, name in CBFF_LANGUAGE_OPTIONS.items()
                if code == 0 or mask & (1 << (code - 1))
            ]
        # Before metadata arrives, only echo a valid observed value or turn off.
        current = self.coordinator.data.get("language")
        return [
            name for code, name in CBFF_LANGUAGE_OPTIONS.items()
            if code == 0 or code == current
        ]

    @property
    def available(self) -> bool:
        """Return whether the controller exposes a usable language setting."""
        if self.coordinator.protocol_mode == 6:
            return (
                self.coordinator.data.get("connected", False)
                and self.coordinator.data.get("language") in CBFF_LANGUAGE_OPTIONS
            )
        return self.coordinator.data.get("connected", False)

    @property
    def current_option(self) -> str | None:
        """Return the current language using this controller's mapping."""
        language_code = self.coordinator.data.get("language")
        if self.coordinator.protocol_mode == 6:
            return CBFF_LANGUAGE_OPTIONS.get(language_code)
        if language_code is not None:
            return LANGUAGE_OPTIONS.get(language_code, f"Unknown ({language_code})")
        return None

    async def async_select_option(self, option: str) -> None:
        """Change language only when the current options permit it."""
        if option not in self.options:
            _LOGGER.error("Unavailable language option: %s", option)
            return
        if self.coordinator.protocol_mode == 6 and not self.available:
            _LOGGER.error("CBFF language setting unavailable")
            return
        mapping = CBFF_LANGUAGE_OPTIONS if self.coordinator.protocol_mode == 6 else LANGUAGE_OPTIONS
        language_code = next(code for code, name in mapping.items() if name == option)
        _LOGGER.info("Changing language to: %s (code: %d)", option, language_code)
        await self.coordinator.async_set_language(language_code)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterPumpTypeSelect(SelectEntity):
    """Select entity for Vevor Heater oil pump type."""

    _attr_has_entity_name = True
    _attr_name = "Pump Type"
    _attr_icon = "mdi:pump"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(PUMP_TYPE_OPTIONS.values())

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        if coordinator.is_warm_drive_controller is True:
            self._attr_name = "Pump Flow"
            self._attr_options = list(WARM_DRIVE_PUMP_FLOW_OPTIONS.values())
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }
        self._attr_unique_id = f"{coordinator.address}_pump_type"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        # Not available if RF433 mode is active (pump_type will be None)
        return (
            self.coordinator.data.get("connected", False)
            and self.coordinator.data.get("pump_type") is not None
        )

    @property
    def current_option(self) -> str | None:
        """Return the current pump type."""
        pump_type = self.coordinator.data.get("pump_type")
        if pump_type is not None:
            options = (
                WARM_DRIVE_PUMP_FLOW_OPTIONS
                if self.coordinator.is_warm_drive_controller is True
                else PUMP_TYPE_OPTIONS
            )
            return options.get(pump_type, f"Type {pump_type}")
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the pump type."""
        # Find the pump type code for the selected option
        pump_code = None
        options = (
            WARM_DRIVE_PUMP_FLOW_OPTIONS
            if self.coordinator.is_warm_drive_controller is True
            else PUMP_TYPE_OPTIONS
        )
        for code, name in options.items():
            if name == option:
                pump_code = code
                break

        if pump_code is not None:
            _LOGGER.info("Changing pump type to: %s (code: %d)", option, pump_code)
            await self.coordinator.async_set_pump_type(pump_code)
        else:
            _LOGGER.error("Unknown pump type: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterTankVolumeSelect(SelectEntity):
    """Select entity for Vevor Heater tank volume."""

    _attr_has_entity_name = True
    _attr_name = "Tank Volume"
    _attr_icon = "mdi:gas-station"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(TANK_VOLUME_OPTIONS.values())

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        if coordinator.is_warm_drive_controller is True:
            self._attr_options = list(WARM_DRIVE_TANK_VOLUME_OPTIONS.values())
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }
        self._attr_unique_id = f"{coordinator.address}_tank_volume_select"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("connected", False)

    @property
    def current_option(self) -> str | None:
        """Return the current tank volume."""
        tank_volume = self.coordinator.data.get("tank_volume")
        if tank_volume is not None:
            # Return exact match or closest option
            options = (
                WARM_DRIVE_TANK_VOLUME_OPTIONS
                if self.coordinator.is_warm_drive_controller is True
                else TANK_VOLUME_OPTIONS
            )
            if tank_volume in options:
                return options[tank_volume]
            # If not an exact match, show the raw value
            return f"{tank_volume} L"
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the tank volume."""
        # Find the volume value for the selected option
        volume = None
        options = (
            WARM_DRIVE_TANK_VOLUME_OPTIONS
            if self.coordinator.is_warm_drive_controller is True
            else TANK_VOLUME_OPTIONS
        )
        for vol, name in options.items():
            if name == option:
                volume = vol
                break

        if volume is not None:
            _LOGGER.info("Changing tank volume to: %s (value: %d)", option, volume)
            await self.coordinator.async_set_tank_volume(volume)
        else:
            _LOGGER.error("Unknown tank volume: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorBacklightSelect(SelectEntity):
    """Select entity for display backlight brightness (cmd 21).

    Discrete brightness values matching the Vevor app:
    Off, 1-10, 20, 30, ..., 100.
    Replaces the old 0-100 number slider which was hard to use.
    """

    _attr_has_entity_name = True
    _attr_name = "Backlight"
    _attr_icon = "mdi:brightness-6"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": "Vevor Heater",
            "manufacturer": "Vevor",
            "model": "Diesel Heater",
        }
        self._attr_unique_id = f"{coordinator.address}_backlight_select"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("backlight") is not None

    def _choices(self) -> dict[int, str]:
        return backlight_options(self.coordinator.protocol_mode, self.coordinator.data.get("backlight"))

    @property
    def options(self) -> list[str]:
        """Return only this controller's supported brightness choices."""
        return list(self._choices().values())

    @property
    def current_option(self) -> str | None:
        """Return the app label for the reported wire value."""
        return self._choices().get(self.coordinator.data.get("backlight"))

    async def async_select_option(self, option: str) -> None:
        """Change the backlight brightness."""
        for value, name in self._choices().items():
            if name == option:
                _LOGGER.info("Setting backlight to: %s (value: %d)", option, value)
                await self.coordinator.async_set_backlight(value)
                return
        _LOGGER.error("Unknown backlight option: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHighAltitudeModeSelect(SelectEntity):
    """High Altitude Mode select entity (Hcalory MVP2 only).

    Hcalory has 3 altitude modes instead of binary on/off:
    - Disabled (0): Normal operation
    - Mode 1 (1): High altitude compensation level 1
    - Mode 2 (2): High altitude compensation level 2

    Per @Xev analysis (issue #34): Cannot switch directly from Disabled to Mode 2
    with a binary switch, so selector is needed.
    """

    _attr_has_entity_name = True
    _attr_name = "High Altitude Mode"
    _attr_icon = "mdi:mountain"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
        }
        self._attr_unique_id = f"{coordinator.address}_high_altitude_mode"
        self._attr_options = list(HIGH_ALTITUDE_MODE_OPTIONS.values())

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("high_altitude") is not None

    @property
    def current_option(self) -> str | None:
        """Return the current high altitude mode."""
        altitude = self.coordinator.data.get("high_altitude")
        if altitude is not None:
            if altitude in HIGH_ALTITUDE_MODE_OPTIONS:
                return HIGH_ALTITUDE_MODE_OPTIONS[altitude]
            return str(altitude)
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the high altitude mode."""
        for value, name in HIGH_ALTITUDE_MODE_OPTIONS.items():
            if name == option:
                _LOGGER.info("Setting high altitude mode to: %s (value: %d)", option, value)
                await self.coordinator.async_set_altitude_mode(value)
                return
        _LOGGER.error("Unknown high altitude mode option: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(
            self.coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
