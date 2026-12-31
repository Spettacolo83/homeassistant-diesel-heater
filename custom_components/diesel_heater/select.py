"""Select platform for Vevor Diesel Heater."""

from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VevorHeaterConfigEntry
from .backlight import backlight_options
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .const import (
    AA_MAX_HEAT_MODE,
    AA_MAX_HEAT_NAME,
    CBFF_LANGUAGE_OPTIONS,
    DOMAIN,
    HIGH_ALTITUDE_MODE_OPTIONS,
    LANGUAGE_OPTIONS,
    PUMP_TYPE_OPTIONS,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_MAX_HEAT,
    RUNNING_MODE_NAMES,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_MODE_VENTILATION,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
    TANK_VOLUME_OPTIONS,
    WARM_DRIVE_PUMP_FLOW_OPTIONS,
    WARM_DRIVE_TANK_VOLUME_OPTIONS,
)
from .coordinator import VevorHeaterCoordinator
from .state_keys import (
    RUNNING_MODE_STATE_KEYS,
    code_for_option_key,
    language_option_keys,
    mode_key_to_int,
    option_keys_for_mapping,
    reported_running_mode,
    CBFF_LANGUAGE_OPTION_KEYS,
    CRONUS_MODE_OPTION_KEYS,
    HIGH_ALTITUDE_MODE_OPTION_KEYS,
    LANGUAGE_OPTION_KEYS,
    PUMP_TYPE_OPTION_KEYS,
    TANK_VOLUME_OPTION_KEYS,
    WARM_DRIVE_PUMP_FLOW_OPTION_KEYS,
    WARM_DRIVE_TANK_VOLUME_OPTION_KEYS,
)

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

        async_add_entities(
            [
                MXRSelect(entry.runtime_data, wire.MODE, "mxr_mode", ["smart", "auto"]),
                MXRSelect(entry.runtime_data, wire.LEVEL, "mxr_level", ["1", "2", "3"]),
            ]
        )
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
        entities: list[SelectEntity] = [CronusModeSelect(coordinator)] if capabilities["cronus_air"] else []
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
    _attr_translation_key = "cronus_mode"
    _attr_icon = "mdi:hvac"

    @property
    def options(self) -> list[str]:
        return list(CRONUS_MODE_OPTION_KEYS.values())
    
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
        return CRONUS_MODE_OPTION_KEYS.get(mode) if mode else None

    async def async_select_option(self, option: str) -> None:
        """Write the app's corresponding controller-mode record."""
        mode = next((m for m, k in CRONUS_MODE_OPTION_KEYS.items() if k == option), None)
        if mode:
            await self.coordinator.async_set_cronus_mode(mode)

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator state changes."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    def _handle_coordinator_update(self) -> None:
        """Refresh the entity after the record cache changes."""
        self.async_write_ha_state()


class VevorHeaterModeSelect(SelectEntity):
    """Select entity for Vevor Heater running mode.

    Includes a "Ventilation" option only when the connected controller
    explicitly advertises fan-only support.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "running_mode"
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
            RUNNING_MODE_STATE_KEYS[RUNNING_MODE_LEVEL],
            RUNNING_MODE_STATE_KEYS[RUNNING_MODE_TEMPERATURE],
        ]

        # ABBA uses a dedicated ventilation command available from standby.
        if self.coordinator.protocol_mode == 5:  # ABBA protocol
            running_step = self.coordinator.data.get("running_step")
            if running_step in (RUNNING_STEP_STANDBY, RUNNING_STEP_VENTILATION):
                base_options.append(RUNNING_MODE_STATE_KEYS[RUNNING_MODE_VENTILATION])

        # Sunster's AA66 app only exposes ventilation for explicitly
        # advertised controller revisions; do not make it a generic AA66 mode.
        elif (self.coordinator.protocol_mode in (2, 4) and self.coordinator.supports_aa66_ventilation) or (
            self.coordinator.protocol_mode == 6 and self.coordinator.supports_cbff_ventilation
        ):
            base_options.append(RUNNING_MODE_STATE_KEYS[RUNNING_MODE_VENTILATION])

        if (
            self.coordinator.protocol_mode == 8
            and self.coordinator.data.get("heatgenie_raw_state") in (5, 8)
            and self.coordinator.data.get("heatgenie_error_raw", self.coordinator.data.get("error_code"))
            in (0, 128, 512)
        ):
            base_options.append(RUNNING_MODE_STATE_KEYS[RUNNING_MODE_VENTILATION])

        if self.coordinator.protocol_mode == 6 and self.coordinator.supports_cbff_max_heat:
            base_options.append(RUNNING_MODE_STATE_KEYS[RUNNING_MODE_MAX_HEAT])
        if self.coordinator.supports_aa_max_heat is True:
            base_options.append("max_heat_aa")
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
        if option == "max_heat_aa":
            await self.coordinator.async_set_mode(AA_MAX_HEAT_MODE)
            return
        mode = mode_key_to_int(option)
        if mode is not None:
            _LOGGER.info("Changing running mode to: %s (value: %d)", option, mode)
            await self.coordinator.async_set_mode(mode)
            return

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterLanguageSelect(SelectEntity):
    """Select entity for Vevor Heater voice notification language."""

    _attr_has_entity_name = True
    _attr_translation_key = "language"
    _attr_icon = "mdi:translate"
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
        self._attr_unique_id = f"{coordinator.address}_language"

    @property
    def options(self) -> list[str]:
        """Return the family-specific, currently supported language choices."""
        if self.coordinator.protocol_mode != 6:
            return option_keys_for_mapping(LANGUAGE_OPTION_KEYS)
        mask = self.coordinator.data.get("cbff_language_mask")
        if type(mask) is int and 0 <= mask <= 0xFFFF:
            return [CBFF_LANGUAGE_OPTION_KEYS[code] for code in CBFF_LANGUAGE_OPTIONS if code == 0 or mask & (1 << (code - 1))]
        # Before metadata arrives, only echo a valid observed value or turn off.
        current = self.coordinator.data.get("language")
        return [CBFF_LANGUAGE_OPTION_KEYS[code] for code in CBFF_LANGUAGE_OPTIONS if code == 0 or code == current]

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
            return CBFF_LANGUAGE_OPTION_KEYS.get(language_code)
        if language_code is not None:
            return LANGUAGE_OPTION_KEYS.get(language_code, f"unknown_language_{language_code}")
        return None

    async def async_select_option(self, option: str) -> None:
        """Change language only when the current options permit it."""
        if option not in self.options:
            _LOGGER.error("Unavailable language option: %s", option)
            return
        if self.coordinator.protocol_mode == 6 and not self.available:
            _LOGGER.error("CBFF language setting unavailable")
            return
        mapping = language_option_keys(self.coordinator.protocol_mode == 6)
        language_code = code_for_option_key(option, mapping)
        if language_code is None:
            return
        _LOGGER.info("Changing language to: %s (code: %d)", option, language_code)
        await self.coordinator.async_set_language(language_code)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterPumpTypeSelect(SelectEntity):
    """Select entity for Vevor Heater oil pump type."""

    _attr_has_entity_name = True
    _attr_translation_key = "pump_type"
    _attr_icon = "mdi:pump"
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
        self._attr_unique_id = f"{coordinator.address}_pump_type"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        # Not available if RF433 mode is active (pump_type will be None)
        return self.coordinator.data.get("connected", False) and self.coordinator.data.get("pump_type") is not None


    @property
    def options(self) -> list[str]:
        """Return pump type option state keys."""
        mapping = (
            WARM_DRIVE_PUMP_FLOW_OPTION_KEYS
            if self.coordinator.is_warm_drive_controller is True
            else PUMP_TYPE_OPTION_KEYS
        )
        return option_keys_for_mapping(mapping)

    @property
    def current_option(self) -> str | None:
        """Return the current pump type."""
        pump_type = self.coordinator.data.get("pump_type")
        if pump_type is not None:
            mapping = (
                WARM_DRIVE_PUMP_FLOW_OPTION_KEYS
                if self.coordinator.is_warm_drive_controller is True
                else PUMP_TYPE_OPTION_KEYS
            )
            return mapping.get(pump_type, f"unknown_pump_{pump_type}")
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the pump type."""
        # Find the pump type code for the selected option
        pump_code = None
        mapping = (
            WARM_DRIVE_PUMP_FLOW_OPTION_KEYS
            if self.coordinator.is_warm_drive_controller is True
            else PUMP_TYPE_OPTION_KEYS
        )
        pump_code = code_for_option_key(option, mapping)

        if pump_code is not None:
            _LOGGER.info("Changing pump type to: %s (code: %d)", option, pump_code)
            await self.coordinator.async_set_pump_type(pump_code)
        else:
            _LOGGER.error("Unknown pump type: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorHeaterTankVolumeSelect(SelectEntity):
    """Select entity for Vevor Heater tank volume."""

    _attr_has_entity_name = True
    _attr_translation_key = "tank_volume_select"
    _attr_icon = "mdi:gas-station"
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
        self._attr_unique_id = f"{coordinator.address}_tank_volume_select"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("connected", False)


    @property
    def options(self) -> list[str]:
        """Return tank volume option state keys."""
        mapping = (
            WARM_DRIVE_TANK_VOLUME_OPTION_KEYS
            if self.coordinator.is_warm_drive_controller is True
            else TANK_VOLUME_OPTION_KEYS
        )
        return option_keys_for_mapping(mapping)

    @property
    def current_option(self) -> str | None:
        """Return the current tank volume."""
        tank_volume = self.coordinator.data.get("tank_volume")
        if tank_volume is not None:
            # Return exact match or closest option
            mapping = (
                WARM_DRIVE_TANK_VOLUME_OPTION_KEYS
                if self.coordinator.is_warm_drive_controller is True
                else TANK_VOLUME_OPTION_KEYS
            )
            if tank_volume in mapping:
                return mapping[tank_volume]
            return f"tank_raw_{tank_volume}_l"
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the tank volume."""
        # Find the volume value for the selected option
        volume = None
        mapping = (
            WARM_DRIVE_TANK_VOLUME_OPTION_KEYS
            if self.coordinator.is_warm_drive_controller is True
            else TANK_VOLUME_OPTION_KEYS
        )
        volume = code_for_option_key(option, mapping)

        if volume is not None:
            _LOGGER.info("Changing tank volume to: %s (value: %d)", option, volume)
            await self.coordinator.async_set_tank_volume(volume)
        else:
            _LOGGER.error("Unknown tank volume: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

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
    _attr_translation_key = "backlight_select"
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
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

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
    _attr_translation_key = "high_altitude_mode"
    _attr_icon = "mdi:mountain"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the select entity."""
        self.coordinator = coordinator
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
        }
        self._attr_unique_id = f"{coordinator.address}_high_altitude_mode"

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("high_altitude") is not None

    @property
    def current_option(self) -> str | None:
        """Return the current high altitude mode."""
        altitude = self.coordinator.data.get("high_altitude")
        if altitude is not None:
            return HIGH_ALTITUDE_MODE_OPTION_KEYS.get(altitude, f"high_altitude_raw_{altitude}")
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the high altitude mode."""
        value = code_for_option_key(option, HIGH_ALTITUDE_MODE_OPTION_KEYS)
        if value is not None:
            _LOGGER.info("Setting high altitude mode to: %s (value: %d)", option, value)
            await self.coordinator.async_set_altitude_mode(value)
            return
        _LOGGER.error("Unknown high altitude mode option: %s", option)

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        self.async_on_remove(self.coordinator.async_add_listener(self._handle_coordinator_update))

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
