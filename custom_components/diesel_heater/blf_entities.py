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
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import blf
from .const import DOMAIN
from .signal_strength import SignalStrengthSensorMixin

if TYPE_CHECKING:
    from homeassistant.helpers.entity import Entity

    from .coordinator import VevorHeaterCoordinator


class BLFEntity(CoordinatorEntity["VevorHeaterCoordinator"]):
    """Represent a capability of one identified BLF heater."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: VevorHeaterCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_blf_{key}"
        self._attr_name = name
        entry = coordinator.config_entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            name=entry.title if entry else coordinator.address,
            manufacturer="Belief / JP Heater",
            model=f"{self.status.identity.profile} ({self.status.identity.product})",
            sw_version=str(self.status.identity.firmware),
        )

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
        super().__init__(coordinator, "power", "Power")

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
        super().__init__(coordinator, "stop", "Stop")

    @property
    def available(self) -> bool:
        return super().available and self.status.mode == blf.TEMPERATURE

    async def async_press(self) -> None:
        await self.control(power=False)


class BLFMode(BLFEntity, SelectEntity):
    """Report the running mode and select a mode for the next start."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "running_mode", "Running mode")

    @property
    def options(self) -> list[str]:
        return [*self.status.modes, blf.STANDBY]

    @property
    def current_option(self) -> str | None:
        if self.status.mode == blf.STANDBY:
            return self.coordinator.data.get("blf_selected_mode", blf.STANDBY)
        if self.status.mode in (blf.COOLDOWN, blf.PRIMING):
            return blf.STANDBY
        return self.status.mode

    async def async_select_option(self, option: str) -> None:
        if option == blf.STANDBY:
            await self.control(power=False)
            return
        if option not in self.status.modes:
            raise HomeAssistantError(f"{option} is a reported heater state")
        await self.control(mode=option)


class BLFNumber(BLFEntity, NumberEntity):
    """Change an active operating parameter or prepare it for the next start."""

    _attr_native_step = 1

    def __init__(
        self,
        coordinator: VevorHeaterCoordinator,
        key: str,
        name: str,
        modes: tuple[str, ...],
        minimum: int,
        maximum: int,
    ) -> None:
        super().__init__(coordinator, key, name)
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

    _presets = ("40 °C", "60 °C", "Boost")
    _attr_options = list(_presets)

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "water_preset", "Water temperature preset")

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
        name: str,
        device_class: SensorDeviceClass | None = None,
        unit: str | None = None,
    ) -> None:
        super().__init__(coordinator, key, name)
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
        return getattr(self.status, self._key)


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
                    "Target room temperature",
                    (blf.TEMPERATURE, blf.AIR, blf.COMBINED),
                    5,
                    30 if profile == blf.Profile.CR12 else 35,
                )
            )
        if profile == blf.Profile.COOLANT:
            entities.append(
                BLFNumber(coordinator, "water_target", "Target coolant temperature", (blf.COOLANT,), 35, 95)
            )
        if profile in (blf.Profile.CR17_WATER, blf.Profile.CR17_COMBI):
            entities.append(BLFNumber(coordinator, "water_target", "Target water temperature", (blf.WATER,), 40, 60))
        if profile in (blf.Profile.AIR, blf.Profile.COOLANT, blf.Profile.CR12):
            high = {blf.Profile.COOLANT: 6, blf.Profile.CR12: 4}.get(profile, 7)
            entities.append(
                BLFNumber(coordinator, "level", "Level", (blf.LEVEL, blf.VENTILATION, blf.COOLANT), 1, high)
            )
        return entities
    if platform == "sensor":
        sensors: list[SensorEntity] = [
            BLFSensor(
                coordinator, "voltage", "Supply voltage", SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT
            ),
            BLFSensor(coordinator, "runtime", "Total runtime", SensorDeviceClass.DURATION, UnitOfTime.MINUTES),
            BLFSensor(coordinator, "error", "Error"),
            BLFSensor(coordinator, "mode", "Running state"),
            BLFSensor(coordinator, "protocol", "Protocol"),
        ]
        if profile in (blf.Profile.AIR, blf.Profile.COOLANT, blf.Profile.CR12):
            name = "Coolant temperature" if profile == blf.Profile.COOLANT else "Interior temperature"
            sensors.append(
                BLFSensor(coordinator, "temperature", name, SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS)
            )
        sensors.append(BLFSignalStrength(coordinator))
        return list(sensors)
    return []


class BLFSignalStrength(SignalStrengthSensorMixin, BLFEntity, SensorEntity):  # type: ignore[misc]
    """Report the last advertisement signal strength for a BLF heater."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "signal_strength", "Signal Strength")
        self._attr_unique_id = f"{coordinator.address}_signal_strength"
