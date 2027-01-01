"""Sunster APK-backed CBFF Max Heat command and status coverage."""

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater.number import VevorHeaterLevelNumber
from custom_components.diesel_heater.select import VevorHeaterModeSelect
from custom_components.diesel_heater.sensor import VevorRunningModeSensor
from diesel_heater_ble import ProtocolCBFF
from tests.test_cbff_ventilation_clock import settings_controller, status
from tests.test_coordinator import create_mock_coordinator


@pytest.mark.parametrize("board", [0, 1, 10, 11, 20, 21])
@pytest.mark.parametrize("power", [1, 2])
def test_cbff_max_heat_requires_app_supported_board_and_power(board, power):
    protocol = ProtocolCBFF()
    protocol.set_device_sn("E466E5BC086D")
    parsed = protocol.parse(status(board=board, mode=2, power=power, level=13))
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = 6
    coordinator.data.update(parsed)
    selector = VevorHeaterModeSelect(coordinator)
    assert ("max_heat" in selector.options) == (board in (1, 10))

    if board in (1, 10) and power == 2:
        packet = protocol.build_command(2, 4, 1234)
        decoded = protocol._decrypt_cbff(packet, "E466E5BC086D")
        assert decoded[6:12] == bytes((1, 1, 4, 13, 255, 255))
    else:
        with pytest.raises(ValueError, match="powered-on"):
            protocol.build_command(2, 4, 1234)


@pytest.mark.parametrize("encrypted", [False, True])
def test_cbff_max_heat_status_and_power_commands_preserve_native_mode(encrypted):
    h = create_mock_coordinator()
    h._protocol_mode = 6
    p = h._protocol = h._protocols[6]
    serial = "E466E5BC086D"
    frame = status(board=1, mode=4, level=10)
    frame[13] = 8
    frame[43] = 4
    frame[-1] = sum(frame[:-1]) & 255
    if encrypted:
        p.set_device_sn(serial)
        frame = p._encrypt_cbff(frame, serial)
    h.data.update(p.parse(frame))
    h.data["connected"] = True

    assert VevorHeaterModeSelect(h).current_option == "max_heat"
    assert VevorRunningModeSensor(h).native_value == "max_heat"
    assert h.data["set_temp"] is None
    assert h.data["set_level"] == 8
    assert not VevorHeaterLevelNumber(h).available
    for arg in (0, 1):
        command = p.build_command(3, arg, 1234)
        if encrypted:
            command = p._decrypt_cbff(command, serial)
        assert command[6:12] == bytes((1, arg, 4, 10, 255, 255))


@pytest.mark.parametrize(
    ("reply", "expected"),
    [("ack", False), ("wrong_mode", False), ("invalid_status", False), ("status", True)],
)
@pytest.mark.asyncio
async def test_cbff_max_heat_selection_waits_for_matching_telemetry(reply, expected):
    h, p, _, _ = settings_controller()
    h._notification_callback(0, status(board=1, mode=2, level=13))
    h.async_request_refresh = AsyncMock()

    async def write(packet):
        assert packet[6:12] == bytes((1, 1, 4, 13, 255, 255))
        frame = status(board=1, mode=2 if reply == "wrong_mode" else 4)
        if reply == "invalid_status":
            frame[23:25] = bytes((255, 255))
        h._notification_callback(
            0,
            p._build_feaa(0x81, 1, b"" if reply == "ack" else frame[8:-1]),
        )

    h._write_gatt = AsyncMock(side_effect=write)
    with patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()):
        assert await h.async_set_mode(4) is expected
    assert (h.data["running_mode"] == 4) is expected
    assert h.async_request_refresh.await_count == int(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize(("family", "power"), [(6, 0), (4, 1), (5, 1), (8, 1)])
async def test_max_heat_requests_never_start_or_change_an_unsupported_heater(family, power):
    h = create_mock_coordinator()
    h._protocol_mode = family
    h.data.update(cbff_mainboard_type=1, running_state=power, connected=True)
    h._send_command = AsyncMock()
    assert not await h.async_set_mode(4)
    h._send_command.assert_not_awaited()


@pytest.mark.parametrize(
    ("requested_mode", "expected_param"),
    [(1, 5), (2, 21), (3, 7)],
)
def test_cbff_other_modes_can_be_selected_after_max_heat(requested_mode, expected_param):
    p = ProtocolCBFF()
    p.parse(status(board=1, mode=1, level=7))
    p.parse(status(board=1, mode=4, level=10))
    packet = p.build_command(2, requested_mode, 1234)
    assert packet[6:12] == bytes((1, 1, requested_mode, expected_param, 255, 255))

    reply = status(board=1, mode=requested_mode, level=expected_param)
    assert p.reports_run_mode(reply, requested_mode)
    assert p.parse(reply)["running_mode"] == requested_mode
