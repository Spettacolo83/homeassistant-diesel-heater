"""Stable entity state keys for Home Assistant translations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from .const import (
    AA_MAX_HEAT_MODE,
    ABBA_ERROR_NAMES,
    ERROR_NAMES,
    HEATGENIE_ERROR_NAMES,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_MANUAL,
    RUNNING_MODE_MAX_HEAT,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_MODE_VENTILATION,
    RUNNING_STEP_COOLDOWN,
    RUNNING_STEP_IGNITION,
    RUNNING_STEP_RUNNING,
    RUNNING_STEP_SELF_TEST,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
    WARM_DRIVE_ERROR_NAMES,
)
from .faults import AA66_ERROR_NAMES, SUNSTER_ERROR_NAMES

if TYPE_CHECKING:
    from .coordinator import VevorHeaterCoordinator

# Standard running-step keys (diesel_heater_ble RUNNING_STEP_* values).
RUNNING_STEP_STATE_KEYS: Final = {
    RUNNING_STEP_STANDBY: "standby",
    RUNNING_STEP_SELF_TEST: "self_test",
    RUNNING_STEP_IGNITION: "ignition",
    RUNNING_STEP_RUNNING: "running",
    RUNNING_STEP_COOLDOWN: "cooldown",
    RUNNING_STEP_VENTILATION: "ventilation",
}

# HeatGenie machine states (operating_state._HEATGENIE_RUNNING_STEPS).
HEATGENIE_STEP_STATE_KEYS: Final = {
    0: "heatgenie_resetting",
    1: "heatgenie_ignition",
    2: "heatgenie_temperature_control",
    3: "heatgenie_manual_control",
    4: "heatgenie_cooldown",
    5: "heatgenie_standby",
    6: "heatgenie_error",
    7: "heatgenie_manual_fuel_pump",
    8: "heatgenie_ventilation",
    9: "heatgenie_start_stop_mode",
    10: "heatgenie_start_stop_mode",
}

RUNNING_MODE_STATE_KEYS: Final = {
    RUNNING_MODE_MANUAL: "off",
    RUNNING_MODE_LEVEL: "level",
    RUNNING_MODE_TEMPERATURE: "temperature",
    RUNNING_MODE_VENTILATION: "ventilation",
    RUNNING_MODE_MAX_HEAT: "max_heat",
}

MODE_KEY_TO_INT: Final = {value: key for key, value in RUNNING_MODE_STATE_KEYS.items()}
MODE_KEY_TO_INT["max_heat_aa"] = AA_MAX_HEAT_MODE

FAULT_NO_FAULT: Final = "no_fault"
FAULT_UNRECOGNISED: Final = "unrecognised_fault"
UNKNOWN_RUNNING_STEP: Final = "unknown_step"
UNKNOWN_RUNNING_MODE: Final = "unknown_mode"
SELECT_UNKNOWN_OPTION: Final = "unknown"

AA55_FAULT_STATE_KEYS: Final = {
    0: FAULT_NO_FAULT,
    1: "aa55_startup_failure",
    2: "aa55_lack_of_fuel",
    3: "aa55_supply_voltage_overrun",
    4: "aa55_outlet_sensor_fault",
    5: "aa55_inlet_sensor_fault",
    6: "aa55_pulse_pump_fault",
    7: "aa55_fan_fault",
    8: "aa55_ignition_unit_fault",
    9: "aa55_overheating",
    10: "aa55_overheat_sensor_fault",
    11: "aa55_co_warning",
    50: "aa55_low_battery",
}

ABBA_FAULT_STATE_KEYS: Final = {
    0: "abba_no_fault",
    2: "abba_voltage_fault",
    3: "abba_igniter_fault",
    4: "abba_fuel_pump_fault",
    5: "abba_over_temperature",
    6: "abba_fan_fault",
    7: "abba_communication_fault",
    8: "abba_flameout",
    9: "abba_sensor_fault",
    10: "abba_startup_failure",
    11: "abba_co_alarm",
}

AA66_FAULT_STATE_KEYS: Final = {
    1: "aa66_voltage_fault",
    2: "aa66_low_battery",
    3: "aa66_ignition_unit_fault",
    4: "aa66_fuel_pump_fault",
    5: "aa66_overheating",
    6: "aa66_fan_fault",
    7: "aa66_intake_air_sensor_fault",
    8: "aa66_lack_of_fuel_flameout",
    9: "aa66_overheat_sensor_fault",
    10: "aa66_second_startup_failure",
    11: "aa66_co_warning",
}

WARM_DRIVE_FAULT_STATE_KEYS: Final = {
    0: "warm_drive_no_fault",
    1: "warm_drive_supply_voltage_low",
    2: "warm_drive_supply_voltage_high",
    3: "warm_drive_igniter_fault",
    4: "warm_drive_fuel_pump_fault",
    5: "warm_drive_overheating",
    6: "warm_drive_fan_motor_fault",
    7: "warm_drive_wiring_fault",
    8: "warm_drive_flame_out",
    9: "warm_drive_case_temperature_sensor_fault",
    10: "warm_drive_ignition_failure",
}

HEATGENIE_FAULT_STATE_KEYS: Final = {
    0: "heatgenie_no_fault",
    1: "heatgenie_undervoltage_fault",
    2: "heatgenie_overvoltage_fault",
    4: "heatgenie_ignition_plug_fault",
    8: "heatgenie_oil_pump_failure",
    16: "heatgenie_machine_overheating_fault",
    32: "heatgenie_motor_fault",
    64: "heatgenie_short_line_fault",
    128: "heatgenie_flame_extinction_fault",
    256: "heatgenie_sensor_fault",
    512: "heatgenie_ignition_fault",
    1024: "heatgenie_temperature_sensor_fault",
    2048: "heatgenie_overtemperature_fault",
    4096: "heatgenie_air_inlet_high_temperature_protection",
    8192: "heatgenie_air_outlet_high_temperature_protection",
    16384: "heatgenie_air_inlet_temperature_sensor_fault",
    32768: "heatgenie_air_outlet_temperature_sensor_fault",
}

FDIK_FAULT_STATE_KEYS: Final = {
    2: "fdik_e02_voltage",
    3: "fdik_e03_glow_plug",
    4: "fdik_e04_fuel_pump",
    5: "fdik_e05_overheating",
    6: "fdik_e06_fan",
    8: "fdik_e08_flameout",
    9: "fdik_e09_temperature_sensor",
    10: "fdik_e10_ignition_failed",
}

# Select option keys (wire value -> translation state key).
LANGUAGE_OPTION_KEYS: Final = {
    0: "english",
    1: "chinese",
    2: "russian",
    3: "silent",
    4: "german",
    5: "turkish",
    6: "korean",
}

CBFF_LANGUAGE_OPTION_KEYS: Final = {
    0: "off",
    1: "english",
    2: "chinese",
    3: "russian",
    4: "german",
    5: "turkish",
    6: "korean",
    7: "french",
    8: "polish",
}

PUMP_TYPE_OPTION_KEYS: Final = {
    0: "pump_16ul",
    1: "pump_22ul",
    2: "pump_28ul",
    3: "pump_32ul",
}

WARM_DRIVE_PUMP_FLOW_OPTION_KEYS: Final = {
    0: "pump_flow_16ml",
    1: "pump_flow_22ml",
    2: "pump_flow_28ml",
    3: "pump_flow_32ml",
}

TANK_VOLUME_OPTION_KEYS: Final = {
    0: "tank_none",
    1: "tank_5l",
    2: "tank_10l",
    3: "tank_15l",
    4: "tank_20l",
    5: "tank_25l",
    6: "tank_30l",
    7: "tank_35l",
    8: "tank_40l",
    9: "tank_45l",
    10: "tank_50l",
}

WARM_DRIVE_TANK_VOLUME_OPTION_KEYS: Final = {
    0: "tank_none",
    1: "tank_4l",
    2: "tank_5l",
    3: "tank_7l",
    4: "tank_9l",
    5: "tank_10l",
    6: "tank_15l",
    7: "tank_20l",
}

HIGH_ALTITUDE_MODE_OPTION_KEYS: Final = {
    0: "high_altitude_disabled",
    1: "high_altitude_mode_1",
    2: "high_altitude_mode_2",
}

CRONUS_MODE_OPTION_KEYS: Final = {
    "heating": "cronus_heating",
    "ventilation": "cronus_ventilation",
    "boost": "cronus_boost",
    "eco": "cronus_eco",
}


def _unknown_step_key(step: int) -> str:
    return UNKNOWN_RUNNING_STEP


def _unknown_mode_key(mode: int) -> str:
    return UNKNOWN_RUNNING_MODE


def running_step_state_key(
    step: int | None,
    protocol: int,
    coordinator: VevorHeaterCoordinator | None = None,
) -> str | None:
    """Map a wire running step to a translation state key."""
    if protocol == 8:
        if step is None:
            return None
        return HEATGENIE_STEP_STATE_KEYS.get(step, _unknown_step_key(step))
    if step is None:
        return None
    if protocol in (1, 2, 3, 4) and step == 5:
        return RUNNING_STEP_STATE_KEYS[RUNNING_STEP_STANDBY]
    return RUNNING_STEP_STATE_KEYS.get(step, _unknown_step_key(step))


def running_mode_state_key(
    mode: int | None,
    protocol: int,
    coordinator: VevorHeaterCoordinator | None = None,
) -> str | None:
    """Map a wire running mode to a translation state key."""
    if mode is None:
        return None
    if mode == RUNNING_MODE_MANUAL:
        return RUNNING_MODE_STATE_KEYS[RUNNING_MODE_MANUAL]
    return RUNNING_MODE_STATE_KEYS.get(mode, _unknown_mode_key(mode))


def mode_key_to_int(option: str) -> int | None:
    """Convert a select option state key back to the wire mode value."""
    return MODE_KEY_TO_INT.get(option)


def _sunster_fault_key(family: str | None, code: int) -> str:
    family_key = (family or "unknown").lower()
    if family_key == "jw" and code == 33:
        code = 0
    return f"sunster_{family_key}_{code}"


def _hcalory_fault_key(error: int, extended: bool) -> str:
    if extended:
        major, minor = error >> 4, error & 15
        base = f"hcalory_e{major:02d}"
        return f"{base}_{minor}" if minor else base
    if error in (10, 11):
        return f"hcalory_e{error}"
    return f"hcalory_e0{error}"


def _warm_drive_water_fault_key(error: int) -> str:
    """Water Neo/Warm Drive: E-label keys only (no air-heater fault descriptions)."""
    if error < 1 or error > 99:
        return FAULT_UNRECOGNISED
    return f"warm_drive_e{error:02d}"



def fault_state_key(coordinator: VevorHeaterCoordinator) -> str | None:
    """Return a stable fault state key for the active error telemetry."""
    data = coordinator.data
    error = data.get("error_code")
    if not isinstance(error, int) or isinstance(error, bool) or error < 0:
        return None
    mode = coordinator.protocol_mode
    if error == 0 and not (mode == 7 and data.get("hcalory_status") == 15):
        return FAULT_NO_FAULT

    if coordinator.is_dz06_neo is True or coordinator.is_warm_drive_controller is True:
        if data.get("neo_controller_type") == "air":
            return WARM_DRIVE_FAULT_STATE_KEYS.get(error, FAULT_UNRECOGNISED)
        return _warm_drive_water_fault_key(error)

    if mode == 8:
        return HEATGENIE_FAULT_STATE_KEYS.get(error, FAULT_UNRECOGNISED)

    if mode == 7:
        extended = data.get("hcalory_error_extended") is True
        return _hcalory_fault_key(error, extended)

    if mode == 5:
        return ABBA_FAULT_STATE_KEYS.get(error, FAULT_UNRECOGNISED)

    if mode in (0, 1, 2) and data.get("motherboard_version") != 6:
        return AA55_FAULT_STATE_KEYS.get(error, FAULT_UNRECOGNISED)

    family = data.get("error_family")
    if mode == 6 or family in ("JW", "TY", "TWX"):
        number = 0 if family == "JW" and error == 33 else error
        if family in SUNSTER_ERROR_NAMES and number in SUNSTER_ERROR_NAMES[family]:
            return _sunster_fault_key(family, number)
        return FAULT_UNRECOGNISED

    if mode in (3, 4):
        if family not in (None, "XMZ"):
            return FAULT_UNRECOGNISED
        return AA66_FAULT_STATE_KEYS.get(error, FAULT_UNRECOGNISED)

    if mode in (0, 1, 2):
        return AA55_FAULT_STATE_KEYS.get(error, FAULT_UNRECOGNISED)

    return FAULT_UNRECOGNISED


def fdik_fault_state_key(code: int | None) -> str | None:
    """Return FDIK last-fault telemetry key."""
    if code is None:
        return None
    return FDIK_FAULT_STATE_KEYS.get(code, FAULT_UNRECOGNISED)


def reported_running_step(coordinator: VevorHeaterCoordinator) -> str | None:
    """Return the running-step state key."""
    data = coordinator.data
    protocol = coordinator.protocol_mode
    if protocol == 8:
        return running_step_state_key(data.get("heatgenie_raw_state"), protocol, coordinator)
    return running_step_state_key(data.get("running_step"), protocol, coordinator)


def reported_running_mode(coordinator: VevorHeaterCoordinator) -> str | None:
    """Return a validated mode or known operating state key."""
    from .const import RUNNING_STATE_OFF, RUNNING_STATE_ON

    data = coordinator.data
    protocol = coordinator.protocol_mode
    step = data.get("running_step")
    mode = data.get("running_mode")

    if protocol == 8:
        raw_state = data.get("heatgenie_raw_state")
        if raw_state in (7, 8, 9, 10):
            return HEATGENIE_STEP_STATE_KEYS[raw_state]

    neo = protocol == 0 and coordinator.is_dz06_neo is True
    if (protocol == 7 and data.get("hcalory_status") == 0xC) or (
        (protocol == 5 or neo) and step == RUNNING_STEP_VENTILATION
    ):
        return RUNNING_MODE_STATE_KEYS[RUNNING_MODE_VENTILATION]
    if protocol == 6 and mode == RUNNING_MODE_MAX_HEAT:
        return RUNNING_MODE_STATE_KEYS[RUNNING_MODE_MAX_HEAT]
    if mode == AA_MAX_HEAT_MODE and coordinator.supports_aa_max_heat is True:
        return "max_heat_aa"
    if mode in (RUNNING_MODE_LEVEL, RUNNING_MODE_TEMPERATURE):
        return RUNNING_MODE_STATE_KEYS[mode]
    if (
        (protocol == 6 or (protocol in (2, 4) and coordinator.supports_aa66_ventilation))
        and mode == RUNNING_MODE_VENTILATION
        and data.get("running_state") == RUNNING_STATE_ON
    ):
        return RUNNING_MODE_STATE_KEYS[RUNNING_MODE_VENTILATION]

    if protocol == 7 and data.get("hcalory_status") == 0xF:
        return "fault"
    if protocol == 8:
        raw_state = data.get("heatgenie_raw_state")
        if raw_state in (0, 4, 5, 6):
            return HEATGENIE_STEP_STATE_KEYS[raw_state]
        return None
    if protocol in (1, 2, 3, 4, 5, 6, 7) or neo:
        if step == RUNNING_STEP_COOLDOWN:
            return RUNNING_STEP_STATE_KEYS[RUNNING_STEP_COOLDOWN]
        standby = step == RUNNING_STEP_STANDBY or (protocol in (1, 2, 3, 4) and step == 5)
        if standby and data.get("running_state") == RUNNING_STATE_OFF:
            return RUNNING_STEP_STATE_KEYS[RUNNING_STEP_STANDBY]
    return None


# English labels for strings.json / en.json state blocks (key -> label).
STATE_LABELS: Final = {
    "standby": "Standby",
    "self_test": "Self-test",
    "ignition": "Ignition",
    "running": "Running",
    "cooldown": "Cooldown",
    "ventilation": "Ventilation",
    "off": "Off",
    "level": "Level",
    "temperature": "Temperature",
    "max_heat": "Max Heat",
    "max_heat_aa": "Max Heat",
    "fault": "Fault",
    "no_fault": "No fault",
    FAULT_UNRECOGNISED: "Unrecognised fault",
    "heatgenie_resetting": "Resetting",
    "heatgenie_ignition": "Ignition",
    "heatgenie_temperature_control": "Temperature Control",
    "heatgenie_manual_control": "Manual Control",
    "heatgenie_cooldown": "Cooldown",
    "heatgenie_standby": "Standby",
    "heatgenie_error": "Error",
    "heatgenie_manual_fuel_pump": "Manual Fuel Pump",
    "heatgenie_ventilation": "Ventilation",
    "heatgenie_start_stop_mode": "Start/Stop Mode",
}

# Populate fault labels from legacy English tables for en.json generation.
for code, label in ERROR_NAMES.items():
    key = AA55_FAULT_STATE_KEYS.get(code)
    if key:
        STATE_LABELS.setdefault(key, label)
for code, label in ABBA_ERROR_NAMES.items():
    key = ABBA_FAULT_STATE_KEYS.get(code)
    if key:
        STATE_LABELS.setdefault(key, label)
for code, label in AA66_ERROR_NAMES.items():
    key = AA66_FAULT_STATE_KEYS.get(code)
    if key:
        STATE_LABELS.setdefault(key, label)
for code, label in WARM_DRIVE_ERROR_NAMES.items():
    key = WARM_DRIVE_FAULT_STATE_KEYS.get(code)
    if key:
        STATE_LABELS.setdefault(key, label)
for code, label in HEATGENIE_ERROR_NAMES.items():
    key = HEATGENIE_FAULT_STATE_KEYS.get(code)
    if key:
        STATE_LABELS.setdefault(key, label)
for family, table in SUNSTER_ERROR_NAMES.items():
    for number, label in table.items():
        STATE_LABELS.setdefault(_sunster_fault_key(family, number), label)



# Hcalory fault keys (mode 7) need catalog entries matching legacy E-labels.
for _hc_code in range(1, 12):
    _hc_key = _hcalory_fault_key(_hc_code, False)
    _hc_label = f"E{_hc_code}" if _hc_code in (10, 11) else f"E0{_hc_code}"
    STATE_LABELS.setdefault(_hc_key, _hc_label)
for _hc_major in range(0, 16):
    for _hc_minor in range(0, 16):
        _hc_err = (_hc_major << 4) | _hc_minor
        if _hc_err == 0:
            continue
        _hc_key = _hcalory_fault_key(_hc_err, True)
        _hc_label = f"E{_hc_major:02d}" + (str(_hc_minor) if _hc_minor else "")
        STATE_LABELS.setdefault(_hc_key, _hc_label)


for _wd_code in range(1, 100):  # E01–E99
    _wd_key = f"warm_drive_e{_wd_code:02d}"
    STATE_LABELS.setdefault(_wd_key, f"E{_wd_code:02d}")

def language_option_keys(cbff: bool) -> dict[int, str]:
    """Return the language wire-code mapping for this controller family."""
    return CBFF_LANGUAGE_OPTION_KEYS if cbff else LANGUAGE_OPTION_KEYS


def option_keys_for_mapping(mapping: dict[int, str]) -> list[str]:
    """Return select option state keys in wire-code order."""
    return [mapping[code] for code in sorted(mapping)]


def code_for_option_key(option: str, mapping: dict[int, str]) -> int | None:
    """Resolve a select option state key to its wire code."""
    for code, key in mapping.items():
        if key == option:
            return code
    return None


def fault_detail_attributes(coordinator: VevorHeaterCoordinator) -> dict[str, int | str] | None:
    """Report raw fault telemetry when the UI shows an unknown fault key."""
    if fault_state_key(coordinator) != FAULT_UNRECOGNISED:
        return None
    data = coordinator.data
    attrs: dict[str, int | str] = {"reported_protocol_mode": coordinator.protocol_mode}
    error = data.get("error_code")
    if isinstance(error, int) and not isinstance(error, bool):
        attrs["reported_error_code"] = error
    family = data.get("error_family")
    if family:
        attrs["reported_error_family"] = family
    return attrs


def running_step_detail_attributes(coordinator: VevorHeaterCoordinator) -> dict[str, int] | None:
    """Expose the wire step when the running-step state is unknown."""
    if reported_running_step(coordinator) != UNKNOWN_RUNNING_STEP:
        return None
    data = coordinator.data
    step = data.get("heatgenie_raw_state") if coordinator.protocol_mode == 8 else data.get("running_step")
    if isinstance(step, int) and not isinstance(step, bool):
        return {"reported_running_step": step}
    return None


def running_mode_detail_attributes(coordinator: VevorHeaterCoordinator) -> dict[str, int] | None:
    """Expose the wire mode when the running-mode state is unknown."""
    mode = coordinator.data.get("running_mode")
    key = running_mode_state_key(mode, coordinator.protocol_mode, coordinator)
    if key != UNKNOWN_RUNNING_MODE:
        return None
    if isinstance(mode, int) and not isinstance(mode, bool):
        return {"reported_running_mode": mode}
    return None
