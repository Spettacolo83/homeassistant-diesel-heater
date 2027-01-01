"""Replay FDIK app commands and Menno000's captured notifications."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.diesel_heater import _platforms_for, button, sensor, switch
from custom_components.diesel_heater import coordinator as source
from custom_components.diesel_heater.const import PROTOCOL_MODE_FDIK
from diesel_heater_ble import ProtocolFDIK
from tests.test_coordinator import create_mock_coordinator

QUERY = bytes.fromhex("aa5502cc00cd")
TOGGLE = bytes.fromhex("aa5503bb01be")
STANDBY = bytes.fromhex("aa55bd00320cfa")
ACK = bytes.fromhex("aa55dd000303e2")
ADDRESS = "EC:B1:AC:00:78:57"


def status_for(state):
    """Build synthetic fixtures for the app's documented state values."""
    status = bytearray(STANDBY)
    status[3] = state
    status[-1] = sum(status[:-1]) & 0xFF
    return status


@pytest.mark.parametrize(
    "command, argument, expected",
    [
        (1, 0, QUERY),
        (3, 0, TOGGLE),
        (3, 1, TOGGLE),
        (5, 1, bytes.fromhex("aa5503bb02bf")),
        (5, -1, bytes.fromhex("aa5503bb03c0")),
        (2, 1, bytes.fromhex("aa5503bb05c2")),
        (2, 2, bytes.fromhex("aa5503bb06c3")),
    ],
)
def test_documented_app_command(command, argument, expected):
    assert ProtocolFDIK().build_command(command, argument, 1234) == expected


def test_captured_status_and_ack_are_distinct():
    protocol = ProtocolFDIK()
    state = protocol.parse(bytearray(STANDBY))
    assert state["running_state"] == 0
    assert state["running_step"] == 0
    assert state["cab_temperature"] == 20
    assert state["supply_voltage"] == 12
    assert protocol.parse(bytearray(ACK))["set_level"] == 3
    assert protocol.parse(bytearray.fromhex("aa55bd00320cfb")) is None
    assert protocol.parse(status_for(255))["running_state"] is None


def setup_transport():
    coordinator = create_mock_coordinator()
    coordinator._address = ADDRESS
    coordinator._protocols[PROTOCOL_MODE_FDIK] = ProtocolFDIK()
    coordinator._fdik_session_verified = False
    writer = SimpleNamespace(uuid=source.ABBA_WRITE_UUID, properties=["write"])
    notifier = SimpleNamespace(uuid=source.ABBA_NOTIFY_UUID, properties=["notify"])
    service = SimpleNamespace(uuid=source.ABBA_SERVICE_UUID, characteristics=[writer, notifier])
    client = SimpleNamespace(
        is_connected=True,
        services=[service],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    advertisement = SimpleNamespace(
        service_uuids=[],
        name="Heater5025",
        manufacturer_data={0xB1EC: bytes.fromhex("ac007857")},
    )
    return coordinator, client, writer, notifier, advertisement


@pytest.mark.asyncio
async def test_discovery_control_entities_and_reconnect():
    coordinator, client, writer, notifier, advertisement = setup_transport()

    async def reply(char, packet, *, response):
        assert char is writer
        assert response
        assert packet == QUERY
        client.start_notify.assert_awaited()
        coordinator._notification_callback(0, bytearray(ACK))
        coordinator._notification_callback(0, bytearray(STANDBY))

    client.write_gatt_char.side_effect = reply
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.bluetooth, "async_last_service_info", return_value=advertisement),
    ):
        await coordinator._ensure_connected()
        assert coordinator.protocol_mode == PROTOCOL_MODE_FDIK
        client.start_notify.assert_awaited_once_with(notifier.uuid, coordinator._notification_callback)
        assert coordinator.data["connected"]
        assert coordinator.data["supply_voltage"] == 12
        assert not coordinator.supports_time_sync
        assert len(_platforms_for(coordinator)) == 3

        entry = SimpleNamespace(runtime_data=coordinator, data={})
        for platform, expected in (
            (
                sensor,
                {
                    "cab_temp",
                    "supply_voltage",
                    "protocol",
                    "signal_strength",
                    "bluetooth_connection_source",
                    "running_step",
                    "running_mode",
                    "set_level",
                    "fdik_target_temperature",
                    "fdik_fault_code",
                },
            ),
            (switch, {"power"}),
            (button, {"level_up", "level_down", "level_mode", "temperature_mode"}),
        ):
            add = Mock()
            await platform.async_setup_entry(coordinator.hass, entry, add)
            assert {entity._attr_translation_key for entity in add.call_args.args[0]} == expected

        await coordinator._cleanup_connection()
        await coordinator._ensure_connected()
        assert await coordinator._send_command(1, 0)
        assert client.start_notify.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "states, enabled, expected, writes",
    [
        ([0, 1], True, True, [QUERY, TOGGLE, QUERY]),
        ([1, 2], False, True, [QUERY, TOGGLE, QUERY]),
        ([4, 0], False, True, [QUERY, TOGGLE, QUERY]),
        ([0], False, True, [QUERY]),
        ([1], True, True, [QUERY]),
        ([2], True, False, [QUERY]),
        ([255], False, False, [QUERY]),
        ([0, 0, 0, 0], True, False, [QUERY, TOGGLE, QUERY, QUERY, QUERY]),
        ([None], True, False, [QUERY]),
    ],
)
async def test_power_is_idempotent_and_never_retries_toggle(states, enabled, expected, writes):
    coordinator, client, writer, notifier, _ = setup_transport()
    coordinator._client = client
    coordinator._active_char_uuid = notifier.uuid
    coordinator._characteristic = notifier
    coordinator._abba_write_char = writer
    coordinator._protocol_mode = PROTOCOL_MODE_FDIK
    coordinator._fdik_session_verified = True
    coordinator._protocol = coordinator._protocols[PROTOCOL_MODE_FDIK]
    coordinator._notification_data = bytearray(STANDBY)
    actual_writes = []
    replies = iter(states)

    async def reply(char, packet, *, response):
        assert char is writer
        assert response
        actual_writes.append(bytes(packet))
        if packet == QUERY:
            state = next(replies)
            if state is not None:
                coordinator._notification_callback(0, status_for(state))
        else:
            assert packet == TOGGLE
            coordinator._notification_callback(0, bytearray(ACK))

    client.write_gatt_char.side_effect = reply
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        assert await coordinator.async_fdik_control(3, int(enabled)) is expected
    assert actual_writes == writes


@pytest.mark.asyncio
async def test_relative_and_mode_buttons_send_once_without_fake_state():
    coordinator, client, writer, notifier, _ = setup_transport()
    coordinator._client = client
    coordinator._active_char_uuid = notifier.uuid
    coordinator._characteristic = notifier
    coordinator._abba_write_char = writer
    coordinator._protocol_mode = PROTOCOL_MODE_FDIK
    coordinator._fdik_session_verified = True
    coordinator._protocol = coordinator._protocols[PROTOCOL_MODE_FDIK]
    coordinator.data.pop("running_mode")
    coordinator.data.pop("set_level", None)
    add = Mock()
    await button.async_setup_entry(coordinator.hass, SimpleNamespace(runtime_data=coordinator, data={}), add)
    # The established protocol is insufficient until this BLE session verifies it.
    coordinator._fdik_session_verified = False
    assert not await coordinator.async_fdik_control(5, 1)
    client.write_gatt_char.assert_not_awaited()
    coordinator._fdik_session_verified = True

    async def reply(char, packet, *, response):
        if packet == QUERY:
            coordinator._notification_callback(0, bytearray(STANDBY))
        else:
            coordinator._notification_callback(0, bytearray(ACK))

    client.write_gatt_char.side_effect = reply
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        for entity in add.call_args.args[0]:
            entity.name = entity._attr_translation_key
            with pytest.raises(HomeAssistantError):
                await entity.async_press()
    assert not await coordinator.async_fdik_control(10, 0)
    assert not await coordinator.async_fdik_control(5, 4)
    assert not await coordinator.async_set_level(1)
    assert "running_mode" not in coordinator.data
    assert "set_level" not in coordinator.data
    assert all(call.args[1] == QUERY for call in client.write_gatt_char.await_args_list)


@pytest.mark.asyncio
async def test_alternating_status_fault_and_control_echo():
    coordinator, client, writer, notifier, _ = setup_transport()
    coordinator._client = client
    coordinator._active_char_uuid = notifier.uuid
    coordinator._characteristic = notifier
    coordinator._abba_write_char = writer
    coordinator._is_abba_device = True

    def report(kind, first, second, third):
        body = bytes((0xAA, 0x55, kind, first, second, third))
        return bytearray(body + bytes((sum(body) & 255,)))

    dd = report(0xDD, 1, 22, 4)
    replies = iter((dd, STANDBY, dd, dd, report(0xDD, 1, 23, 4), status_for(2)))

    async def reply(char, packet, *, response):
        coordinator._notification_callback(0, bytearray(next(replies) if packet == QUERY else ACK))

    client.write_gatt_char.side_effect = reply
    assert await coordinator._probe_fdik_status()
    assert coordinator.data.get("set_level") is None
    assert await coordinator._send_command(1, 0)
    assert coordinator.data["fdik_target_temperature"] == 22
    assert coordinator.data["set_level"] == 4
    assert coordinator.data["supply_voltage"] == 12
    assert await coordinator.async_fdik_control(5, 1)
    assert coordinator.data["set_level"] == 4
    coordinator._notification_callback(0, report(0xED, 5, 0, 0))
    assert sensor.FDIKFaultSensor(coordinator).native_value == "fdik_e05_overheating"
    assert await coordinator._send_command(1, 0)
    assert coordinator.data["running_step"] == source.RUNNING_STEP_COOLDOWN
    assert coordinator.data["supply_voltage"] == 12


@pytest.mark.asyncio
async def test_unrelated_notification_does_not_satisfy_fdik_poll():
    coordinator, client, writer, notifier, _ = setup_transport()
    coordinator._client = client
    coordinator._active_char_uuid = notifier.uuid
    coordinator._characteristic = notifier
    coordinator._abba_write_char = writer
    coordinator._protocol_mode = PROTOCOL_MODE_FDIK
    coordinator._fdik_session_verified = True

    async def reply(*args, **kwargs):
        coordinator._notification_data = bytearray.fromhex("abba00000000")

    client.write_gatt_char.side_effect = reply
    assert not await coordinator._probe_fdik_status(timeout=0.05, require_bd=False)


async def test_release_rediscovers_fdik_and_requires_fresh_bd():
    coordinator, client, writer, _, advertisement = setup_transport()
    coordinator._release_between_polls = True
    coordinator._ble_release_pending = False

    async def connect(*args, **kwargs):
        client.is_connected = True
        return client

    async def disconnect():
        client.is_connected = False

    async def reply(char, packet, *, response):
        assert char is writer
        assert packet == QUERY
        callback = client.start_notify.await_args.args[1]
        callback(0, bytearray(ACK))
        callback(0, bytearray(STANDBY))

    client.disconnect.side_effect = disconnect
    client.write_gatt_char.side_effect = reply
    with (
        patch.object(source, "establish_connection", AsyncMock(side_effect=connect)),
        patch.object(source.bluetooth, "async_last_service_info", return_value=advertisement),
    ):
        for _ in range(2):
            status = await coordinator._async_update_data()
            assert status["connected"] and status["supply_voltage"] == 12
            assert coordinator._client is None
            assert not coordinator._fdik_session_verified
    assert client.start_notify.await_count == 2
