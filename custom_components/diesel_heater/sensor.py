"""Sensor platform for Vevor Diesel Heater."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfFrequency,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VevorHeaterConfigEntry
from .blf import BLF_PROTOCOL
from .capabilities import controller_capabilities
from .connection_source_sensor import ConnectionSourceSensor
from .const import (
    DOMAIN,
    PROTOCOL_MODE_FDIK,
    RUNNING_MODE_MANUAL,
    RUNNING_MODE_NAMES,
    RUNNING_STEP_RUNNING,
)
from .coordinator import VevorHeaterCoordinator
from .faults import error_name
from .operating_state import reported_running_mode, reported_running_step
from .signal_strength import SignalStrengthSensorMixin
from .temperature import NativeTemperatureMixin

try:
    from homeassistant.const import UnitOfRatio  # type: ignore[attr-defined]
except ImportError:
    from homeassistant.const import CONCENTRATION_PARTS_PER_MILLION as CO_UNIT
else:
    CO_UNIT = UnitOfRatio.PARTS_PER_MILLION  # type: ignore[misc]


PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VevorHeaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vevor Heater sensors.

    Entities are created conditionally based on the detected BLE protocol.
    """
    from . import mxr_protocol as wire

    if entry.data.get(wire.MXR_CONFIG) is True:
        from .mxr import MXRCoordinator
        from .mxr_entities import MXRExchanger, MXRProtocol, MXRSignalStrength

        mxr = cast(MXRCoordinator, entry.runtime_data)
        async_add_entities(
            [
                MXRExchanger(mxr),
                MXRProtocol(mxr),
                MXRSignalStrength(mxr),
                ConnectionSourceSensor(mxr),
            ]
        )
        return

    coordinator = entry.runtime_data
    if coordinator.protocol_mode == BLF_PROTOCOL:
        from .blf_entities import entities_for

        async_add_entities(
            [
                *entities_for("sensor", coordinator),
                ConnectionSourceSensor(coordinator),
            ]
        )
        return
    capabilities = controller_capabilities(coordinator)

    # Telemetry shared by the established protocols and ThermoConnect.
    entities: list[SensorEntity] = [
        VevorCabTemperatureSensor(coordinator),
        VevorSupplyVoltageSensor(coordinator),
        VevorProtocolSensor(coordinator),
        VevorSignalStrengthSensor(coordinator),
        ConnectionSourceSensor(coordinator),
    ]

    if coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
        entities.extend(
            (
                VevorRunningStepSensor(coordinator),
                VevorRunningModeSensor(coordinator),
                VevorSetLevelSensor(coordinator),
                FDIKTargetTemperatureSensor(coordinator),
                FDIKFaultSensor(coordinator),
            )
        )
        async_add_entities(entities)
        return

    if capabilities["level_telemetry"]:
        entities.append(VevorSetLevelSensor(coordinator))

    if capabilities["non_cronus"]:
        entities.extend(
            [
                VevorErrorCodeSensor(coordinator),
                VevorRunningStepSensor(coordinator),
                VevorRunningModeSensor(coordinator),
                VevorBurnoffRemainingSensor(coordinator),
                VevorBurnoffCyclesSensor(coordinator),
                VevorBurnoffHoursSensor(coordinator),
            ]
        )

    if capabilities["case_temperature"]:
        entities.append(VevorCaseTemperatureSensor(coordinator))

    # These are integration-local estimates. Cronus exposes them only after a
    # matching, user-selected model profile supplies the documented fuel curve.
    if capabilities["fuel"]:
        entities.extend(
            [
                VevorHourlyFuelConsumptionSensor(coordinator),
                VevorDailyFuelConsumedSensor(coordinator),
                VevorTotalFuelConsumedSensor(coordinator),
                VevorDailyFuelHistorySensor(coordinator),
                VevorDailyRuntimeSensor(coordinator),
                VevorTotalRuntimeSensor(coordinator),
                VevorDailyRuntimeHistorySensor(coordinator),
                VevorFuelRemainingSensor(coordinator),
                VevorLastRefueledSensor(coordinator),
                VevorFuelConsumedSinceResetSensor(coordinator),
            ]
        )

    if capabilities["cronus"]:
        entities.extend(
            [
                VevorAuxTemperatureSensor(coordinator, "cronus_external_temperature", "External Temperature"),
                VevorAuxTemperatureSensor(coordinator, "cronus_coolant_temperature", "Coolant Temperature"),
                VevorCronusDurationSensor(coordinator, "cronus_duration", "Configured Run Duration"),
                VevorCronusDurationSensor(coordinator, "cronus_max_duration", "Maximum Run Duration"),
            ]
        )
        if capabilities["cronus_water"]:
            entities.append(VevorCronusModeSensor(coordinator))
        if capabilities["cronus_air"]:
            entities.append(VevorCronusAirPressureSensor(coordinator))

    # Altitude sensor (not available for Hcalory - @Xev, issue #34)
    if capabilities["altitude"]:
        entities.append(VevorAltitudeSensor(coordinator))

    # Extended sensors (encrypted protocols + CBFF: heater_offset, CO, raw temp)
    if capabilities["heater_offset"]:
        entities.extend(
            [
                VevorRawInteriorTemperatureSensor(coordinator),
                VevorHeaterOffsetSensor(coordinator),
            ]
        )
    if capabilities["co_sensor"]:
        entities.append(VevorCOSensor(coordinator))

    # CBFF-only sensors (HW/SW version, remaining run time, temp diff)
    if capabilities["cbff"]:
        entities.extend(
            [
                VevorHardwareVersionSensor(coordinator),
                VevorSoftwareVersionSensor(coordinator),
                VevorRemainingRunTimeSensor(coordinator),
            ]
        )

    if capabilities["startup_temp_diff"]:
        entities.append(VevorStartupTempDiffSensor(coordinator))
    if capabilities["shutdown_temp_diff"]:
        entities.append(VevorShutdownTempDiffSensor(coordinator))
    if capabilities["warm_drive"]:
        entities.extend(
            [
                VevorMotorSpeedSensor(coordinator),
                VevorAuxTemperatureSensor(coordinator, "fire_temperature", "Fire Temperature"),
            ]
        )

    if capabilities["warm_drive_water"]:
        entities.extend(
            [
                VevorAuxTemperatureSensor(coordinator, "hot_water_temperature", "Hot Water Temperature"),
                VevorAuxTemperatureSensor(coordinator, "water_temperature", "Water Temperature"),
            ]
        )

    # A HeatGenie frame omits each probe that the controller marks unsupported.
    if capabilities["intake_temperature"]:
        entities.append(VevorAuxTemperatureSensor(coordinator, "intake_temperature", "Intake Temperature"))
    if capabilities["outlet_temperature"]:
        entities.append(VevorAuxTemperatureSensor(coordinator, "outlet_temperature", "Outlet Temperature"))
    pump_added = capabilities["pump_frequency"] is True
    if pump_added:
        entities.append(VevorPumpFrequencySensor(coordinator))

    if coordinator.is_dz06_neo is True:

        @callback
        def add_observed_pump_sensor() -> None:
            nonlocal pump_added
            if not pump_added and controller_capabilities(coordinator)["pump_frequency"] is True:
                pump_added = True
                async_add_entities([VevorPumpFrequencySensor(coordinator)])

        entry.async_on_unload(coordinator.async_add_listener(add_observed_pump_sensor))
    async_add_entities(entities)


class VevorSensorBase(CoordinatorEntity[VevorHeaterCoordinator], SensorEntity):
    """Base class for Vevor Heater sensors."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: VevorHeaterCoordinator,
        key: str,
        name: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_name = name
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
        """Return if entity is available."""
        return self.coordinator.last_update_success and self.native_value is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()


class VevorCaseTemperatureSensor(NativeTemperatureMixin, VevorSensorBase):
    """Case temperature sensor.

    Beta.37: Reports temperature in heater's native unit (issue #43).
    """

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "case_temp", "Case Temperature")
        # Set unit statically based on heater's native unit (issue #43)
        self._attr_native_unit_of_measurement = (
            UnitOfTemperature.FAHRENHEIT if coordinator._heater_uses_fahrenheit else UnitOfTemperature.CELSIUS
        )

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("case_temperature")


class VevorCabTemperatureSensor(NativeTemperatureMixin, VevorSensorBase):
    """Cab/interior temperature sensor.

    Beta.37: Reports temperature in heater's native unit (issue #43).
    """

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "cab_temp", "Interior Temperature")
        # Set unit statically based on heater's native unit (issue #43)
        self._attr_native_unit_of_measurement = (
            UnitOfTemperature.FAHRENHEIT if coordinator._heater_uses_fahrenheit else UnitOfTemperature.CELSIUS
        )

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("cab_temperature")


class VevorAuxTemperatureSensor(NativeTemperatureMixin, VevorSensorBase):
    """Temperature sensor exposed only by protocols that report it."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator, key: str, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, key, name)
        self._attr_native_unit_of_measurement = (
            UnitOfTemperature.FAHRENHEIT if coordinator._heater_uses_fahrenheit else UnitOfTemperature.CELSIUS
        )

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get(self._key)


class VevorCronusDurationSensor(VevorSensorBase):
    """ThermoConnect configured duration, reported in minutes."""

    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator, key: str, name: str) -> None:
        """Initialize a documented controller duration record."""
        super().__init__(coordinator, key, name)

    @property
    def native_value(self) -> int | None:
        """Return the record value in minutes."""
        return self.coordinator.data.get(self._key)


class VevorCronusModeSensor(VevorSensorBase):
    """Read-only mode reported by a ThermoConnect water controller."""

    _attr_icon = "mdi:hvac"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the app-reported water-controller mode."""
        super().__init__(coordinator, "cronus_mode", "Mode")

    @property
    def native_value(self) -> str | None:
        """Return the current mode without exposing an unsupported control."""
        return self.coordinator.data.get(self._key)


class VevorCronusAirPressureSensor(VevorSensorBase):
    """Raw air-pressure telemetry reported by ThermoConnect."""

    _attr_icon = "mdi:gauge"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the app-reported value without inventing a unit."""
        super().__init__(coordinator, "cronus_air_pressure", "Air Pressure")

    @property
    def native_value(self) -> int | None:
        """Return the raw value used by ThermoConnect."""
        return self.coordinator.data.get("cronus_air_pressure")


class VevorRawInteriorTemperatureSensor(NativeTemperatureMixin, VevorSensorBase):
    """Raw interior temperature sensor (before any offset).

    This shows the actual temperature reading from the heater's internal
    sensor, before any offset is applied. Useful for debugging and
    understanding the offset calibration.

    Beta.37: Reports temperature in heater's native unit (issue #43).
    """

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_registry_enabled_default = False  # Disabled by default

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "cab_temp_raw", "Interior Temperature (Raw)")
        # Set unit statically based on heater's native unit (issue #43)
        self._attr_native_unit_of_measurement = (
            UnitOfTemperature.FAHRENHEIT if coordinator._heater_uses_fahrenheit else UnitOfTemperature.CELSIUS
        )

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("cab_temperature_raw")


class VevorHeaterOffsetSensor(VevorSensorBase):
    """Heater temperature offset sensor.

    Shows the current temperature offset that has been sent to the heater
    via BLE command 12. This offset is used by the heater's control board
    for its temperature-based auto-start/stop logic.
    """

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:thermometer-plus"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "heater_offset", "Temperature Offset")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("heater_offset")

    @property
    def available(self) -> bool:
        """Return whether a supported controller has supplied an offset."""
        return self.coordinator.protocol_mode != 7 and super().available


class VevorSignalStrengthSensor(SignalStrengthSensorMixin, VevorSensorBase):  # type: ignore[misc]
    """Report the heater's last advertisement signal strength."""

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "signal_strength", "Signal Strength")


class VevorSupplyVoltageSensor(VevorSensorBase):
    """Supply voltage sensor."""

    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "supply_voltage", "Supply Voltage")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("supply_voltage")


class VevorRunningStepSensor(VevorSensorBase):
    """Running step sensor."""

    _attr_icon = "mdi:progress-clock"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "running_step", "Running Step")

    @property
    def native_value(self) -> str | None:
        """Return the state."""
        return reported_running_step(self.coordinator)


class VevorRunningModeSensor(VevorSensorBase):
    """Running mode sensor."""

    _attr_icon = "mdi:cog"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "running_mode", "Running Mode")

    @property
    def native_value(self) -> str | None:
        """Return the state."""
        mode = self.coordinator.data.get("running_mode")
        if self.coordinator.protocol_mode == PROTOCOL_MODE_FDIK:
            if not isinstance(mode, int) or self.coordinator.data.get("set_level") is None:
                return None
            return RUNNING_MODE_NAMES.get(mode)
        if (reported := reported_running_mode(self.coordinator)) is not None:
            return reported
        if mode is None or mode == RUNNING_MODE_MANUAL:
            return None
        return f"Unknown ({mode})"


class VevorSetLevelSensor(VevorSensorBase):
    """Set level sensor."""

    _attr_icon = "mdi:gauge"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "set_level", "Set Level")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("set_level")


class VevorAltitudeSensor(VevorSensorBase):
    """Altitude sensor."""

    _attr_icon = "mdi:altimeter"
    _attr_native_unit_of_measurement = "m"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "altitude", "Altitude")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("altitude")


class VevorMotorSpeedSensor(VevorSensorBase):
    """Motor speed reported by the DZ06 Neo status frame."""

    _attr_native_unit_of_measurement = "rpm"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the motor speed sensor."""
        super().__init__(coordinator, "motor_speed", "Motor Speed")

    @property
    def native_value(self) -> int | None:
        """Return the motor speed in RPM."""
        return self.coordinator.data.get("motor_speed")


class VevorPumpFrequencySensor(VevorSensorBase):
    """Live dosing-pump frequency reported by the DZ06 Neo status frame."""

    _attr_icon = "mdi:pump"
    _attr_device_class = SensorDeviceClass.FREQUENCY
    _attr_native_unit_of_measurement = UnitOfFrequency.HERTZ
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the pump frequency sensor."""
        super().__init__(coordinator, "pump_frequency", "Pump Frequency")

    @property
    def native_value(self) -> float | None:
        """Return the pump frequency in Hz."""
        frequency = self.coordinator.data.get("pump_frequency")
        if frequency == 0 and self.coordinator.data.get("running_step") == RUNNING_STEP_RUNNING:
            return None
        return frequency


class FDIKTargetTemperatureSensor(VevorSensorBase):
    """Report the controller's Celsius target in temperature mode."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "fdik_target_temperature", "Target Temperature")

    @property
    def native_value(self) -> int | None:
        return self.coordinator.data.get("fdik_target_temperature")


class FDIKFaultSensor(VevorSensorBase):
    """Report the last FDIK fault received from the controller."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _faults = {
        2: "Voltage",
        3: "Glow plug",
        4: "Fuel pump",
        5: "Overheating",
        6: "Fan",
        8: "Flameout",
        9: "Temperature sensor",
        10: "Ignition failed",
    }

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        super().__init__(coordinator, "fdik_fault_code", "Last Fault")

    @property
    def native_value(self) -> str | None:
        code = self.coordinator.data.get("fdik_fault_code")
        if code is None:
            return None
        label = self._faults.get(code)
        return f"E{code:02d} - {label}" if label else f"E{code:02d}"


class VevorErrorCodeSensor(VevorSensorBase):
    """Error code sensor."""

    _attr_icon = "mdi:alert-circle"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "error_code", "Error")

    @property
    def native_value(self) -> str | None:
        """Return the state."""
        return error_name(self.coordinator)


# Fuel consumption sensors


class VevorHourlyFuelConsumptionSensor(VevorSensorBase):
    """Estimated hourly fuel consumption sensor (instantaneous rate)."""

    _attr_device_class = SensorDeviceClass.VOLUME_FLOW_RATE
    _attr_native_unit_of_measurement = f"{UnitOfVolume.LITERS}/h"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:gauge"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "est_hourly_fuel_consumption", "Estimated Hourly Fuel Consumption")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("hourly_fuel_consumption")

    @property
    def extra_state_attributes(self) -> dict | None:
        """Do not imply a coarse session counter is an instantaneous flow meter."""
        source = self.coordinator.data.get("fuel_estimate_source")
        if source == "controller_session":
            return {"estimate_basis": "level_table"}
        if source == "fan_rpm_estimate":
            return {"estimate_basis": "fan_rpm"}
        return None


class VevorDailyFuelConsumedSensor(VevorSensorBase):
    """Estimated daily fuel consumed sensor."""

    _attr_device_class = SensorDeviceClass.GAS
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_icon = "mdi:gas-station"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "est_daily_fuel_consumed", "Estimated Daily Fuel Consumed")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("daily_fuel_consumed")


class VevorTotalFuelConsumedSensor(VevorSensorBase):
    """Estimated total fuel consumed sensor."""

    _attr_device_class = SensorDeviceClass.GAS
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_icon = "mdi:gas-station"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "est_total_fuel_consumed", "Estimated Total Fuel Consumed")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("total_fuel_consumed")

    @property
    def extra_state_attributes(self) -> dict | None:
        """Identify the supported controller's session-derived accumulated estimate."""
        data = self.coordinator.data
        if data.get("fuel_estimate_source") != "controller_session":
            return None
        return {
            "estimate_basis": "controller_session",
            "session_estimated_fuel": data.get("hcalory_session_fuel_litres"),
            "session_runtime_minutes": data.get("hcalory_session_runtime_minutes"),
            "report_available": data.get("hcalory_fuel_report_available", False),
        }


class VevorDailyFuelHistorySensor(VevorSensorBase):
    """Estimated daily fuel consumption history sensor."""

    _attr_icon = "mdi:chart-bar"
    _attr_native_unit_of_measurement = "days"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "est_daily_fuel_history", "Estimated Daily Fuel History")

    @property
    def native_value(self) -> int | None:
        """Return the number of days in history."""
        history = self.coordinator.data.get("daily_fuel_history", {})
        return len(history)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes with daily consumption history."""
        history = self.coordinator.data.get("daily_fuel_history", {})

        if not history:
            return {
                "history": {},
                "days_tracked": 0,
                "total_in_history": 0.0,
            }

        # Sort history by date (newest first)
        sorted_history = dict(sorted(history.items(), reverse=True))

        return {
            "history": sorted_history,
            "days_tracked": len(sorted_history),
            "total_in_history": round(sum(sorted_history.values()), 2),
            "last_7_days": round(sum(v for k, v in list(sorted_history.items())[:7]), 2),
            "last_30_days": round(sum(sorted_history.values()), 2),
        }


# Runtime tracking sensors


class VevorDailyRuntimeSensor(VevorSensorBase):
    """Daily runtime sensor."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "daily_runtime", "Daily Runtime")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("daily_runtime_hours")


class VevorTotalRuntimeSensor(VevorSensorBase):
    """Total runtime sensor."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_icon = "mdi:clock-check"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "total_runtime", "Total Runtime")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("total_runtime_hours")


class VevorDailyRuntimeHistorySensor(VevorSensorBase):
    """Daily runtime history sensor."""

    _attr_icon = "mdi:chart-timeline-variant"
    _attr_native_unit_of_measurement = "days"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "daily_runtime_history", "Daily Runtime History")

    @property
    def native_value(self) -> int | None:
        """Return the number of days in history."""
        history = self.coordinator.data.get("daily_runtime_history", {})
        return len(history)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes with daily runtime history."""
        history = self.coordinator.data.get("daily_runtime_history", {})

        if not history:
            return {
                "history": {},
                "days_tracked": 0,
                "total_hours_in_history": 0.0,
            }

        # Sort history by date (newest first)
        sorted_history = dict(sorted(history.items(), reverse=True))

        return {
            "history": sorted_history,
            "days_tracked": len(sorted_history),
            "total_hours_in_history": round(sum(sorted_history.values()), 2),
            "last_7_days_hours": round(sum(v for k, v in list(sorted_history.items())[:7]), 2),
            "last_30_days_hours": round(sum(sorted_history.values()), 2),
        }


# Fuel level tracking


class VevorFuelRemainingSensor(VevorSensorBase):
    """Estimated fuel remaining sensor.

    Calculates remaining fuel based on tank capacity minus
    fuel consumed since the last refuel reset.
    """

    _attr_device_class = SensorDeviceClass.VOLUME
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:fuel"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "fuel_remaining", "Estimated Fuel Remaining")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("fuel_remaining")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional attributes."""
        tank_capacity = self.coordinator.data.get("tank_capacity")
        consumed = self.coordinator.data.get("fuel_consumed_since_reset", 0.0)
        remaining = self.coordinator.data.get("fuel_remaining")

        attrs = {
            "fuel_consumed_since_reset": round(consumed, 2),
        }
        if tank_capacity is not None:
            attrs["tank_capacity"] = tank_capacity
            if remaining is not None and tank_capacity > 0:
                percentage = round((remaining / tank_capacity) * 100, 1)
                attrs["fuel_remaining_percent"] = percentage

        return attrs


class VevorLastRefueledSensor(VevorSensorBase):
    """Last refueled timestamp sensor.

    Shows when the user last pressed the Reset Estimated Fuel Level button.
    Persisted across restarts.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:gas-station-outline"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "last_refueled", "Last Refueled")

    @property
    def native_value(self) -> datetime | None:
        """Return the state as datetime object."""
        ts = self.coordinator.data.get("last_refueled")
        if ts is None:
            return None
        try:
            return datetime.fromisoformat(ts)
        except (ValueError, TypeError):
            return None

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.native_value is not None


class VevorFuelConsumedSinceResetSensor(VevorSensorBase):
    """Estimated fuel consumed since last refuel reset.

    Shows how much fuel has been estimated to be consumed since the user
    last pressed the Reset Estimated Fuel Remaining button. Useful for
    verifying estimation accuracy against actual fuel usage.
    """

    _attr_device_class = SensorDeviceClass.VOLUME
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:gas-station-outline"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "est_fuel_since_refuel", "Estimated Fuel Since Refuel")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("fuel_consumed_since_reset")

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("fuel_consumed_since_reset") is not None


class VevorCOSensor(VevorSensorBase):
    """Carbon monoxide (CO) sensor.

    Only available on CBFF/Sunster v2.1 protocol heaters that have
    a built-in CO sensor. Shows CO concentration in PPM.
    """

    _attr_device_class = SensorDeviceClass.CO
    _attr_native_unit_of_measurement = CO_UNIT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:molecule-co"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "co_ppm", "Carbon Monoxide")

    @property
    def native_value(self) -> float | None:
        """Return the state."""
        return self.coordinator.data.get("co_ppm")

    @property
    def available(self) -> bool:
        """Return if entity is available (only for CBFF devices with CO sensor)."""
        return self.coordinator.data.get("co_ppm") is not None


# CBFF extended info sensors


class VevorHardwareVersionSensor(VevorSensorBase):
    """Hardware version sensor (CBFF protocol only)."""

    _attr_icon = "mdi:chip"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "hardware_version", "Hardware Version")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("hardware_version")

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("hardware_version") is not None


class VevorSoftwareVersionSensor(VevorSensorBase):
    """Software version sensor (CBFF protocol only)."""

    _attr_icon = "mdi:tag"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "software_version", "Software Version")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("software_version")

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("software_version") is not None


class VevorRemainingRunTimeSensor(VevorSensorBase):
    """Remaining run time sensor (CBFF protocol only).

    Shows the heater's remaining run time countdown in minutes.
    """

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:timer-sand"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "remain_run_time", "Remaining Run Time")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("remain_run_time")

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("remain_run_time") is not None


class VevorStartupTempDiffSensor(VevorSensorBase):
    """Startup temperature difference sensor (CBFF protocol only).

    The temperature difference threshold at which the heater will auto-start.
    """

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_icon = "mdi:thermometer-chevron-up"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "startup_temp_diff", "Startup Temp Difference")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("startup_temp_diff")

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("startup_temp_diff") is not None


class VevorShutdownTempDiffSensor(VevorSensorBase):
    """Shutdown temperature difference sensor (CBFF protocol only).

    The temperature difference threshold at which the heater will auto-stop.
    """

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_icon = "mdi:thermometer-chevron-down"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "shutdown_temp_diff", "Shutdown Temp Difference")

    @property
    def native_value(self) -> int | None:
        """Return the state."""
        return self.coordinator.data.get("shutdown_temp_diff")

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.data.get("shutdown_temp_diff") is not None


class VevorProtocolSensor(VevorSensorBase):
    """Detected BLE protocol sensor.

    Shows which protocol variant is being used to communicate with the heater.
    This is useful for debugging and understanding device compatibility.
    """

    _attr_icon = "mdi:protocol"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "protocol", "Protocol")

    @property
    def native_value(self) -> str | None:
        """Return the detected protocol name."""
        return self.coordinator.protocol_name

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        # Always available once coordinator is set up
        return self.coordinator.last_update_success


class VevorBurnoffRemainingSensor(VevorSensorBase):
    """Remaining time in the current max-power burn-off cycle."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:timer-sand"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "burnoff_remaining", "Burn-off Remaining")

    @property
    def native_value(self) -> int | None:
        """Return remaining burn-off seconds."""
        return self.coordinator.burnoff_remaining_seconds

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.burnoff_active


class VevorBurnoffCyclesSensor(VevorSensorBase):
    """Controller heat cycles since the last successful burn-off."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:counter"

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "burnoff_cycles", "Heat Cycles Since Burn-off")

    @property
    def native_value(self) -> int:
        """Return cycles since last successful burn-off."""
        return self.coordinator.burnoff_cycles_since


class VevorBurnoffHoursSensor(VevorSensorBase):
    """RUNNING hours since the last successful burn-off."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:timer-outline"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: VevorHeaterCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "burnoff_hours", "Heat Hours Since Burn-off")

    @property
    def native_value(self) -> float:
        """Return hours since last successful burn-off."""
        return self.coordinator.burnoff_hours_since
