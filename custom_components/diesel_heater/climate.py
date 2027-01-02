"""Climate platform for Vevor Diesel Heater."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import (
    PRESET_AWAY,
    PRESET_COMFORT,
    PRESET_NONE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .const import (
    CONF_PRESET_AWAY_TEMP,
    CONF_PRESET_COMFORT_TEMP,
    DEFAULT_PRESET_AWAY_TEMP,
    DEFAULT_PRESET_COMFORT_TEMP,
    DOMAIN,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_STEP_COOLDOWN,
    RUNNING_STEP_IGNITION,
    RUNNING_STEP_RUNNING,
    RUNNING_STEP_SELF_TEST,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
)
from .coordinator import VevorHeaterCoordinator
from .temperature import convert_native_temperature, temperature_bounds

PARALLEL_UPDATES = 1

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater climate from config entry."""
    from . import mxr_protocol as wire

    if entry.data.get(wire.MXR_CONFIG) is True:
        from typing import cast

        from .mxr import MXRCoordinator
        from .mxr_entities import MXRClimate

        async_add_entities([MXRClimate(cast(MXRCoordinator, entry.runtime_data))])
        return

    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        return
    async_add_entities([VevorHeaterClimate(coordinator, entry)])


class VevorHeaterClimate(CoordinatorEntity[VevorHeaterCoordinator], ClimateEntity, RestoreEntity):
    """Climate entity for Vevor Heater."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.PRESET_MODE
    )
    _attr_preset_modes = [PRESET_NONE, PRESET_AWAY, PRESET_COMFORT]

    def __init__(self, coordinator: VevorHeaterCoordinator, config_entry: ConfigEntry) -> None:
        """Initialize the climate entity.

        Beta.37 fix for issue #43 (@Xev's analysis):
        Set temperature unit and range statically at init based on heater's native unit.
        This is more reliable than dynamic properties which HA may not handle correctly.
        """
        super().__init__(coordinator)
        self._config_entry = config_entry
        self._current_preset: str | None = None
        self._restored_abba_target: float | None = None
        self._restored_abba_uses_fahrenheit = coordinator._heater_uses_fahrenheit
        self._user_cleared_preset: bool = False  # Track if user explicitly selected "None"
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
                "name": "Vevor Heater",
                "manufacturer": "Vevor",
                "model": "Diesel Heater",
            }
        )
        self._attr_unique_id = f"{coordinator.address}_climate"

        # Use the controller-provided bounds for the split-FFF0 Warm Drive path.
        # The controller stores Celsius and Warm Drive converts only for display.
        if coordinator.is_dz06_neo:
            minimum = int(coordinator.data.get("neo_min_target") or 8)
            maximum = int(coordinator.data.get("neo_max_target") or 36)
            self._attr_target_temperature_step = 1.0
            if coordinator._heater_uses_fahrenheit:
                self._attr_min_temp = int((minimum * 9 / 5) + 32)
                self._attr_max_temp = int((maximum * 9 / 5) + 32)
            else:
                self._attr_min_temp = minimum
                self._attr_max_temp = maximum
        elif coordinator._heater_uses_fahrenheit:
            self._attr_min_temp = 50 if coordinator.protocol_mode == 8 else 32
            self._attr_max_temp = 104
            self._attr_target_temperature_step = 1.0
        elif coordinator.protocol_mode == 9:
            self._attr_min_temp = 5
            self._attr_max_temp = 35
        else:
            self._attr_min_temp = 10 if coordinator.protocol_mode == 8 else 0
            self._attr_max_temp = 40
            self._attr_target_temperature_step = 1.0

    @property
    def native_temperature_unit(self):
        return UnitOfTemperature.FAHRENHEIT if self.coordinator._heater_uses_fahrenheit else UnitOfTemperature.CELSIUS

    @property
    def min_temp(self):
        return temperature_bounds(self.coordinator)[0]

    @property
    def max_temp(self):
        return temperature_bounds(self.coordinator)[1]

    async def async_added_to_hass(self) -> None:
        """Restore the last ABBA target in the current native unit."""
        await super().async_added_to_hass()
        if self.coordinator.protocol_mode != 5:
            return

        last_state = await self.async_get_last_state()
        if last_state is None:
            return

        target = last_state.attributes.get(ATTR_TEMPERATURE)
        if isinstance(target, (int, float)):
            saved_unit = last_state.attributes.get("unit_of_measurement") or self.hass.config.units.temperature_unit
            if saved_unit in (UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT):
                target = convert_native_temperature(
                    target,
                    saved_unit == UnitOfTemperature.FAHRENHEIT,
                    self.coordinator._heater_uses_fahrenheit,
                )
            if self.min_temp <= target <= self.max_temp:
                self._restored_abba_target = float(target)
                self._restored_abba_uses_fahrenheit = self.coordinator._heater_uses_fahrenheit

    @property
    def _temperature_control_available(self) -> bool:
        """A power level or ventilation setting is not a room-temperature target."""
        if self.coordinator.burnoff_active:
            return False
        if self.coordinator.protocol_mode == 9:
            return (
                self.coordinator.data.get("cronus_controller_type") == "air"
                and self.coordinator.data.get("cronus_mode") != "ventilation"
            )
        return (
            self.coordinator.data.get("running_mode") == RUNNING_MODE_TEMPERATURE
            and self.coordinator.data.get("running_step") != RUNNING_STEP_VENTILATION
        )

    @property
    def supported_features(self) -> ClimateEntityFeature:
        """Return the controls the active controller and burn-off state allow.

        HVAC on/off stay available during burn-off so Heat can cancel the cycle
        and Off can skip the remaining time. Cronus exposes only the controls
        documented for its air or water controller.
        """
        if self.coordinator.burnoff_active:
            return ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
        if self.coordinator.protocol_mode != 9:
            if self._temperature_control_available:
                return self._attr_supported_features
            return ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
        power_features = ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
        if self.coordinator.data.get("cronus_controller_type") != "air":
            return power_features
        if self.coordinator.data.get("cronus_mode") == "ventilation":
            return power_features
        return power_features | ClimateEntityFeature.TARGET_TEMPERATURE

    @property
    def preset_modes(self) -> list[str] | None:
        """Cronus does not expose the integration-specific temperature presets."""
        if self.coordinator.protocol_mode == 9 or not self._temperature_control_available:
            return None
        return self._attr_preset_modes

    @property
    def native_current_temperature(self) -> float | None:
        """Return the current temperature (interior/cabin temperature)."""
        return self.coordinator.data.get("cab_temperature")

    @property
    def native_target_temperature(self) -> float | None:
        """Return the target temperature."""
        if self.coordinator.protocol_mode != 9 and not self._temperature_control_available:
            return None
        target = self.coordinator.data.get("set_temp")
        if self.coordinator.protocol_mode == 5:
            native_fahrenheit = self.coordinator._heater_uses_fahrenheit
            if self._restored_abba_target is not None:
                self._restored_abba_target = convert_native_temperature(
                    self._restored_abba_target,
                    self._restored_abba_uses_fahrenheit,
                    native_fahrenheit,
                )
            self._restored_abba_uses_fahrenheit = native_fahrenheit
            if isinstance(target, (int, float)) and self.min_temp <= target <= self.max_temp:
                self._restored_abba_target = float(target)
                return target
            return self._restored_abba_target
        return target

    if not hasattr(ClimateEntity, "native_temperature_unit"):
        temperature_unit = native_temperature_unit
        current_temperature = native_current_temperature
        target_temperature = native_target_temperature

    @property
    def hvac_modes(self) -> list[HVACMode]:
        if self.coordinator.protocol_mode == 8:
            return [HVACMode.OFF, HVACMode.HEAT, HVACMode.FAN_ONLY]
        return self._attr_hvac_modes

    @property
    def hvac_mode(self) -> HVACMode:
        """Return current HVAC mode."""
        running_state = self.coordinator.data.get("running_state", 0)
        if self.coordinator.protocol_mode == 8 and self.coordinator.data.get("heatgenie_raw_state") == 8:
            return HVACMode.FAN_ONLY
        if running_state == 1:
            return HVACMode.HEAT
        return HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        """Return the current HVAC action (what the heater is actually doing).

        Uses both running_state and running_step to determine the action:
        - running_state OFF + Standby = OFF (heater is completely off)
        - running_state ON + Standby = IDLE (heater is on but waiting, e.g. Auto Start/Stop)
        """
        running_step = self.coordinator.data.get("running_step")
        running_state = self.coordinator.data.get("running_state", 0)

        if self.coordinator.protocol_mode == 9:
            if running_state != 1:
                return HVACAction.OFF
            return HVACAction.FAN if self.coordinator.data.get("cronus_mode") == "ventilation" else HVACAction.HEATING

        if running_step is None:
            return None

        if running_step == RUNNING_STEP_STANDBY:
            # Check if heater is actually ON or OFF
            # When ON but Standby, it's idle (e.g., Auto Start/Stop waiting)
            # When OFF and Standby, it's truly off
            if running_state == 1:  # RUNNING_STATE_ON
                return HVACAction.IDLE
            return HVACAction.OFF
        elif running_step in (RUNNING_STEP_SELF_TEST, RUNNING_STEP_IGNITION, RUNNING_STEP_RUNNING):
            return HVACAction.HEATING
        elif running_step in (RUNNING_STEP_COOLDOWN, RUNNING_STEP_VENTILATION):
            # Cooldown and Ventilation both run fans at full speed
            return HVACAction.FAN
        else:
            # Unknown step, return idle as safe default
            return HVACAction.IDLE

    def _get_away_temp(self) -> int:
        """Get configured away preset temperature."""
        celsius = self._config_entry.data.get(CONF_PRESET_AWAY_TEMP, DEFAULT_PRESET_AWAY_TEMP)
        return round(celsius * 9 / 5 + 32) if self.coordinator._heater_uses_fahrenheit else celsius

    def _get_comfort_temp(self) -> int:
        """Get configured comfort preset temperature."""
        celsius = self._config_entry.data.get(CONF_PRESET_COMFORT_TEMP, DEFAULT_PRESET_COMFORT_TEMP)
        return round(celsius * 9 / 5 + 32) if self.coordinator._heater_uses_fahrenheit else celsius

    @property
    def preset_mode(self) -> str | None:
        """Return the current preset mode.

        Auto-detects preset based on current target temperature,
        unless user explicitly cleared the preset.
        """
        if self.coordinator.protocol_mode == 9 or not self._temperature_control_available:
            return None
        # If user explicitly selected "None", respect that choice
        if self._user_cleared_preset:
            return PRESET_NONE

        current_temp = self.coordinator.data.get("set_temp")
        if current_temp is None:
            return self._current_preset if self._current_preset else PRESET_NONE

        # Check if current temp matches a preset
        if current_temp == self._get_away_temp():
            return PRESET_AWAY
        elif current_temp == self._get_comfort_temp():
            return PRESET_COMFORT

        # If we manually set the preset, keep it even if temp doesn't match exactly
        # This handles cases where heater rounds temperature
        return self._current_preset if self._current_preset else PRESET_NONE

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the preset using the heater’s native unit."""
        if self.coordinator.protocol_mode == 9 or not self._temperature_control_available:
            raise HomeAssistantError("Temperature presets require Temperature mode")
        self._current_preset = preset_mode

        if preset_mode == PRESET_AWAY:
            self._user_cleared_preset = False  # Clear the "None" flag
            temp = self._get_away_temp()
            unit_str = "°F" if self.coordinator._heater_uses_fahrenheit else "°C"
            _LOGGER.info("Setting preset to Away (%d%s)", temp, unit_str)
            await self.coordinator.async_set_temperature(temp)
        elif preset_mode == PRESET_COMFORT:
            self._user_cleared_preset = False  # Clear the "None" flag
            temp = self._get_comfort_temp()
            unit_str = "°F" if self.coordinator._heater_uses_fahrenheit else "°C"
            _LOGGER.info("Setting preset to Comfort (%d%s)", temp, unit_str)
            await self.coordinator.async_set_temperature(temp)
        elif preset_mode == PRESET_NONE:
            _LOGGER.info("Clearing preset mode")
            # Keep current temperature, just clear the preset
            self._current_preset = None
            self._user_cleared_preset = True  # User explicitly selected "None"
            # Persist the state change
            self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature (in heater's native unit, no conversions).

        Beta.34: Temperature is passed in native unit (°F or °C) to eliminate
        double conversions that caused precision loss (@Xev, issue #43).
        """
        if not self._temperature_control_available:
            raise HomeAssistantError("Select Temperature mode before setting a temperature target")
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return

        # Beta.34: Keep as float for Fahrenheit precision (allow 66.5°F, 67.0°F, etc.)
        # User is manually setting temperature, clear the "None" flag
        self._user_cleared_preset = False

        # Auto-select preset if temperature matches (only for Celsius)
        # TODO: Presets need to be unit-aware in the future
        if not self.coordinator._heater_uses_fahrenheit:
            if int(temperature) == self._get_away_temp():
                self._current_preset = PRESET_AWAY
            elif int(temperature) == self._get_comfort_temp():
                self._current_preset = PRESET_COMFORT
            else:
                self._current_preset = None

        unit_str = "°F" if self.coordinator._heater_uses_fahrenheit else "°C"
        _LOGGER.info("Setting target temperature to %.1f%s", temperature, unit_str)
        await self.coordinator.async_set_temperature(temperature)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new HVAC mode."""
        if hvac_mode == HVACMode.HEAT:
            _LOGGER.info("Turning heater ON")
            if await self.coordinator.async_turn_on() is False:
                raise HomeAssistantError("Heater did not confirm power on")
        elif hvac_mode == HVACMode.FAN_ONLY and self.coordinator.protocol_mode == 8:
            if await self.coordinator.async_set_mode(3) is False:
                raise HomeAssistantError("Heater did not confirm ventilation")
        elif hvac_mode == HVACMode.OFF:
            _LOGGER.info("Turning heater OFF")
            if await self.coordinator.async_turn_off() is False:
                raise HomeAssistantError("Heater did not confirm power off")
        else:
            raise HomeAssistantError("HVAC mode is not supported by this heater")

    async def async_turn_on(self) -> None:
        """Turn on the heater."""
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        """Turn off the heater."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
