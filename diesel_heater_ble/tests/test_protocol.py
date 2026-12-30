"""Tests for BLE protocol handlers.

These tests are pure Python — no Home Assistant dependency required.
Each protocol class is tested with hand-crafted bytearray data that
exercises the parser and command builder.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from diesel_heater_ble import (
    HeaterProtocol,
    ProtocolAA55,
    ProtocolAA55Encrypted,
    ProtocolAA66,
    ProtocolAA66Encrypted,
    ProtocolABBA,
    ProtocolCBFF,
    ProtocolCronus,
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


class TestProtocolCronus:
    """Tests for the ThermoConnect Webasto Cronus record transport."""

    def test_read_record_matches_app_frame(self):
        assert ProtocolCronus.build_read_record(0x20) == bytearray((0, 0, 0, 0, 0x55, 0, 1, 0x20))

    def test_power_command_matches_app_frame(self):
        assert ProtocolCronus.build_power_command(True) == bytearray((0, 0, 0, 0, 0x50, 0, 4, 0x81, 2, 1, 1))
        assert ProtocolCronus.build_power_command(False) == bytearray((0, 0, 0, 0, 0x50, 0, 4, 0x81, 2, 1, 0))

    def test_write_record_uses_app_fragmentation(self):
        assert ProtocolCronus.build_write_record(0x48, bytes(range(8))) == bytearray(
            (0, 0, 0, 0, 0x50, 0, 8, 0x48, 8, 0, 1, 2, 3, 4, 5, 0, 0, 0, 0, 0x51, 0, 3, 0x48, 6, 7)
        )

    def test_parses_app_write_ack_record_id_and_status(self):
        assert ProtocolCronus.parse_write_ack(bytearray((0, 0, 0, 0, 0x52, 0, 2, 0x30, 0))) == (0x30, True)
        assert ProtocolCronus.parse_write_ack(bytearray((0, 0, 0, 0, 0x52, 0, 2, 0x31, 1))) == (0x31, False)
        assert ProtocolCronus.parse_write_ack(bytearray((0, 0, 0, 0, 0x56, 0, 2, 0x30, 0))) is None

    def test_parses_app_response_fragments(self):
        assert ProtocolCronus.parse_frame(bytearray((0, 0, 0, 0, 0x56, 0, 3, 0x20, 0, 1, 72))) == (
            0x20,
            b"H",
            1,
            True,
        )
        assert ProtocolCronus.parse_frame(bytearray((0, 0, 0, 0, 0x57, 0, 3, 0x48, 6, 7))) == (
            0x48,
            b"\x06\x07",
            -1,
            False,
        )

    def test_normalizes_air_controller_records(self):
        parsed = ProtocolCronus().parse_records(
            {
                "h1_available": b"\x02",
                "air_state": b"\x01",
                "air_state_real": b"\x03",
                "air_mode": b"\x02",
                "air_interlock": b"\x00",
                "air_setpoint_boost": b"F",
                "air_level": b"\x04",
                "temp_int": b"G",
                "temp_ext": b"A",
                "temp_coolant": b"D",
                "voltage": b"/\xe4",
                "air_pressure": b"\x03\xf5",
            }
        )
        assert parsed == {
            "connected": True,
            "cronus_controller_type": "air",
            "cronus_mode": "boost",
            "cronus_state": 1,
            "cronus_state_real": 3,
            "cronus_interlock": False,
            "running_state": 1,
            "running_step": 3,
            "supply_voltage": 12.26,
            "cab_temperature": 21,
            "cronus_external_temperature": 15,
            "cronus_coolant_temperature": 18,
            "cronus_air_pressure": 1013,
            "set_temp": 20,
            "set_level": 4,
            "running_mode": 1,
        }

    def test_normalizes_water_controller_records(self):
        parsed = ProtocolCronus().parse_records(
            {
                "h1_available": b"\x01",
                "water_state": b"\x02",
                "water_state_real": b"\x04",
                "water_mode": b"\x03",
                "water_interlock": b"\x01",
                "water_duration": b"\x1e",
                "water_max_duration": b"\x78",
                "water_nonstop": b"\x00",
                "temp_int": b"G",
                "temp_ext": b"A",
                "temp_coolant": b"D",
                "voltage": b"/\xe4",
            }
        )
        assert parsed == {
            "connected": True,
            "cronus_controller_type": "water",
            "cronus_mode": "eco",
            "cronus_state": 2,
            "cronus_state_real": 4,
            "cronus_interlock": True,
            "running_state": 1,
            "running_step": 4,
            "cronus_duration": 30,
            "cronus_max_duration": 120,
            "cronus_nonstop": 0,
            "supply_voltage": 12.26,
            "cab_temperature": 21,
            "cronus_external_temperature": 15,
            "cronus_coolant_temperature": 18,
        }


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

    def test_fahrenheit_display_keeps_measured_telemetry_celsius(self):
        """AirHeaterBLE converts AA66 Celsius telemetry only while rendering."""
        data = _make_aa66enc_data(
            temp_unit=1,
            set_temp_raw=68,
            cab_temp_raw=200,
            case_temp_raw=150,
        )

        result = self.proto.parse(data)

        assert result["set_temp"] == 20
        assert result["cab_temperature"] == 20.0
        assert result["case_temperature"] == 150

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
        """run_mode 3 (ventilation) → RUNNING_MODE_VENTILATION with level control."""
        data = _make_cbff_data(run_mode=3, run_param=5)
        result = self.proto.parse(data)
        assert result["running_mode"] == 3  # RUNNING_MODE_VENTILATION
        assert result["set_level"] == 5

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

    def test_parse_auto_start_stop_255_omitted(self):
        """A 255 capability marker means auto start/stop is unsupported."""
        data = _make_cbff_data(auto_start_stop=255)
        result = self.proto.parse(data)
        assert result["auto_start_stop"] is None
        assert self.proto.supports_auto_start_stop is False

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

    def test_build_command_uses_feaa(self):
        """CBFF uses FEAA command format (not AA55)."""
        pkt = self.proto.build_command(1, 0, 1234)
        assert pkt[0] == 0xFE
        assert pkt[1] == 0xAA
        # FEAA format: header(2) + version_num(1) + package_num(1) + length(2) + cmd_1(1) + cmd_2(1) + checksum(1) = 9
        assert len(pkt) == 9

    def test_feaa_status_request(self):
        """FEAA status request uses cmd_1=0x00, cmd_2=0x00."""
        pkt = self.proto.build_command(0, 0, 1234)
        assert pkt[0:2] == bytes([0xFE, 0xAA])
        assert pkt[6] == 0x00  # cmd_1 = status request
        assert pkt[7] == 0x00  # cmd_2 = read
        assert len(pkt) == 9  # 9-byte status query
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_feaa_power_on_defaults(self):
        """FEAA power on uses _last_mode/_last_param (defaults: level 5)."""
        pkt = self.proto.build_command(3, 1, 1234)  # cmd 3, arg 1 = power on
        assert pkt[0:2] == bytes([0xFE, 0xAA])
        assert pkt[6] == 0x01  # cmd_1 = control
        assert pkt[7] == 0x01  # cmd_2 = set with payload
        assert pkt[8] == 1  # mode = level (default)
        assert pkt[9] == 5  # default level
        assert pkt[10] == 0xFF  # time MSB
        assert pkt[11] == 0xFF  # time LSB
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_feaa_power_on_remembers_last_state(self):
        """Power on uses last known mode/param from heater status."""
        # Simulate heater reporting temp mode at 28°C
        data = _make_cbff_data(run_mode=2, run_param=28, now_gear=6)
        self.proto.parse(data)
        pkt = self.proto.build_command(3, 1, 1234)
        assert pkt[8] == 2  # mode = temperature (remembered)
        assert pkt[9] == 28  # param = 28°C (remembered)

    def test_feaa_power_off(self):
        """FEAA power off uses cmd_1=0x01, cmd_2=0x00, with last mode/param payload."""
        pkt = self.proto.build_command(3, 0, 1234)  # cmd 3, arg 0 = power off
        assert pkt[0:2] == bytes([0xFE, 0xAA])
        assert pkt[6] == 0x01  # cmd_1 = control
        assert pkt[7] == 0x00  # cmd_2 = off
        assert pkt[8] == 1  # last_mode default = level
        assert pkt[9] == 5  # last_param default = 5
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_feaa_power_off_remembers_last_state(self):
        """Power off uses last known mode/param from heater status."""
        data = _make_cbff_data(run_mode=2, run_param=22, now_gear=4)
        self.proto.parse(data)
        pkt = self.proto.build_command(3, 0, 1234)
        assert pkt[8] == 2  # mode = temperature (remembered)
        assert pkt[9] == 22  # param = 22°C (remembered)

    def test_feaa_set_temperature(self):
        """FEAA set temperature uses cmd_1=0x01, cmd_2=0x01, payload=[2, temp, 0xFF, 0xFF]."""
        pkt = self.proto.build_command(4, 25, 1234)  # cmd 4, arg 25 = set temp 25C
        assert pkt[0:2] == bytes([0xFE, 0xAA])
        assert pkt[6] == 0x01  # cmd_1 = control
        assert pkt[7] == 0x01  # cmd_2 = set with payload
        assert pkt[8] == 2  # running_mode = temperature mode
        assert pkt[9] == 25  # temperature
        assert pkt[10] == 0xFF  # time
        assert pkt[11] == 0xFF  # time
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_feaa_set_level(self):
        """FEAA set level uses cmd_1=0x01, cmd_2=0x01, payload=[1, level, 0xFF, 0xFF]."""
        pkt = self.proto.build_command(5, 5, 1234)  # cmd 5, arg 5 = set level 5
        assert pkt[0:2] == bytes([0xFE, 0xAA])
        assert pkt[6] == 0x01  # cmd_1 = control
        assert pkt[7] == 0x01  # cmd_2 = set with payload
        assert pkt[8] == 1  # running_mode = level mode
        assert pkt[9] == 5  # level
        assert pkt[10] == 0xFF  # time
        assert pkt[11] == 0xFF  # time
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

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

    def test_v21_handshake_response_requires_authenticated_result(self):
        """The app accepts only 86/00 with result byte 01 as a handshake."""
        self.proto.set_device_sn("E466E5BC086D")
        raw_success = self.proto._build_feaa(0x86, 0x00, b"\x01")
        raw_rejected = self.proto._build_feaa(0x86, 0x00, b"\x02")

        success = self.proto._encrypt_cbff(raw_success, "E466E5BC086D")
        rejected = self.proto._encrypt_cbff(raw_rejected, "E466E5BC086D")

        assert self.proto.v21_handshake_result(success) is True
        assert self.proto.v21_handshake_result(rejected) is False

    def test_v21_time_sync_uses_settings_write(self):
        """The app syncs V2.1 time through the 03/01 settings payload."""
        status = bytearray(47)
        status[17] = 1
        status[20] = 2
        status[34:43] = bytes(range(9))
        self.proto._remember_v21_settings(status)

        packet = self.proto.build_v21_time_sync(datetime(2026, 10, 14, 9, 30))

        assert packet is not None
        assert packet[6:8] == bytes((0x03, 0x01))
        assert packet[8:21] == bytes((2, 1, 58, 130, 234, 10, 14, 3, 4, 5, 6, 7, 8))

    def test_v21_time_sync_converts_unit_capability_markers(self):
        """The 03/01 unit bytes use the app's capability conversion."""
        status = bytearray(47)
        status[17] = 0xF1
        status[20] = 0xF2
        self.proto._remember_v21_settings(status)

        packet = self.proto.build_v21_time_sync(datetime(2026, 10, 14, 0, 0))

        assert packet is not None
        assert packet[8:10] == bytes((128, 129))

    def test_v21_time_sync_accepts_only_settings_ack(self):
        """A successful 03/01 write is acknowledged as encrypted 83/01."""
        self.proto.set_device_sn("E466E5BC086D")
        settings_ack = self.proto._encrypt_cbff(self.proto._build_feaa(0x83, 0x01, b"\x01"), "E466E5BC086D")
        status_ack = self.proto._encrypt_cbff(self.proto._build_feaa(0x80, 0x00), "E466E5BC086D")

        assert self.proto.is_v21_settings_response(settings_ack) is True
        assert self.proto.is_v21_settings_response(status_ack) is False

    def test_feaa_status_encrypted_matches_btsnoop(self):
        """Encrypted status query must match @BradleyDeLar btsnoop capture."""
        proto = ProtocolCBFF()
        proto.set_device_sn("DC32623528D3")
        pkt = proto.build_command(0, 0, 1234)
        expected = bytes.fromhex("ca884041485d4151c2")
        assert pkt == bytearray(expected)

    def test_feaa_set_level_encrypted_matches_btsnoop(self):
        """Encrypted set level 10 must match @BradleyDeLar btsnoop capture."""
        proto = ProtocolCBFF()
        proto.set_device_sn("DC32623528D3")
        pkt = proto.build_command(5, 10, 1234)  # level 10
        # Decrypted: fe aa 00 00 0d 00 01 01 01 0a ff ff c0
        expected = bytes.fromhex("ca8840414c5d405072008ffcbd")
        assert pkt == bytearray(expected)

    def test_feaa_setting_without_snapshot_is_rejected(self):
        with pytest.raises(ValueError):
            self.proto.build_command(14, 2, 1234)

    def test_feaa_set_mode_level(self):
        """Set mode to level uses cmd1=0x01, cmd2=0x01 with level payload."""
        pkt = self.proto.build_command(2, 1, 1234)
        assert pkt[8] == 1  # mode=level
        assert pkt[9] == 5  # default level 5 (no prior state)

    def test_feaa_set_mode_temperature(self):
        """Set mode to temperature uses cmd1=0x01, cmd2=0x01 with temp payload."""
        pkt = self.proto.build_command(2, 2, 1234)
        assert pkt[8] == 2  # mode=temperature
        assert pkt[9] == 21  # default 21°C (no prior state)

    def test_feaa_set_mode_remembers_last_param(self):
        """Set mode uses last known param for the target mode."""
        # First, heater reports level mode at level 8
        data = _make_cbff_data(run_mode=1, run_param=8)
        self.proto.parse(data)
        # Switch to temperature (no prior temp state → default 21)
        pkt = self.proto.build_command(2, 2, 1234)
        assert pkt[8] == 2
        assert pkt[9] == 21
        # Now heater reports temp mode at 30°C
        data = _make_cbff_data(run_mode=2, run_param=30, now_gear=6)
        self.proto.parse(data)
        # Switch back to level (last level was 8)
        pkt = self.proto.build_command(2, 1, 1234)
        assert pkt[8] == 1
        assert pkt[9] == 5  # default because last_mode was temp, not level

    def test_feaa_unsupported_commands_are_not_queries(self):
        for command in (10, 11, 12, 13):
            with pytest.raises(ValueError):
                self.proto.build_command(command, 0, 1234)

    def test_feaa_auto_start_stop_uses_native_settings_write(self):
        """CBFF carries the app's retained settings into the 03/01 write."""
        self.proto.parse(
            _make_cbff_data(
                temp_unit=0xF1,
                altitude_unit=0xF2,
                heater_offset=-2,
                language=3,
                tank_volume=5,
                pump_byte=7,
                backlight=40,
                startup_temp_diff=4,
                shutdown_temp_diff=6,
                wifi=1,
                auto_start_stop=0,
            )
        )

        pkt = self.proto.build_command(18, 1, 1234)

        assert self.proto.supports_auto_start_stop is True
        assert pkt[6:8] == bytes((0x03, 0x01))
        assert pkt[8:21] == bytes((128, 129, 0, 0, 254, 3, 5, 7, 40, 4, 6, 1, 1))
        assert pkt[-1] == sum(pkt[:-1]) & 0xFF

    def test_feaa_auto_start_stop_without_capability_is_rejected(self):
        self.proto.parse(_make_cbff_data(auto_start_stop=255))
        with pytest.raises(ValueError):
            self.proto.build_command(18, 1, 1234)

    def test_feaa_update_last_state_level(self):
        """Parsing level mode updates _last_mode and _last_param."""
        data = _make_cbff_data(run_mode=1, run_param=8)
        self.proto.parse(data)
        assert self.proto._last_mode == 1  # FEAA_MODE_LEVEL
        assert self.proto._last_param == 8

    def test_feaa_update_last_state_temperature(self):
        """Parsing temperature mode updates _last_mode and _last_param."""
        data = _make_cbff_data(run_mode=2, run_param=25, now_gear=6)
        self.proto.parse(data)
        assert self.proto._last_mode == 2  # FEAA_MODE_TEMPERATURE
        assert self.proto._last_param == 25

    def test_feaa_update_last_state_ventilation(self):
        """Parsing ventilation mode updates _last_mode and _last_param."""
        data = _make_cbff_data(run_mode=3, run_param=7)
        self.proto.parse(data)
        assert self.proto._last_mode == 3  # FEAA_MODE_VENTILATION
        assert self.proto._last_param == 7

    def test_feaa_power_cycle_with_state(self):
        """Full power cycle: parse status → power off → power on preserves state."""
        # Heater is running in temp mode at 26°C
        data = _make_cbff_data(run_mode=2, run_param=26, now_gear=5, run_state=1)
        self.proto.parse(data)
        # Power off
        off_pkt = self.proto.build_command(3, 0, 1234)
        assert off_pkt[8] == 2  # temp mode
        assert off_pkt[9] == 26  # 26°C
        # Power on (should resume same mode/param)
        on_pkt = self.proto.build_command(3, 1, 1234)
        assert on_pkt[8] == 2  # temp mode
        assert on_pkt[9] == 26  # 26°C

    def test_feaa_set_level_updates_state(self):
        """Setting level via cmd 5 should be reflected in next power on."""
        # Parse initial state
        data = _make_cbff_data(run_mode=1, run_param=3)
        self.proto.parse(data)
        assert self.proto._last_param == 3
        # After setting level 7, heater reports back
        data = _make_cbff_data(run_mode=1, run_param=7)
        self.proto.parse(data)
        # Power on should use level 7
        pkt = self.proto.build_command(3, 1, 1234)
        assert pkt[8] == 1  # level mode
        assert pkt[9] == 7  # level 7

    def test_is_heater_protocol(self):
        assert isinstance(self.proto, HeaterProtocol)

    def test_is_not_vevor_command_mixin(self):
        """CBFF no longer inherits VevorCommandMixin - uses FEAA directly."""
        assert not isinstance(self.proto, VevorCommandMixin)


# ProtocolHeatGenie (mode=8, Boygu/HeatGenie)
# ---------------------------------------------------------------------------


def _make_heatgenie_status(flags: int = 0x2F) -> bytearray:
    protocol = ProtocolHeatGenie()
    frame = bytearray(50)
    frame[0] = 0xAA
    frame[1] = 9
    frame[7] = 0xF2
    registers = memoryview(frame)[8:48]
    registers[0] = 3
    registers[1] = flags
    registers[2:4] = (126).to_bytes(2, "little")
    registers[6:8] = (215).to_bytes(2, "little", signed=True)
    registers[8:10] = (315).to_bytes(2, "little", signed=True)
    registers[16:18] = (123).to_bytes(2, "little", signed=True)
    registers[18:20] = (456).to_bytes(2, "little", signed=True)
    registers[32] = 5
    registers[33] = 22
    frame[-2:] = protocol.crc16(frame[:-2]).to_bytes(2, "big")
    return frame


class TestProtocolHeatGenie:
    """Tests for frames and register fields verified from the HeatGenie app."""

    def setup_method(self):
        self.proto = ProtocolHeatGenie()

    def test_app_command_frames(self, monkeypatch):
        monkeypatch.setattr("diesel_heater_ble.protocol.randrange", lambda _: 0)
        assert self.proto.build_command(1, 0, 0)[:6] == bytearray((0xAA, 0, 0x65, 2, 20, 30))
        assert self.proto.build_command(2, 1, 0)[:6] == bytearray((0xAA, 0, 0x66, 0, 0, 1))
        assert self.proto.build_command(3, 1, 0).hex() == "aa00610100007f7c"
        assert self.proto.build_command(3, 0, 0).hex() == "aa0061020000262c"
        assert self.proto.build_command(4, 20, 0)[:6] == bytearray((0xAA, 0, 0x66, 1, 0, 20))
        assert self.proto.build_command(5, 6, 0)[:6] == bytearray((0xAA, 0, 0x66, 2, 0, 6))
        assert self.proto.build_command(15, 1, 0).hex() == "aa00610a00008f8d"
        self.proto.parse(_make_heatgenie_status(flags=0x3F))
        assert self.proto.build_command(4, 68, 0)[:6] == bytearray((0xAA, 0, 0x66, 1, 1, 68))
        assert self.proto.build_time_sync(0, 12, 34)[:6] == bytearray((0xAA, 0, 0x66, 3, 12, 34))

    def test_parses_button_acknowledgement_used_by_the_app(self):
        frame = bytearray((0xAA, 0, 0x41, 0, 0xAE, 0, 0, 0))
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")

        assert self.proto.parse_command_ack(frame) == (True, 0xAE)

        frame[3] = 1
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")
        assert self.proto.parse_command_ack(frame) == (False, 0xAE)

    def test_rejects_invalid_button_acknowledgement(self):
        frame = bytearray((0xAA, 0, 0x41, 0, 0xAE, 0, 0, 0))
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")
        frame[4] ^= 1

        assert self.proto.parse_command_ack(frame) is None

    def test_parses_captured_extended_f2_frame(self):
        frame = bytearray.fromhex(
            "aa09ff06000000f2332572002003d2001c08210000008b0bf87ff87f00000440b1145942000000000510000000000000af0c6409"
        )

        parsed = self.proto.parse(frame)

        assert parsed is not None
        assert parsed["supply_voltage"] == 11.4
        assert parsed["cab_temperature"] == 21.0
        assert parsed["set_level"] == 5
        assert parsed["set_temp"] == 16

    def test_rejects_corrupted_extended_f2_frame(self):
        frame = bytearray.fromhex(
            "aa09ff06000000f2332572002003d2001c08210000008b0bf87ff87f00000440b1145942000000000510000000000000af0c6409"
        )
        frame[20] ^= 0x01

        assert not self.proto.is_status_frame(frame)
        assert self.proto.parse(frame) is None

    def test_idle_state_and_button_echo_match_the_controller_report(self):
        frame = _make_heatgenie_status()
        frame[8] = 5
        frame[42] = 2
        frame[43] = 0xAE
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")

        parsed = self.proto.parse(frame)

        assert parsed is not None
        assert parsed["running_state"] == 0
        assert parsed["running_step"] == 0
        assert parsed["heatgenie_raw_state"] == 5
        assert parsed["heatgenie_last_button"] == 2
        assert parsed["heatgenie_last_button_nonce"] == 0xAE

    def test_cooldown_reports_power_off(self):
        frame = _make_heatgenie_status()
        frame[8] = 4
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")

        parsed = self.proto.parse(frame)

        assert parsed is not None
        assert parsed["running_state"] == 0
        assert parsed["running_step"] == 4

    def test_error_state_does_not_alias_generic_ventilation(self):
        frame = _make_heatgenie_status()
        frame[8] = 6
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")

        parsed = self.proto.parse(frame)

        assert parsed is not None
        assert parsed["running_state"] == 0
        assert parsed["running_step"] is None
        assert parsed["heatgenie_raw_state"] == 6

    def test_power_state_matches_the_app_state_table(self):
        for state in range(10):
            frame = _make_heatgenie_status()
            frame[8] = state
            frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")

            parsed = self.proto.parse(frame)

            assert parsed is not None
            assert parsed["running_state"] == int(state in (1, 2, 3))

    def test_parses_independent_temperature_and_component_fields(self):
        parsed = self.proto.parse(_make_heatgenie_status())
        assert parsed is not None
        assert parsed["intake_temperature"] == 12.3
        assert parsed["outlet_temperature"] == 45.6
        assert parsed["pump_active"]
        assert parsed["fan_active"]
        assert parsed["glow_plug_active"]

    def test_parses_52_byte_controller_status_frame(self):
        """Accept the full-notification CRC used by newer HeatGenie controllers."""
        frame = bytearray.fromhex(
            "aa09ff06000000f2332572002003d2001c08210000008b0bf87ff87f00000440b1145942000000000510000000000000af0c6409"
        )

        parsed = self.proto.parse(frame)

        assert parsed is not None
        assert parsed["supply_voltage"] == 11.4
        assert parsed["cab_temperature"] == 21.0
        assert parsed["case_temperature"] == 207.6
        assert parsed["set_level"] == 5
        assert parsed["set_temp"] == 16
        assert parsed["intake_temperature"] is None
        assert parsed["outlet_temperature"] is None

    def test_rejects_corrupted_52_byte_controller_status_frame(self):
        """The extended report must retain its full-frame CRC validation."""
        frame = bytearray.fromhex(
            "aa09ff06000000f2332572002003d2001c08210000008b0bf87ff87f00000440b1145942000000000510000000000000af0c6409"
        )
        frame[20] ^= 0x01

        assert not self.proto.is_status_frame(frame)
        assert self.proto.parse(frame) is None

    def test_rejects_crc_valid_unverified_status_length(self):
        """Only the captured 50-byte base and 52-byte extension are supported."""
        frame = bytearray.fromhex(
            "aa09ff06000000f2332572002003d2001c08210000008b0bf87ff87f00000440b1145942000000000510000000000000af0c6409"
        )
        frame[1] = 10
        frame[-2:-2] = b"\x00\x00"
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")

        assert len(frame) == 54
        assert not self.proto.is_status_frame(frame)
        assert self.proto.parse(frame) is None

    def test_unsupported_temperatures_are_not_reported(self):
        frame = _make_heatgenie_status()
        frame[24:26] = (32760).to_bytes(2, "little", signed=True)
        frame[26:28] = (32760).to_bytes(2, "little", signed=True)
        frame[-2:] = self.proto.crc16(frame[:-2]).to_bytes(2, "big")
        parsed = self.proto.parse(frame)
        assert parsed is not None
        assert parsed["intake_temperature"] is None
        assert parsed["outlet_temperature"] is None
