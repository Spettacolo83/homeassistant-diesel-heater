"""Expose entities backed by authenticated MaXpeedingRods datapoints."""

from __future__ import annotations

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import mxr_protocol as wire
from .const import DOMAIN
from .mxr import MXRCoordinator
from .signal_strength import SignalStrengthSensorMixin


class MXREntity(CoordinatorEntity[MXRCoordinator]):
    """Common device identity and connection availability."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MXRCoordinator, suffix: str) -> None:
        super().__init__(coordinator)
        address = coordinator.address
        self._attr_unique_id = f"{address}_{suffix}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, address)},
            manufacturer="MaXpeedingRods",
            model="Tuya BLE (vmdizama)",
            name=f"MaXpeedingRods Heater {address[-5:].replace(':', '')}",
        )

    @property
    def available(self):
        return super().available and (self.coordinator.release_between_polls or self.coordinator.connected)


class MXRClimate(MXREntity, ClimateEntity):
    """Power and Celsius target temperature."""

    _attr_name = None
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = 0
    _attr_max_temp = 40
    _attr_target_temperature_step = 1

    def __init__(self, coordinator: MXRCoordinator) -> None:
        super().__init__(coordinator, "climate")

    @property
    def supported_features(self):
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if self.coordinator.data.get(wire.UNIT, 0) == 0:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        return features

    @property
    def target_temperature(self):
        if self.coordinator.data.get(wire.UNIT, 0) == 0:
            return self.coordinator.data.get(wire.SETPOINT)
        return None

    @property
    def hvac_mode(self):
        power = self.coordinator.data.get(wire.POWER)
        if power is None:
            return None
        return HVACMode.HEAT if power else HVACMode.OFF

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self.hvac_modes:
            raise ServiceValidationError("Only Heat and Off are supported")
        await self.coordinator.async_write(wire.POWER, hvac_mode == HVACMode.HEAT)

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_temperature(self, **kwargs) -> None:
        if kwargs.get("hvac_mode") is not None:
            raise ServiceValidationError("Use the power control to change HVAC mode")
        temperature = kwargs[ATTR_TEMPERATURE]
        if not 0 <= temperature <= 40 or int(temperature) != temperature:
            raise ServiceValidationError("Choose a whole Celsius temperature from 0 to 40")
        await self.coordinator.async_write(wire.SETPOINT, int(temperature))


class MXRSelect(MXREntity, SelectEntity):
    """Controller-defined running mode or writable heat level."""

    def __init__(self, coordinator, dp, key, options) -> None:
        super().__init__(coordinator, key)
        self.dp = dp
        self._attr_translation_key = key
        self._attr_options = options

    @property
    def current_option(self):
        value = self.coordinator.data.get(self.dp)
        return self.options[value] if value is not None and 0 <= value < len(self.options) else None

    async def async_select_option(self, option: str) -> None:
        if option not in self.options or (self.dp == wire.LEVEL and int(option) > 3):
            raise ServiceValidationError("This heater only accepts levels 1–3")
        await self.coordinator.async_write(self.dp, self.options.index(option))


class MXRExchanger(MXREntity, SensorEntity):
    """Report heat exchanger temperature independently of room temperature."""

    _attr_translation_key = "mxr_exchanger"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: MXRCoordinator) -> None:
        super().__init__(coordinator, "mxr_exchanger")

    @property
    def native_value(self):
        if self.coordinator.data.get(wire.POWER) and self.coordinator.data.get(wire.UNIT, 0) == 0:
            return self.coordinator.data.get(wire.EXCHANGER)
        return None


class MXRProtocol(MXREntity, SensorEntity):
    """Identify the transport used for the heater."""

    _attr_translation_key = "mxr_protocol"
    _attr_native_value = "Tuya BLE"

    def __init__(self, coordinator: MXRCoordinator) -> None:
        super().__init__(coordinator, "mxr_protocol")


class MXRSignalStrength(SignalStrengthSensorMixin, MXREntity, SensorEntity):  # type: ignore[misc]
    """Report the last advertisement signal strength for a MaXpeedingRods heater."""

    def __init__(self, coordinator: MXRCoordinator) -> None:
        super().__init__(coordinator, "signal_strength")
