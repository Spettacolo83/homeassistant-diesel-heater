"""Home Assistant entities for validated Belief and JP Heater profiles."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import UnitOfElectricPotential, UnitOfTemperature, UnitOfTime
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import blf
from .const import DOMAIN
from .signal_strength import SignalStrengthSensorMixin

if TYPE_CHECKING:
    from homeassistant.helpers.entity import Entity

    from .coordinator import VevorHeaterCoordinator

# Internal BLF mode strings stay as the protocol layer defines them; entities
# expose stable translation state keys instead of English display text.
MODE_STATE_KEYS = {
    blf.TEMPERATURE: "temperature",
    blf.LEVEL: "level",
    blf.VENTILATION: "ventilation",
    blf.COOLANT: "coolant_heat",
    blf.AIR: "air_heat",
    blf.WATER: "water_heat",
    blf.COMBINED: "air_and_water_heat",
    blf.STANDBY: "standby",
    blf.COOLDOWN: "cooldown",
    blf.PRIMING: "priming",
    blf.COOKING: "cooking",
}
MODE_KEY_TO_MODE = {value: key for key, value in MODE_STATE_KEYS.items()}


class BLFEntity(CoordinatorEntity["VevorHeaterCoordinator"]):
    """Represent a capability of one identified BLF heater."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: VevorHeaterCoordinator, key: str, translation_key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_blf_{key}"
        self._attr_translation_key = translation_key
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.address)},
            "name": coordinator.config_entry.title,
            "manufacturer": "Belief / JP Heater",
            "model": f"{self.status.identity.profile} ({self.status.identity.product})",
            "sw_version": str(self.status.identity.firmware),
        }

    @property
    def status(self) -> blf.Status:
        return self.coordinator.data["blf_status"]

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.data.get("connected"))

    async def control(self, **kwargs) -> None:
        try:
            await self.coordinator.async_control_blf(**kwargs)
        except (blf.BLFError, BleakError, OSError, TimeoutError) as err:
            raise HomeAssistantError(str(err) or "No reply from the heater") from err


class BLFPower(BLFEntity, SwitchEntity):
    """Start the selected mode, or request the controller's normal shutdown."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "power", "power")

    @property
    def is_on(self) -> bool | None:
        return self.status.power

    async def async_turn_on(self, **kwargs) -> None:
        await self.control(power=True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.control(power=False)


class BLFStop(BLFEntity, ButtonEntity):
    """Stop a CR14 that was started at the control panel."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "stop", "stop")

    @property
    def available(self) -> bool:
        return super().available and self.status.mode == blf.TEMPERATURE

    async def async_press(self) -> None:
        await self.control(power=False)


class BLFMode(BLFEntity, SelectEntity):
    """Report the running mode and select a mode for the next start."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "running_mode", "blf_running_mode")

    @property
    def options(self) -> list[str]:
        return [MODE_STATE_KEYS[mode] for mode in self.status.modes] + [MODE_STATE_KEYS[blf.STANDBY]]

    @property
    def current_option(self) -> str | None:
        if self.status.mode == blf.STANDBY:
            selected = self.coordinator.data.get("blf_selected_mode", blf.STANDBY)
            return MODE_STATE_KEYS.get(selected)
        if self.status.mode in (blf.COOLDOWN, blf.PRIMING):
            return MODE_STATE_KEYS[blf.STANDBY]
        return MODE_STATE_KEYS.get(self.status.mode) if self.status.mode else None

    async def async_select_option(self, option: str) -> None:
        mode = MODE_KEY_TO_MODE.get(option)
        if mode == blf.STANDBY:
            await self.control(power=False)
            return
        if mode not in self.status.modes:
            raise HomeAssistantError(f"{option} is a reported heater state")
        await self.control(mode=mode)


class BLFNumber(BLFEntity, NumberEntity):
    """Change an active operating parameter or prepare it for the next start."""

    _attr_native_step = 1

    def __init__(
        self,
        coordinator: VevorHeaterCoordinator,
        key: str,
        translation_key: str,
        modes: tuple[str, ...],
        minimum: int,
        maximum: int,
    ) -> None:
        super().__init__(coordinator, key, translation_key)
        self._key = key
        self._modes = modes
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        if key.endswith("_target"):
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        if self.status.identity.profile == blf.Profile.CR14 and not self.status.power:
            return False
        mode = (
            self.status.mode
            if self.status.power
            else self.coordinator.data.get("blf_selected_mode", next(iter(self.status.modes), None))
        )
        return mode in self._modes and mode in self.status.modes

    @property
    def native_value(self) -> int | None:
        reported = getattr(self.status, self._key)
        if self.status.power:
            return reported
        mode = self.coordinator.data.get("blf_selected_mode", next(iter(self.status.modes), None))
        return self.coordinator.data.get("blf_preferences", {}).get((mode, self._key), reported)

    async def async_set_native_value(self, value: float) -> None:
        if not float(value).is_integer() or not self._attr_native_min_value <= value <= self._attr_native_max_value:
            raise HomeAssistantError("Value is outside the controller range")
        await self.control(parameter=self._key, value=int(value))


class BLFWaterPreset(BLFEntity, SelectEntity):
    """Select a CR12 water temperature preset in a water-capable mode."""

    _presets = ("preset_40c", "preset_60c", "boost")
    _attr_options = list(_presets)

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "water_preset", "blf_water_preset")

    @property
    def available(self) -> bool:
        mode = self.status.mode if self.status.power else self.coordinator.data.get("blf_selected_mode")
        return super().available and mode in (blf.WATER, blf.COMBINED)

    @property
    def current_option(self) -> str | None:
        preset = self.status.water_preset
        if not self.status.power:
            mode = self.coordinator.data.get("blf_selected_mode")
            preset = self.coordinator.data.get("blf_preferences", {}).get((mode, "water_preset"), preset)
        return self._presets[preset - 1] if preset else None

    async def async_select_option(self, option: str) -> None:
        await self.control(parameter="water_preset", value=self._presets.index(option) + 1)


class BLFSensor(BLFEntity, SensorEntity):
    """Expose a field read from the heater."""

    def __init__(
        self,
        coordinator: VevorHeaterCoordinator,
        key: str,
        translation_key: str,
        device_class: SensorDeviceClass | None = None,
        unit: str | None = None,
    ) -> None:
        super().__init__(coordinator, key, translation_key)
        self._key = key
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        if key in ("temperature", "voltage"):
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key == "runtime":
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def native_value(self) -> str | int | float | None:
        if self._key == "protocol":
            return "Belief / JP Heater"
        if self._key == "voltage":
            return self.status.sensors[3] / 5
        if self._key == "mode":
            return MODE_STATE_KEYS.get(self.status.mode) if self.status.mode else None
        if self._key == "error":
            reported = self.status.error
            if reported == "No fault":
                return "no_fault"
            return "alarm" if reported.startswith("Alarm") else "fault"
        return getattr(self.status, self._key)

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        if self._key == "error":
            return {"reported_error": self.status.error}
        return None


def entities_for(platform: str, coordinator: VevorHeaterCoordinator) -> list[Entity]:
    """Return entities backed by the detected product and platform."""
    status: blf.Status = coordinator.data["blf_status"]
    profile = status.identity.profile
    if platform == "switch":
        return [] if profile == blf.Profile.CR14 else [BLFPower(coordinator)]
    if platform == "button":
        return [BLFStop(coordinator)] if profile == blf.Profile.CR14 and blf.TEMPERATURE in status.modes else []
    if platform == "select":
        if profile == blf.Profile.CR14:
            return []
        entities: list[Entity] = [BLFMode(coordinator)] if len(status.modes) > 1 else []
        if profile == blf.Profile.CR12:
            entities.append(BLFWaterPreset(coordinator))
        return entities
    if platform == "number":
        entities = []
        if blf.TEMPERATURE in status.modes or blf.AIR in status.modes:
            entities.append(
                BLFNumber(
                    coordinator,
                    "room_target",
                    "room_target",
                    (blf.TEMPERATURE, blf.AIR, blf.COMBINED),
                    5,
                    30 if profile == blf.Profile.CR12 else 35,
                )
            )
        if profile == blf.Profile.COOLANT:
            entities.append(
                BLFNumber(coordinator, "water_target", "target_coolant_temperature", (blf.COOLANT,), 35, 95)
            )
        if profile in (blf.Profile.CR17_WATER, blf.Profile.CR17_COMBI):
            entities.append(BLFNumber(coordinator, "water_target", "water_target", (blf.WATER,), 40, 60))
        if profile in (blf.Profile.AIR, blf.Profile.COOLANT, blf.Profile.CR12):
            high = {blf.Profile.COOLANT: 6, blf.Profile.CR12: 4}.get(profile, 7)
            entities.append(
                BLFNumber(coordinator, "level", "level", (blf.LEVEL, blf.VENTILATION, blf.COOLANT), 1, high)
            )
        return entities
    if platform == "sensor":
        sensors = [
            BLFSensor(
                coordinator, "voltage", "supply_voltage", SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT
            ),
            BLFSensor(coordinator, "runtime", "total_runtime", SensorDeviceClass.DURATION, UnitOfTime.MINUTES),
            BLFSensor(coordinator, "error", "blf_error"),
            BLFSensor(coordinator, "mode", "blf_running_mode"),
            BLFSensor(coordinator, "protocol", "protocol"),
        ]
        if profile in (blf.Profile.AIR, blf.Profile.COOLANT, blf.Profile.CR12):
            translation_key = "cronus_coolant_temperature" if profile == blf.Profile.COOLANT else "cab_temp"
            sensors.append(
                BLFSensor(
                    coordinator,
                    "temperature",
                    translation_key,
                    SensorDeviceClass.TEMPERATURE,
                    UnitOfTemperature.CELSIUS,
                )
            )
        sensors.append(BLFSignalStrength(coordinator))
        return list(sensors)
    return []


class BLFSignalStrength(SignalStrengthSensorMixin, BLFEntity, SensorEntity):
    """Report the last advertisement signal strength for a BLF heater."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "signal_strength", "signal_strength")
        self._attr_unique_id = f"{coordinator.address}_signal_strength"
