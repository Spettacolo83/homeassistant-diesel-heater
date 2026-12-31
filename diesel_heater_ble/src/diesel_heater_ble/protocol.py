"""Protocol handlers for diesel heater BLE communication.

Each protocol class encapsulates the byte-level parsing (parse) and
command building (build_command) for a specific BLE protocol variant.
The coordinator uses these classes via a common HeaterProtocol interface.

Protocols supported:
  - AA55 (unencrypted, 18-20 bytes)
  - AA55 encrypted (48 bytes, XOR)
  - AA66 (unencrypted, 20 bytes, BYD variant)
  - AA66 encrypted (48 bytes, XOR)
  - ABBA/HeaterCC (21+ bytes, own command format)
  - CBFF/Sunster v2.1 (47 bytes, optional double-XOR encryption)

This module has no dependency on Home Assistant.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from random import randrange
from typing import Any

from .const import (
    ABBA_STATUS_MAP,
    CBFF_MAX_HEAT_MAINBOARD_TYPES,
    CBFF_RUN_STATE_ON,
    ENCRYPTION_KEY,
    HCALORY_ALTITUDE_TOGGLE_CMD,
    HCALORY_CMD_POWER,
    HCALORY_CMD_SET_ALTITUDE,
    HCALORY_CMD_SET_GEAR,
    HCALORY_CMD_SET_TEMP,
    HCALORY_MAX_LEVEL,
    HCALORY_MAX_TEMP_CELSIUS,
    HCALORY_MAX_TEMP_FAHRENHEIT,
    HCALORY_MIN_LEVEL,
    HCALORY_MIN_TEMP_CELSIUS,
    HCALORY_MIN_TEMP_FAHRENHEIT,
    HCALORY_POWER_AUTO_TOGGLE,
    HCALORY_POWER_CELSIUS,
    HCALORY_POWER_FAHRENHEIT,
    HCALORY_POWER_OFF,
    HCALORY_POWER_ON,
    HCALORY_POWER_QUERY,
    MAX_TEMP_CELSIUS,
    MIN_TEMP_CELSIUS,
    PROTOCOL_HEADER_FEAA,
    PROTOCOL_MODE_FDIK,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_MANUAL,
    RUNNING_MODE_MAX_HEAT,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_MODE_VENTILATION,
    RUNNING_STEP_COOLDOWN,
    RUNNING_STEP_IGNITION,
    RUNNING_STEP_RUNNING,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
    SUNSTER_V21_KEY,
)

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _u8_to_number(value: int) -> int:
    """Convert unsigned 8-bit value."""
    return (value + 256) if (value < 0) else value


def _unsign_to_sign(value: int) -> int:
    """Convert unsigned to signed value."""
    if value > 32767.5:
        value = value | -65536
    return value


def _decrypt_data(data: bytearray) -> bytearray:
    """Decrypt encrypted data using XOR with password key."""
    decrypted = bytearray(data)
    for j in range(6):
        base_index = 8 * j
        for i in range(8):
            if base_index + i < len(decrypted):
                decrypted[base_index + i] = ENCRYPTION_KEY[i] ^ decrypted[base_index + i]
    return decrypted


def _encrypt_data(data: bytearray) -> bytearray:
    """Encrypt data using XOR with password key (symmetric)."""
    return _decrypt_data(data)


def _minutes_to_time_str(minutes: int) -> str:
    """Convert minutes from midnight to HH:MM format.

    Args:
        minutes: Minutes since midnight (0-1439)

    Returns:
        Time string in HH:MM format

    Example:
        _minutes_to_time_str(90) -> "01:30"
    """
    h = minutes // 60
    m = minutes % 60
    return f"{h:02d}:{m:02d}"


def _format_timer(timer_start: int, timer_duration: int, timer_enabled: bool) -> str:
    """Format timer fields to human-readable string.

    Args:
        timer_start: Start time in minutes from midnight
        timer_duration: Duration in minutes (65535 = infinite)
        timer_enabled: Timer enabled status

    Returns:
        Formatted timer string

    Example:
        _format_timer(90, 120, True) -> "Start: 01:30, Duration: 120 min, Status: ON"
    """
    start_str = _minutes_to_time_str(timer_start)
    dur_str = f"{timer_duration} min" if timer_duration != 65535 else "infinite"
    status = "ON" if timer_enabled else "OFF"
    return f"Start: {start_str}, Duration: {dur_str}, Status: {status}"


# ---------------------------------------------------------------------------
# Parsed state dataclass
# ---------------------------------------------------------------------------


@dataclass
class HeaterState:
    """Parsed heater state from BLE notification data.

    All fields are optional (None by default) because not every protocol
    provides every value.  The coordinator can read whichever fields its
    platform entities need.
    """

    # Core state
    running_state: int | None = None
    error_code: int | None = None
    running_step: int | None = None
    running_mode: int | None = None
    set_level: int | None = None
    set_temp: int | None = None

    # Measurements
    supply_voltage: float | None = None
    case_temperature: float | None = None
    cab_temperature: float | None = None
    cab_temperature_raw: float | None = None
    intake_temperature: float | None = None
    outlet_temperature: float | None = None
    pump_active: bool | None = None
    fan_active: bool | None = None
    glow_plug_active: bool | None = None
    altitude: float | None = None

    # Configuration
    temp_unit: int | None = None
    language: int | None = None
    tank_volume: int | None = None
    pump_type: int | None = None
    auto_start_stop: bool | None = None
    rf433_enabled: bool | None = None
    altitude_unit: int | None = None
    high_altitude: int | None = None

    # Offset / CO / hardware
    heater_offset: int | None = None
    co_ppm: float | None = None
    backlight: int | None = None
    hardware_version: int | None = None
    software_version: int | None = None
    motherboard_version: int | None = None
    aa_level_limit: int | None = None
    cbff_mainboard_type: int | None = None
    part_number: str | None = None

    # Timer (AA55/AA66 encrypted)
    device_time: str | None = None
    device_time_minutes: int | None = None
    timer_start_minutes: int | None = None
    timer_duration_minutes: int | None = None
    timer_enabled: bool | None = None
    timer: str | None = None

    # CBFF-specific
    cbff_protocol_version: int | None = None
    pwr_onoff: int | None = None
    startup_temp_diff: int | None = None
    shutdown_temp_diff: int | None = None
    wifi_enabled: bool | None = None
    heater_mode: int | None = None
    remain_run_time: int | None = None

    # Hcalory-specific
    hcalory_status: int | None = None
    hcalory_running_step: int | None = None
    hcalory_set_mode: int | None = None
    hcalory_set_value_none: bool | None = None

    # Connection flag (ABBA/CBFF/Hcalory set this)
    connected: bool | None = None

    # Extra fields not covered above (forward-compatible)
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Convert to a flat dict, merging extra fields.

        Returns the same structure as the legacy ``parse()`` dict so that
        existing coordinator code can migrate incrementally.
        """
        result: dict[str, Any] = {}
        for f in self.__dataclass_fields__:
            if f == "extra":
                continue
            val = getattr(self, f)
            if val is not None:
                result[f] = val
        result.update(self.extra)
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HeaterState:
        """Create a HeaterState from a parse() dict.

        Known fields are set as attributes; unknown fields go into ``extra``.
        """
        known = {f.name for f in cls.__dataclass_fields__.values() if f.name != "extra"}
        kwargs: dict[str, Any] = {}
        extra: dict[str, Any] = {}
        for key, val in data.items():
            if key in known:
                kwargs[key] = val
            else:
                extra[key] = val
        return cls(**kwargs, extra=extra)


# ---------------------------------------------------------------------------
# Abstract base class
# ---------------------------------------------------------------------------


class HeaterProtocol(ABC):
    """Abstract base class for heater BLE protocol handlers."""

    protocol_mode: int = 0
    name: str = "Unknown"
    needs_calibration: bool = True  # Call _apply_ui_temperature_offset after parse
    needs_post_status: bool = False  # Send follow-up status request after commands

    @abstractmethod
    def parse(self, data: bytearray) -> dict[str, Any] | None:
        """Parse BLE response data into a normalized dict.

        Returns:
            dict with parsed values, or None if data is too short / invalid.
        Raises:
            Exception on parse errors (coordinator handles fallback).
        """

    @abstractmethod
    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build a command packet for this protocol."""

    def parse_to_state(self, data: bytearray) -> HeaterState | None:
        """Parse BLE data and return a HeaterState dataclass.

        Calls ``parse()`` internally for backward compatibility, then wraps
        the resulting dict into a ``HeaterState``.  Returns ``None`` when
        ``parse()`` returns ``None``.
        """
        parsed = self.parse(data)
        if parsed is None:
            return None
        return HeaterState.from_dict(parsed)


# ---------------------------------------------------------------------------
# Shared command builder for Vevor AA55-based protocols
# ---------------------------------------------------------------------------


class VevorCommandMixin:
    """Shared AA55 8-byte command builder used by protocols 1, 2, 3, 4, 6."""

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build 8-byte AA55 command packet (always unencrypted)."""
        packet = bytearray([0xAA, 0x55, 0, 0, 0, 0, 0, 0])
        packet[2] = passkey // 100
        packet[3] = passkey % 100
        packet[4] = command % 256
        packet[5] = argument % 256
        packet[6] = (argument // 256) % 256
        packet[7] = (packet[2] + packet[3] + packet[4] + packet[5] + packet[6]) % 256
        return packet


# ---------------------------------------------------------------------------
# Protocol implementations
# ---------------------------------------------------------------------------


class ProtocolAA55(VevorCommandMixin, HeaterProtocol):
    """AA55 unencrypted protocol (mode=1, 18-20 bytes)."""

    protocol_mode = 1
    name = "AA55"

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        if len(data) < 17:
            return None
        parsed: dict[str, Any] = {}

        parsed["running_state"] = _u8_to_number(data[3])
        parsed["error_code"] = _u8_to_number(data[4])
        if len(data) > 44 and data[44] == 6:
            parsed["error_family"] = "TWX"
        parsed["running_step"] = _u8_to_number(data[5])
        parsed["altitude"] = _u8_to_number(data[6]) + 256 * _u8_to_number(data[7])
        parsed["running_mode"] = _u8_to_number(data[8])

        if parsed["running_mode"] == RUNNING_MODE_LEVEL:
            parsed["set_level"] = _u8_to_number(data[9])
        elif parsed["running_mode"] == RUNNING_MODE_TEMPERATURE:
            parsed["set_temp"] = _u8_to_number(data[9])
            parsed["set_level"] = _u8_to_number(data[10]) + 1
        elif parsed["running_mode"] == RUNNING_MODE_MANUAL:
            parsed["set_level"] = _u8_to_number(data[10]) + 1

        parsed["supply_voltage"] = (256 * _u8_to_number(data[12]) + _u8_to_number(data[11])) / 10
        parsed["case_temperature"] = _unsign_to_sign(256 * data[14] + data[13])
        parsed["cab_temperature"] = _unsign_to_sign(256 * data[16] + data[15])

        return parsed


class ProtocolAA66(VevorCommandMixin, HeaterProtocol):
    """AA66 unencrypted protocol (mode=3, 20 bytes) - BYD/Vevor variant."""

    protocol_mode = 3
    name = "AA66"

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        if len(data) < 18:
            return None
        parsed: dict[str, Any] = {}

        parsed["running_state"] = _u8_to_number(data[3])
        raw_error = _u8_to_number(data[17])
        parsed["error_code_raw"] = raw_error
        parsed["error_code"] = raw_error & 0x3F
        parsed["error_family"] = ("XMZ", "JW", "unknown", "unknown")[raw_error >> 6]
        if len(data) > 44 and data[44] == 6:
            parsed["error_family"] = "TWX"
            parsed["error_code"] = raw_error
        parsed["running_step"] = _u8_to_number(data[5])
        parsed["altitude"] = _u8_to_number(data[6]) + 256 * _u8_to_number(data[7])
        parsed["running_mode"] = _u8_to_number(data[8])

        if parsed["running_mode"] == RUNNING_MODE_LEVEL:
            parsed["set_level"] = max(1, min(10, _u8_to_number(data[9])))
        elif parsed["running_mode"] == RUNNING_MODE_TEMPERATURE:
            parsed["set_temp"] = max(MIN_TEMP_CELSIUS, min(MAX_TEMP_CELSIUS, _u8_to_number(data[9])))
            parsed["set_level"] = max(1, min(10, _u8_to_number(data[10]) + 1))
        elif parsed["running_mode"] == RUNNING_MODE_MANUAL:
            parsed["set_level"] = max(1, min(10, _u8_to_number(data[10]) + 1))

        voltage_raw = _u8_to_number(data[11]) | (_u8_to_number(data[12]) << 8)
        parsed["supply_voltage"] = voltage_raw / 10.0

        # AirHeaterBLE ble.js decodes both plain AA variants as signed
        # whole degrees; magnitude is not an encoding discriminator.
        parsed["case_temperature"] = _unsign_to_sign(data[13] | (data[14] << 8))

        parsed["cab_temperature"] = _unsign_to_sign(256 * data[16] + data[15])

        return parsed


def _parse_aa_encrypted_settings(data: bytearray, parsed: dict[str, Any]) -> None:
    """Parse the settings shared by AirHeaterBLE's two encrypted families."""
    # Byte 31: Automatic Start/Stop flag
    auto_start_stop = _u8_to_number(data[31])
    parsed["auto_start_stop"] = auto_start_stop == 1 if auto_start_stop in (0, 1) else None
    parsed["supports_auto_start_stop"] = (
        False if auto_start_stop == 255 else True if auto_start_stop in (0, 1) else None
    )

    # Configuration settings (bytes 26, 28, 29, 30)
    if len(data) > 26:
        parsed["language"] = data[26] & 0x0F
        parsed["supports_language"] = data[26] >> 4 != 0x0F

    if len(data) > 28:
        parsed["tank_volume"] = _u8_to_number(data[28])
        parsed["supports_tank_volume"] = data[28] <= 10

    # Byte 29: Pump type / RF433 status (20=off, 21=on)
    if len(data) > 29:
        pump_byte = _u8_to_number(data[29])
        parsed["supports_pump_type"] = pump_byte <= 10
        if pump_byte == 20:
            parsed["rf433_enabled"] = False
            parsed["pump_type"] = None
        elif pump_byte == 21:
            parsed["rf433_enabled"] = True
            parsed["pump_type"] = None
        else:
            parsed["pump_type"] = pump_byte
            parsed["rf433_enabled"] = None

    if len(data) > 30:
        parsed["altitude_unit"] = data[30] & 0x0F
        parsed["supports_altitude_unit"] = data[30] >> 4 != 0x0F


def _encrypted_aa_level_limit(data: bytearray, motherboard: int) -> int | None:
    """Return the AirHeaterBLE level limit for a recognized encrypted AA board."""
    if motherboard == 6:
        return 5
    if len(data) > 17 and data[17] == 0xF0:
        return 4
    return None


class _ExtendedAATemperatureMixin:
    """Normalize display settings without changing native Celsius telemetry."""

    def __init__(self) -> None:
        """Initialize the extended AA protocol handler."""
        self._temperature_unit_override: int | None = None

    def set_temperature_unit_override(self, unit: int | None) -> None:
        """Override the reported temperature unit for defective firmware."""
        if unit not in (None, 0, 1):
            raise ValueError("Temperature unit override must be None, 0, or 1")
        self._temperature_unit_override = unit

    def _parse_temperature(self, data: bytearray, parsed: dict[str, Any]) -> None:
        unit_byte = data[27]
        parsed["supports_temp_unit"] = unit_byte >> 4 != 0x0F
        unit = self._temperature_unit_override
        if unit is None:
            unit = unit_byte & 0x0F
            if unit == 0x0F:
                unit = 0
        parsed["temp_unit"] = unit
        target = round((data[9] - 32) * 5 / 9) if unit == 1 else data[9]
        parsed["set_temp"] = max(MIN_TEMP_CELSIUS, min(MAX_TEMP_CELSIUS, target))


class ProtocolAA55Encrypted(_ExtendedAATemperatureMixin, VevorCommandMixin, HeaterProtocol):
    """AA55 encrypted protocol (mode=2, 48 bytes decrypted).

    Receives already-decrypted data from coordinator._detect_protocol.
    """

    protocol_mode = 2
    name = "AA55 encrypted"

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        parsed: dict[str, Any] = {}

        parsed["running_state"] = _u8_to_number(data[3])
        parsed["error_code"] = _u8_to_number(data[4])
        if len(data) > 44 and data[44] == 6:
            parsed["error_family"] = "TWX"
        parsed["running_step"] = _u8_to_number(data[5])
        parsed["altitude"] = (_u8_to_number(data[7]) + 256 * _u8_to_number(data[6])) / 10
        parsed["running_mode"] = _u8_to_number(data[8])
        parsed["set_level"] = max(1, min(10, _u8_to_number(data[10])))
        self._parse_temperature(data, parsed)

        parsed["supply_voltage"] = (256 * data[11] + data[12]) / 10
        parsed["case_temperature"] = _unsign_to_sign(256 * data[13] + data[14])
        parsed["cab_temperature"] = _unsign_to_sign(256 * data[32] + data[33]) / 10

        _parse_aa_encrypted_settings(data, parsed)

        # Byte 34: Temperature offset (signed)
        if len(data) > 34:
            raw = data[34]
            parsed["heater_offset"] = (raw - 256) if raw > 127 else raw

        # Byte 36: Backlight brightness
        if len(data) > 36:
            parsed["backlight"] = _u8_to_number(data[36])
            parsed["supports_backlight"] = data[36] != 0

        # Byte 37: CO sensor present, Bytes 38-39: CO PPM (big endian)
        if len(data) > 39:
            parsed["supports_co_sensor"] = _u8_to_number(data[37]) == 1
            if parsed["supports_co_sensor"]:
                parsed["co_ppm"] = float((_u8_to_number(data[38]) << 8) | _u8_to_number(data[39]))
            else:
                parsed["co_ppm"] = None

        # Bytes 40-43: Part number (uint32 LE, hex string)
        if len(data) > 43:
            part = (
                _u8_to_number(data[40])
                | (_u8_to_number(data[41]) << 8)
                | (_u8_to_number(data[42]) << 16)
                | (_u8_to_number(data[43]) << 24)
            )
            if part != 0:
                parsed["part_number"] = format(part, "x")

        # AirHeaterBLE 2.2.000 recognizes four-level and TWX five-level boards.
        motherboard = data[44] if len(data) > 44 else 0
        if motherboard:
            parsed["motherboard_version"] = motherboard
        if (limit := _encrypted_aa_level_limit(data, motherboard)) is not None:
            parsed["aa_level_limit"] = limit

        # Bytes 19-20: Device time (minutes from midnight, issue #48)
        if len(data) > 20:
            device_time_minutes = (data[19] << 8) | data[20]
            parsed["device_time"] = _minutes_to_time_str(device_time_minutes)
            parsed["device_time_minutes"] = device_time_minutes

        # Bytes 21-25: Timer support (AAXX protocols, issue #48 @Xev)
        # Only AA55/AA66 encrypted support timer (single timer slot)
        if len(data) > 25:
            timer_start = (data[21] << 8) | data[22]
            timer_duration = (data[23] << 8) | data[24]
            timer_enabled = data[25] == 1
            # The enable switch and time fields have independent sentinels.
            # In particular, 0xFFFF duration must not hide a valid enable switch.
            parsed["supports_timer"] = True if data[25] in (0, 1) else False if data[25] == 255 else None

            parsed["timer_start_minutes"] = timer_start
            parsed["timer_duration_minutes"] = timer_duration
            parsed["timer_enabled"] = timer_enabled
            parsed["timer"] = _format_timer(timer_start, timer_duration, timer_enabled)

        return parsed


class ProtocolAA66Encrypted(_ExtendedAATemperatureMixin, VevorCommandMixin, HeaterProtocol):
    """AA66 encrypted protocol (mode=4, 48 bytes decrypted).

    Receives already-decrypted data from coordinator._detect_protocol.
    Includes configuration settings (language, tank volume, pump type, etc.).
    """

    protocol_mode = 4
    name = "AA66 encrypted"

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        parsed: dict[str, Any] = {}

        parsed["running_state"] = _u8_to_number(data[3])
        raw_error = _u8_to_number(data[35])
        parsed["error_code_raw"] = raw_error
        parsed["error_code"] = raw_error & 0x3F
        parsed["error_family"] = ("XMZ", "JW", "unknown", "unknown")[raw_error >> 6]
        if len(data) > 44 and data[44] == 6:
            parsed["error_family"] = "TWX"
            parsed["error_code"] = raw_error
        parsed["running_step"] = _u8_to_number(data[5])
        parsed["altitude"] = (_u8_to_number(data[7]) + 256 * _u8_to_number(data[6])) / 10
        parsed["running_mode"] = _u8_to_number(data[8])
        parsed["set_level"] = max(1, min(10, _u8_to_number(data[10])))

        self._parse_temperature(data, parsed)

        _parse_aa_encrypted_settings(data, parsed)

        parsed["supply_voltage"] = (256 * data[11] + data[12]) / 10
        parsed["case_temperature"] = _unsign_to_sign(256 * data[13] + data[14])
        parsed["cab_temperature"] = _unsign_to_sign(256 * data[32] + data[33]) / 10

        # Byte 34: Temperature offset (signed)
        if len(data) > 34:
            raw = data[34]
            parsed["heater_offset"] = (raw - 256) if raw > 127 else raw

        # Byte 36: Backlight brightness
        if len(data) > 36:
            parsed["backlight"] = _u8_to_number(data[36])
            parsed["supports_backlight"] = data[36] != 0

        # Byte 37: CO sensor present, Bytes 38-39: CO PPM (big endian)
        if len(data) > 39:
            parsed["supports_co_sensor"] = _u8_to_number(data[37]) == 1
            if parsed["supports_co_sensor"]:
                parsed["co_ppm"] = float((_u8_to_number(data[38]) << 8) | _u8_to_number(data[39]))
            else:
                parsed["co_ppm"] = None

        # Bytes 40-43: Part number (uint32 LE, hex string)
        if len(data) > 43:
            part = (
                _u8_to_number(data[40])
                | (_u8_to_number(data[41]) << 8)
                | (_u8_to_number(data[42]) << 16)
                | (_u8_to_number(data[43]) << 24)
            )
            if part != 0:
                parsed["part_number"] = format(part, "x")

        # AirHeaterBLE 2.2.000 recognizes four-level and TWX five-level boards.
        motherboard = data[44] if len(data) > 44 else 0
        if motherboard:
            parsed["motherboard_version"] = motherboard
        if (limit := _encrypted_aa_level_limit(data, motherboard)) is not None:
            parsed["aa_level_limit"] = limit

        # Bytes 19-20: Device time (minutes from midnight, issue #48)
        if len(data) > 20:
            device_time_minutes = (data[19] << 8) | data[20]
            parsed["device_time"] = _minutes_to_time_str(device_time_minutes)
            parsed["device_time_minutes"] = device_time_minutes

        # Bytes 21-25: Timer support (AAXX protocols, issue #48 @Xev)
        # Only AA55/AA66 encrypted support timer (single timer slot)
        if len(data) > 25:
            timer_start = (data[21] << 8) | data[22]
            timer_duration = (data[23] << 8) | data[24]
            timer_enabled = data[25] == 1
            # The enable switch and time fields have independent sentinels.
            # In particular, 0xFFFF duration must not hide a valid enable switch.
            parsed["supports_timer"] = True if data[25] in (0, 1) else False if data[25] == 255 else None

            parsed["timer_start_minutes"] = timer_start
            parsed["timer_duration_minutes"] = timer_duration
            parsed["timer_enabled"] = timer_enabled
            parsed["timer"] = _format_timer(timer_start, timer_duration, timer_enabled)

        return parsed


class ProtocolCronus(HeaterProtocol):
    """Webasto Cronus Smart record protocol (mode=9)."""

    protocol_mode = 9
    name = "Webasto Cronus"
    needs_calibration = False

    _READ = 0x55
    _WRITE = 0x50
    _WRITE_CONTINUATION = 0x51
    _RESPONSE = 0x56
    _RESPONSE_CONTINUATION = 0x57
    RECORD_IDS = {
        "h1_available": 17,
        "water_state": 25,
        "water_mode": 16,
        "water_interlock": 39,
        "water_state_real": 37,
        "water_duration": 18,
        "water_nonstop": 20,
        "water_max_duration": 22,
        "air_state": 26,
        "air_mode": 48,
        "air_interlock": 40,
        "air_state_real": 36,
        "air_duration": 53,
        "air_nonstop": 19,
        "air_max_duration": 21,
        "air_level": 49,
        "air_setpoint": 50,
        "air_setpoint_boost": 27,
        "air_setpoint_eco": 28,
        "temp_int": 32,
        "temp_ext": 33,
        "temp_coolant": 34,
        "voltage": 24,
        "air_pressure": 23,
        "power": 129,
        "timer_available": 73,
        "timer_disposable_day": 74,
        "timer_assignment": 71,
        "activated_timers": 72,
        "timer_mo": 75,
        "timer_tu": 76,
        "timer_we": 77,
        "timer_th": 78,
        "timer_fr": 79,
        "timer_sa": 80,
        "timer_su": 81,
        "time": 97,
    }
    POWER_RECORD_ID = 0x81
    _AIR_MODE_NAMES = {0: "heating", 1: "ventilation", 2: "boost", 3: "eco"}
    _ACTIVE_STATES = {1, 2, 3, 4, 5}

    @classmethod
    def build_read_record(cls, record_id: int) -> bytearray:
        """Build the app's one-record read request."""
        return bytearray((0, 0, 0, 0, cls._READ, 0, 1, record_id))

    @classmethod
    def build_write_record(cls, record_id: int, payload: bytes | bytearray) -> bytearray:
        """Build the app's record write, including its 6/7-byte fragmentation."""
        payload = bytes(payload)
        first_size = min(6, len(payload))
        packet = bytearray((0, 0, 0, 0, cls._WRITE, 0, first_size + 2, record_id, len(payload)))
        packet.extend(payload[:first_size])
        offset = first_size
        while offset < len(payload):
            chunk = payload[offset : offset + 7]
            packet.extend((0, 0, 0, 0, cls._WRITE_CONTINUATION, 0, len(chunk) + 1, record_id))
            packet.extend(chunk)
            offset += len(chunk)
        return packet

    @classmethod
    def build_write_frames(cls, record_id: int, payload: bytes | bytearray) -> list[bytearray]:
        """Return distinct APK BLE writes instead of one concatenated ATT write."""
        packet = cls.build_write_record(record_id, payload)
        frames = []
        offset = 0
        while offset < len(packet):
            size = 7 + packet[offset + 6]
            frames.append(packet[offset : offset + size])
            offset += size
        return frames

    @classmethod
    def build_power_command(cls, enabled: bool) -> bytearray:
        """Build the app's Cronus auxiliary-heater on/off record write."""
        return cls.build_write_record(cls.POWER_RECORD_ID, bytes((1, int(enabled))))

    @classmethod
    def parse_frame(cls, data: bytearray) -> tuple[int, bytes, int, bool] | None:
        """Parse one response fragment into id, payload, total length, completion."""
        if len(data) < 8:
            return None
        frame_type = data[4]
        record_id = data[7]
        if frame_type == cls._RESPONSE:
            if len(data) < 10 or data[8] != 0:
                return None
            total_length = data[9]
            payload = bytes(data[10 : 10 + min(total_length, 5)])
            return record_id, payload, total_length, len(payload) >= total_length
        if frame_type == cls._RESPONSE_CONTINUATION:
            payload_length = max(0, data[6] - 1)
            return record_id, bytes(data[8 : 8 + payload_length]), -1, False
        return None

    @classmethod
    def parse_write_ack(cls, data: bytearray) -> tuple[int, bool] | None:
        """Return the record ID and success state from an app-style write ack."""
        if len(data) < 9 or data[4] != 0x52 or data[6] != 2:
            return None
        return data[7], data[8] == 0

    @staticmethod
    def _int(records: dict[str, bytes], key: str, default: int | None = None) -> int | None:
        value = records.get(key)
        return int.from_bytes(value, "big") if value else default

    def parse_records(self, records: dict[str, bytes]) -> dict[str, Any] | None:
        """Normalize a complete Cronus record cache into integration state."""
        controller_type = records.get("h1_available")
        if controller_type not in (b"\x01", b"\x02"):
            return None
        prefix = "water" if controller_type == b"\x01" else "air"
        if not all(records.get(f"{prefix}_{name}") for name in ("state", "state_real", "mode")):
            return None
        state = self._int(records, f"{prefix}_state")
        state_real = self._int(records, f"{prefix}_state_real")
        mode = self._int(records, f"{prefix}_mode")
        interlock = self._int(records, f"{prefix}_interlock", 0)
        parsed: dict[str, Any] = {
            "connected": True,
            "cronus_controller_type": prefix,
            "cronus_mode": self._AIR_MODE_NAMES.get(mode) if mode is not None else None,
            "cronus_state": state,
            "cronus_state_real": state_real,
            "cronus_interlock": bool(interlock),
            "running_state": int(state in self._ACTIVE_STATES) if state is not None else None,
            "running_step": state_real,
        }
        for record_name, state_name in (
            (f"{prefix}_duration", "cronus_duration"),
            (f"{prefix}_max_duration", "cronus_max_duration"),
            (f"{prefix}_nonstop", "cronus_nonstop"),
        ):
            value = self._int(records, record_name)
            if value is not None:
                parsed[state_name] = value

        voltage = self._int(records, "voltage")
        if voltage is not None:
            parsed["supply_voltage"] = voltage / 1000
        for record_name, state_name in (
            ("temp_int", "cab_temperature"),
            ("temp_ext", "cronus_external_temperature"),
            ("temp_coolant", "cronus_coolant_temperature"),
        ):
            value = self._int(records, record_name)
            if value is not None:
                parsed[state_name] = value - 50
        pressure = self._int(records, "air_pressure")
        if pressure is not None:
            parsed["cronus_air_pressure"] = pressure
        if prefix == "air":
            mode_name = parsed["cronus_mode"]
            setpoint_key = {
                "heating": "air_setpoint",
                "boost": "air_setpoint_boost",
                "eco": "air_setpoint_eco",
            }.get(mode_name)
            if setpoint_key:
                setpoint = self._int(records, setpoint_key)
                if setpoint is not None:
                    parsed["set_temp"] = setpoint - 50
            level = self._int(records, "air_level")
            if level is not None:
                parsed["set_level"] = level
            parsed["running_mode"] = 2 if mode_name == "ventilation" else 1
        return {key: value for key, value in parsed.items() if value is not None}

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        """Cronus has no standalone status frame; parse one complete record."""
        frame = self.parse_frame(data)
        if frame is None:
            return None
        record_id, payload, total_length, complete = frame
        if not complete or total_length < 0:
            return None
        for name, known_id in self.RECORD_IDS.items():
            if known_id == record_id:
                return self.parse_records({name: payload})
        return None

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build common commands backed by direct app evidence."""
        del passkey
        if command == 3:
            return self.build_power_command(bool(argument))
        raise ValueError(f"Cronus commands are record-based: {command}")


class ProtocolHeatGenie(HeaterProtocol):
    """HeatGenie / Boygu controller protocol (mode=8)."""

    protocol_mode = 8
    name = "HeatGenie"

    _FRAME_PREFIX = 0xAA
    _COMMAND_ACK = 0x41
    _STATUS_TYPE = 0xF2
    _COMMAND_BUTTON = 0x61
    _COMMAND_MANUAL_PUMP = 0x62
    _COMMAND_AUTO_UPDATE = 0x65
    _COMMAND_SHORT_PARAMETER = 0x66
    _BUTTON_ON = 1
    _BUTTON_OFF = 2
    _BUTTON_BLOW_ON = 9
    VENTILATION_STATE = 8
    _BUTTON_SWITCH_TEMP_TO_CELSIUS = 8
    _BUTTON_SWITCH_TEMP_TO_FAHRENHEIT = 10
    _BUTTON_PUMP_ON = 11
    _BUTTON_PUMP_OFF = 12
    PRIMING_SECONDS = 20
    STANDBY_STATE = 5
    PRIMING_STATE = 7
    _REGISTER_AREA = 2
    _SHORT_RUN_MODE = 0
    _SHORT_TARGET_TEMP = 1
    _SHORT_TARGET_GEAR = 2
    _SHORT_TIMER_ADJUST = 3
    _MODE_AUTO = 0
    _MODE_MANUAL = 1
    _MODE_START_STOP = 2
    _UNSUPPORTED_TEMPERATURE = 32760

    def __init__(self) -> None:
        self._uses_fahrenheit = False

    @classmethod
    def parse_command_ack(cls, data: bytearray) -> tuple[bool, int] | None:
        """Decode the app button acknowledgement (AA 00 41 result nonce CRC)."""
        if len(data) != 8 or data[0] != cls._FRAME_PREFIX or data[2] != cls._COMMAND_ACK or cls.crc16(data) != 0:
            return None
        return data[3] == 0, data[4]

    @staticmethod
    def crc16(data: bytes | bytearray) -> int:
        """Calculate the controller's nibble-wise CRC16."""
        crc = 0
        for value in data:
            for nibble in (value >> 4, value & 0x0F):
                crc ^= nibble << 12
                for _ in range(4):
                    crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        return crc

    @classmethod
    def is_status_frame(cls, data: bytearray) -> bool:
        """Return True for a complete automatic register-area report."""
        if len(data) < 50 or data[0] != cls._FRAME_PREFIX:
            return False
        base_length = 8 + 4 * (data[1] + 1) + 2
        if base_length != 50 or data[7] != cls._STATUS_TYPE:
            return False
        # The controller emits either the base register report or the
        # verified two-byte extension, with CRC over the entire report.
        if len(data) not in (base_length, base_length + 2):
            return False
        return cls.crc16(data) == 0

    @classmethod
    def _frame(cls, command: int, first: int, second: int, third: int) -> bytearray:
        packet = bytearray((cls._FRAME_PREFIX, 0, command, first, second, third, 0, 0))
        packet[-2:] = cls.crc16(packet[:-2]).to_bytes(2, "big")
        return packet

    def _button_frame(self, button: int) -> bytearray:
        """Build a button frame with the app's per-command acknowledgement nonce."""
        return self._frame(self._COMMAND_BUTTON, button, randrange(255), 0)

    def build_fuel_priming_setup(self) -> bytearray:
        """Enter manual pump mode with the app's default controller-side cutoff."""
        return self._frame(self._COMMAND_MANUAL_PUMP, self.PRIMING_SECONDS, randrange(255), 0)

    def build_fuel_priming_button(self, *, start: bool) -> bytearray:
        """Start or stop the timed pumping phase after entering manual pump mode."""
        return self._button_frame(self._BUTTON_PUMP_ON if start else self._BUTTON_PUMP_OFF)

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Translate standard integration commands to verified app frames."""
        del passkey
        if command == 1:
            return self._frame(self._COMMAND_AUTO_UPDATE, self._REGISTER_AREA, 20, 30)
        if command == 2:
            return self._frame(self._COMMAND_SHORT_PARAMETER, self._SHORT_RUN_MODE, 0, argument)
        if command == 3:
            button = self._BUTTON_ON if argument else self._BUTTON_OFF
            return self._button_frame(button)
        if command == 4:
            return self._frame(
                self._COMMAND_SHORT_PARAMETER,
                self._SHORT_TARGET_TEMP,
                int(self._uses_fahrenheit),
                argument,
            )
        if command == 5:
            return self._frame(self._COMMAND_SHORT_PARAMETER, self._SHORT_TARGET_GEAR, 0, argument)
        if command == 10:
            return self._frame(
                self._COMMAND_SHORT_PARAMETER,
                self._SHORT_TIMER_ADJUST,
                (argument >> 6) & 0xFF,
                argument & 0x3F,
            )
        if command == 101:
            return self._button_frame(self._BUTTON_BLOW_ON)
        if command == 15:
            button = self._BUTTON_SWITCH_TEMP_TO_FAHRENHEIT if argument else self._BUTTON_SWITCH_TEMP_TO_CELSIUS
            return self._button_frame(button)
        raise ValueError(f"Unsupported HeatGenie command: {command}")

    def build_time_sync(self, weekday: int, hour: int, minute: int) -> bytearray:
        """Build the app's weekday and clock synchronization command."""
        return self._frame(
            self._COMMAND_SHORT_PARAMETER,
            self._SHORT_TIMER_ADJUST,
            (weekday << 5) | hour,
            minute,
        )

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        """Parse the F2 automatic register-area report."""
        if not self.is_status_frame(data):
            return None

        registers = data[8:48]
        state = registers[0] & 0x0F
        running_step = {
            0: RUNNING_STEP_STANDBY,
            1: RUNNING_STEP_IGNITION,
            2: RUNNING_STEP_RUNNING,
            3: RUNNING_STEP_RUNNING,
            4: RUNNING_STEP_COOLDOWN,
            5: RUNNING_STEP_STANDBY,
            8: RUNNING_STEP_VENTILATION,
            9: RUNNING_STEP_STANDBY,
        }.get(state)
        flags = registers[1]
        raw_error = int.from_bytes(registers[20:22], "little")
        temp_unit = 1 if flags & 0x10 else 0
        self._uses_fahrenheit = bool(temp_unit)

        running_mode = {
            self._MODE_AUTO: RUNNING_MODE_TEMPERATURE,
            self._MODE_MANUAL: RUNNING_MODE_LEVEL,
            self._MODE_START_STOP: RUNNING_MODE_MANUAL,
        }.get((flags >> 5) & 0x03, RUNNING_MODE_MANUAL)

        parsed: dict[str, Any] = {
            "connected": True,
            # The app marks only ignition, automatic heat, and manual heat as
            # powered. Cooldown, faults, pump, ventilation, and start/stop
            # states are distinct non-powered controller states.
            "running_state": int(state in (1, 2, 3)),
            "running_step": running_step,
            "heatgenie_raw_state": state,
            "heatgenie_priming_remaining": (
                int.from_bytes(registers[12:14], "little") if state == self.PRIMING_STATE else None
            ),
            "running_mode": RUNNING_MODE_VENTILATION if state == self.VENTILATION_STATE else running_mode,
            "heatgenie_last_button": registers[34],
            "heatgenie_last_button_nonce": registers[35],
            "heatgenie_run_mode": (flags >> 5) & 0x03,
            "set_level": registers[32] // 2 if state == self.VENTILATION_STATE else registers[32],
            "heatgenie_wire_level": registers[32],
            "set_temp": (registers[33] - 32) * 5 / 9 if temp_unit else registers[33],
            "supply_voltage": int.from_bytes(registers[2:4], "little") / 10,
            "altitude": int.from_bytes(registers[4:6], "little"),
            "cab_temperature": int.from_bytes(registers[6:8], "little", signed=True) / 10,
            "case_temperature": int.from_bytes(registers[8:10], "little", signed=True) / 10,
            "temp_unit": temp_unit,
            "error_code": raw_error & -raw_error if raw_error else 0,
            "heatgenie_error_raw": raw_error,
            "pump_active": bool(flags & 0x03),
            "fan_active": bool(flags & 0x04),
            "glow_plug_active": bool(flags & 0x08),
        }

        intake_temperature = int.from_bytes(registers[16:18], "little", signed=True)
        parsed["intake_temperature"] = (
            intake_temperature / 10 if intake_temperature != self._UNSUPPORTED_TEMPERATURE else None
        )
        parsed["supports_intake_temperature"] = parsed["intake_temperature"] is not None

        outlet_temperature = int.from_bytes(registers[18:20], "little", signed=True)
        parsed["outlet_temperature"] = (
            outlet_temperature / 10 if outlet_temperature != self._UNSUPPORTED_TEMPERATURE else None
        )
        parsed["supports_outlet_temperature"] = parsed["outlet_temperature"] is not None

        return parsed


class ProtocolFDIK(HeaterProtocol):
    """FDIK A5.0 six-byte AA55 status and app controls."""

    protocol_mode = PROTOCOL_MODE_FDIK
    name = "FDIK A5.0"
    STATUS_REQUEST = bytes.fromhex("aa 55 02 cc 00 cd")
    _STEPS = {
        0x00: RUNNING_STEP_STANDBY,
        0x01: RUNNING_STEP_RUNNING,
        0x02: RUNNING_STEP_COOLDOWN,
        0x04: RUNNING_STEP_VENTILATION,
    }

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        """Decode each checksum-valid partial FDIK report."""
        if len(data) != 7 or data[:2] != b"\xaa\x55":
            return None
        if sum(data[:-1]) & 0xFF != data[-1]:
            return None
        if data[2] == 0xDD:
            mode, value, level = data[3:6]
            if mode not in (0, 1) or not 1 <= level <= 6:
                return None
            return {
                "running_mode": RUNNING_MODE_TEMPERATURE if mode else RUNNING_MODE_LEVEL,
                "set_level": level,
                "fdik_target_temperature": value if mode else None,
            }
        if data[2] == 0xED:
            return {"fdik_fault_code": data[3]}
        if data[2] != 0xBD:
            return None
        step = self._STEPS.get(data[3])
        return {
            "running_step": step,
            "cab_temperature": data[4] - 30,
            "supply_voltage": data[5],
            "running_state": int(data[3] in (1, 4)) if step is not None else None,
            "temp_unit": 0,
        }

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build a documented FDIK command. There is no passkey field."""
        if command == 1 and argument == 0:
            return bytearray(self.STATUS_REQUEST)

        button = {
            (3, 0): 1,  # Both directions use the same power toggle.
            (3, 1): 1,
            (5, 1): 2,  # Relative adjustment to the current mode.
            (5, -1): 3,
            (2, RUNNING_MODE_LEVEL): 5,
            (2, RUNNING_MODE_TEMPERATURE): 6,
        }.get((command, argument))
        if button is None:
            raise ValueError("Unsupported FDIK A5.0 command")
        packet = bytearray((0xAA, 0x55, 0x03, 0xBB, button))
        packet.append(sum(packet) & 0xFF)
        return packet


class ProtocolABBA(HeaterProtocol):
    """ABBA/HeaterCC protocol (mode=5, 21+ bytes).

    Uses its own command format (BAAB header) instead of AA55.
    Does NOT need temperature calibration (sets cab_temperature_raw directly).

    Byte mapping (verified by @Xev and @postal):
    - Byte 4: Status (0=Off, 1=Heating, 2=Cooldown, 4=Ventilation, 6=Standby)
    - Byte 5: Mode (0=Level, 1=Temperature, 0xFF=Error)
    - Byte 6: Gear/Target temp or Error code
    - Byte 8: Auto Start/Stop
    - Byte 9: Voltage (decimal V)
    - Byte 10: Temperature Unit (0=C, 1=F)
    - Byte 11: Environment Temp (subtract 30 for C, 22 for F)
    - Bytes 12-13: Case Temperature (uint16 BE)
    - Byte 14: Altitude unit
    - Byte 15: High-altitude mode
    - Bytes 16-17: Altitude (uint16 BE)
    """

    protocol_mode = 5
    name = "ABBA"

    def __init__(self) -> None:
        self._uses_fahrenheit = False

    needs_calibration = False
    needs_post_status = True

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        # AirHeaterCC store/index.ts dispatches only AB BA 11 CC to
        # handData; clock (24 EC) and configuration (04 DC) are separate.
        if len(data) < 21 or data[:4] != bytes((0xAB, 0xBA, 0x11, 0xCC)):
            return None

        parsed: dict[str, Any] = {"connected": True}

        # Byte 4: Status
        status_byte = _u8_to_number(data[4])
        parsed["running_state"] = 1 if status_byte in (0x01, 0x02, 0x04) else 0
        parsed["running_step"] = ABBA_STATUS_MAP.get(status_byte, status_byte)

        # Byte 5: Mode (0x00=Level, 0x01=Temperature, 0xFF=Error)
        mode_byte = _u8_to_number(data[5])
        if mode_byte == 0xFF:
            parsed["error_code"] = _u8_to_number(data[6])
            # Keep last known mode — don't set running_mode
        else:
            parsed["error_code"] = 0
            if mode_byte == 0x00:
                parsed["running_mode"] = RUNNING_MODE_LEVEL
            elif mode_byte == 0x01:
                parsed["running_mode"] = RUNNING_MODE_TEMPERATURE
            else:
                parsed["running_mode"] = mode_byte

        # Byte 6: Gear/Target temp — only parse if NOT in error state
        # (when mode_byte == 0xFF, byte 6 is the error code, not gear)
        if "running_mode" in parsed:
            gear_byte = _u8_to_number(data[6])
            if parsed["running_mode"] == RUNNING_MODE_LEVEL:
                parsed["set_level"] = gear_byte
            else:
                parsed["set_temp"] = gear_byte

        # Byte 8: Auto Start/Stop
        parsed["auto_start_stop"] = _u8_to_number(data[8]) == 1

        # Byte 9: Supply voltage
        parsed["supply_voltage"] = float(_u8_to_number(data[9]))

        # Byte 10: Temperature unit
        parsed["temp_unit"] = _u8_to_number(data[10])
        uses_fahrenheit = parsed["temp_unit"] == 1
        self._uses_fahrenheit = uses_fahrenheit

        # Byte 11: Environment/Cabin temperature
        env_temp_raw = _u8_to_number(data[11])
        env_temp = env_temp_raw - (22 if uses_fahrenheit else 30)
        parsed["cab_temperature"] = float(env_temp)
        parsed["cab_temperature_raw"] = float(env_temp)

        # Bytes 12-13: Case temperature (uint16 BE)
        parsed["case_temperature"] = float((_u8_to_number(data[12]) << 8) | _u8_to_number(data[13]))

        # Byte 14: Altitude unit
        parsed["altitude_unit"] = _u8_to_number(data[14])

        # Byte 15: High-altitude mode
        parsed["high_altitude"] = _u8_to_number(data[15])

        # Bytes 16-17: Altitude (uint16 BE)
        parsed["altitude"] = (_u8_to_number(data[16]) << 8) | _u8_to_number(data[17])

        return parsed

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build ABBA protocol command by translating Vevor command codes."""
        # Map Vevor commands to ABBA hex commands
        if command == 1:
            return self._build_abba("baab04cc000000")
        elif command == 10:
            # AirHeaterCC sends BA AB 05 EA HH MM SS weekday after connecting.
            hour = (argument >> 24) & 0xFF
            minute = (argument >> 16) & 0xFF
            second = (argument >> 8) & 0xFF
            weekday = argument & 0xFF
            return self._build_abba(f"baab05ea{hour:02x}{minute:02x}{second:02x}{weekday:02x}")
        elif command == 3:
            # ABBA uses openOnHeat (0xA1) as a toggle: same command for
            # both ON and OFF.  The AirHeaterCC app has no explicit "off"
            # function — the Heat button toggles between heating and
            # cooldown.  The old 0xA4 (openOnBlow/ventilation) was ignored
            # by the heater while actively heating.
            return self._build_abba("baab04bba10000")
        elif command == 4:
            temp_hex = format(argument, "02x")
            return self._build_abba(f"baab04db{temp_hex}00{int(self._uses_fahrenheit):02x}")
        elif command == 5:
            # A2/A3 step the active setpoint: the level in Level mode, the
            # target temperature in Temperature mode.
            if argument > 0:
                return self._build_abba("baab04bba20000")  # Step up
            elif argument < 0:
                return self._build_abba("baab04bba30000")  # Step down
            raise ValueError("ABBA step command needs a direction (+1 or -1)")
        elif command == 2:
            if argument == 2:
                return self._build_abba("baab04bbad0000")  # Const temp mode
            elif argument == 3:
                # Ventilation mode (fan-only) - 0xA4
                # Only works when heater is in standby/off state
                return self._build_abba("baab04bba40000")
            else:
                return self._build_abba("baab04bbac0000")  # Level mode
        elif command == 18:
            return self._build_abba("baab04bba60000")
        elif command == 15:
            if argument == 1:
                return self._build_abba("baab04bba80000")  # Fahrenheit
            else:
                return self._build_abba("baab04bba70000")  # Celsius
        elif command == 19:
            if argument == 1:
                return self._build_abba("baab04bbaa0000")  # Feet
            else:
                return self._build_abba("baab04bba90000")  # Meters
        elif command == 99:
            return self._build_abba("baab04bba50000")  # High altitude toggle
        elif command == 101:
            # Ventilation command (direct) - 0xA4
            return self._build_abba("baab04bba40000")
        # Never substitute another packet: a silent status request would
        # make an unsupported write look successful.
        raise ValueError(f"Unsupported ABBA command: {command}")

    @staticmethod
    def _build_abba(cmd_hex: str) -> bytearray:
        """Build ABBA packet with checksum."""
        cmd_bytes = bytes.fromhex(cmd_hex.replace(" ", ""))
        checksum = sum(cmd_bytes) & 0xFF
        return bytearray(cmd_bytes) + bytearray([checksum])


class ProtocolCBFF(HeaterProtocol):
    """CBFF/Sunster v2.1 protocol (mode=6, 47 bytes).

    Newer protocol used by Sunster TB10Pro WiFi and similar heaters.
    Heater sends 47-byte CBFF notifications; commands use FEAA format,
    heater ACKs with AA77.

    FEAA Command Format (reverse-engineered by @Xev):
    - Bytes 0-1: FEAA header
    - Byte 2: version_num (0=heater, 10=AC)
    - Byte 3: package_num (0)
    - Bytes 4-5: total_length (uint16 LE)
    - Byte 6: cmd_1 (command code, +128 for request)
    - Byte 7: cmd_2 (0=read, 1=response, 2=cmd w/o payload, 3=cmd w/ payload)
    - Bytes 8+: payload (command-specific)
    - Last byte: checksum (sum of all previous bytes & 0xFF)

    V2.1 Protocol (AA77 beacon):
    When the heater sends 0xAA77, it's in "locked state" and requires:
    1. Handshake command (CMD1=0x06) with PIN
    2. All commands must be encrypted using double-XOR

    Encryption (discovered by @Xev from the Sunster app):
      key1 = "passwordA2409PW" (15 bytes, hardcoded)
      key2 = BLE MAC address without colons, uppercased (12 bytes)
      Apply key1 first, then key2 (XOR is order-dependent with different key lengths)

    Byte mapping (reverse-engineered from Sunster app by @Xev).
    """

    protocol_mode = 6
    name = "CBFF"

    # FEAA run_mode constants (payload byte 0)
    FEAA_MODE_LEVEL: int = 1
    FEAA_MODE_TEMPERATURE: int = 2
    FEAA_MODE_VENTILATION: int = 3
    FEAA_MODE_MAX_HEAT: int = 4

    # Defaults when no state is known yet
    _DEFAULT_MODE: int = 1  # level
    _DEFAULT_PARAM: int = 5  # level 5

    def __init__(self) -> None:
        self._device_sn: str | None = None
        self._v21_mode: bool = False  # Enable V2.1 encrypted mode
        # Track last known mode/param from heater status for power on/mode switch
        # (@Xev, issue #45: FEAA has no separate mode/param commands —
        # a single command sets both, so we need to remember the last values)
        self._last_mode: int = self._DEFAULT_MODE
        self._last_param: int = self._DEFAULT_PARAM
        self._last_run_param: int | None = None
        self._v21_settings: bytes | None = None
        self._mainboard_type: int | None = None
        self._last_power_on: bool | None = None
        self._last_fan_level: int | None = None
        self.settings_revision = 0
        self.attribute_revision = 0

    def set_device_sn(self, sn: str) -> None:
        """Set the device serial number (BLE MAC without colons, uppercased).

        Used as key2 for CBFF double-XOR encryption/decryption.
        """
        self._device_sn = sn

    def set_v21_mode(self, enabled: bool) -> None:
        """Enable or disable V2.1 encrypted mode.

        When enabled, all outgoing commands will be encrypted with double-XOR.
        This should be enabled when the heater sends AA77 (locked state).
        """
        self._v21_mode = enabled

    @property
    def v21_mode(self) -> bool:
        """Return True if V2.1 encrypted mode is enabled."""
        return self._v21_mode

    @property
    def supports_auto_start_stop(self) -> bool:
        """Return whether the last status exposes a writable auto-stop setting."""
        return self._v21_settings is not None and self._v21_settings[-1] != 0xFF

    def build_handshake(self, passkey: int) -> bytearray:
        """Build V2.1 handshake/authentication command.

        The handshake is required when the heater sends AA77 (locked state).
        The PIN is encoded as two bytes: [PIN % 100, PIN // 100].

        Args:
            passkey: 4-digit PIN code (0000-9999)

        Returns:
            Encrypted FEAA handshake packet
        """
        # PIN encoding: e.g., 1234 -> [34, 12]
        payload = bytes([passkey % 100, passkey // 100])
        packet = self._build_feaa(cmd_1=0x06, cmd_2=0x00, payload=payload)

        # Handshake is always encrypted in V2.1
        if self._device_sn:
            return self._encrypt_cbff(packet, self._device_sn)
        return packet

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build FEAA command packet for CBFF/Sunster heaters.

        Command mapping (FEAA protocol, @Xev btsnoop analysis):
        - cmd 0/1: Status request (cmd_1=0x00, cmd_2=0x00)
        - cmd 2: Set mode (cmd_1=0x01, cmd_2=0x01, payload=[mode, last_param, 0xFF, 0xFF])
        - cmd 3: Power on/off (cmd_1=0x01, cmd_2=0x01/0x00, payload=[last_mode, last_param, ...])
        - cmd 4: Set temperature (cmd_1=0x01, cmd_2=0x01, payload=[2, temp, 0xFF, 0xFF])
        - cmd 5: Set level (cmd_1=0x01, cmd_2=0x01, payload=[1, level, 0xFF, 0xFF])
        - cmd 10-21: Not implemented (FEAA uses cmd1=0x03 for settings)

        Power on/off and set_mode use _last_mode/_last_param from heater state
        instead of hardcoded defaults (@Xev, issue #45).

        All commands are encrypted with double-XOR when device_sn is available.
        """
        payload: bytes | bytearray

        # Status request
        if command in (0, 1):
            packet = self._build_feaa(cmd_1=0x00, cmd_2=0x00)

        # Power on/off (cmd 3: argument=1 for on, 0 for off)
        # @Xev (issue #45): FEAA uses last_mode/last_param, not hardcoded values
        elif command == 3:
            if argument == 1:
                # Power ON: resume with last known mode and param
                payload = bytes([self._last_mode, self._last_param, 0xFF, 0xFF])
                packet = self._build_feaa(cmd_1=0x01, cmd_2=0x01, payload=payload)
            else:
                # Power OFF: also sends last mode/param (@Xev btsnoop confirmation)
                payload = bytes([self._last_mode, self._last_param, 0xFF, 0xFF])
                packet = self._build_feaa(cmd_1=0x01, cmd_2=0x00, payload=payload)

        # Set temperature (cmd 4)
        elif command == 4:
            # mode=2 (temp), param=temp, time=0xFFFF
            payload = bytes([2, argument, 0xFF, 0xFF])
            packet = self._build_feaa(cmd_1=0x01, cmd_2=0x01, payload=payload)

        # Set level (cmd 5)
        elif command == 5:
            # Sunster adjusts run_param without leaving ventilation mode.
            mode = 3 if self._last_mode == self.FEAA_MODE_VENTILATION else 1
            payload = bytes([mode, argument, 0xFF, 0xFF])
            power = int(bool(self._last_power_on)) if mode == 3 else 1
            packet = self._build_feaa(cmd_1=0x01, cmd_2=power, payload=payload)

        # Set mode (cmd 2): 1=Level, 2=Temperature, 3=Ventilation, 4=Max Heat
        # @Xev (issue #45): use last known param for the target mode
        elif command == 2:
            if argument == 3:
                # The APK offers aMode only for these mainboard types. A mode
                # choice is only sent while the heater is already on.
                if self._mainboard_type not in (1, 11, 21) or not self._last_power_on:
                    raise ValueError("CBFF ventilation selection requires a supported, powered-on controller")
                param = self._last_fan_level or 1
                payload = bytes([3, param, 0xFF, 0xFF])
            elif argument == self.FEAA_MODE_MAX_HEAT:
                if (
                    self._mainboard_type not in CBFF_MAX_HEAT_MAINBOARD_TYPES
                    or not self._last_power_on
                    or self._last_run_param is None
                ):
                    raise ValueError("CBFF Max Heat selection requires a supported, powered-on controller")
                # The app changes only the mode for Max Heat and keeps the
                # raw run parameter from the last validated status.
                payload = bytes([self.FEAA_MODE_MAX_HEAT, self._last_run_param, 0xFF, 0xFF])
            elif argument == 1:
                # Switch to level mode — use last_param if we were in level, else default 5
                param = self._last_param if self._last_mode == self.FEAA_MODE_LEVEL else self._DEFAULT_PARAM
                payload = bytes([self.FEAA_MODE_LEVEL, param, 0xFF, 0xFF])
            else:
                # Switch to temperature mode — use last_param if we were in temp, else default 21
                param = self._last_param if self._last_mode == self.FEAA_MODE_TEMPERATURE else 21
                payload = bytes([self.FEAA_MODE_TEMPERATURE, param, 0xFF, 0xFF])
            power = int(bool(self._last_power_on)) if argument == 3 else 1
            packet = self._build_feaa(cmd_1=0x01, cmd_2=power, payload=payload)

        elif command == 18 and self.supports_auto_start_stop:
            settings = self._v21_settings
            assert settings is not None
            payload = bytearray(settings)
            payload[-1] = 1 if argument else 0
            packet = self._build_feaa(cmd_1=0x03, cmd_2=0x01, payload=payload)

        elif command in (14, 15, 16, 17, 19, 20, 21):
            # Sunster 03/01 is a read-modify-write of the last 13-byte settings
            # snapshot. Never invent defaults for fields we have not read.
            index = {19: 0, 15: 1, 20: 4, 14: 5, 16: 6, 17: 7, 21: 8}[command]
            settings = self._v21_settings
            if settings is None or (command != 20 and settings[index] == 0xFF):
                raise ValueError("FEAA setting unavailable until a supported status snapshot")
            if command == 17 and settings[index] in (20, 21):
                raise ValueError("FEAA field is RF433 state, not a pump-model setting")
            payload = bytearray(settings)
            if command in (15, 19) and payload[index] in (128, 129):
                payload[index] = 128 + int(bool(argument))
            else:
                payload[index] = argument & 0xFF
            packet = self._build_feaa(cmd_1=0x03, cmd_2=0x01, payload=payload)
        else:
            raise ValueError(f"Unsupported FEAA command: {command}")

        # Always encrypt when device_sn is available
        if self._device_sn:
            return self._encrypt_cbff(packet, self._device_sn)
        return packet

    @staticmethod
    def _build_feaa(cmd_1: int, cmd_2: int, payload: bytes | bytearray = b"") -> bytearray:
        """Build FEAA packet with checksum.

        Format: FEAA + version + pkg_num + length(2) + cmd_1 + cmd_2 + payload + checksum
        """
        # Base length: header(2) + version(1) + pkg_num(1) + length(2) + cmd_1(1) + cmd_2(1) = 8
        # Plus payload + checksum
        total_length = 8 + len(payload) + 1

        packet = bytearray(
            [
                0xFE,
                0xAA,  # Header
                0x00,  # version_num (0=heater)
                0x00,  # package_num
                total_length & 0xFF,  # length LSB
                (total_length >> 8) & 0xFF,  # length MSB
                cmd_1,  # command code
                cmd_2,  # command type
            ]
        )
        packet.extend(payload)

        # Checksum: sum of all bytes & 0xFF
        checksum = sum(packet) & 0xFF
        packet.append(checksum)

        return packet

    def _update_last_state(self, parsed: dict[str, Any], run_param: int) -> None:
        """Update _last_mode/_last_param from parsed heater status.

        This allows power on/off and mode switch commands to use the
        heater's actual last mode and param instead of hardcoded defaults.
        """
        self._mainboard_type = parsed.get("cbff_mainboard_type")
        self._last_power_on = bool(parsed["running_state"])
        mode = parsed.get("running_mode")
        if mode != RUNNING_MODE_MANUAL:
            self._last_run_param = run_param
        if mode == RUNNING_MODE_MAX_HEAT:
            self._last_mode = self.FEAA_MODE_MAX_HEAT
            self._last_param = run_param
        elif mode == RUNNING_MODE_LEVEL:
            self._last_mode = self.FEAA_MODE_LEVEL
            level = parsed.get("set_level")
            if level is not None:
                self._last_param = level
                self._last_fan_level = level
        elif mode == RUNNING_MODE_TEMPERATURE:
            self._last_mode = self.FEAA_MODE_TEMPERATURE
            temp = parsed.get("set_temp")
            if temp is not None:
                self._last_param = temp
        elif mode == RUNNING_MODE_VENTILATION:
            self._last_mode = self.FEAA_MODE_VENTILATION
            level = parsed.get("set_level")
            if level is not None:
                self._last_param = level
                self._last_fan_level = level

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        if len(data) < 46:
            return None

        # A decoded FEAA envelope takes precedence over the legacy header.
        envelope = self._decode_feaa_packet(data)
        if envelope is not None:
            if envelope[6:8] != bytes((0x80, 0)) and not self._is_feaa_run_reply(envelope):
                return None
            parsed = self._parse_cbff_fields(envelope)
            if self._is_data_suspect(parsed):
                return None
            if envelope is not data:
                parsed["_cbff_decrypted"] = True
            self._update_last_state(parsed, envelope[12])
            self._remember_v21_settings(envelope)
            return parsed

        # Validate the envelope before interpreting plausible-looking fields.
        raw_status = self._is_status_packet(data)
        decoded_status = False
        parsed = self._parse_cbff_fields(data)
        if raw_status and not self._is_data_suspect(parsed):
            self._update_last_state(parsed, data[12])
            self._remember_v21_settings(data)
            return parsed

        # Raw data looks wrong — try decryption if device_sn is available
        if self._device_sn:
            decrypted = self._decrypt_cbff(data, self._device_sn)
            decoded_status = self._is_status_packet(decrypted)
            parsed_dec = self._parse_cbff_fields(decrypted)
            if decoded_status and not self._is_data_suspect(parsed_dec):
                parsed_dec["_cbff_decrypted"] = True
                self._update_last_state(parsed_dec, decrypted[12])
                self._remember_v21_settings(decrypted)
                return parsed_dec

        if not raw_status and not decoded_status:
            return None
        # Neither raw nor decrypted data is physically plausible.
        parsed["_cbff_data_suspect"] = True
        for key in (
            "cab_temperature",
            "case_temperature",
            "supply_voltage",
            "altitude",
            "co_ppm",
            "heater_offset",
            "error_code",
            "running_step",
            "running_mode",
            "set_level",
            "set_temp",
            "temp_unit",
            "altitude_unit",
            "language",
            "tank_volume",
            "pump_type",
            "rf433_enabled",
            "backlight",
            "startup_temp_diff",
            "shutdown_temp_diff",
            "wifi_enabled",
            "auto_start_stop",
            "heater_mode",
            "remain_run_time",
            "hardware_version",
            "software_version",
            "pwr_onoff",
            "cbff_mainboard_type",
        ):
            parsed.pop(key, None)
        return parsed

    def _is_status_packet(self, data: bytearray) -> bool:
        """Accept legacy CBFF or an APK checksum-validated FEAA 80/00 report."""
        if len(data) < 46:
            return False
        return data[:2] == bytes((0xCB, 0xFF)) or (self._has_valid_feaa_packet(data) and data[6:8] == bytes((0x80, 0)))

    def is_feaa_frame(self, data: bytearray) -> bool:
        """Return True if raw or decrypted data is a valid FEAA packet."""
        if self._has_valid_feaa_packet(data):
            return True

        if self._device_sn:
            decrypted = self._decrypt_cbff(data, self._device_sn)
            return self._has_valid_feaa_packet(decrypted)

        return False

    def v21_handshake_result(self, data: bytearray) -> bool | None:
        """Return the APK-defined V2.1 handshake result, if this is one.

        Sunster V2.1 replies to the encrypted 06/00 handshake with
        86/00. Payload byte 0 is 01 only when the PIN is accepted.
        """
        packet = self._decode_feaa_packet(data)
        if packet is None or packet[6] != 0x86 or packet[7] != 0x00:
            return None
        return len(packet) > 8 and packet[8] == 0x01

    @staticmethod
    def _is_feaa_run_reply(packet: bytearray) -> bool:
        """Recognize Sunster V2.1 power and run-control reply opcodes."""
        return packet[6] == 0x81 and packet[7] in (0, 1, 2)

    def is_control_response(self, data: bytearray) -> bool:
        """Recognize a checksum/length-validated FEAA control/settings reply."""
        packet = self._decode_feaa_packet(data)
        return packet is not None and (self._is_feaa_run_reply(packet) or (packet[6] == 0x83 and packet[7] == 1))

    def is_control_ack_only(self, data: bytearray) -> bool:
        """Keep short run acknowledgements and settings replies out of telemetry."""
        packet = self._decode_feaa_packet(data)
        return packet is not None and (
            (self._is_feaa_run_reply(packet) and len(packet) < 46) or (packet[6] == 0x83 and packet[7] == 1)
        )

    def is_v21_status_response(self, data: bytearray) -> bool:
        """Return whether a packet is the V2.1 response to 00/00."""
        packet = self._decode_feaa_packet(data)
        return packet is not None and packet[6] == 0x80 and packet[7] == 0x00

    def matches_response(self, data: bytearray, command: int) -> bool:
        """Accept a real status or the acknowledgement for this command family."""
        packet = self._decode_feaa_packet(data)
        if packet is not None:
            if packet[6:8] == bytes((0x80, 0)):
                return len(packet) >= 46 and not self._is_data_suspect(self._parse_cbff_fields(packet))
            if command in (0, 1):
                return False
            expected = 0x83 if command in (14, 15, 16, 17, 18, 19, 20, 21) else 0x81
            if packet[6] != expected:
                return False
            if self._is_feaa_run_reply(packet):
                return len(packet) < 46 or not self._is_data_suspect(self._parse_cbff_fields(packet))
            return packet[7] == 1
        candidates = [data]
        if self._device_sn:
            candidates.append(self._decrypt_cbff(data, self._device_sn))
        return any(
            len(candidate) >= 46
            and candidate[:2] == bytes((0xCB, 0xFF))
            and not self._is_data_suspect(self._parse_cbff_fields(candidate))
            for candidate in candidates
        )

    def reports_powered_off(self, data: bytearray) -> bool:
        """Recognize a Sunster V2.1 status report with the controller off."""
        packet = self._decode_feaa_packet(data)
        # Sunster 2.2.000 maps run_state 1 to Off, except in ventilation.
        # State 5 is armed Standby and must still accept a shutdown request.
        return (
            packet is not None
            and len(packet) >= 46
            and packet[6:8] == bytes((0x80, 0))
            and packet[10] == 1
            and packet[11] in (self.FEAA_MODE_LEVEL, self.FEAA_MODE_TEMPERATURE)
            and packet[14] == 0
            and not self._is_data_suspect(self._parse_cbff_fields(packet))
        )

    def reports_ventilation(self, data: bytearray) -> bool:
        """Return whether this reply contains a ventilation status."""
        return self.reports_run_mode(data, self.FEAA_MODE_VENTILATION)

    def reports_run_mode(self, data: bytearray, mode: int) -> bool:
        """Require valid telemetry reporting the requested wire mode."""
        packet = self._decode_feaa_packet(data)
        if packet is not None:
            return (
                len(packet) >= 46
                and (packet[6:8] == bytes((0x80, 0)) or self._is_feaa_run_reply(packet))
                and packet[11] == mode
                and not self._is_data_suspect(self._parse_cbff_fields(packet))
            )
        candidates = [data]
        if self._device_sn:
            candidates.append(self._decrypt_cbff(data, self._device_sn))
        return any(
            self._is_status_packet(candidate)
            and candidate[11] == mode
            and not self._is_data_suspect(self._parse_cbff_fields(candidate))
            for candidate in candidates
        )

    def _decode_feaa_packet(self, data: bytearray) -> bytearray | None:
        """Return a validated raw FEAA packet from raw or encrypted input."""
        if self._has_valid_feaa_packet(data):
            return data
        if self._device_sn:
            decrypted = self._decrypt_cbff(data, self._device_sn)
            if self._has_valid_feaa_packet(decrypted):
                return decrypted
        return None

    def build_settings_query(self) -> bytearray:
        """Read current settings using the Sunster app's 03/00 request."""
        packet = self._build_feaa(cmd_1=0x03, cmd_2=0x00)
        return self._encrypt_cbff(packet, self._device_sn) if self._device_sn else packet

    def build_metadata_query(self) -> bytearray:
        """Read the app's 00/03 metadata, including supported languages."""
        packet = self._build_feaa(cmd_1=0x00, cmd_2=0x03)
        return self._encrypt_cbff(packet, self._device_sn) if self._device_sn else packet

    def parse_metadata_response(self, data: bytearray) -> dict[str, Any] | None:
        """Decode only a validated metadata response, never a status report."""
        packet = self._decode_feaa_packet(data)
        if packet is None or len(packet) < 25 or packet[6:8] != bytes((0x80, 0x03)):
            return None
        metadata = {"cbff_language_mask": int.from_bytes(packet[16:18], "little")}
        if len(packet) >= 29 and packet[27] in (1, 2):
            # AirHeaterBLE uses these max_gear enumerators for four/five levels.
            metadata["cbff_level_limit"] = packet[27] + 3
        return metadata

    def parse_settings_response(self, data: bytearray) -> dict[str, Any] | None:
        """Refresh settings from the full attribute replies handled by the app."""
        packet = self._decode_feaa_packet(data)
        if packet is None or len(packet) < 46 or packet[6] != 0x83 or packet[7] not in (0, 1, 2):
            return None
        parsed = self._parse_cbff_fields(packet)
        if self._is_data_suspect(parsed):
            return None
        self._remember_v21_settings(packet)
        if packet[7] == 0:
            self.attribute_revision += 1
        keys = (
            "language",
            "heater_offset",
            "tank_volume",
            "pump_type",
            "rf433_enabled",
            "backlight",
            "startup_temp_diff",
            "shutdown_temp_diff",
            "wifi_enabled",
            "auto_start_stop",
            "temp_unit",
            "altitude_unit",
            "supports_auto_start_stop",
            "supports_language",
            "supports_tank_volume",
            "supports_pump_type",
            "supports_backlight",
            "supports_startup_temp_diff",
            "supports_shutdown_temp_diff",
        )
        return {key: parsed[key] for key in keys}

    def build_v21_time_sync(self, now: datetime) -> bytearray | None:
        """Build the Sunster app's V2.1 03/01 settings time-sync packet.

        The app copies the current controller settings and replaces only the
        little-endian clock field with 60 * hour + minute + 0x8000.
        """
        if self._v21_settings is None:
            return None
        current_time = 60 * now.hour + now.minute + 0x8000
        payload = bytearray(self._v21_settings)
        payload[2] = current_time & 0xFF
        payload[3] = current_time >> 8
        # In clock-write form the APK reuses these setting slots for date.
        # Uint8Array truncates the year to its low byte.
        payload[4:8] = bytes((now.year & 0xFF, now.month, now.day, (now.weekday() + 1) % 7))
        packet = self._build_feaa(cmd_1=0x03, cmd_2=0x01, payload=payload)
        if self._device_sn:
            return self._encrypt_cbff(packet, self._device_sn)
        return packet

    def is_v21_settings_response(self, data: bytearray) -> bool:
        """Return whether a packet is the V2.1 response to a 03/01 write."""
        packet = self._decode_feaa_packet(data)
        return packet is not None and packet[6] == 0x83 and packet[7] == 0x01

    def _remember_v21_settings(self, data: bytearray) -> None:
        """Store the status fields the app echoes in a 03/01 settings write."""
        if len(data) < 43:
            return
        self.settings_revision += 1
        self._v21_settings = bytes(
            (
                self._v21_altitude_unit_setting(data[20]),
                self._v21_temp_unit_setting(data[17]),
                0,
                0,
                data[34],
                data[35],
                data[36],
                data[37],
                data[38],
                data[39],
                data[40],
                data[41],
                data[42],
            )
        )

    @staticmethod
    def _v21_temp_unit_setting(value: int) -> int:
        """Mirror the APK's temp-unit capability conversion for 03/01."""
        capability, unit = value >> 4, value & 0x0F
        if capability != 0x0F:
            return unit
        if unit == 0:
            return 128
        if unit == 1:
            return 129
        return 255

    @staticmethod
    def _v21_altitude_unit_setting(value: int) -> int:
        """Mirror the APK's altitude-unit capability conversion for 03/01."""
        capability, unit = value >> 4, value & 0x0F
        if capability != 0x0F:
            return unit
        if unit in (0, 2):
            return 128
        if unit in (1, 3):
            return 129
        return 255

    @staticmethod
    def _has_valid_feaa_packet(data: bytearray) -> bool:
        if len(data) < 9:
            return False

        header = (_u8_to_number(data[0]) << 8) | _u8_to_number(data[1])
        # AirHeaterBLE uses the same FEAA header for air conditioners, but
        # protocol version 0x0A has a different payload layout.
        if header != PROTOCOL_HEADER_FEAA or data[2] == 0x0A:
            return False

        packet_length = _u8_to_number(data[4]) | (_u8_to_number(data[5]) << 8)
        if packet_length != len(data):
            return False

        return (sum(data[:-1]) & 0xFF) == _u8_to_number(data[-1])

    @staticmethod
    def _is_data_suspect(parsed: dict[str, Any]) -> bool:
        """Check if parsed CBFF data has physically impossible values."""
        voltage = parsed.get("supply_voltage", 0)
        cab_temp = parsed.get("cab_temperature", 0)
        return bool(voltage > 100 or voltage < 0 or abs(cab_temp) > 500)

    @staticmethod
    def _encrypt_cbff(data: bytearray, device_sn: str) -> bytearray:
        """Encrypt CBFF data using double-XOR (key1 + key2).

        This is symmetric with decryption (XOR is its own inverse).

        key1 = "passwordA2409PW" (15 bytes, hardcoded in Sunster app)
        key2 = device_sn.upper() (BLE MAC without colons)
        """
        key1 = bytearray(SUNSTER_V21_KEY)
        key2 = bytearray(device_sn.upper().encode("ascii"))
        out = bytearray(data)

        j = 0
        for i in range(len(out)):
            out[i] ^= key1[j]
            j = (j + 1) % len(key1)

        j = 0
        for i in range(len(out)):
            out[i] ^= key2[j]
            j = (j + 1) % len(key2)

        return out

    @staticmethod
    def _decrypt_cbff(data: bytearray, device_sn: str) -> bytearray:
        """Decrypt CBFF data using double-XOR (key1 + key2).

        Same algorithm as encrypt (XOR is symmetric).
        key1 = "passwordA2409PW" (15 bytes, hardcoded in Sunster app)
        key2 = device_sn.upper() (BLE MAC without colons)
        """
        return ProtocolCBFF._encrypt_cbff(data, device_sn)

    @staticmethod
    def _parse_cbff_fields(data: bytearray) -> dict[str, Any]:
        """Parse CBFF byte fields into a dict."""
        parsed: dict[str, Any] = {
            "connected": True,
            **dict.fromkeys(
                (
                    "language",
                    "tank_volume",
                    "pump_type",
                    "rf433_enabled",
                    "hardware_version",
                    "software_version",
                    "backlight",
                    "startup_temp_diff",
                    "shutdown_temp_diff",
                    "wifi_enabled",
                    "auto_start_stop",
                )
            ),
        }

        # Byte 2: protocol_version (stored for diagnostics)
        parsed["cbff_protocol_version"] = _u8_to_number(data[2])

        # Sunster V2.1 mainboard_type selects available operating modes.
        parsed["cbff_mainboard_type"] = _u8_to_number(data[8])

        # Byte 10: run_state (2/5/6 = ON)
        parsed["running_state"] = 1 if _u8_to_number(data[10]) in CBFF_RUN_STATE_ON else 0

        # Byte 14: run_step
        parsed["running_step"] = _u8_to_number(data[14])

        # Byte 11: run_mode (1=Level, 2=Temperature, 3=Ventilation, 4=Max Heat)
        run_mode = _u8_to_number(data[11])
        if run_mode == 1:
            parsed["running_mode"] = RUNNING_MODE_LEVEL
        elif run_mode == 2:
            parsed["running_mode"] = RUNNING_MODE_TEMPERATURE
        elif run_mode == 3:
            parsed["running_mode"] = RUNNING_MODE_VENTILATION
        elif run_mode == 4:
            parsed["running_mode"] = RUNNING_MODE_MAX_HEAT
        else:
            parsed["running_mode"] = RUNNING_MODE_MANUAL

        # Byte 12: run_param
        run_param = _u8_to_number(data[12])
        if parsed["running_mode"] in (RUNNING_MODE_LEVEL, RUNNING_MODE_VENTILATION):
            parsed["set_level"] = max(1, min(10, run_param))
        elif parsed["running_mode"] == RUNNING_MODE_TEMPERATURE:
            parsed["set_temp"] = run_param
            # Byte 13: now_gear (current gear in temp mode)
            parsed["set_level"] = max(1, min(10, _u8_to_number(data[13])))
        elif parsed["running_mode"] == RUNNING_MODE_MAX_HEAT:
            # Max Heat has no adjustable target. Keep the current gear for
            # telemetry and fuel estimation when the controller reports it.
            parsed["set_temp"] = None
            gear = _u8_to_number(data[13])
            parsed["set_level"] = gear if 1 <= gear <= 10 else None
        else:
            parsed["set_temp"] = run_param

        # Byte 15: fault_display
        display = _u8_to_number(data[15])
        fault = _u8_to_number(data[16])
        parsed["error_display_raw"] = display
        parsed["error_detail_raw"] = fault
        parsed["error_code"] = display & 0x3F
        parsed["error_family"] = ("XMZ", "TY", "DD1", "DD2")[display >> 6]
        if fault >= 128:
            parsed["error_code"] = display
            parsed["error_family"] = {128: "XMZ", 129: "TY", 130: "JW"}.get(fault, "unknown")

        # Byte 17: temp_unit (lower nibble)
        parsed["temp_unit"] = _u8_to_number(data[17]) & 0x0F

        # Bytes 18-19: cabin temperature (int16 LE)
        cab = data[18] | (data[19] << 8)
        if cab >= 32768:
            cab -= 65536
        parsed["cab_temperature"] = float(cab)

        # Byte 20: altitude_unit (lower nibble)
        parsed["altitude_unit"] = _u8_to_number(data[20]) & 0x0F

        # Bytes 21-22: altitude (uint16 LE, /10)
        parsed["altitude"] = (data[21] | (data[22] << 8)) / (1.0 if data[2] == 1 else 10.0)

        # Bytes 23-24: voltage (uint16 LE, /10)
        parsed["supply_voltage"] = (data[23] | (data[24] << 8)) / 10.0

        # Bytes 25-26: case temperature (int16 LE, /10)
        case = data[25] | (data[26] << 8)
        if case >= 32768:
            case -= 65536
        parsed["case_temperature"] = case / 10.0

        # Bytes 27-28: CO sensor (uint16 LE, /10)
        co_ppm = (data[27] | (data[28] << 8)) / 10.0
        parsed["co_ppm"] = co_ppm if co_ppm < 6553 else None
        parsed["supports_co_sensor"] = co_ppm < 6553

        # Byte 34: temp_comp (int8)
        temp_comp = data[34]
        parsed["heater_offset"] = (temp_comp - 256) if temp_comp > 127 else temp_comp

        # Byte 35: language
        lang = _u8_to_number(data[35])
        parsed["supports_language"] = lang != 255
        if lang != 255:
            parsed["language"] = lang

        # Byte 36: tank volume index
        tank = _u8_to_number(data[36])
        parsed["supports_tank_volume"] = tank != 255
        if tank != 255:
            parsed["tank_volume"] = tank

        # Byte 37: pump_model / RF433
        pump = _u8_to_number(data[37])
        parsed["supports_pump_type"] = pump not in (20, 21, 255)
        if pump != 255:
            if pump == 20:
                parsed["rf433_enabled"] = False
                parsed["pump_type"] = None
            elif pump == 21:
                parsed["rf433_enabled"] = True
                parsed["pump_type"] = None
            else:
                parsed["pump_type"] = pump
                parsed["rf433_enabled"] = None

        # Byte 29: pwr_onoff
        parsed["pwr_onoff"] = _u8_to_number(data[29])

        # Bytes 30-31: hardware_version (uint16 LE)
        hw_ver = data[30] | (data[31] << 8)
        if hw_ver != 0:
            parsed["hardware_version"] = hw_ver

        # Bytes 32-33: software_version (uint16 LE)
        sw_ver = data[32] | (data[33] << 8)
        if sw_ver != 0:
            parsed["software_version"] = sw_ver

        # Byte 38: back_light (255=not available)
        backlight = _u8_to_number(data[38])
        parsed["supports_backlight"] = backlight != 255
        if backlight != 255:
            parsed["backlight"] = backlight

        # Byte 39: startup_temp_difference (255=not available)
        startup_diff = _u8_to_number(data[39])
        parsed["supports_startup_temp_diff"] = startup_diff != 255
        if startup_diff != 255:
            parsed["startup_temp_diff"] = startup_diff

        # Byte 40: shutdown_temp_difference (255=not available)
        shutdown_diff = _u8_to_number(data[40])
        parsed["supports_shutdown_temp_diff"] = shutdown_diff != 255
        if shutdown_diff != 255:
            parsed["shutdown_temp_diff"] = shutdown_diff

        # Byte 41: wifi (255=not available)
        wifi = _u8_to_number(data[41])
        if wifi != 255:
            parsed["wifi_enabled"] = wifi == 1

        # Byte 42: auto start/stop (255=not supported)
        auto_start_stop = _u8_to_number(data[42])
        parsed["supports_auto_start_stop"] = (
            False if auto_start_stop == 255 else True if auto_start_stop in (0, 1) else None
        )
        if auto_start_stop in (0, 1):
            parsed["auto_start_stop"] = auto_start_stop == 1

        # Byte 43: heater_mode
        parsed["heater_mode"] = _u8_to_number(data[43])

        # Bytes 44-45: remain_run_time (uint16 LE, 65535=not available)
        if len(data) >= 47:
            remain = data[44] | (data[45] << 8)
            if remain != 65535:
                parsed["remain_run_time"] = remain

        return parsed


class ProtocolHcalory(HeaterProtocol):
    """Hcalory MVP1/MVP2 protocol (mode=7).

    Used by Hcalory HBU1S and similar heaters.
    Completely different packet structure from AA55/ABBA/CBFF.

    MVP1: Service UUID 0000FFF0-..., older models
    MVP2: Service UUID 0000BD39-..., newer models (e.g., HBU1S)

    Protocol reverse-engineered by @Xev from Hcalory APK.
    """

    protocol_mode = 7
    name = "Hcalory"
    needs_calibration = True
    needs_post_status = True

    def __init__(self) -> None:
        """Initialize Hcalory protocol handler."""
        self._bd39_transport: bool = True
        self._is_mvp2: bool = True  # Default to MVP2, can be set by coordinator
        self._password_sent: bool = False  # Track if MVP2 password handshake was sent
        self._custom_query_dt: datetime | None = None  # Custom timestamp for time sync
        self._uses_fahrenheit: bool = False  # Set by coordinator from parsed temp_unit

    def set_mvp_version(self, is_mvp2: bool) -> None:
        """Set MVP version (MVP1 vs MVP2) based on service UUID detection."""
        self._is_mvp2 = is_mvp2
        self._password_sent = False  # Reset password state on version change

    def set_transport(self, *, bd39: bool) -> None:
        """Select the APK's GATT-dependent clock layout."""
        self._bd39_transport = bd39

    def reset_password_state(self) -> None:
        """Reset password handshake state (call on reconnect)."""
        self._password_sent = False

    @property
    def needs_password_handshake(self) -> bool:
        """Check if MVP2 password handshake is needed."""
        return self._is_mvp2 and not self._password_sent

    def mark_password_sent(self) -> None:
        """Mark password handshake as completed."""
        self._password_sent = True

    def set_query_timestamp(self, dt: datetime | None) -> None:
        """Set custom timestamp for next query command (time sync).

        Used by coordinator to sync heater time with Home Assistant local time.
        If None, _build_mvp2_query_cmd() will use current system time.
        """
        self._custom_query_dt = dt

    @staticmethod
    def build_fuel_query() -> bytearray:
        """Hcalory3.3.1 q2/h.h: read current-session DPID14 statistics."""
        packet = bytearray.fromhex("00020001000100061400000100")
        packet.append(sum(packet[8:]) & 255)
        return packet

    @staticmethod
    def parse_fuel_response(data: bytes | bytearray) -> dict[str, int] | None:
        """Decode q2/h.H, retaining exact centilitres instead of float counters."""
        if len(data) < 19 or data[8] != 0x14 or sum(data[8:-1]) & 255 != data[-1]:
            return None
        return {
            "session_runtime_minutes": int.from_bytes(data[12:15], "big"),
            "session_fuel_centilitres": int.from_bytes(data[15:17], "big") * 100 + data[17],
        }

    @staticmethod
    def parse_password_response(data: bytes | bytearray) -> bool | None:
        """Validate the APK 0003/0B0C auth response separately from telemetry."""
        if (
            len(data) != 19
            or data[:2] != bytes((0, 3))
            or data[7:9] != bytes((0x0B, 0x0C))
            or data[11] != 6
            or sum(data[8:-1]) & 255 != data[-1]
        ):
            return None
        return data[17] == 1

    def parse(self, data: bytearray) -> dict[str, Any] | None:
        """Parse Hcalory response data.

        MVP2 Byte mapping (reverse-engineered by @Xev, issue #34):
        - Byte 18: Altitude mode (0-2)
        - Byte 20: Complete state byte (high nibble=status, low nibble=running_step)
        - Byte 21: Set mode (0=Off, 1=Temperature, 2=Level, 3=Ventilation)
        - Byte 22: Set value (temperature or gear level)
        - Byte 23: Auto start/stop (1=on, 2=off per @Xev's dumps)
        - Bytes 24-25: Voltage (uint16 LE, /10)
        - Bytes 27-28: Shell/Case temperature (sign/magnitude BE, /10, unit from byte 37) [beta.26]
        - Bytes 30-31: Ambient/Cabin temperature (sign/magnitude BE, /10, unit from byte 37) [beta.26]
        - Byte 37: Temperature unit (0=C, 1=F)

        Status byte (byte 20) parsing:
        - High nibble (bits 4-7): Running status (0x0=Off, 0x4=Turning Off, 0x8=Heating, 0xC=Ventilation, 0xF=Error)
        - Low nibble (bits 0-3): Running step (0x0=Inactive, 0x1=Fan, 0x3=Ignition, 0x5=Running, 0x7=Standby)
        """
        # Minimum length: 38 bytes for MVP2
        if len(data) < 38 or data[8] != 0x03:
            return None
        # p2/e0.c validates the checksum before q2/h.D handles DPID03.
        if sum(data[8:-1]) & 0xFF != data[-1]:
            return None

        parsed: dict[str, Any] = {"connected": True}
        # Hcalory 3.3.1 q2/h.D reads this word; the app checks the model
        # before interpreting it as a CO reading.
        parsed["hcalory_co_ppm_raw"] = int.from_bytes(data[12:14], "big")

        try:
            # Import MVP2 constants
            from .const import (
                HCALORY_MODE_LEVEL,
                HCALORY_MODE_TEMPERATURE,
                HCALORY_MODE_VENTILATION,
                HCALORY_RUNNING_STATUS_ERROR,
                HCALORY_RUNNING_STATUS_OFF,
                HCALORY_RUNNING_STATUS_TURNING_OFF,
                HCALORY_RUNNING_STEP_COOLDOWN,
                HCALORY_RUNNING_STEP_FAN,
                HCALORY_RUNNING_STEP_IGNITION,
                HCALORY_RUNNING_STEP_INACTIVE,
                HCALORY_RUNNING_STEP_RUNNING,
                HCALORY_RUNNING_STEP_STANDBY,
            )

            # Byte 20: Complete state byte (status in high nibble, running_step in low nibble)
            complete_state_byte = _u8_to_number(data[20])
            status = (complete_state_byte & 0xF0) >> 4  # High nibble
            running_step_raw = complete_state_byte & 0x0F  # Low nibble

            # Synthetic COOLDOWN state: when status is TURNING_OFF, set running_step to COOLDOWN
            if status == HCALORY_RUNNING_STATUS_TURNING_OFF:
                running_step = HCALORY_RUNNING_STEP_COOLDOWN
            else:
                running_step = running_step_raw

            # Store raw values for diagnostics
            parsed["hcalory_status"] = status
            parsed["hcalory_running_step"] = running_step

            # Map status to running_state (0=off, 1=on)
            if status in (HCALORY_RUNNING_STATUS_OFF, HCALORY_RUNNING_STATUS_ERROR):
                parsed["running_state"] = 0
            else:
                parsed["running_state"] = 1

            # Map running_step to standard running_step
            # MVP2 steps: 0x0=Inactive, 0x1=Fan, 0x3=Ignition, 0x4=Cooldown, 0x5=Running, 0x7=Standby
            # Standard steps: 0=Standby, 1=Self-test, 2=Ignition, 3=Running, 4=Cooldown, 6=Ventilation
            step_mapping = {
                HCALORY_RUNNING_STEP_INACTIVE: 0,  # Standby
                HCALORY_RUNNING_STEP_FAN: 6,  # Ventilation/Fan
                HCALORY_RUNNING_STEP_IGNITION: 2,  # Ignition
                HCALORY_RUNNING_STEP_COOLDOWN: 4,  # Cooldown
                HCALORY_RUNNING_STEP_RUNNING: 3,  # Running
                HCALORY_RUNNING_STEP_STANDBY: 0,  # Standby
            }
            parsed["running_step"] = step_mapping.get(running_step, running_step)

            # Byte 21: Set mode (0=Off, 1=Temperature, 2=Level, 3=Ventilation)
            set_mode = _u8_to_number(data[21])
            parsed["hcalory_set_mode"] = set_mode

            # Map set_mode to running_mode
            if set_mode == HCALORY_MODE_TEMPERATURE:
                parsed["running_mode"] = RUNNING_MODE_TEMPERATURE
            elif set_mode == HCALORY_MODE_LEVEL:
                parsed["running_mode"] = RUNNING_MODE_LEVEL
            elif set_mode == HCALORY_MODE_VENTILATION:
                parsed["running_mode"] = RUNNING_MODE_MANUAL  # Fan-only
            else:
                parsed["running_mode"] = RUNNING_MODE_MANUAL

            # Byte 22: Set value (temperature or gear) - BUT can be None when heater is OFF
            set_value_raw = _u8_to_number(data[22])

            # Critical: set_value is None when heater is OFF, TURNING_OFF, or ERROR (@Xev's discovery)
            if complete_state_byte == HCALORY_RUNNING_STATUS_OFF or status in (
                HCALORY_RUNNING_STATUS_TURNING_OFF,
                HCALORY_RUNNING_STATUS_ERROR,
            ):
                # Heater is OFF - don't parse set_value (coordinator must remember last value)
                parsed["hcalory_set_value_none"] = True
            else:
                # Heater is ON - parse set_value based on mode
                if parsed.get("running_mode") == RUNNING_MODE_TEMPERATURE:
                    # Beta.28 fix: Don't clamp here! Value may be in Fahrenheit (46-97°F).
                    # Coordinator will convert F→C if needed, then clamp to 8-36°C.
                    parsed["set_temp"] = set_value_raw
                else:
                    # Beta.36: Hcalory uses 1-10 gear levels directly (no mapping, @Xev issue #46)
                    hcalory_level = max(HCALORY_MIN_LEVEL, min(HCALORY_MAX_LEVEL, set_value_raw))
                    parsed["set_level"] = hcalory_level

            # Byte 23: Auto start/stop (@Xev note 2026-02-19: was swapped, now fixed)
            # 1 = enabled, 2 = disabled (corrected from initial analysis)
            auto_byte = _u8_to_number(data[23])
            parsed["auto_start_stop"] = auto_byte == 1  # 1 = enabled (fixed swap)

            # Bytes 24-25: Voltage (uint16 BE, /10) - fixed beta.28 per @Xev
            voltage_raw = (_u8_to_number(data[24]) << 8) | _u8_to_number(data[25])
            parsed["supply_voltage"] = voltage_raw / 10.0

            # APK q2/h.D: sign at 26, magnitude at 27-28; preserve tenths.
            case_temp_raw = (_u8_to_number(data[27]) << 8) | _u8_to_number(data[28])
            parsed["case_temperature"] = (-1 if data[26] == 1 else 1) * case_temp_raw / 10.0

            # APK q2/h.D: sign at 29, magnitude at 30-31; preserve tenths.
            ambient_raw = (_u8_to_number(data[30]) << 8) | _u8_to_number(data[31])
            parsed["cab_temperature"] = (-1 if data[29] == 1 else 1) * ambient_raw / 10.0

            # Byte 18: Altitude mode
            if len(data) > 18:
                parsed["high_altitude"] = _u8_to_number(data[18])

            # Byte 37: Temperature unit (0=C, 1=F)
            parsed["temp_unit"] = _u8_to_number(data[37]) if len(data) > 38 else 0

            # Error handling: when status == ERROR (0xF), byte 22 contains error code
            if status == HCALORY_RUNNING_STATUS_ERROR:
                parsed["error_code"] = set_value_raw
            else:
                parsed["error_code"] = 0

        except (ValueError, IndexError) as e:
            # Parse error - return minimal data
            parsed["_hcalory_parse_error"] = True
            parsed["_parse_error_msg"] = str(e)

        return parsed

    @staticmethod
    def _map_hcalory_to_standard_level(hcalory_level: int) -> int:
        """Map Hcalory 1-6 gear to standard 1-10 level.

        Hcalory: 1, 2, 3, 4, 5, 6
        Standard: 2, 4, 5, 6, 8, 10
        """
        mapping = {1: 2, 2: 4, 3: 5, 4: 6, 5: 8, 6: 10}
        return mapping.get(hcalory_level, max(1, min(10, hcalory_level * 2)))

    @staticmethod
    def _map_standard_to_hcalory_level(standard_level: int) -> int:
        """Map standard 1-10 level to Hcalory 1-6 gear.

        Standard: 1-2->1, 3-4->2, 5->3, 6->4, 7-8->5, 9-10->6
        """
        if standard_level <= 2:
            return 1
        elif standard_level <= 4:
            return 2
        elif standard_level == 5:
            return 3
        elif standard_level == 6:
            return 4
        elif standard_level <= 8:
            return 5
        else:
            return 6

    def build_command(self, command: int, argument: int, passkey: int) -> bytearray:
        """Build Hcalory command packet.

        Command mapping from standard Vevor commands:
        - 0, 1: Status query
        - 2: Set mode (Temperature=2, Level=1)
        - 3: Power on/off
        - 4: Set temperature
        - 5: Set gear level
        - 14: Set altitude
        - 15: Set temp unit (Celsius/Fahrenheit)

        MVP1 vs MVP2 differences:
        - MVP1: Uses dpID 0E04 for query with 9-byte payload
        - MVP2: Uses dpID 0A0A for query with timestamp payload
        """
        # Status request - different for MVP1 vs MVP2
        if command in (0, 1):
            if self._is_mvp2:
                # MVP2: Use 0A0A with timestamp
                return self._build_mvp2_query_cmd()
            else:
                # MVP1: Use 0E04 with query byte
                return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_QUERY]))

        # Set mode (cmd 2) - Temperature=2, Level=1
        # @Xev btsnoop analysis (issue #43): mode switch uses CMD_POWER, not CMD_SET_MODE
        if command == 2:
            # argument: 1=Level mode, 2=Temperature mode
            from .const import HCALORY_POWER_MODE_LEVEL, HCALORY_POWER_MODE_TEMP

            mode_value = HCALORY_POWER_MODE_TEMP if argument == 2 else HCALORY_POWER_MODE_LEVEL
            return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, mode_value]))

        # Power on/off (cmd 3)
        if command == 3:
            power_arg = HCALORY_POWER_ON if argument == 1 else HCALORY_POWER_OFF
            return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, power_arg]))

        # Set temperature (cmd 4)
        # Beta.41 fix: Use Hcalory-specific limits (0-40°C / 32-104°F)
        # and respect heater's native temperature unit
        if command == 4:
            if self._uses_fahrenheit:
                temp = max(HCALORY_MIN_TEMP_FAHRENHEIT, min(HCALORY_MAX_TEMP_FAHRENHEIT, argument))
                unit_byte = 0x01  # Fahrenheit
            else:
                temp = max(HCALORY_MIN_TEMP_CELSIUS, min(HCALORY_MAX_TEMP_CELSIUS, argument))
                unit_byte = 0x00  # Celsius
            return self._build_hcalory_cmd(HCALORY_CMD_SET_TEMP, bytes([temp, unit_byte]))

        # Set level (cmd 5)
        if command == 5:
            # Beta.36: Use level 1-10 directly, no mapping (@Xev issue #46)
            level = max(HCALORY_MIN_LEVEL, min(HCALORY_MAX_LEVEL, argument))
            return self._build_hcalory_cmd(HCALORY_CMD_SET_GEAR, bytes([level]))

        # Set auto start/stop — toggle command (@Xev, issue #43)
        # Auto start/stop is a TOGGLE (0x05), not separate ON/OFF values
        # cmd 18 = coordinator standard, cmd 22 = legacy/custom
        if command in (18, 22):
            return self._build_hcalory_cmd(
                HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_AUTO_TOGGLE])
            )

        # Set temperature unit (cmd 15)
        if command == 15:
            temp_unit_arg = HCALORY_POWER_FAHRENHEIT if argument == 1 else HCALORY_POWER_CELSIUS
            return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, temp_unit_arg]))

        # Time sync (cmd 10) - MVP2 uses query command with timestamp to sync time
        # The query packet (dpID 0x0A0A) contains HH:MM:SS:DOW which the heater uses to sync
        if command == 10:
            if self._is_mvp2:
                # MVP2: Send query with current timestamp (heater syncs from it)
                return self._build_mvp2_query_cmd()
            else:
                # MVP1: Fallback to query (MVP1 may not support explicit time sync)
                return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_QUERY]))

        # Toggle altitude mode (cmd 9) - MVP2 only (@Xev, issue #34)
        # Cycles through: OFF(0) → MODE_1(1) → MODE_2(2) → OFF(0)
        # Payload: 0x04 0x00 0x00 0x09 [8 zeros] 0x09
        if command == 9:
            # Use dpID 0x0E04 with special payload ending in 0x09 (toggle command)
            return self._build_hcalory_cmd(
                HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_ALTITUDE_TOGGLE_CMD])
            )

        # Set altitude (cmd 14)
        if command == 14:
            # argument is altitude in meters
            sign = 0x00 if argument >= 0 else 0x01
            alt_abs = abs(argument)
            unit = 0x00  # Meters
            return self._build_hcalory_cmd(
                HCALORY_CMD_SET_ALTITUDE, bytes([sign, (alt_abs >> 8) & 0xFF, alt_abs & 0xFF, unit])
            )

        # Default: status query
        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_QUERY]))

    @staticmethod
    def _build_hcalory_cmd(cmd_type: int, payload: bytes) -> bytearray:
        """Build Hcalory command packet with checksum.

        Format (based on @Xev's analysis, issue #34):
        - Bytes 0-7: Header (00 02 00 01 00 01 00 XX)
          - Bytes 0-1: Protocol ID (00 02)
          - Bytes 2-3: Reserved (00 01)
          - Bytes 4-5: Flags (00 01 = expects response)
          - Bytes 6-7: Command type high byte (00 XX)
        - Bytes 8+: Payload for checksum calculation:
          - Byte 8: Command type low byte (YY)
          - Bytes 9-10: Padding (00 00)
          - Byte 11: Payload length
          - Bytes 12+: Actual payload data
        - Last byte: Checksum = sum(bytes 8 onwards) & 0xFF

        Example - Set Temperature to 20:
          00 02 00 01 00 01 00 07 | 06 00 00 02 14 00 | 1C
          Header (0-7)            | Payload (8-13)    | Checksum=28
        """
        cmd_hi = (cmd_type >> 8) & 0xFF
        cmd_lo = cmd_type & 0xFF
        payload_len = len(payload)

        # Build header (bytes 0-7)
        packet = bytearray(
            [
                0x00,
                0x02,  # Protocol ID (bytes 0-1)
                0x00,
                0x01,  # Reserved (bytes 2-3)
                0x00,
                0x01,  # Flags (bytes 4-5)
                0x00,
                cmd_hi,  # Command high (bytes 6-7)
            ]
        )

        # Build payload for checksum calculation (bytes 8+)
        payload_for_checksum = bytearray(
            [
                cmd_lo,  # Command low (byte 8)
                0x00,
                0x00,  # Padding (bytes 9-10)
                payload_len,  # Payload length (byte 11)
            ]
        )
        payload_for_checksum.extend(payload)

        packet.extend(payload_for_checksum)

        # Calculate checksum on payload portion only (bytes 8 onwards)
        checksum = sum(payload_for_checksum) & 0xFF
        packet.append(checksum)

        return packet

    @staticmethod
    def _to_bcd(num: int) -> int:
        """Convert a decimal number (0-99) to a single BCD byte."""
        return ((num // 10) << 4) | (num % 10)

    def _build_mvp2_query_cmd(self) -> bytearray:
        """Build MVP2 query state command with timestamp.

        MVP2 uses dpID 0A0A with timestamp payload (@Xev's analysis, issue #34):
        Template: 00 02 00 01 00 01 00 0A 0A 00 00 05 [HH MM SS DOW] 00 + checksum

        Timestamp is 4 bytes (NOT BCD): hour, minute, second, isoweekday (1-7)
        """
        # Use custom timestamp if set (for time sync), otherwise current time
        now = self._custom_query_dt if self._custom_query_dt is not None else datetime.now()
        if now.tzinfo is None:
            now = now.astimezone()
        # @Xev: timestamp is NOT BCD encoded, just raw bytes + isoweekday()
        timestamp = bytes(
            [
                now.hour,
                now.minute,
                now.second,
                now.isoweekday(),  # 1=Monday, 7=Sunday
            ]
        )

        if not self._bd39_transport:
            from datetime import timedelta

            shifted_epoch = int(now.timestamp()) + int((now.utcoffset() or timedelta()).total_seconds())
            timestamp = (shifted_epoch & 0xFFFFFFFF).to_bytes(4, "big")

        # Build packet: header + dpID 0A0A + payload length (5) + timestamp + 00
        packet = bytearray(
            [
                0x00,
                0x02,  # Protocol ID
                0x00,
                0x01,  # Reserved
                0x00,
                0x01,  # Flags (expects response)
                0x00,
                0x0A,
                0x0A,
                0x00,  # dpID 0A0A
                0x00,
                0x05,  # Payload length = 5
            ]
        )

        # Add timestamp (4 bytes: HH MM SS DOW) + trailing 00
        packet.extend(timestamp)
        packet.append(0x00)

        # MVP2 uses the same command/payload checksum window as _build_hcalory_cmd.
        checksum = sum(packet[8:]) & 0xFF
        packet.append(checksum)

        return packet

    def build_password_handshake(self, passkey: int = 1234) -> bytearray:
        """Build MVP2 password handshake command.

        MVP2 requires password authentication before accepting commands.
        dpID 0A0C with payload: 05 01 [D1] [D2] [D3] [D4]

        Password encoding: each digit as separate byte with leading zero
        Example: "1234" -> 01 02 03 04

        Args:
            passkey: 4-digit PIN code (default 1234)

        Returns:
            Password handshake command packet
        """
        # Extract individual digits from passkey
        digits: list[int] = []
        pk = passkey
        for _ in range(4):
            digits.insert(0, pk % 10)
            pk //= 10

        # Build packet according to @Xev's analysis (issue #34)
        # Correct structure for PIN=0: 00 02 00 01 00 01 00 0A 0C 00 00 05 01 00 00 00 00 12
        # Header (bytes 0-7): 00 02 00 01 00 01 00 0A
        # Payload for checksum (bytes 8-16): 0C 00 00 05 01 D1 D2 D3 D4
        # Checksum (byte 17): sum(bytes 8-16) & 0xFF

        packet = bytearray(
            [
                0x00,
                0x02,  # Protocol ID (bytes 0-1)
                0x00,
                0x01,  # Reserved (bytes 2-3)
                0x00,
                0x01,  # Flags (bytes 4-5)
                0x00,
                0x0A,  # Command 0A (bytes 6-7)
            ]
        )

        # Payload for checksum calculation starts here (byte 8)
        # Structure: 0C 00 00 05 01 D1 D2 D3 D4
        payload_for_checksum = bytearray(
            [
                0x0C,
                0x00,
                0x00,  # dpID continuation + padding
                0x05,  # Payload type/length indicator
                0x01,  # Fixed byte
            ]
        )
        payload_for_checksum.extend(digits)  # Add 4 PIN digits

        packet.extend(payload_for_checksum)

        # Calculate checksum on bytes 8 onwards
        checksum = sum(payload_for_checksum) & 0xFF
        packet.append(checksum)

        return packet

    # -------------------------
    # Convenience command builders (@Xev's improvements from issue #34)
    # -------------------------

    def set_temperature_celsius(self, temp: int) -> bytearray:
        """Set temperature in Celsius mode.

        Args:
            temp: Temperature in Celsius (0-40 for Hcalory)

        Returns:
            Command packet to set temperature
        """
        temp_clamped = max(HCALORY_MIN_TEMP_CELSIUS, min(HCALORY_MAX_TEMP_CELSIUS, temp))
        # Use CMD_SET_TEMP (0x0706) with [temp, unit=0]
        from .const import HCALORY_CMD_SET_TEMP

        return self._build_hcalory_cmd(
            HCALORY_CMD_SET_TEMP,
            bytes([temp_clamped, 0x00]),  # temp, unit=Celsius
        )

    def set_temperature_fahrenheit(self, temp_f: int) -> bytearray:
        """Set temperature in Fahrenheit mode.

        Args:
            temp_f: Temperature in Fahrenheit

        Returns:
            Command packet to set temperature
        """
        from .const import HCALORY_CMD_SET_TEMP

        return self._build_hcalory_cmd(
            HCALORY_CMD_SET_TEMP,
            bytes([temp_f, 0x01]),  # temp, unit=Fahrenheit
        )

    def set_level_mode(self) -> bytearray:
        """Switch to Level/Gear mode.

        @Xev identified (issue #34, 2026-02-19) that the command is likely:
        00 02 00 01 00 01 00 0e 04 00 00 09 00 00 00 00 00 00 00 00 07 14
        Which translates to: dpID 0x0E04 with payload [00 00 00 00 00 00 00 00 07]

        Testing needed to confirm if this works better than CMD_SET_MODE approach.

        Returns:
            Command packet to switch to level mode
        """
        from .const import HCALORY_CMD_POWER, HCALORY_POWER_MODE_LEVEL

        # @Xev btsnoop analysis (issue #43): 0x07=Level, 0x06=Temp
        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_MODE_LEVEL]))

    def set_temperature_mode(self) -> bytearray:
        """Switch to Temperature mode.

        Returns:
            Command packet to switch to temperature mode
        """
        from .const import HCALORY_CMD_POWER, HCALORY_POWER_MODE_TEMP

        # @Xev btsnoop analysis (issue #43): 0x07=Level, 0x06=Temp
        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_MODE_TEMP]))

    def set_ventilation_mode(self) -> bytearray:
        """Switch to Ventilation/Fan-only mode.

        Note: Ventilation only works when heater is in standby/off state.

        Returns:
            Command packet to enable ventilation mode
        """
        from .const import HCALORY_CMD_POWER, HCALORY_POWER_VENTILATION

        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_VENTILATION]))

    def toggle_auto_start_stop(self) -> bytearray:
        """Toggle automatic start/stop feature.

        Auto start/stop is a toggle command (0x05) — the heater flips
        its current state internally. (@Xev analysis, issue #43)

        Returns:
            Command packet to toggle auto start/stop
        """
        from .const import HCALORY_CMD_POWER, HCALORY_POWER_AUTO_TOGGLE

        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_AUTO_TOGGLE]))

    # Keep aliases for backwards compatibility
    def enable_auto_start_stop(self) -> bytearray:
        """Enable auto start/stop (sends toggle command)."""
        return self.toggle_auto_start_stop()

    def disable_auto_start_stop(self) -> bytearray:
        """Disable auto start/stop (sends toggle command)."""
        return self.toggle_auto_start_stop()

    def set_temperature_unit_celsius(self) -> bytearray:
        """Set temperature display unit to Celsius.

        Returns:
            Command packet to switch to Celsius
        """
        from .const import HCALORY_CMD_POWER, HCALORY_POWER_CELSIUS

        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_CELSIUS]))

    def set_temperature_unit_fahrenheit(self) -> bytearray:
        """Set temperature display unit to Fahrenheit.

        Returns:
            Command packet to switch to Fahrenheit
        """
        from .const import HCALORY_CMD_POWER, HCALORY_POWER_FAHRENHEIT

        return self._build_hcalory_cmd(HCALORY_CMD_POWER, bytes([0, 0, 0, 0, 0, 0, 0, 0, HCALORY_POWER_FAHRENHEIT]))
