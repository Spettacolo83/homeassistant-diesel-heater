"""Tests for BLE protocol handlers.

These tests are pure Python — no Home Assistant dependency required.
Each protocol class is tested with hand-crafted bytearray data that
exercises the parser and command builder.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from diesel_heater_ble import (
    HeaterProtocol,
    ProtocolAA55,
    ProtocolAA55Encrypted,
    ProtocolAA66,
    ProtocolAA66Encrypted,
    ProtocolABBA,
    ProtocolCBFF,
    ProtocolHcalory,
    ProtocolHeatGenie,
    VevorCommandMixin,
    _decrypt_data,
    _encrypt_data,
    _u8_to_number,
    _unsign_to_sign,
)

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


class TestHelpers:
    """Tests for module-level helper functions."""

    def test_u8_to_number_positive(self):
        assert _u8_to_number(0) == 0
        assert _u8_to_number(127) == 127
        assert _u8_to_number(255) == 255

    def test_u8_to_number_negative(self):
        """Negative values (Java-style signed bytes) get +256."""
        assert _u8_to_number(-1) == 255
        assert _u8_to_number(-128) == 128

    def test_unsign_to_sign_positive(self):
        assert _unsign_to_sign(0) == 0
        assert _unsign_to_sign(100) == 100
        assert _unsign_to_sign(32767) == 32767

    def test_unsign_to_sign_negative(self):
        """Values above 32767.5 become negative (two's complement)."""
        assert _unsign_to_sign(65535) == -1
        assert _unsign_to_sign(65534) == -2
        assert _unsign_to_sign(32768) == -32768

    def test_decrypt_encrypt_roundtrip(self):
        """Encryption is symmetric XOR — decrypt(encrypt(x)) == x."""
        original = bytearray(range(48))
        encrypted = _encrypt_data(original)
        decrypted = _decrypt_data(encrypted)
        assert decrypted == original

    def test_decrypt_data_modifies_first_48_bytes(self):
        """XOR encryption covers 6 blocks of 8 bytes = 48 bytes."""
        data = bytearray(48)
        encrypted = _encrypt_data(data)
        # At least some bytes should differ (key is not all zeros)
        assert encrypted != data

    def test_encrypt_is_decrypt(self):
        """_encrypt_data is literally _decrypt_data (symmetric XOR)."""
        data = bytearray([0x42] * 48)
        assert _encrypt_data(data) == _decrypt_data(data)


# ---------------------------------------------------------------------------
# VevorCommandMixin (shared AA55 command builder)
# ---------------------------------------------------------------------------


class TestVevorCommandMixin:
    """Tests for the AA55 8-byte command builder."""

    def setup_method(self):
        self.proto = ProtocolAA55()  # Uses VevorCommandMixin

    def test_command_header(self):
        pkt = self.proto.build_command(1, 0, 1234)
        assert pkt[0] == 0xAA
        assert pkt[1] == 0x55

    def test_command_passkey(self):
        pkt = self.proto.build_command(1, 0, 1234)
        assert pkt[2] == 12  # 1234 // 100
        assert pkt[3] == 34  # 1234 % 100

    def test_command_code(self):
        pkt = self.proto.build_command(3, 1, 1234)
        assert pkt[4] == 3

    def test_command_argument_low_byte(self):
        pkt = self.proto.build_command(2, 5, 1234)
        assert pkt[5] == 5
        assert pkt[6] == 0

    def test_command_argument_high_byte(self):
        pkt = self.proto.build_command(2, 300, 1234)
        assert pkt[5] == 300 % 256  # 44
        assert pkt[6] == 300 // 256  # 1

    def test_command_checksum(self):
        pkt = self.proto.build_command(1, 0, 1234)
        expected_checksum = (pkt[2] + pkt[3] + pkt[4] + pkt[5] + pkt[6]) % 256
        assert pkt[7] == expected_checksum

    def test_command_length(self):
        pkt = self.proto.build_command(1, 0, 0)
        assert len(pkt) == 8

    def test_status_request(self):
        """Command 1 = status request."""
        pkt = self.proto.build_command(1, 0, 1234)
        assert pkt[4] == 1
        assert pkt[5] == 0


# ---------------------------------------------------------------------------
# ProtocolAA55 (mode=1, 18-20 bytes, unencrypted)
# ---------------------------------------------------------------------------


def _make_aa55_data(
    running_state=0,
    error_code=0,
    running_step=0,
    altitude_lo=0,
    altitude_hi=0,
    running_mode=1,
    byte9=5,
    byte10=0,
    voltage_lo=0xC8,
    voltage_hi=0x00,
    case_lo=0x96,
    case_hi=0x00,
    cab_lo=0xE8,
    cab_hi=0x00,
    extra_bytes=None,
) -> bytearray:
    """Build a valid AA55 packet (18 bytes minimum)."""
    data = bytearray(18)
    data[0] = 0xAA
    data[1] = 0x55
    data[2] = 0x00  # unused
    data[3] = running_state
    data[4] = error_code
    data[5] = running_step
    data[6] = altitude_lo
    data[7] = altitude_hi
    data[8] = running_mode
    data[9] = byte9
    data[10] = byte10
    data[11] = voltage_lo
    data[12] = voltage_hi
    data[13] = case_lo
    data[14] = case_hi
    data[15] = cab_lo
    data[16] = cab_hi
    data[17] = 0x00  # padding
    if extra_bytes:
        data.extend(extra_bytes)
    return data


class TestProtocolAA55:
    """Tests for AA55 unencrypted protocol (mode=1)."""

    def setup_method(self):
        self.proto = ProtocolAA55()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 1
        assert self.proto.name == "AA55"
        assert self.proto.needs_calibration is True
        assert self.proto.needs_post_status is False

    def test_parse_level_mode(self):
        """Level mode: set_level from byte 9."""
        data = _make_aa55_data(running_state=1, running_mode=1, byte9=7)
        result = self.proto.parse(data)
        assert result["running_state"] == 1
        assert result["running_mode"] == 1
        assert result["set_level"] == 7

    def test_parse_temperature_mode(self):
        """Temperature mode: set_temp from byte 9, set_level from byte 10 + 1."""
        data = _make_aa55_data(running_mode=2, byte9=22, byte10=4)
        result = self.proto.parse(data)
        assert result["running_mode"] == 2
        assert result["set_temp"] == 22
        assert result["set_level"] == 5  # byte10 + 1

    def test_parse_manual_mode(self):
        """Manual mode: set_level from byte 10 + 1."""
        data = _make_aa55_data(running_mode=0, byte10=3)
        result = self.proto.parse(data)
        assert result["running_mode"] == 0
        assert result["set_level"] == 4  # byte10 + 1

    def test_parse_voltage(self):
        """Voltage = (256 * byte12 + byte11) / 10."""
        # 12.0V → voltage_lo=120, voltage_hi=0 → (0*256+120)/10=12.0
        data = _make_aa55_data(voltage_lo=120, voltage_hi=0)
        result = self.proto.parse(data)
        assert result["supply_voltage"] == 12.0

    def test_parse_voltage_high(self):
        """24.5V → voltage value = 245 → lo=245, hi=0."""
        data = _make_aa55_data(voltage_lo=245, voltage_hi=0)
        result = self.proto.parse(data)
        assert result["supply_voltage"] == 24.5

    def test_parse_case_temperature_positive(self):
        """Case temperature: signed 16-bit (256 * byte14 + byte13)."""
        # 150°C → case_lo=150, case_hi=0
        data = _make_aa55_data(case_lo=150, case_hi=0)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 150

    def test_parse_case_temperature_negative(self):
        """Negative case temperature via _unsign_to_sign."""
        # -10 in uint16 = 65526 → hi=0xFF, lo=0xF6
        data = _make_aa55_data(case_lo=0xF6, case_hi=0xFF)
        result = self.proto.parse(data)
        assert result["case_temperature"] == -10

    def test_parse_cab_temperature(self):
        """Cabin temperature: signed 16-bit (256 * byte16 + byte15)."""
        # 23°C → cab_lo=23, cab_hi=0
        data = _make_aa55_data(cab_lo=23, cab_hi=0)
        result = self.proto.parse(data)
        assert result["cab_temperature"] == 23

    def test_parse_altitude(self):
        """Altitude = byte6 + 256 * byte7."""
        data = _make_aa55_data(altitude_lo=0xE8, altitude_hi=0x03)
        result = self.proto.parse(data)
        assert result["altitude"] == 1000  # 0xE8 + 256*0x03

    def test_parse_error_code(self):
        data = _make_aa55_data(error_code=5)
        result = self.proto.parse(data)
        assert result["error_code"] == 5

    def test_parse_running_step(self):
        data = _make_aa55_data(running_step=3)
        result = self.proto.parse(data)
        assert result["running_step"] == 3

    def test_parse_20_byte_packet(self):
        """20-byte packets should parse identically (extra bytes ignored)."""
        data = _make_aa55_data(running_state=1, running_mode=1, byte9=5)
        data.extend([0x00, 0x00])  # Extend to 20 bytes
        result = self.proto.parse(data)
        assert result["running_state"] == 1
        assert result["set_level"] == 5

    def test_parse_complete_level_status_frame(self):
        """A level-mode AA55 reply exposes every decoded controller field."""
        data = bytearray.fromhex("aa5500010303e8030108007e00c800190000")

        assert self.proto.parse(data) == {
            "running_state": 1,
            "error_code": 3,
            "running_step": 3,
            "altitude": 1000,
            "running_mode": 1,
            "set_level": 8,
            "supply_voltage": 12.6,
            "case_temperature": 200,
            "cab_temperature": 25,
        }

    def test_parse_complete_temperature_status_frame(self):
        """A temperature-mode AA55 reply carries target and current level."""
        data = bytearray.fromhex("aa5500010003d204021704f0009cfffbff00")

        assert self.proto.parse(data) == {
            "running_state": 1,
            "error_code": 0,
            "running_step": 3,
            "altitude": 1234,
            "running_mode": 2,
            "set_temp": 23,
            "set_level": 5,
            "supply_voltage": 24.0,
            "case_temperature": -100,
            "cab_temperature": -5,
        }

    def test_parse_complete_manual_status_frame(self):
        """A manual-mode AA55 reply takes its level from byte 10."""
        data = bytearray.fromhex("aa5500002a00000000000678000000120000")

        assert self.proto.parse(data) == {
            "running_state": 0,
            "error_code": 42,
            "running_step": 0,
            "altitude": 0,
            "running_mode": 0,
            "set_level": 7,
            "supply_voltage": 12.0,
            "case_temperature": 0,
            "cab_temperature": 18,
        }

    def test_build_command_complete_aa55_packet_matrix(self):
        """AA55 commands retain the APK-defined eight-byte wire layout."""
        expected_packets = {
            (0, 0): "aa550c220000002e",
            (1, 0): "aa550c220100002f",
            (2, 1): "aa550c2202010031",
            (2, 2): "aa550c2202020032",
            (3, 0): "aa550c2203000031",
            (3, 1): "aa550c2203010032",
            (4, 25): "aa550c220419004b",
            (5, 7): "aa550c220507003a",
            (10, 510): "aa550c220afe0137",
            (15, 1): "aa550c220f01003e",
            (19, 1): "aa550c2213010042",
            (99, 0): "aa550c2263000091",
        }

        for (command, argument), expected in expected_packets.items():
            assert self.proto.build_command(command, argument, 1234).hex() == expected

    def test_is_heater_protocol(self):
        assert isinstance(self.proto, HeaterProtocol)

    def test_is_vevor_command_mixin(self):
        assert isinstance(self.proto, VevorCommandMixin)


# ---------------------------------------------------------------------------
# ProtocolAA66 (mode=3, 20 bytes, unencrypted)
# ---------------------------------------------------------------------------


def _make_aa66_data(
    running_state=0,
    error_code=0,
    running_step=0,
    altitude=0,
    running_mode=1,
    byte9=5,
    byte10=0,
    voltage_lo=120,
    voltage_hi=0,
    case_lo=150,
    case_hi=0,
    cab_temp=23,
) -> bytearray:
    """Build a valid AA66 packet (20 bytes)."""
    data = bytearray(20)
    data[0] = 0xAA
    data[1] = 0x66
    data[2] = 0x00
    data[3] = running_state
    data[4] = 0x00
    data[5] = running_step
    data[6] = altitude & 0xFF
    data[7] = (altitude >> 8) & 0xFF
    data[8] = running_mode
    data[9] = byte9
    data[10] = byte10
    data[11] = voltage_lo
    data[12] = voltage_hi
    data[13] = case_lo
    data[14] = case_hi
    data[15] = cab_temp & 0xFF
    data[16] = (cab_temp >> 8) & 0xFF
    data[17] = error_code
    return data


class TestProtocolAA66:
    """Tests for AA66 unencrypted protocol (mode=3)."""

    def setup_method(self):
        self.proto = ProtocolAA66()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 3
        assert self.proto.name == "AA66"
        assert self.proto.needs_calibration is True
        assert self.proto.needs_post_status is False

    def test_parse_level_mode(self):
        data = _make_aa66_data(running_state=1, running_mode=1, byte9=8)
        result = self.proto.parse(data)
        assert result["running_mode"] == 1
        assert result["set_level"] == 8

    def test_parse_level_mode_clamped(self):
        """set_level clamped to 1-10."""
        data = _make_aa66_data(running_mode=1, byte9=15)
        result = self.proto.parse(data)
        assert result["set_level"] == 10  # max(1, min(10, 15))

    def test_parse_temperature_mode(self):
        data = _make_aa66_data(running_mode=2, byte9=25, byte10=4)
        result = self.proto.parse(data)
        assert result["running_mode"] == 2
        assert result["set_temp"] == 25
        assert result["set_level"] == 5

    def test_parse_temperature_mode_clamped(self):
        """set_temp clamped to 8-36."""
        data = _make_aa66_data(running_mode=2, byte9=50)
        result = self.proto.parse(data)
        assert result["set_temp"] == 36  # max(8, min(36, 50))

    def test_parse_voltage(self):
        """Voltage = (byte11 | byte12<<8) / 10."""
        data = _make_aa66_data(voltage_lo=120, voltage_hi=0)
        result = self.proto.parse(data)
        assert result["supply_voltage"] == 12.0

    def test_parse_case_temperature_direct(self):
        """case_temp <= 350 → direct value."""
        data = _make_aa66_data(case_lo=150, case_hi=0)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 150.0

    def test_parse_case_temperature_scaled(self):
        """Plain AA66 uses signed whole degrees regardless of magnitude."""
        # 1500 = 0x05DC → lo=0xDC, hi=0x05 → 1500/10 = 150.0
        data = _make_aa66_data(case_lo=0xDC, case_hi=0x05)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 1500

    def test_parse_case_temperature_boundary(self):
        """350 exactly → treated as direct value."""
        # 350 = lo=0x5E, hi=0x01
        data = _make_aa66_data(case_lo=0x5E, case_hi=0x01)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 350.0

    def test_parse_case_temperature_above_boundary(self):
        """351 remains 351 whole degrees as decoded by AirHeaterBLE."""
        # 351 = lo=0x5F, hi=0x01
        data = _make_aa66_data(case_lo=0x5F, case_hi=0x01)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 351

    def test_parse_cab_temperature(self):
        data = _make_aa66_data(cab_temp=25)
        result = self.proto.parse(data)
        assert result["cab_temperature"] == 25

    def test_parse_cab_temperature_signed(self):
        data = _make_aa66_data(cab_temp=0xFFF6)
        result = self.proto.parse(data)
        assert result["cab_temperature"] == -10

    def test_parse_altitude(self):
        data = _make_aa66_data(altitude=1000)
        result = self.proto.parse(data)
        assert result["altitude"] == 1000

    def test_parse_manual_mode_level(self):
        data = _make_aa66_data(running_mode=0, byte10=3)
        result = self.proto.parse(data)
        assert result["set_level"] == 4

    def test_parse_error_code_from_byte_17(self):
        data = _make_aa66_data(error_code=12)
        data[4] = 99
        result = self.proto.parse(data)
        assert result["error_code"] == 12

    def test_is_heater_protocol(self):
        assert isinstance(self.proto, HeaterProtocol)

    def test_parse_complete_status_frames(self):
        """AA66 preserves each mode's APK-defined target and level bytes."""
        frames = {
            "aa6600010003e8030108007e00c8001900030000": {
                "running_state": 1,
                "error_code": 3,
                "running_step": 3,
                "altitude": 1000,
                "running_mode": 1,
                "set_level": 8,
                "supply_voltage": 12.6,
                "case_temperature": 200.0,
                "cab_temperature": 25,
            },
            "aa6600010003d204021704f000c800fbff000000": {
                "running_state": 1,
                "error_code": 0,
                "running_step": 3,
                "altitude": 1234,
                "running_mode": 2,
                "set_temp": 23,
                "set_level": 5,
                "supply_voltage": 24.0,
                "case_temperature": 200.0,
                "cab_temperature": -5,
            },
            "aa6600002a000000000006780000001200000000": {
                "running_state": 0,
                "error_code": 0,
                "running_step": 0,
                "altitude": 0,
                "running_mode": 0,
                "set_level": 7,
                "supply_voltage": 12.0,
                "case_temperature": 0.0,
                "cab_temperature": 18,
            },
        }

        for frame, expected in frames.items():
            expected.update(error_code_raw=bytearray.fromhex(frame)[17], error_family="XMZ")
            assert self.proto.parse(bytearray.fromhex(frame)) == expected

    def test_build_command_complete_aa55_packet_matrix(self):
        """AA66 uses the shared, unencrypted AA55 control packet."""
        expected_packets = {
            (0, 0): "aa550c220000002e",
            (1, 0): "aa550c220100002f",
            (2, 1): "aa550c2202010031",
            (2, 2): "aa550c2202020032",
            (3, 0): "aa550c2203000031",
            (3, 1): "aa550c2203010032",
            (4, 25): "aa550c220419004b",
            (5, 7): "aa550c220507003a",
            (10, 510): "aa550c220afe0137",
            (15, 1): "aa550c220f01003e",
            (19, 1): "aa550c2213010042",
            (99, 0): "aa550c2263000091",
        }

        for (command, argument), expected in expected_packets.items():
            assert self.proto.build_command(command, argument, 1234).hex() == expected


# ---------------------------------------------------------------------------
# ProtocolAA55Encrypted (mode=2, 48 bytes, pre-decrypted)
# ---------------------------------------------------------------------------


def _make_aa55enc_data(**overrides) -> bytearray:
    """Build a valid AA55 encrypted packet (48 bytes, pre-decrypted)."""
    data = bytearray(48)
    data[0] = 0xAA
    data[1] = 0x55
    data[3] = overrides.get("running_state", 0)
    data[4] = overrides.get("error_code", 0)
    data[5] = overrides.get("running_step", 0)
    # Altitude: (byte7 + 256*byte6) / 10
    alt = int(overrides.get("altitude_raw", 0))
    data[6] = (alt >> 8) & 0xFF
    data[7] = alt & 0xFF
    data[8] = overrides.get("running_mode", 1)
    data[9] = overrides.get("set_temp", 22)
    data[10] = overrides.get("set_level", 5)
    # Voltage: (256*byte11 + byte12) / 10
    voltage_raw = overrides.get("voltage_raw", 120)
    data[11] = (voltage_raw >> 8) & 0xFF
    data[12] = voltage_raw & 0xFF
    # Case temp: (256*byte13 + byte14) signed
    case = overrides.get("case_temp_raw", 150)
    if case < 0:
        case = case + 65536
    data[13] = (case >> 8) & 0xFF
    data[14] = case & 0xFF
    # Cab temp: (256*byte32 + byte33) / 10 signed
    cab = overrides.get("cab_temp_raw", 230)
    if cab < 0:
        cab = cab + 65536
    data[32] = (cab >> 8) & 0xFF
    data[33] = cab & 0xFF
    # Heater offset (signed byte)
    offset = overrides.get("heater_offset", 0)
    data[34] = offset if offset >= 0 else (offset + 256)
    # Backlight
    data[36] = overrides.get("backlight", 50)
    # CO sensor
    co_present = overrides.get("co_present", 0)
    data[37] = co_present
    co_ppm = overrides.get("co_ppm_raw", 0)
    data[38] = (co_ppm >> 8) & 0xFF
    data[39] = co_ppm & 0xFF
    # Part number (uint32 LE)
    part = overrides.get("part_number_raw", 0)
    data[40] = part & 0xFF
    data[41] = (part >> 8) & 0xFF
    data[42] = (part >> 16) & 0xFF
    data[43] = (part >> 24) & 0xFF
    # Motherboard version
    data[44] = overrides.get("motherboard_version", 0)
    return data


class TestProtocolAA55Encrypted:
    """Tests for AA55 encrypted protocol (mode=2, receives pre-decrypted data)."""

    def setup_method(self):
        self.proto = ProtocolAA55Encrypted()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 2
        assert self.proto.name == "AA55 encrypted"
        assert self.proto.needs_calibration is True

    def test_parse_basic_fields(self):
        data = _make_aa55enc_data(running_state=1, error_code=3, running_step=2)
        result = self.proto.parse(data)
        assert result["running_state"] == 1
        assert result["error_code"] == 3
        assert result["running_step"] == 2

    def test_parse_complete_encrypted_status_frame(self):
        """A decrypted AA55 frame exposes every encrypted-protocol field."""
        data = _make_aa55enc_data(
            running_state=2,
            error_code=7,
            running_step=3,
            altitude_raw=1234,
            running_mode=2,
            set_temp=26,
            set_level=7,
            voltage_raw=240,
            case_temp_raw=-150,
            cab_temp_raw=-55,
            heater_offset=-3,
            backlight=80,
            co_present=1,
            co_ppm_raw=300,
            part_number_raw=0x78563412,
            motherboard_version=5,
        )
        data[19:26] = b"\x02\x3a\x01\x95\x00\x5a\x01"

        assert self.proto.parse(data) == {
            "supports_co_sensor": True,
            "temp_unit": 0,
            "supports_temp_unit": True,
            "supports_backlight": True,
            "supports_timer": True,
            "auto_start_stop": False,
            "supports_auto_start_stop": True,
            "altitude_unit": 0,
            "supports_altitude_unit": True,
            "language": 0,
            "supports_language": True,
            "tank_volume": 0,
            "supports_tank_volume": True,
            "pump_type": 0,
            "supports_pump_type": True,
            "rf433_enabled": None,
            "running_state": 2,
            "error_code": 7,
            "running_step": 3,
            "altitude": 123.4,
            "running_mode": 2,
            "set_level": 7,
            "set_temp": 26,
            "supply_voltage": 24.0,
            "case_temperature": -150,
            "cab_temperature": -5.5,
            "heater_offset": -3,
            "backlight": 80,
            "co_ppm": 300.0,
            "part_number": "78563412",
            "motherboard_version": 5,
            "device_time": "09:30",
            "device_time_minutes": 570,
            "timer_start_minutes": 405,
            "timer_duration_minutes": 90,
            "timer_enabled": True,
            "timer": "Start: 06:45, Duration: 90 min, Status: ON",
        }

    def test_build_command_complete_aa55_packet_matrix(self):
        """Encrypted AA55 uses the same unencrypted control packet layout."""
        expected_packets = {
            (0, 0): "aa550c220000002e",
            (1, 0): "aa550c220100002f",
            (2, 1): "aa550c2202010031",
            (2, 2): "aa550c2202020032",
            (3, 0): "aa550c2203000031",
            (3, 1): "aa550c2203010032",
            (4, 25): "aa550c220419004b",
            (5, 7): "aa550c220507003a",
            (10, 510): "aa550c220afe0137",
            (15, 1): "aa550c220f01003e",
            (19, 1): "aa550c2213010042",
            (99, 0): "aa550c2263000091",
        }

        for (command, argument), expected in expected_packets.items():
            assert self.proto.build_command(command, argument, 1234).hex() == expected

    def test_parse_altitude(self):
        """Altitude = (byte7 + 256*byte6) / 10."""
        data = _make_aa55enc_data(altitude_raw=1000)
        result = self.proto.parse(data)
        assert result["altitude"] == 100.0  # 1000/10

    def test_parse_set_level_clamped(self):
        data = _make_aa55enc_data(set_level=15)
        result = self.proto.parse(data)
        assert result["set_level"] == 10  # max(1, min(10, 15))

    def test_parse_set_temp_clamped(self):
        data = _make_aa55enc_data(set_temp=50)
        result = self.proto.parse(data)
        assert result["set_temp"] == 36  # max(8, min(36, 50))

    def test_parse_voltage(self):
        """Voltage = (256*byte11 + byte12) / 10."""
        data = _make_aa55enc_data(voltage_raw=120)
        result = self.proto.parse(data)
        assert result["supply_voltage"] == 12.0

    def test_parse_case_temperature(self):
        data = _make_aa55enc_data(case_temp_raw=200)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 200

    def test_parse_cab_temperature(self):
        """Cab temp = (256*byte32 + byte33) / 10."""
        data = _make_aa55enc_data(cab_temp_raw=230)
        result = self.proto.parse(data)
        assert result["cab_temperature"] == 23.0  # 230/10

    def test_parse_heater_offset_positive(self):
        data = _make_aa55enc_data(heater_offset=5)
        result = self.proto.parse(data)
        assert result["heater_offset"] == 5

    def test_parse_heater_offset_negative(self):
        data = _make_aa55enc_data(heater_offset=-3)
        result = self.proto.parse(data)
        assert result["heater_offset"] == -3

    def test_parse_backlight(self):
        data = _make_aa55enc_data(backlight=75)
        result = self.proto.parse(data)
        assert result["backlight"] == 75

    def test_parse_co_sensor_present(self):
        data = _make_aa55enc_data(co_present=1, co_ppm_raw=150)
        result = self.proto.parse(data)
        assert result["co_ppm"] == 150.0

    def test_parse_co_sensor_absent(self):
        data = _make_aa55enc_data(co_present=0)
        result = self.proto.parse(data)
        assert result["co_ppm"] is None

    def test_parse_part_number(self):
        data = _make_aa55enc_data(part_number_raw=0xDEADBEEF)
        result = self.proto.parse(data)
        assert result["part_number"] == "deadbeef"

    def test_parse_part_number_zero_omitted(self):
        data = _make_aa55enc_data(part_number_raw=0)
        result = self.proto.parse(data)
        assert "part_number" not in result

    def test_parse_motherboard_version(self):
        data = _make_aa55enc_data(motherboard_version=12)
        result = self.proto.parse(data)
        assert result["motherboard_version"] == 12

    def test_parse_motherboard_version_zero_omitted(self):
        data = _make_aa55enc_data(motherboard_version=0)
        result = self.proto.parse(data)
        assert "motherboard_version" not in result


# ---------------------------------------------------------------------------
# ProtocolAA66Encrypted (mode=4, 48 bytes, pre-decrypted)
# ---------------------------------------------------------------------------


def _make_aa66enc_data(**overrides) -> bytearray:
    """Build a valid AA66 encrypted packet (48 bytes, pre-decrypted)."""
    data = bytearray(48)
    data[0] = 0xAA
    data[1] = 0x66
    data[3] = overrides.get("running_state", 0)
    data[5] = overrides.get("running_step", 0)
    alt = int(overrides.get("altitude_raw", 0))
    data[6] = (alt >> 8) & 0xFF
    data[7] = alt & 0xFF
    data[8] = overrides.get("running_mode", 1)
    data[9] = overrides.get("set_temp_raw", 22)
    data[10] = overrides.get("set_level", 5)
    voltage_raw = overrides.get("voltage_raw", 120)
    data[11] = (voltage_raw >> 8) & 0xFF
    data[12] = voltage_raw & 0xFF
    case = overrides.get("case_temp_raw", 150)
    if case < 0:
        case = case + 65536
    data[13] = (case >> 8) & 0xFF
    data[14] = case & 0xFF
    data[26] = overrides.get("language", 0)
    data[27] = overrides.get("temp_unit", 0)
    data[28] = overrides.get("tank_volume", 0)
    data[29] = overrides.get("pump_byte", 0)
    data[30] = overrides.get("altitude_unit", 0)
    data[31] = overrides.get("auto_start_stop", 0)
    cab = overrides.get("cab_temp_raw", 230)
    if cab < 0:
        cab = cab + 65536
    data[32] = (cab >> 8) & 0xFF
    data[33] = cab & 0xFF
    offset = overrides.get("heater_offset", 0)
    data[34] = offset if offset >= 0 else (offset + 256)
    data[35] = overrides.get("error_code", 0)
    data[36] = overrides.get("backlight", 50)
    data[37] = overrides.get("co_present", 0)
    co_ppm = overrides.get("co_ppm_raw", 0)
    data[38] = (co_ppm >> 8) & 0xFF
    data[39] = co_ppm & 0xFF
    part = overrides.get("part_number_raw", 0)
    data[40] = part & 0xFF
    data[41] = (part >> 8) & 0xFF
    data[42] = (part >> 16) & 0xFF
    data[43] = (part >> 24) & 0xFF
    data[44] = overrides.get("motherboard_version", 0)
    return data


class TestProtocolAA66Encrypted:
    """Tests for AA66 encrypted protocol (mode=4, receives pre-decrypted data)."""

    def setup_method(self):
        self.proto = ProtocolAA66Encrypted()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 4
        assert self.proto.name == "AA66 encrypted"
        assert self.proto.needs_calibration is True

    def test_parse_error_code_at_byte_35(self):
        """AA66enc has error_code at byte 35 (different from AA55enc byte 4)."""
        data = _make_aa66enc_data(error_code=7)
        result = self.proto.parse(data)
        assert result["error_code"] == 7

    def test_parse_celsius_mode(self):
        """temp_unit=0 → Celsius, set_temp used directly."""
        data = _make_aa66enc_data(temp_unit=0, set_temp_raw=22)
        result = self.proto.parse(data)
        assert result["temp_unit"] == 0
        assert result["set_temp"] == 22

    def test_parse_fahrenheit_mode(self):
        """temp_unit=1 → Fahrenheit, set_temp converted to Celsius."""
        # 72°F → (72-32)*5/9 = 22.2 → round = 22
        data = _make_aa66enc_data(temp_unit=1, set_temp_raw=72)
        result = self.proto.parse(data)
        assert result["temp_unit"] == 1
        assert result["set_temp"] == 22

    def test_force_celsius_override_preserves_celsius_target(self):
        """Issue #64 firmware flags Fahrenheit while AA66 values remain Celsius."""
        self.proto.set_temperature_unit_override(0)
        data = _make_aa66enc_data(
            temp_unit=1,
            set_temp_raw=25,
            cab_temp_raw=160,
        )

        result = self.proto.parse(data)

        assert result["temp_unit"] == 0
        assert result["set_temp"] == 25
        assert result["cab_temperature"] == 16.0

    def test_parse_fahrenheit_clamped(self):
        """Converted temp clamped to 8-36°C."""
        # 100°F → (100-32)*5/9 = 37.8 → clamped to 36
        data = _make_aa66enc_data(temp_unit=1, set_temp_raw=100)
        result = self.proto.parse(data)
        assert result["set_temp"] == 36

    def test_parse_auto_start_stop(self):
        data = _make_aa66enc_data(auto_start_stop=1)
        result = self.proto.parse(data)
        assert result["auto_start_stop"] is True

    def test_parse_auto_start_stop_off(self):
        data = _make_aa66enc_data(auto_start_stop=0)
        result = self.proto.parse(data)
        assert result["auto_start_stop"] is False

    def test_parse_language(self):
        data = _make_aa66enc_data(language=2)
        result = self.proto.parse(data)
        assert result["language"] == 2

    def test_parse_tank_volume(self):
        data = _make_aa66enc_data(tank_volume=5)
        result = self.proto.parse(data)
        assert result["tank_volume"] == 5

    def test_parse_pump_type_normal(self):
        data = _make_aa66enc_data(pump_byte=2)
        result = self.proto.parse(data)
        assert result["pump_type"] == 2
        assert result["rf433_enabled"] is None

    def test_parse_complete_encrypted_status_frame(self):
        """AA66 encrypted retains status, configuration, and timer fields."""
        data = _make_aa66enc_data(
            running_state=2,
            error_code=7,
            running_step=3,
            altitude_raw=1234,
            running_mode=2,
            set_temp_raw=26,
            set_level=7,
            voltage_raw=240,
            case_temp_raw=-150,
            language=4,
            temp_unit=0,
            tank_volume=12,
            pump_byte=21,
            altitude_unit=1,
            auto_start_stop=1,
            cab_temp_raw=-55,
            heater_offset=-3,
            backlight=80,
            co_present=1,
            co_ppm_raw=300,
            part_number_raw=0x78563412,
            motherboard_version=5,
        )
        data[19:26] = b"\x02\x3a\x01\x95\x00\x5a\x01"

        assert self.proto.parse(data) == {
            "supports_co_sensor": True,
            "supports_auto_start_stop": True,
            "supports_pump_type": False,
            "supports_backlight": True,
            "supports_timer": True,
            "supports_temp_unit": True,
            "supports_language": True,
            "supports_tank_volume": False,
            "supports_altitude_unit": True,
            "error_code_raw": 7,
            "error_family": "XMZ",
            "running_state": 2,
            "error_code": 7,
            "running_step": 3,
            "altitude": 123.4,
            "running_mode": 2,
            "set_level": 7,
            "temp_unit": 0,
            "set_temp": 26,
            "auto_start_stop": True,
            "language": 4,
            "tank_volume": 12,
            "pump_type": None,
            "rf433_enabled": True,
            "altitude_unit": 1,
            "supply_voltage": 24.0,
            "case_temperature": -150,
            "cab_temperature": -5.5,
            "heater_offset": -3,
            "backlight": 80,
            "co_ppm": 300.0,
            "part_number": "78563412",
            "motherboard_version": 5,
            "device_time": "09:30",
            "device_time_minutes": 570,
            "timer_start_minutes": 405,
            "timer_duration_minutes": 90,
            "timer_enabled": True,
            "timer": "Start: 06:45, Duration: 90 min, Status: ON",
        }

    def test_build_command_complete_aa55_packet_matrix(self):
        """Encrypted AA66 uses the shared unencrypted AA55 control packet."""
        assert self.proto.build_command(10, 510, 1234).hex() == "aa550c220afe0137"
        assert self.proto.build_command(19, 1, 1234).hex() == "aa550c2213010042"

    def test_build_command_ventilation_mode(self):
        """Sunster sends AA66 ventilation as set-mode command 2, value 3."""
        assert self.proto.build_command(2, 3, 1234).hex() == "aa550c2202030033"

    def test_parse_rf433_off(self):
        data = _make_aa66enc_data(pump_byte=20)
        result = self.proto.parse(data)
        assert result["rf433_enabled"] is False
        assert result["pump_type"] is None

    def test_parse_rf433_on(self):
        data = _make_aa66enc_data(pump_byte=21)
        result = self.proto.parse(data)
        assert result["rf433_enabled"] is True
        assert result["pump_type"] is None

    def test_parse_altitude_unit(self):
        data = _make_aa66enc_data(altitude_unit=1)
        result = self.proto.parse(data)
        assert result["altitude_unit"] == 1

    def test_parse_backlight(self):
        data = _make_aa66enc_data(backlight=80)
        result = self.proto.parse(data)
        assert result["backlight"] == 80

    def test_parse_co_ppm(self):
        data = _make_aa66enc_data(co_present=1, co_ppm_raw=100)
        result = self.proto.parse(data)
        assert result["co_ppm"] == 100.0

    def test_parse_part_number(self):
        """AA66enc also has part_number at bytes 40-43."""
        data = _make_aa66enc_data(part_number_raw=0xABCD1234)
        result = self.proto.parse(data)
        assert result["part_number"] == "abcd1234"

    def test_parse_motherboard_version(self):
        """AA66enc also has motherboard_version at byte 44."""
        data = _make_aa66enc_data(motherboard_version=15)
        result = self.proto.parse(data)
        assert result["motherboard_version"] == 15


# ---------------------------------------------------------------------------
# ProtocolABBA (mode=5, 21+ bytes)
# ---------------------------------------------------------------------------


def _make_abba_data(**overrides) -> bytearray:
    """Build a valid ABBA packet (21 bytes minimum)."""
    data = bytearray(21)
    data[0] = 0xAB
    data[1] = 0xBA
    data[2] = 0x11
    data[3] = 0xCC
    data[4] = overrides.get("status_byte", 0x00)
    data[5] = overrides.get("mode_byte", 0x00)
    data[6] = overrides.get("gear_byte", 5)
    data[7] = 0x00
    data[8] = overrides.get("auto_start_stop", 0)
    data[9] = overrides.get("voltage", 12)
    data[10] = overrides.get("temp_unit", 0)
    data[11] = overrides.get("env_temp_raw", 53)  # 53-30=23°C
    data[12] = overrides.get("case_hi", 0x00)
    data[13] = overrides.get("case_lo", 0xDC)  # 220°C
    data[14] = overrides.get("altitude_unit", 0)
    data[15] = overrides.get("high_altitude", 0)
    data[16] = overrides.get("altitude_hi", 0)
    data[17] = overrides.get("altitude_lo", 0)
    data[18] = 0x00
    data[19] = 0x00
    data[20] = 0x00
    return data


class TestProtocolABBA:
    """Tests for ABBA/HeaterCC protocol (mode=5)."""

    def setup_method(self):
        self.proto = ProtocolABBA()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 5
        assert self.proto.name == "ABBA"
        assert self.proto.needs_calibration is False
        assert self.proto.needs_post_status is True

    def test_parse_short_data_returns_none(self):
        data = bytearray(20)
        assert self.proto.parse(data) is None

    def test_parse_off_state(self):
        data = _make_abba_data(status_byte=0x00)
        result = self.proto.parse(data)
        assert result["running_state"] == 0
        assert result["running_step"] == 0  # RUNNING_STEP_STANDBY

    def test_parse_heating_state(self):
        data = _make_abba_data(status_byte=0x01)
        result = self.proto.parse(data)
        assert result["running_state"] == 1
        assert result["running_step"] == 3  # RUNNING_STEP_RUNNING

    def test_parse_cooldown_state(self):
        data = _make_abba_data(status_byte=0x02)
        result = self.proto.parse(data)
        assert result["running_state"] == 1
        assert result["running_step"] == 4  # RUNNING_STEP_COOLDOWN

    def test_parse_ventilation_state(self):
        data = _make_abba_data(status_byte=0x04)
        result = self.proto.parse(data)
        assert result["running_state"] == 1
        assert result["running_step"] == 6  # RUNNING_STEP_VENTILATION

    def test_parse_level_mode(self):
        data = _make_abba_data(mode_byte=0x00, gear_byte=7)
        result = self.proto.parse(data)
        assert result["running_mode"] == 1  # RUNNING_MODE_LEVEL
        assert result["set_level"] == 7
        assert result["error_code"] == 0

    def test_parse_temperature_mode(self):
        data = _make_abba_data(mode_byte=0x01, gear_byte=25)
        result = self.proto.parse(data)
        assert result["running_mode"] == 2  # RUNNING_MODE_TEMPERATURE
        assert result["set_temp"] == 25
        assert result["error_code"] == 0

    def test_parse_error_state(self):
        """mode_byte=0xFF → error, byte6 is error code."""
        data = _make_abba_data(mode_byte=0xFF, gear_byte=5)
        result = self.proto.parse(data)
        assert result["error_code"] == 5
        # running_mode should NOT be in result when error
        assert "running_mode" not in result
        # set_level/set_temp should NOT be parsed in error state
        assert "set_level" not in result
        assert "set_temp" not in result

    def test_parse_unknown_mode(self):
        """mode_byte not 0x00/0x01/0xFF → raw value stored."""
        data = _make_abba_data(mode_byte=0x05, gear_byte=3)
        result = self.proto.parse(data)
        assert result["running_mode"] == 5  # raw mode byte
        assert result["error_code"] == 0

    def test_parse_voltage(self):
        data = _make_abba_data(voltage=24)
        result = self.proto.parse(data)
        assert result["supply_voltage"] == 24.0

    def test_parse_celsius_temperature(self):
        """Celsius: env_temp = raw - 30."""
        data = _make_abba_data(temp_unit=0, env_temp_raw=53)
        result = self.proto.parse(data)
        assert result["temp_unit"] == 0
        assert result["cab_temperature"] == 23.0  # 53-30

    def test_parse_fahrenheit_temperature(self):
        """Fahrenheit: env_temp = raw - 22."""
        data = _make_abba_data(temp_unit=1, env_temp_raw=95)
        result = self.proto.parse(data)
        assert result["temp_unit"] == 1
        assert result["cab_temperature"] == 73.0  # 95-22

    def test_parse_case_temperature(self):
        """Case temp: uint16 BE → (byte12 << 8) | byte13."""
        # 220°C → case_hi=0x00, case_lo=0xDC
        data = _make_abba_data(case_hi=0x00, case_lo=0xDC)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 220.0

    def test_parse_auto_start_stop(self):
        data = _make_abba_data(auto_start_stop=1)
        result = self.proto.parse(data)
        assert result["auto_start_stop"] is True

    def test_parse_altitude(self):
        """Altitude: uint16 BE → (byte16 << 8) | byte17."""
        data = _make_abba_data(altitude_hi=0x03, altitude_lo=0xE8)
        result = self.proto.parse(data)
        assert result["altitude"] == 1000

    def test_parse_high_altitude(self):
        data = _make_abba_data(high_altitude=1)
        result = self.proto.parse(data)
        assert result["high_altitude"] == 1

    def test_parse_connected_always_true(self):
        data = _make_abba_data()
        result = self.proto.parse(data)
        assert result["connected"] is True

    def test_parse_complete_level_status_frame(self):
        """A level-mode ABBA reply exposes every HeaterCC status field."""
        result = self.proto.parse(bytearray.fromhex("ab ba 11 cc 01 00 07 00 01 0c 00 2e 02 bc 00 01 04 d2 00 00 00"))

        assert result == {
            "connected": True,
            "running_state": 1,
            "running_step": 3,
            "error_code": 0,
            "running_mode": 1,
            "set_level": 7,
            "auto_start_stop": True,
            "supply_voltage": 12.0,
            "temp_unit": 0,
            "cab_temperature": 16.0,
            "cab_temperature_raw": 16.0,
            "case_temperature": 700.0,
            "altitude_unit": 0,
            "high_altitude": 1,
            "altitude": 1234,
        }

    def test_parse_complete_temperature_cooldown_status_frame(self):
        """A Fahrenheit temperature-mode reply remains active during cooldown."""
        result = self.proto.parse(bytearray.fromhex("ab ba 11 cc 02 01 19 00 00 18 01 5f 03 20 01 00 14 a0 00 00 00"))

        assert result == {
            "connected": True,
            "running_state": 1,
            "running_step": 4,
            "error_code": 0,
            "running_mode": 2,
            "set_temp": 25,
            "auto_start_stop": False,
            "supply_voltage": 24.0,
            "temp_unit": 1,
            "cab_temperature": 73.0,
            "cab_temperature_raw": 73.0,
            "case_temperature": 800.0,
            "altitude_unit": 1,
            "high_altitude": 0,
            "altitude": 5280,
        }

    def test_parse_complete_ventilation_status_frame(self):
        """Ventilation is an active ABBA state, not an off-state reply."""
        result = self.proto.parse(bytearray.fromhex("ab ba 11 cc 04 00 03 00 00 0c 00 32 00 c8 00 00 00 64 00 00 00"))

        assert result == {
            "connected": True,
            "running_state": 1,
            "running_step": 6,
            "error_code": 0,
            "running_mode": 1,
            "set_level": 3,
            "auto_start_stop": False,
            "supply_voltage": 12.0,
            "temp_unit": 0,
            "cab_temperature": 20.0,
            "cab_temperature_raw": 20.0,
            "case_temperature": 200.0,
            "altitude_unit": 0,
            "high_altitude": 0,
            "altitude": 100,
        }

    def test_parse_complete_error_status_frame(self):
        """Error replies use byte 6 as an error code, not a set point."""
        result = self.proto.parse(bytearray.fromhex("ab ba 11 cc 06 ff 2a 00 01 0c 00 2d 01 2c 00 01 00 00 00 00 00"))

        assert result == {
            "connected": True,
            "running_state": 0,
            "running_step": 0,
            "error_code": 42,
            "auto_start_stop": True,
            "supply_voltage": 12.0,
            "temp_unit": 0,
            "cab_temperature": 15.0,
            "cab_temperature_raw": 15.0,
            "case_temperature": 300.0,
            "altitude_unit": 0,
            "high_altitude": 1,
            "altitude": 0,
        }

    # --- Command building ---

    def test_build_command_status(self):
        """Command 1 → status request."""
        pkt = self.proto.build_command(1, 0, 1234)
        # Should start with baab04cc000000 + checksum
        assert pkt[0] == 0xBA
        assert pkt[1] == 0xAB
        assert pkt[3] == 0xCC  # Status command

    def test_build_command_time_matches_airheatercc(self):
        """Command 10 mirrors AirHeaterCC: BA AB 05 EA HH MM SS weekday."""
        packet = self.proto.build_command(10, 0x0D040500, 1234)
        assert packet.hex() == "baab05ea0d0405006a"

    def test_build_command_toggle_on_off(self):
        """Command 3 → heat toggle (0xA1)."""
        pkt = self.proto.build_command(3, 1, 1234)
        assert pkt[0] == 0xBA
        assert pkt[1] == 0xAB
        assert pkt[3] == 0xBB
        assert pkt[4] == 0xA1  # openOnHeat toggle

    def test_build_command_set_temperature(self):
        """Command 4 with argument → set temperature."""
        pkt = self.proto.build_command(4, 25, 1234)
        assert pkt[0] == 0xBA
        assert pkt[1] == 0xAB
        assert pkt[3] == 0xDB
        assert pkt[4] == 25  # Temperature value

    def test_build_command_level_step_packets(self):
        """Command 5 uses ABBA level up/down button packets."""
        assert self.proto.build_command(5, 1, 1234).hex() == "baab04bba20000c6"
        assert self.proto.build_command(5, -1, 1234).hex() == "baab04bba30000c7"

    def test_build_command_const_temp_mode(self):
        """Command 2, argument 2 → const temp mode."""
        pkt = self.proto.build_command(2, 2, 1234)
        assert pkt.hex() == "baab04bbad0000d1"

    def test_build_command_other_mode(self):
        """Command 2, argument 1 → level mode."""
        pkt = self.proto.build_command(2, 1, 1234)
        assert pkt.hex() == "baab04bbac0000d0"

    def test_build_command_fahrenheit(self):
        """Command 15, argument 1 → Fahrenheit."""
        pkt = self.proto.build_command(15, 1, 1234)
        assert pkt[4] == 0xA8

    def test_build_command_celsius(self):
        """Command 15, argument 0 → Celsius."""
        pkt = self.proto.build_command(15, 0, 1234)
        assert pkt[4] == 0xA7

    def test_build_command_feet(self):
        """Command 19, argument 1 → Feet."""
        pkt = self.proto.build_command(19, 1, 1234)
        assert pkt[4] == 0xAA

    def test_build_command_meters(self):
        """Command 19, argument 0 → Meters."""
        pkt = self.proto.build_command(19, 0, 1234)
        assert pkt[4] == 0xA9

    def test_build_command_high_altitude(self):
        """Command 99 → high altitude toggle."""
        pkt = self.proto.build_command(99, 0, 1234)
        assert pkt[4] == 0xA5

    def test_build_command_checksum(self):
        """Last byte is checksum (sum of all previous bytes & 0xFF)."""
        pkt = self.proto.build_command(1, 0, 1234)
        expected = sum(pkt[:-1]) & 0xFF
        assert pkt[-1] == expected

    @pytest.mark.parametrize(("command", "argument"), [(255, 0), (0, 0), (9, 1), (5, 0)])
    def test_build_command_unsupported_is_rejected(self, command, argument):
        """Unsupported commands raise instead of silently sending a status request."""
        with pytest.raises(ValueError):
            self.proto.build_command(command, argument, 1234)

    @pytest.mark.parametrize(
        ("command", "argument", "expected"),
        [
            (1, 0, "baab04cc00000035"),  # Status request
            (5, 1, "baab04bba20000c6"),  # Setpoint +1
            (5, -1, "baab04bba30000c7"),  # Setpoint -1
            (2, 2, "baab04bbad0000d1"),  # Switch to Temperature mode
            (2, 1, "baab04bbac0000d0"),  # Switch to Level mode
            (10, 0x0F2A0400, "baab05ea0f2a040091"),  # Clock 15:42:04, Sunday
        ],
    )
    def test_build_command_matches_airheatercc_capture(self, command, argument, expected):
        """Packets match AirHeaterCC captures byte for byte, checksum included."""
        pkt = self.proto.build_command(command, argument, 1234)
        assert pkt.hex() == expected
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    @pytest.mark.parametrize(
        ("frame", "expected"),
        [
            # Off, Level mode, 13 V
            (
                "abba11cc00000000000d002900160000000000008e",
                {
                    "running_state": 0,
                    "running_mode": 1,
                    "set_level": 0,
                    "supply_voltage": 13.0,
                    "cab_temperature": 11.0,
                    "case_temperature": 22.0,
                },
            ),
            # Running in Level mode at level 4
            (
                "abba11cc01000405000c002400d20000000000004e",
                {
                    "running_state": 1,
                    "running_mode": 1,
                    "set_level": 4,
                    "supply_voltage": 12.0,
                    "cab_temperature": 6.0,
                    "case_temperature": 210.0,
                },
            ),
            # Running in Temperature mode with a 15 °C target
            (
                "abba11cc01010f05000c002500e20000000000006b",
                {
                    "running_state": 1,
                    "running_mode": 2,
                    "set_temp": 15,
                    "supply_voltage": 12.0,
                    "cab_temperature": 7.0,
                    "case_temperature": 226.0,
                },
            ),
        ],
    )
    def test_parse_airheatercc_capture(self, frame, expected):
        """Status replies captured from a Vevor heater with AirHeaterCC."""
        data = bytearray.fromhex(frame)
        assert data[-1] == sum(data[:-1]) & 0xFF
        result = self.proto.parse(data)
        assert {key: result[key] for key in expected} == expected
        assert ("set_temp" in result) is ("set_temp" in expected)

    def test_build_command_complete_heatercc_packet_matrix(self):
        """Every supported HeaterCC action emits its complete BAAB packet."""
        expected_packets = {
            (1, 0): "baab04cc00000035",
            (3, 0): "baab04bba10000c5",
            (4, 25): "baab04db1900005d",
            (5, 1): "baab04bba20000c6",
            (5, -1): "baab04bba30000c7",
            (2, 1): "baab04bbac0000d0",
            (2, 2): "baab04bbad0000d1",
            (2, 3): "baab04bba40000c8",
            (15, 0): "baab04bba70000cb",
            (15, 1): "baab04bba80000cc",
            (19, 0): "baab04bba90000cd",
            (19, 1): "baab04bbaa0000ce",
            (99, 0): "baab04bba50000c9",
            (101, 0): "baab04bba40000c8",
        }

        for (command, argument), expected in expected_packets.items():
            assert self.proto.build_command(command, argument, 1234).hex() == expected

    def test_is_heater_protocol(self):
        assert isinstance(self.proto, HeaterProtocol)

    def test_is_not_vevor_command_mixin(self):
        """ABBA has its own command builder, not VevorCommandMixin."""
        assert not isinstance(self.proto, VevorCommandMixin)


# ---------------------------------------------------------------------------
# ProtocolCBFF (mode=6, 47 bytes)
# ---------------------------------------------------------------------------


def _make_cbff_data(**overrides) -> bytearray:
    """Build a valid CBFF packet (47 bytes)."""
    data = bytearray(47)
    data[0] = 0xCB
    data[1] = 0xFF
    data[2] = overrides.get("protocol_version", 0x01)
    # Byte 10: run_state
    data[10] = overrides.get("run_state", 2)  # 2=ON by default
    # Byte 11: run_mode
    data[11] = overrides.get("run_mode", 1)
    # Byte 12: run_param
    data[12] = overrides.get("run_param", 5)
    # Byte 13: now_gear
    data[13] = overrides.get("now_gear", 3)
    # Byte 14: run_step
    data[14] = overrides.get("run_step", 0)
    # Byte 15: fault_display
    data[15] = overrides.get("fault_display", 0)
    # Byte 17: temp_unit (lower nibble)
    data[17] = overrides.get("temp_unit", 0)
    # Bytes 18-19: cab temp (int16 LE)
    cab = overrides.get("cab_temp", 23)
    if cab < 0:
        cab = cab + 65536
    data[18] = cab & 0xFF
    data[19] = (cab >> 8) & 0xFF
    # Byte 20: altitude_unit
    data[20] = overrides.get("altitude_unit", 0)
    # Bytes 21-22: altitude (uint16 LE)
    alt = overrides.get("altitude", 0)
    data[21] = alt & 0xFF
    data[22] = (alt >> 8) & 0xFF
    # Bytes 23-24: voltage (uint16 LE, /10)
    voltage = overrides.get("voltage_raw", 120)
    data[23] = voltage & 0xFF
    data[24] = (voltage >> 8) & 0xFF
    # Bytes 25-26: case temp (int16 LE, /10)
    case = overrides.get("case_temp_raw", 1500)
    if case < 0:
        case = case + 65536
    data[25] = case & 0xFF
    data[26] = (case >> 8) & 0xFF
    # Bytes 27-28: CO ppm (uint16 LE, /10)
    co = overrides.get("co_raw", 0)
    data[27] = co & 0xFF
    data[28] = (co >> 8) & 0xFF
    # Byte 29: pwr_onoff
    data[29] = overrides.get("pwr_onoff", 0)
    # Bytes 30-31: hardware_version
    hw = overrides.get("hw_version", 0)
    data[30] = hw & 0xFF
    data[31] = (hw >> 8) & 0xFF
    # Bytes 32-33: software_version
    sw = overrides.get("sw_version", 0)
    data[32] = sw & 0xFF
    data[33] = (sw >> 8) & 0xFF
    # Byte 34: temp_comp (heater offset)
    offset = overrides.get("heater_offset", 0)
    data[34] = offset if offset >= 0 else (offset + 256)
    # Byte 35: language
    data[35] = overrides.get("language", 255)
    # Byte 36: tank_volume
    data[36] = overrides.get("tank_volume", 255)
    # Byte 37: pump_model
    data[37] = overrides.get("pump_byte", 255)
    # Byte 38: backlight
    data[38] = overrides.get("backlight", 255)
    # Byte 39: startup_temp_diff
    data[39] = overrides.get("startup_temp_diff", 255)
    # Byte 40: shutdown_temp_diff
    data[40] = overrides.get("shutdown_temp_diff", 255)
    # Byte 41: wifi
    data[41] = overrides.get("wifi", 255)
    # Byte 42: auto_start_stop
    data[42] = overrides.get("auto_start_stop", 0)
    # Byte 43: heater_mode
    data[43] = overrides.get("heater_mode", 0)
    # Bytes 44-45: remain_run_time
    remain = overrides.get("remain_run_time", 65535)
    data[44] = remain & 0xFF
    data[45] = (remain >> 8) & 0xFF
    # Byte 46: padding
    data[46] = 0x00
    return data


class TestProtocolCBFF:
    """Tests for CBFF/Sunster protocol (mode=6)."""

    def setup_method(self):
        self.proto = ProtocolCBFF()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 6
        assert self.proto.name == "CBFF"
        assert self.proto.needs_calibration is True
        assert self.proto.needs_post_status is False

    def test_parse_short_data_returns_none(self):
        data = bytearray(45)
        assert self.proto.parse(data) is None

    def test_parse_running_state_on(self):
        """run_state in {2, 5, 6} → ON."""
        for state in (2, 5, 6):
            data = _make_cbff_data(run_state=state)
            result = self.proto.parse(data)
            assert result["running_state"] == 1, f"run_state={state} should be ON"

    def test_parse_running_state_off(self):
        """run_state not in {2, 5, 6} → OFF."""
        for state in (0, 1, 3, 4):
            data = _make_cbff_data(run_state=state)
            result = self.proto.parse(data)
            assert result["running_state"] == 0, f"run_state={state} should be OFF"

    def test_parse_level_mode(self):
        """run_mode 1 → RUNNING_MODE_LEVEL."""
        data = _make_cbff_data(run_mode=1, run_param=7)
        result = self.proto.parse(data)
        assert result["running_mode"] == 1  # RUNNING_MODE_LEVEL
        assert result["set_level"] == 7

    def test_parse_ventilation_mode(self):
        """run_mode 3 → RUNNING_MODE_VENTILATION."""
        data = _make_cbff_data(run_mode=3, run_param=7)
        result = self.proto.parse(data)
        assert result["running_mode"] == 3  # RUNNING_MODE_VENTILATION
        assert result["set_level"] == 7

    def test_parse_temperature_mode(self):
        """run_mode 2 → RUNNING_MODE_TEMPERATURE."""
        data = _make_cbff_data(run_mode=2, run_param=25, now_gear=6)
        result = self.proto.parse(data)
        assert result["running_mode"] == 2  # RUNNING_MODE_TEMPERATURE
        assert result["set_temp"] == 25
        assert result["set_level"] == 6  # now_gear in temp mode

    def test_parse_other_mode(self):
        """Unknown wire modes fall back to RUNNING_MODE_MANUAL."""
        for mode in (0, 5, 255):
            data = _make_cbff_data(run_mode=mode)
            result = self.proto.parse(data)
            assert result["running_mode"] == 0  # RUNNING_MODE_MANUAL

    def test_parse_voltage(self):
        data = _make_cbff_data(voltage_raw=120)
        result = self.proto.parse(data)
        assert result["supply_voltage"] == 12.0

    def test_parse_cab_temperature(self):
        data = _make_cbff_data(cab_temp=23)
        result = self.proto.parse(data)
        assert result["cab_temperature"] == 23.0

    def test_parse_cab_temperature_negative(self):
        data = _make_cbff_data(cab_temp=-5)
        result = self.proto.parse(data)
        assert result["cab_temperature"] == -5.0

    def test_parse_case_temperature(self):
        """Case temp = int16 LE / 10."""
        data = _make_cbff_data(case_temp_raw=1500)
        result = self.proto.parse(data)
        assert result["case_temperature"] == 150.0

    def test_parse_case_temperature_negative(self):
        """Negative case temp (int16 LE / 10)."""
        # -100 raw → -10.0°C
        data = _make_cbff_data(case_temp_raw=-100)
        result = self.proto.parse(data)
        assert result["case_temperature"] == -10.0

    def test_parse_co_ppm(self):
        """CO = uint16 LE / 10."""
        data = _make_cbff_data(co_raw=100)
        result = self.proto.parse(data)
        assert result["co_ppm"] == 10.0

    def test_parse_co_ppm_high_is_none(self):
        """CO >= 6553 → None (sensor not present)."""
        data = _make_cbff_data(co_raw=65530)
        result = self.proto.parse(data)
        assert result["co_ppm"] is None

    def test_parse_error_code(self):
        """Error code: lower 6 bits of byte 15."""
        data = _make_cbff_data(fault_display=0xC3)
        result = self.proto.parse(data)
        assert result["error_code"] == 3  # 0xC3 & 0x3F = 3

    def test_parse_heater_offset_positive(self):
        data = _make_cbff_data(heater_offset=5)
        result = self.proto.parse(data)
        assert result["heater_offset"] == 5

    def test_parse_heater_offset_negative(self):
        data = _make_cbff_data(heater_offset=-3)
        result = self.proto.parse(data)
        assert result["heater_offset"] == -3

    def test_parse_language(self):
        data = _make_cbff_data(language=2)
        result = self.proto.parse(data)
        assert result["language"] == 2

    def test_parse_language_255_omitted(self):
        data = _make_cbff_data(language=255)
        result = self.proto.parse(data)
        assert result["language"] is None

    def test_parse_tank_volume(self):
        data = _make_cbff_data(tank_volume=5)
        result = self.proto.parse(data)
        assert result["tank_volume"] == 5

    def test_parse_tank_volume_255_omitted(self):
        data = _make_cbff_data(tank_volume=255)
        result = self.proto.parse(data)
        assert result["tank_volume"] is None

    def test_parse_pump_type(self):
        data = _make_cbff_data(pump_byte=2)
        result = self.proto.parse(data)
        assert result["pump_type"] == 2
        assert result["rf433_enabled"] is None

    def test_parse_rf433_off(self):
        data = _make_cbff_data(pump_byte=20)
        result = self.proto.parse(data)
        assert result["rf433_enabled"] is False
        assert result["pump_type"] is None

    def test_parse_rf433_on(self):
        data = _make_cbff_data(pump_byte=21)
        result = self.proto.parse(data)
        assert result["rf433_enabled"] is True
        assert result["pump_type"] is None

    def test_parse_pump_255_omitted(self):
        data = _make_cbff_data(pump_byte=255)
        result = self.proto.parse(data)
        assert result["pump_type"] is None
        assert result["rf433_enabled"] is None

    def test_parse_backlight(self):
        data = _make_cbff_data(backlight=50)
        result = self.proto.parse(data)
        assert result["backlight"] == 50

    def test_parse_backlight_255_omitted(self):
        data = _make_cbff_data(backlight=255)
        result = self.proto.parse(data)
        assert result["backlight"] is None

    def test_parse_wifi_enabled(self):
        data = _make_cbff_data(wifi=1)
        result = self.proto.parse(data)
        assert result["wifi_enabled"] is True

    def test_parse_wifi_disabled(self):
        data = _make_cbff_data(wifi=0)
        result = self.proto.parse(data)
        assert result["wifi_enabled"] is False

    def test_parse_wifi_255_omitted(self):
        data = _make_cbff_data(wifi=255)
        result = self.proto.parse(data)
        assert result["wifi_enabled"] is None

    def test_parse_auto_start_stop(self):
        data = _make_cbff_data(auto_start_stop=1)
        result = self.proto.parse(data)
        assert result["auto_start_stop"] is True

    def test_parse_remain_run_time(self):
        data = _make_cbff_data(remain_run_time=120)
        result = self.proto.parse(data)
        assert result["remain_run_time"] == 120

    def test_parse_remain_run_time_65535_omitted(self):
        data = _make_cbff_data(remain_run_time=65535)
        result = self.proto.parse(data)
        assert "remain_run_time" not in result

    def test_parse_hw_sw_versions(self):
        data = _make_cbff_data(hw_version=100, sw_version=200)
        result = self.proto.parse(data)
        assert result["hardware_version"] == 100
        assert result["software_version"] == 200

    def test_parse_hw_sw_zero_omitted(self):
        data = _make_cbff_data(hw_version=0, sw_version=0)
        result = self.proto.parse(data)
        assert result["hardware_version"] is None
        assert result["software_version"] is None

    def test_parse_protocol_version(self):
        data = _make_cbff_data(protocol_version=0x45)
        result = self.proto.parse(data)
        assert result["cbff_protocol_version"] == 0x45

    def test_parse_connected_always_true(self):
        data = _make_cbff_data()
        result = self.proto.parse(data)
        assert result["connected"] is True

    def test_parse_complete_temperature_status_frame(self):
        """A CBFF temperature reply exposes every available controller field."""
        data = _make_cbff_data(
            protocol_version=1,
            run_state=5,
            run_mode=2,
            run_param=25,
            now_gear=7,
            run_step=3,
            fault_display=0xC3,
            temp_unit=1,
            cab_temp=-5,
            altitude_unit=1,
            altitude=1234,
            voltage_raw=126,
            case_temp_raw=1512,
            co_raw=110,
            pwr_onoff=1,
            hw_version=0x1234,
            sw_version=0x5678,
            heater_offset=-4,
            language=2,
            tank_volume=5,
            pump_byte=21,
            backlight=50,
            startup_temp_diff=4,
            shutdown_temp_diff=6,
            wifi=1,
            auto_start_stop=1,
            heater_mode=2,
            remain_run_time=120,
        )

        assert self.proto.parse(data) == {
            "supports_co_sensor": True,
            "supports_auto_start_stop": True,
            "supports_pump_type": False,
            "supports_backlight": True,
            "supports_language": True,
            "supports_tank_volume": True,
            "supports_startup_temp_diff": True,
            "supports_shutdown_temp_diff": True,
            "error_display_raw": 195,
            "error_detail_raw": 0,
            "error_family": "DD2",
            "connected": True,
            "cbff_protocol_version": 1,
            "cbff_mainboard_type": 0,
            "running_state": 1,
            "running_step": 3,
            "running_mode": 2,
            "set_temp": 25,
            "set_level": 7,
            "error_code": 3,
            "temp_unit": 1,
            "cab_temperature": -5.0,
            "altitude_unit": 1,
            "altitude": 1234.0,
            "supply_voltage": 12.6,
            "case_temperature": 151.2,
            "co_ppm": 11.0,
            "heater_offset": -4,
            "language": 2,
            "tank_volume": 5,
            "rf433_enabled": True,
            "pump_type": None,
            "pwr_onoff": 1,
            "hardware_version": 4660,
            "software_version": 22136,
            "backlight": 50,
            "startup_temp_diff": 4,
            "shutdown_temp_diff": 6,
            "wifi_enabled": True,
            "auto_start_stop": True,
            "heater_mode": 2,
            "remain_run_time": 120,
        }

    def test_parse_decrypted_captured_v21_status_frame(self):
        """The APK-decrypted #45 status capture keeps its complete state."""
        data = bytearray.fromhex(
            "feaa00002f00800001000100000000000000130001e40c7f00000000006e010000000000ffff0a020201000094816d"
        )

        assert self.proto.parse(data) == {
            "supports_co_sensor": True,
            "supports_auto_start_stop": True,
            "supports_pump_type": False,
            "supports_backlight": True,
            "supports_language": True,
            "supports_tank_volume": False,
            "supports_startup_temp_diff": True,
            "supports_shutdown_temp_diff": True,
            "error_display_raw": 0,
            "error_detail_raw": 0,
            "error_family": "XMZ",
            "connected": True,
            "cbff_protocol_version": 0,
            "cbff_mainboard_type": 1,
            "running_state": 0,
            "running_step": 0,
            "running_mode": 0,
            "set_temp": 0,
            "error_code": 0,
            "temp_unit": 0,
            "cab_temperature": 19.0,
            "altitude_unit": 1,
            "altitude": 330.0,
            "supply_voltage": 12.7,
            "case_temperature": 0.0,
            "co_ppm": 0.0,
            "heater_offset": 0,
            "language": 0,
            "pwr_onoff": 110,
            "hardware_version": 1,
            "software_version": None,
            "tank_volume": None,
            "pump_type": None,
            "rf433_enabled": None,
            "backlight": 10,
            "startup_temp_diff": 2,
            "shutdown_temp_diff": 2,
            "wifi_enabled": True,
            "auto_start_stop": False,
            "heater_mode": 0,
            "remain_run_time": 33172,
        }

    # --- CBFF encryption ---

    def test_set_device_sn(self):
        self.proto.set_device_sn("E466E5BC086D")
        assert self.proto._device_sn == "E466E5BC086D"

    def test_decrypt_cbff_roundtrip(self):
        """Double-XOR decrypt → re-encrypt should give original."""
        original = _make_cbff_data(voltage_raw=120, cab_temp=23)
        sn = "E466E5BC086D"
        encrypted = ProtocolCBFF._decrypt_cbff(original, sn)
        decrypted = ProtocolCBFF._decrypt_cbff(encrypted, sn)
        assert decrypted == original

    def test_parse_encrypted_data(self):
        """Encrypt valid data, set device_sn, parse should succeed."""
        original = _make_cbff_data(
            voltage_raw=120,
            cab_temp=23,
            run_state=2,
        )
        sn = "E466E5BC086D"
        encrypted = ProtocolCBFF._decrypt_cbff(original, sn)
        self.proto.set_device_sn(sn)
        result = self.proto.parse(encrypted)
        assert result is not None
        assert result["supply_voltage"] == 12.0
        assert result["cab_temperature"] == 23.0
        assert result.get("_cbff_decrypted") is True

    def test_suspect_data_detection_high_voltage(self):
        """Voltage > 100 → suspect."""
        parsed = {"supply_voltage": 150, "cab_temperature": 23}
        assert ProtocolCBFF._is_data_suspect(parsed) is True

    def test_suspect_data_detection_high_cab_temp(self):
        """|cab_temp| > 500 → suspect."""
        parsed = {"supply_voltage": 12, "cab_temperature": 600}
        assert ProtocolCBFF._is_data_suspect(parsed) is True

    def test_suspect_data_detection_negative_cab_temp(self):
        """|cab_temp| > 500 negative → suspect."""
        parsed = {"supply_voltage": 12, "cab_temperature": -600}
        assert ProtocolCBFF._is_data_suspect(parsed) is True

    def test_suspect_data_detection_negative_voltage(self):
        """Voltage < 0 → suspect."""
        parsed = {"supply_voltage": -5, "cab_temperature": 23}
        assert ProtocolCBFF._is_data_suspect(parsed) is True

    def test_normal_data_not_suspect(self):
        parsed = {"supply_voltage": 12.0, "cab_temperature": 23}
        assert ProtocolCBFF._is_data_suspect(parsed) is False

    def test_suspect_data_strips_sensor_values(self):
        """When data is suspect and no SN, sensor values should be stripped."""
        # Create data with impossible values (no encryption, just bad data)
        data = _make_cbff_data(voltage_raw=2000, cab_temp=1000)
        result = self.proto.parse(data)
        assert result.get("_cbff_data_suspect") is True
        assert "cab_temperature" not in result
        assert "supply_voltage" not in result

    # --- FEAA command building ---

    def test_build_command_status_request(self):
        """Status request uses FEAA format with cmd_1=0x00, cmd_2=0x00."""
        pkt = self.proto.build_command(1, 0, 1234)
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x00  # cmd_1 (status query)
        assert pkt[7] == 0x00  # cmd_2 (read)
        # Checksum is sum of all previous bytes & 0xFF
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_build_command_power_on(self):
        """Power on uses FEAA with cmd_1=0x01, cmd_2=0x01 and state payload."""
        pkt = self.proto.build_command(3, 1, 1234)  # cmd=3 (power), arg=1 (on)
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x01  # cmd_1 (power command)
        assert pkt[7] == 0x01  # cmd_2 (power on)
        assert pkt[8:12] == bytes([1, 5, 0xFF, 0xFF])
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_build_command_power_off(self):
        """Power off uses FEAA with cmd_1=0x01, cmd_2=0x00 and state payload."""
        pkt = self.proto.build_command(3, 0, 1234)  # cmd=3 (power), arg=0 (off)
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x01  # cmd_1 (power command)
        assert pkt[7] == 0x00  # cmd_2 (power off)
        assert pkt[8:12] == bytes([1, 5, 0xFF, 0xFF])
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_build_command_set_temperature(self):
        """Set temperature uses FEAA with cmd_1=0x01, payload=[2, temp]."""
        pkt = self.proto.build_command(4, 25, 1234)  # cmd=4 (set temp), arg=25
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x01  # cmd_1 (control command)
        assert pkt[7] == 0x01  # cmd_2 (with payload)
        assert pkt[8] == 0x02  # run_mode: temperature
        assert pkt[9] == 25  # run_param: temperature value
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_build_command_set_level(self):
        """Set level uses FEAA with cmd_1=0x01, payload=[1, level]."""
        pkt = self.proto.build_command(5, 7, 1234)  # cmd=5 (set level), arg=7
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x01  # cmd_1 (control command)
        assert pkt[7] == 0x01  # cmd_2 (with payload)
        assert pkt[8] == 0x01  # run_mode: level
        assert pkt[9] == 7  # run_param: level value
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_build_command_set_mode(self):
        """Set mode uses FEAA with cmd_1=0x01 and mode/state payload."""
        pkt = self.proto.build_command(2, 1, 1234)
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x01  # cmd_1 (control command)
        assert pkt[7] == 0x01  # cmd_2 (with payload)
        assert pkt[8:12] == bytes([1, 5, 0xFF, 0xFF])
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_settings_require_a_supported_snapshot(self):
        for cmd in (14, 15, 16, 17, 19, 20, 21):
            with pytest.raises(ValueError):
                self.proto.build_command(cmd, 0, 1234)

    def test_unknown_command_is_rejected(self):
        with pytest.raises(ValueError):
            self.proto.build_command(99, 0, 1234)

    def test_feaa_packet_length_field(self):
        """FEAA packet length field is correct (uint16 LE)."""
        pkt = self.proto.build_command(1, 0, 1234)  # status request (9 bytes)
        # Length field is bytes 4-5 (LE), should be 9
        length = pkt[4] | (pkt[5] << 8)
        assert length == len(pkt)

    def test_feaa_checksum_calculation(self):
        """Verify FEAA checksum is sum of all previous bytes & 0xFF."""
        pkt = self.proto.build_command(3, 1, 1234)  # power on
        expected_checksum = sum(pkt[:-1]) & 0xFF
        assert pkt[-1] == expected_checksum

    def test_build_command_complete_default_packet_matrix(self):
        """Every supported FEAA command has its APK-defined wire packet."""
        expected_packets = {
            (0, 0): "feaa000009000000b1",
            (1, 0): "feaa000009000000b1",
            (3, 0): "feaa00000d0001000105ffffba",
            (3, 1): "feaa00000d0001010105ffffbb",
            (4, 25): "feaa00000d0001010219ffffd0",
            (5, 7): "feaa00000d0001010107ffffbd",
            (2, 1): "feaa00000d0001010105ffffbb",
            (2, 2): "feaa00000d0001010215ffffcc",
        }

        for (command, argument), expected in expected_packets.items():
            assert self.proto.build_command(command, argument, 1234).hex() == expected

    def test_build_command_uses_complete_remembered_state(self):
        """Power and mode packets preserve the controller-reported state."""
        self.proto.parse(_make_cbff_data(run_mode=2, run_param=26, now_gear=5))

        assert self.proto.build_command(3, 0, 1234).hex() == "feaa00000d000100021affffd0"
        assert self.proto.build_command(3, 1, 1234).hex() == "feaa00000d000101021affffd1"
        assert self.proto.build_command(2, 1, 1234).hex() == "feaa00000d0001010105ffffbb"
        assert self.proto.build_command(2, 2, 1234).hex() == "feaa00000d000101021affffd1"

    def test_build_handshake_complete_packet(self):
        """The APK sends the PIN as little-endian base-100 bytes."""
        assert self.proto.build_handshake(1234).hex() == "feaa00000b000600220ce7"

    def test_is_heater_protocol(self):
        assert isinstance(self.proto, HeaterProtocol)

    def test_not_vevor_command_mixin(self):
        """CBFF no longer uses VevorCommandMixin (uses FEAA instead)."""
        assert not isinstance(self.proto, VevorCommandMixin)

    # -----------------------------------------------------------------------
    # V2.1 Encrypted Mode Tests
    # -----------------------------------------------------------------------

    def test_v21_mode_default_false(self):
        """V2.1 mode is disabled by default."""
        assert self.proto.v21_mode is False

    def test_set_v21_mode(self):
        """Can enable and disable V2.1 mode."""
        self.proto.set_v21_mode(True)
        assert self.proto.v21_mode is True
        self.proto.set_v21_mode(False)
        assert self.proto.v21_mode is False

    def test_build_handshake_basic(self):
        """Handshake command builds correctly."""
        self.proto.set_device_sn("E466E5BC086D")
        pkt = self.proto.build_handshake(1234)
        # Handshake is always encrypted, so we can't check raw bytes
        # Just verify it's a bytearray with reasonable length
        assert isinstance(pkt, bytearray)
        assert len(pkt) > 8  # At least header + payload + checksum

    def test_build_handshake_pin_encoding(self):
        """Handshake PIN is encoded as [PIN % 100, PIN // 100]."""
        # Build unencrypted handshake (no device_sn)
        proto = ProtocolCBFF()
        pkt = proto.build_handshake(1234)  # Should be [34, 12]
        # Without encryption, we can verify the payload
        # Packet: FEAA + ver + pkg + len(2) + cmd1(0x06) + cmd2(0x00) + payload(2) + checksum
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x06  # CMD1 for password/handshake
        assert pkt[7] == 0x00  # CMD2
        assert pkt[8] == 34  # 1234 % 100
        assert pkt[9] == 12  # 1234 // 100

    def test_v21_encrypt_decrypt_roundtrip(self):
        """Double-XOR encryption/decryption is symmetric."""
        device_sn = "E466E5BC086D"
        original = bytearray([0xFE, 0xAA, 0x00, 0x00, 0x09, 0x00, 0x80, 0x00, 0x27])
        encrypted = ProtocolCBFF._encrypt_cbff(original, device_sn)
        decrypted = ProtocolCBFF._decrypt_cbff(encrypted, device_sn)
        assert decrypted == original

    def test_v21_known_power_off_encryption(self):
        """Verify Power OFF encryption matches @Xev's documented example.

        From documentation:
        Raw:       FE AA 00 00 09 00 01 00 B8
        Encrypted: CB FF 45 45 3B 5A 31 27 C9
        """
        device_sn = "E466E5BC086D"
        raw = bytearray([0xFE, 0xAA, 0x00, 0x00, 0x09, 0x00, 0x01, 0x00, 0xB8])
        encrypted = ProtocolCBFF._encrypt_cbff(raw, device_sn)
        expected = bytearray([0xCB, 0xFF, 0x45, 0x45, 0x3B, 0x5A, 0x31, 0x27, 0xC9])
        assert encrypted == expected

    def test_v21_command_encrypted_when_device_sn_is_known(self):
        """Commands are encrypted when the V2.1 device serial is known."""
        unencrypted = self.proto.build_command(0, 0, 1234)

        self.proto.set_device_sn("E466E5BC086D")
        encrypted = self.proto.build_command(0, 0, 1234)

        # Encrypted packet should be different
        assert encrypted != unencrypted
        # Header should be encrypted (not FEAA anymore)
        assert encrypted[:2] != bytearray([0xFE, 0xAA])

    def test_v21_power_on_with_payload(self):
        """V2.1 Power ON includes mode/param/time payload."""
        proto = ProtocolCBFF()
        proto.set_v21_mode(True)
        # Without device_sn, we can see the unencrypted structure
        pkt = proto.build_command(3, 1, 1234)  # Power ON

        # Check packet structure (before encryption, since no device_sn)
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        assert pkt[6] == 0x01  # CMD1 for control
        assert pkt[7] == 0x01  # CMD2 for power on
        # Payload: [mode, param, time_l, time_h] = [1, 5, 0xFF, 0xFF]
        assert pkt[8] == 1  # run_mode (level)
        assert pkt[9] == 5  # run_param (level 5)
        assert pkt[10] == 0xFF  # remain_time low
        assert pkt[11] == 0xFF  # remain_time high

    def test_v21_power_off_no_payload(self):
        """V2.1 Power OFF is a simple command without payload."""
        proto = ProtocolCBFF()
        proto.set_v21_mode(True)
        pkt = proto.build_command(3, 0, 1234)  # Power OFF

        assert pkt[6] == 0x01  # CMD1 for control
        assert pkt[7] == 0x00  # CMD2 for power off
        # Length includes the current mode/parameter/time payload.
        length = pkt[4] | (pkt[5] << 8)
        assert length == 13

    def test_v21_set_temperature_with_payload(self):
        """V2.1 set temperature includes mode/param/time payload."""
        proto = ProtocolCBFF()
        proto.set_v21_mode(True)
        pkt = proto.build_command(4, 25, 1234)  # Set temp to 25°C

        assert pkt[8] == 2  # run_mode (temperature)
        assert pkt[9] == 25  # run_param (25°C)
        assert pkt[10] == 0xFF  # remain_time low
        assert pkt[11] == 0xFF  # remain_time high

    def test_v21_set_level_with_payload(self):
        """V2.1 set level includes mode/param/time payload."""
        proto = ProtocolCBFF()
        proto.set_v21_mode(True)
        pkt = proto.build_command(5, 7, 1234)  # Set level 7

        assert pkt[8] == 1  # run_mode (level)
        assert pkt[9] == 7  # run_param (level 7)
        assert pkt[10] == 0xFF  # remain_time low
        assert pkt[11] == 0xFF  # remain_time high


# ---------------------------------------------------------------------------
# ProtocolHcalory (mode=7, MVP1/MVP2, variable length)
# ---------------------------------------------------------------------------


def _make_hcalory_response(
    device_state=0x00,  # 0=standby, 1=temp, 2=gear, 3=fan, FF=fault
    temp_or_gear=20,
    auto_start_stop=0,
    voltage=124,  # raw value, /10 = 12.4V
    shell_temp_sign=0,
    shell_temp=450,  # raw value, /10 = 45.0°C
    ambient_temp_sign=0,
    ambient_temp=200,  # raw value, /10 = 20.0°C
    status_flags=0b00000000,
    highland_mode=0,
    temp_unit=0,
    altitude_unit=0,
    altitude_sign=0,
    altitude=0,
) -> bytearray:
    """Build a Hcalory response packet.

    Response hex char positions (from protocol docs):
    - 0-3: device_id (4 chars)
    - 4-7: timestamp (4 chars)
    - 8-11: reserved (4 chars)
    - 12-13: highland_gear (2 chars)
    - 14-15: reserved (2 chars)
    - 16-17: status_flags (2 chars)
    - 18-19: device_state (2 chars)
    - 20-21: temp_or_gear (2 chars)
    - 22-23: auto_start_stop (2 chars)
    - 24-27: voltage_raw (4 chars)
    - 28-29: shell_temp_sign (2 chars)
    - 30-33: shell_temp_raw (4 chars)
    - 34-35: ambient_temp_sign (2 chars)
    - 36-39: ambient_temp_raw (4 chars)
    - 40-45: reserved (6 chars)
    - 46-47: scene_id (2 chars)
    - 48-49: highland_mode (2 chars)
    - 50-51: temp_unit (2 chars)
    MVP2 extended:
    - 52-53: height_unit (2 chars)
    - 54-55: altitude_sign (2 chars)
    - 56-59: altitude_raw (4 chars)
    """
    hex_data = ""

    # 0-3: device_id (4 chars)
    hex_data += "0000"
    # 4-7: timestamp (4 chars)
    hex_data += "0000"
    # 8-11: reserved (4 chars)
    hex_data += "0000"
    # 12-13: highland_gear (2 chars)
    hex_data += "00"
    # 14-15: reserved (2 chars)
    hex_data += "00"
    # 16-17: status_flags (2 chars)
    hex_data += f"{status_flags:02X}"
    # 18-19: device_state (2 chars)
    hex_data += f"{device_state:02X}"
    # 20-21: temp_or_gear (2 chars)
    hex_data += f"{temp_or_gear:02X}"
    # 22-23: auto_start_stop (2 chars)
    hex_data += f"{auto_start_stop:02X}"
    # 24-27: voltage_raw (4 chars)
    hex_data += f"{voltage:04X}"
    # 28-29: shell_temp_sign (2 chars)
    hex_data += f"{shell_temp_sign:02X}"
    # 30-33: shell_temp_raw (4 chars)
    hex_data += f"{shell_temp:04X}"
    # 34-35: ambient_temp_sign (2 chars)
    hex_data += f"{ambient_temp_sign:02X}"
    # 36-39: ambient_temp_raw (4 chars)
    hex_data += f"{ambient_temp:04X}"
    # 40-45: reserved (6 chars)
    hex_data += "000000"
    # 46-47: scene_id (2 chars)
    hex_data += "00"
    # 48-49: highland_mode (2 chars)
    hex_data += f"{highland_mode:02X}"
    # 50-51: temp_unit (2 chars)
    hex_data += f"{temp_unit:02X}"
    # 52-53: height_unit (2 chars)
    hex_data += f"{altitude_unit:02X}"
    # 54-55: altitude_sign (2 chars)
    hex_data += f"{altitude_sign:02X}"
    # 56-59: altitude_raw (4 chars)
    hex_data += f"{altitude:04X}"

    return bytearray.fromhex(hex_data)


class TestProtocolHcalory:
    """Tests for Hcalory MVP1/MVP2 protocol (mode=7)."""

    def setup_method(self):
        self.proto = ProtocolHcalory()

    def test_protocol_properties(self):
        assert self.proto.protocol_mode == 7
        assert self.proto.name == "Hcalory"
        assert self.proto.needs_calibration is True
        assert self.proto.needs_post_status is True

    def test_is_heater_protocol(self):
        assert isinstance(self.proto, HeaterProtocol)

    def test_not_vevor_command_mixin(self):
        """Hcalory uses its own command format, not VevorCommandMixin."""
        assert not isinstance(self.proto, VevorCommandMixin)

    def test_set_mvp_version(self):
        """Test MVP version setter."""
        self.proto.set_mvp_version(True)
        assert self.proto._is_mvp2 is True
        self.proto.set_mvp_version(False)
        assert self.proto._is_mvp2 is False

    def test_parse_returns_none_for_short_data(self):
        """Data shorter than 26 bytes (52 hex chars) returns None."""
        short_data = bytearray(20)
        result = self.proto.parse(short_data)
        assert result is None

    def test_parse_heating_temperature_status_packet(self):
        """Parse an MVP2 status packet from issue #42."""
        data = bytearray.fromhex(
            "00010001000100230300001EFFFF01F40000000085014602007800102C00023000000000000100000000C9"
        )
        result = self.proto.parse(data)
        assert result is not None
        assert result.get("connected") is True
        assert result.get("running_state") == 1
        assert result.get("running_step") == 3
        assert result.get("running_mode") == 2
        assert result.get("set_temp") == 70
        assert result.get("auto_start_stop") is False
        assert result.get("supply_voltage") == 12.0
        assert result.get("case_temperature") == 414
        assert result.get("cab_temperature") == 56
        assert result.get("temp_unit") == 1
        assert result.get("high_altitude") == 0
        assert result.get("error_code") == 0

    def test_parse_off_status_packet(self):
        """Parse an MVP2 off status packet from issue #42."""
        data = bytearray.fromhex(
            "00030001000100230300001EFFFF01F40000000000000002008200049C000262000000000001000000009D"
        )
        result = self.proto.parse(data)
        assert result is not None
        assert result.get("running_state") == 0
        assert result.get("running_step") == 0
        assert result.get("running_mode") == 0
        assert result.get("hcalory_set_value_none") is True
        assert result.get("auto_start_stop") is False
        assert result.get("supply_voltage") == 13.0
        assert result.get("case_temperature") == 118
        assert result.get("cab_temperature") == 61
        assert result.get("temp_unit") == 1
        assert result.get("error_code") == 0

    def test_parse_btsnoop_state_transitions(self):
        """Parse captured MVP2 startup and control-state frames from issue #42."""
        frames = (
            (
                "00010001000100230300001EFFFF01F40000000080014602008200049C0002620000000000010000000064",
                {
                    "running_state": 1,
                    "running_step": 0,
                    "running_mode": 2,
                    "set_temp": 70,
                    "auto_start_stop": False,
                    "supply_voltage": 13.0,
                    "case_temperature": 118,
                    "cab_temperature": 61,
                },
            ),
            (
                "00010001000100230300001EFFFF01F40000000081014602007800049C000262000000000001000000005B",
                {
                    "running_state": 1,
                    "running_step": 6,
                    "running_mode": 2,
                    "set_temp": 70,
                    "auto_start_stop": False,
                    "supply_voltage": 12.0,
                    "case_temperature": 118,
                    "cab_temperature": 61,
                },
            ),
            (
                "00010001000100230300001EFFFF01F40000000083014602008200049C0002620000000000010000000067",
                {
                    "running_state": 1,
                    "running_step": 2,
                    "running_mode": 2,
                    "set_temp": 70,
                    "auto_start_stop": False,
                    "supply_voltage": 13.0,
                    "case_temperature": 118,
                    "cab_temperature": 61,
                },
            ),
            (
                "00010001000100230300001EFFFF01F400000000850205020078000E9C0002620000000000010000000029",
                {
                    "running_state": 1,
                    "running_step": 3,
                    "running_mode": 1,
                    "set_level": 5,
                    "auto_start_stop": False,
                    "supply_voltage": 12.0,
                    "case_temperature": 374,
                    "cab_temperature": 61,
                },
            ),
            (
                "00010001000100230300001EFFFF01F400000000850156010078000E5600026C000000000001000000003C",
                {
                    "running_state": 1,
                    "running_step": 3,
                    "running_mode": 2,
                    "set_temp": 86,
                    "auto_start_stop": True,
                    "supply_voltage": 12.0,
                    "case_temperature": 367,
                    "cab_temperature": 62,
                },
            ),
        )

        for packet, expected in frames:
            result = self.proto.parse(bytearray.fromhex(packet))
            assert result is not None
            for key, value in expected.items():
                assert result[key] == value

    # Beta.33: Level mapping tests removed (issue #40)
    # Hcalory now uses 1-10 levels directly without mapping to 1-10

    # --- Command builder tests ---

    def test_build_password_handshake_exact_packets(self):
        assert self.proto.build_password_handshake(5678).hex().upper() == ("000200010001000A0C00000501050607082C")
        assert self.proto.build_password_handshake(9999).hex().upper() == ("000200010001000A0C000005010909090936")

    def test_build_status_query_exact_packets(self):
        self.proto.set_query_timestamp(datetime(2026, 2, 18, 8, 15, 30, tzinfo=UTC))
        assert self.proto.build_command(1, 0, 1234).hex().upper() == ("000200010001000A0A000005080F1E030047")

        self.proto.set_query_timestamp(datetime(2026, 2, 17, 18, 54, 48, tzinfo=UTC))
        assert self.proto.build_command(1, 0, 1234).hex().upper() == ("000200010001000A0A000005123630020089")
        self.proto.set_query_timestamp(None)

    def test_build_power_exact_packets(self):
        assert self.proto.build_command(3, 1, 1234).hex().upper() == ("000200010001000E040000090000000000000000020F")
        assert self.proto.build_command(3, 0, 1234).hex().upper() == ("000200010001000E040000090000000000000000010E")

    def test_build_temperature_exact_packets(self):
        assert self.proto.build_command(4, 15, 1234).hex().upper() == ("0002000100010007060000020F0017")

        self.proto._uses_fahrenheit = True
        assert self.proto.build_command(4, 68, 1234).hex().upper() == ("00020001000100070600000244014D")

    def test_build_level_exact_packets(self):
        assert self.proto.build_command(5, 1, 1234).hex().upper() == ("0002000100010006070000010109")
        assert self.proto.build_command(5, 3, 1234).hex().upper() == ("000200010001000607000001030B")
        assert self.proto.build_command(5, 6, 1234).hex().upper() == ("000200010001000607000001060E")

    def test_build_mode_level_exact_packet(self):
        assert self.proto.build_command(2, 1, 1234).hex().upper() == ("000200010001000E0400000900000000000000000714")

    def test_build_auto_start_stop_exact_packet(self):
        assert self.proto.build_command(22, 1, 1234).hex().upper() == ("000200010001000E0400000900000000000000000512")

    def test_build_unit_and_altitude_exact_packets(self):
        assert self.proto.build_command(15, 0, 1234).hex().upper() == ("000200010001000E0400000900000000000000000A17")
        assert self.proto.build_command(15, 1, 1234).hex().upper() == ("000200010001000E0400000900000000000000000B18")
        assert self.proto.build_command(9, 0, 1234).hex().upper() == ("000200010001000E0400000900000000000000000916")

    def test_mvp1_query_uses_0e04_dpid(self):
        """MVP1 status query should use dpID 0E04."""
        self.proto.set_mvp_version(False)
        pkt = self.proto.build_command(0, 0, 1234)
        assert "0e04" in pkt.hex().lower()

    def test_password_state_tracking(self):
        """Test password handshake state tracking."""
        self.proto.set_mvp_version(True)
        # Initially needs password
        assert self.proto.needs_password_handshake is True
        # Mark as sent
        self.proto.mark_password_sent()
        assert self.proto.needs_password_handshake is False
        # Reset state
        self.proto.reset_password_state()
        assert self.proto.needs_password_handshake is True

    def test_mvp1_does_not_need_password(self):
        """MVP1 should not require password handshake."""
        self.proto.set_mvp_version(False)
        assert self.proto.needs_password_handshake is False

    def test_bcd_encoding(self):
        """Test BCD encoding helper."""
        # 12 in BCD is 0x12 (not 0x0C)
        assert self.proto._to_bcd(12) == 0x12
        assert self.proto._to_bcd(59) == 0x59
        assert self.proto._to_bcd(0) == 0x00
        assert self.proto._to_bcd(99) == 0x99


def test_heatgenie_raw_run_mode_packets_match_the_app() -> None:
    protocol = ProtocolHeatGenie()
    assert protocol.build_command(2, 0, 0).hex() == "aa00660000001961"
    assert protocol.build_command(2, 1, 0).hex() == "aa00660000010940"
    assert protocol.build_command(2, 2, 0).hex() == "aa00660000023923"


def test_heatgenie_time_sync_packet_matches_the_app_frame() -> None:
    """Clock synchronization retains the app-defined weekday/hour/minute layout."""
    protocol = ProtocolHeatGenie()
    argument = (2 << 11) | (8 << 6) | 15

    assert protocol.build_command(10, argument, 0) == protocol.build_time_sync(2, 8, 15)
    assert protocol.build_command(10, argument, 0).hex() == "aa006603480f35bb"


def test_heatgenie_status_preserves_raw_app_run_mode() -> None:
    protocol = ProtocolHeatGenie()
    frame = bytearray(50)
    frame[0], frame[1], frame[7] = 0xAA, 9, 0xF2
    frame[9] = 2 << 5
    frame[-2:] = protocol.crc16(frame[:-2]).to_bytes(2, "big")

    assert protocol.parse(frame)["heatgenie_run_mode"] == 2
