"""Unknown wire values map to catalogued state keys with detail attributes."""

from __future__ import annotations

from custom_components.diesel_heater.sensor import VevorErrorCodeSensor, VevorRunningStepSensor
from custom_components.diesel_heater.state_keys import FAULT_UNRECOGNISED, UNKNOWN_RUNNING_STEP
from tests.test_sensor import create_mock_coordinator


def test_unknown_running_step_exposes_wire_code() -> None:
    coordinator = create_mock_coordinator()
    coordinator.data["running_step"] = 99
    sensor = VevorRunningStepSensor(coordinator)
    assert sensor.native_value == UNKNOWN_RUNNING_STEP
    assert sensor.extra_state_attributes == {"reported_running_step": 99}


def test_unknown_fault_exposes_wire_code() -> None:
    coordinator = create_mock_coordinator()
    coordinator.protocol_mode = 0
    coordinator.data["error_code"] = 99
    sensor = VevorErrorCodeSensor(coordinator)
    assert sensor.native_value == FAULT_UNRECOGNISED
    assert sensor.extra_state_attributes == {
        "reported_protocol_mode": 0,
        "reported_error_code": 99,
    }
