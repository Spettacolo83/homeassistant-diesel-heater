"""Regression coverage for current AirHeaterPro and AirHeaterBLE builds."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater import coordinator as source
from custom_components.diesel_heater.const import NOTIFY_UUID
from custom_components.diesel_heater.fan import VevorHeaterFan
from diesel_heater_ble import ProtocolAA55Encrypted, ProtocolAA66Encrypted, ProtocolCBFF
from tests.test_audit_repairs import abba_status
from tests.test_coordinator import create_mock_coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize("valid_status", [True, False])
async def test_split_ffe0_abba_requires_status_before_clock(valid_status):
    coordinator = create_mock_coordinator()
    notifier = SimpleNamespace(uuid=NOTIFY_UUID, properties=["notify"])
    writer = SimpleNamespace(uuid=source.CHARACTERISTIC_UUID, properties=["write"])
    client = SimpleNamespace(
        is_connected=True,
        services=[SimpleNamespace(uuid=source.SERVICE_UUID, characteristics=[writer, notifier])],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    command_headers = []
    query = bytes.fromhex("BA AB 04 CC")
    clock = bytes.fromhex("BA AB 05 EA")

    async def respond(char, packet, response):
        assert char is writer
        assert response is True
        client.start_notify.assert_awaited()
        command_headers.append(bytes(packet[:4]))
        if packet[:4] == query:
            status = abba_status(unit=0, target=21)
            if not valid_status:
                status = status[:8]
            coordinator._notification_callback(0, status)

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        if valid_status:
            await coordinator._ensure_connected()
            assert coordinator.protocol_mode == 5
            assert coordinator.data["set_temp"] == 21
            client.start_notify.assert_awaited_once_with(notifier.uuid, coordinator._notification_callback)
            await coordinator._cleanup_connection()
            await coordinator._ensure_connected()
            assert command_headers == [query, clock, query] * 2
        else:
            with pytest.raises(source.BleakError, match="No valid ABBA status"):
                await coordinator._ensure_connected()
            assert command_headers == [query]
            assert coordinator.protocol_mode == 0
            client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("version, level_flag, expected", [(6, 0xF0, 5), (6, 0, 5), (5, 0xF0, 4), (5, 0, None)])
@pytest.mark.parametrize("protocol_type", [ProtocolAA55Encrypted, ProtocolAA66Encrypted])
def test_encrypted_aa_reports_app_backed_level_limit(protocol_type, version, level_flag, expected):
    packet = bytearray(48)
    packet[17] = level_flag
    packet[44] = version
    parsed = protocol_type().parse(packet)
    assert parsed.get("aa_level_limit") == expected


@pytest.mark.parametrize("gear_flag, expected", [(0, None), (1, 4), (2, 5), (3, None)])
def test_feaa_metadata_reports_app_backed_level_limit(gear_flag, expected):
    protocol = ProtocolCBFF()
    payload = bytearray(20)
    payload[19] = gear_flag
    packet = protocol._build_feaa(0x80, 0x03, payload)
    assert protocol.parse_metadata_response(packet).get("cbff_level_limit") == expected
    packet = protocol._build_feaa(0x80, 0x03, payload[:19])
    assert "cbff_level_limit" not in protocol.parse_metadata_response(packet)


def test_air_conditioner_frames_do_not_select_heater_protocol():
    coordinator = create_mock_coordinator()
    with patch.object(coordinator, "_queue_v21_handshake") as handshake:
        coordinator._notification_callback(0, bytearray.fromhex("aa770a0100"))
        assert coordinator.protocol_mode == 0
        assert coordinator._notification_data is None
        handshake.assert_not_called()

    protocol = coordinator._protocols[6]
    protocol.set_device_sn("AABBCCDDEEFF")
    packet = protocol._build_feaa(0x86, 0, b"\x01")
    packet[2] = 10
    packet[-1] = sum(packet[:-1]) & 0xFF
    encrypted = protocol._encrypt_cbff(packet, "AABBCCDDEEFF")
    assert not protocol.is_feaa_frame(packet)
    assert not protocol.is_feaa_frame(encrypted)
    assert protocol.v21_handshake_result(encrypted) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode, key, limit, command",
    [(2, "aa_level_limit", 4, 4), (4, "aa_level_limit", 5, 4), (6, "cbff_level_limit", 5, 5)],
)
async def test_confirmed_level_limit_applies_to_entity_and_wire(mode, key, limit, command):
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = mode
    fan = VevorHeaterFan(coordinator)
    assert fan.speed_count == 10
    coordinator.data[key] = limit
    coordinator.data["set_level"] = limit
    assert fan.speed_count == limit
    assert fan._ordered_levels == [str(level) for level in range(1, limit + 1)]
    with (
        patch.object(coordinator, "_send_command", new_callable=AsyncMock, return_value=True) as send,
        patch.object(coordinator, "_refresh_after_control_command", new_callable=AsyncMock),
    ):
        assert await coordinator.async_set_level(10)
        send.assert_awaited_once_with(command, limit)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode, board, state, expected",
    [(2, 5, 1, True), (4, 5, 2, True), (4, 6, 1, False), (4, 5, 0, False)],
)
async def test_encrypted_aa_max_heat_is_capability_gated(mode, board, state, expected):
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = mode
    coordinator.data.update(motherboard_version=board, running_state=state)
    with (
        patch.object(coordinator, "_send_command", new_callable=AsyncMock, return_value=True) as send,
        patch.object(coordinator, "_refresh_after_control_command", new_callable=AsyncMock),
    ):
        assert await coordinator.async_set_mode(4) is expected
        if expected:
            send.assert_awaited_once_with(2, 4)
        else:
            send.assert_not_awaited()
