"""App-backed extended AA settings and HeatGenie fan-only frames."""

import pytest

from diesel_heater_ble import ProtocolAA55Encrypted, ProtocolAA66Encrypted, ProtocolHeatGenie


@pytest.mark.parametrize("protocol", [ProtocolAA55Encrypted, ProtocolAA66Encrypted])
@pytest.mark.parametrize("unit,writable", [(0x81, True), (0xF1, False)])
def test_packed_display_unit_changes_target_only(protocol, unit, writable):
    frame = bytearray(48)
    frame[9], frame[26], frame[27], frame[30], frame[33], frame[36] = 68, 0x84, unit, 0x81, 200, 255
    data = protocol().parse(frame)
    assert data["temp_unit"] == 1 and data["supports_temp_unit"] is writable
    assert data["set_temp"] == 20 and data["cab_temperature"] == 20
    assert data["language"] == 4 and data["altitude_unit"] == 1
    assert data["supports_backlight"]


def test_heatgenie_fan_only_is_button_nine_and_not_heat_on():
    protocol = ProtocolHeatGenie()
    frame = protocol.build_command(101, 0, 0)
    assert len(frame) == 8 and frame[2:4] == bytes((0x61, 9))
    assert frame[5] == 0 and protocol.crc16(frame) == 0
    status = bytearray(50)
    status[0], status[1], status[7], status[8], status[9], status[40] = 0xAA, 9, 0xF2, 8, 4, 10
    status[-2:] = protocol.crc16(status[:-2]).to_bytes(2, "big")
    data = protocol.parse(status)
    assert data["running_mode"] == 3 and data["set_level"] == 5
    assert data["running_state"] == 0 and data["fan_active"]
