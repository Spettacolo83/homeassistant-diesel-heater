"""Regressions for the remaining APK audit findings, combined with PRs 202/224."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.diesel_heater import async_unload_entry
from custom_components.diesel_heater import coordinator as source
from custom_components.diesel_heater.climate import HVACMode, VevorHeaterClimate
from diesel_heater_ble import ProtocolABBA, ProtocolHcalory

from .test_coordinator import create_mock_coordinator
from .test_fdik import ACK, QUERY, setup_transport
from .test_heatgenie_priming import heater


@pytest.mark.asyncio
@pytest.mark.parametrize("attempt", [3, 4])
async def test_reconnect_backoff_precedes_connect_deadline(attempt):
    c = create_mock_coordinator()
    c._client = None
    c._connection_attempts = attempt
    c._last_connection_attempt = 100
    clock = [100.0]
    deadlines = []

    async def sleep(seconds):
        assert not deadlines
        clock[0] += seconds

    @asynccontextmanager
    async def timeout(seconds):
        deadlines.append(seconds)
        yield
        deadlines.pop()

    async def establish():
        assert deadlines == [20.0]
        assert clock[0] >= 120

    c._ensure_connected = AsyncMock(side_effect=establish)
    with (
        patch.object(source.time, "time", lambda: clock[0]),
        patch.object(source.asyncio, "sleep", sleep),
        patch.object(source.asyncio, "timeout", timeout),
    ):
        await c._ensure_connected_with_timeout()
    c._ensure_connected.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [asyncio.CancelledError(), RuntimeError("save failed")])
async def test_unload_finishes_shutdown_even_if_save_fails(failure):
    c = SimpleNamespace(
        protocol_mode=4,
        async_save_data=AsyncMock(side_effect=failure),
        async_shutdown=AsyncMock(),
    )
    hass = MagicMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    with pytest.raises(type(failure)):
        await async_unload_entry(hass, SimpleNamespace(runtime_data=c, data={}))
    c.async_shutdown.assert_awaited_once()


@pytest.mark.parametrize("mode", [1, 2, 3, 4])
@pytest.mark.parametrize("command,argument,index", [(2, 2, 8), (3, 1, 3), (4, 22, 9)])
def test_aa_echoed_opcode_without_matching_value_is_not_confirmation(mode, command, argument, index):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    frame = bytearray(48 if mode in (2, 4) else 20)
    frame[2], frame[8] = command, 2
    frame[index] = argument
    assert c._aa_reply_confirms_value(frame, command, argument)
    frame[index] = 0
    assert not c._aa_reply_confirms_value(frame, command, argument)


@pytest.mark.parametrize("mode", [2, 4])
@pytest.mark.parametrize(
    "command,argument,index,wire",
    [
        (14, 4, 26, 0x84),
        (15, 1, 27, 0x81),
        (19, 1, 30, 0x81),
        (20, -2, 34, 254),
        (21, 255, 36, 255),
        (18, 1, 31, 1),
    ],
)
def test_extended_aa_settings_confirm_native_values(mode, command, argument, index, wire):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    frame = bytearray(48)
    frame[index] = wire
    assert c._aa_reply_confirms_value(frame, command, argument)
    frame[index] = 0
    assert not c._aa_reply_confirms_value(frame, command, argument)


@pytest.mark.asyncio
async def test_mvp2_rejects_control_after_failed_authentication():
    c = create_mock_coordinator()
    c._protocol_mode = 7
    c._protocol = MagicMock(needs_password_handshake=True)
    c._async_password_handshake = AsyncMock(return_value=False)
    c._write_gatt = AsyncMock()
    assert not await c._send_command(3, 1)
    c._write_gatt.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("running", [0, 1])
async def test_climate_propagates_power_write_failure(running):
    c = create_mock_coordinator()
    c.async_turn_on = AsyncMock(return_value=False)
    c.async_turn_off = AsyncMock(return_value=False)
    entity = VevorHeaterClimate(c, SimpleNamespace(data={}, options={}))
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT if running else HVACMode.OFF)


def test_heatgenie_ventilation_is_not_reported_as_off():
    c = heater()
    c.data.update(heatgenie_raw_state=8, running_state=0)
    entity = VevorHeaterClimate(c, SimpleNamespace(data={}, options={}))
    assert entity.hvac_mode == HVACMode.FAN_ONLY
    assert HVACMode.FAN_ONLY in entity.hvac_modes
    c._protocol_mode = 4
    assert HVACMode.FAN_ONLY not in entity.hvac_modes


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [1, 2])
@pytest.mark.parametrize("delta", [-1, 1])
@pytest.mark.parametrize("confirmed", [False, True])
async def test_fdik_steps_require_solicited_changed_dd(mode, delta, confirmed):
    c, client, writer, notifier, _ = setup_transport()
    c._client, c._characteristic, c._abba_write_char = client, notifier, writer
    c._active_char_uuid = notifier.uuid
    c._protocol_mode = source.PROTOCOL_MODE_FDIK
    c._fdik_session_verified = True
    c._protocol = c._protocols[c._protocol_mode]
    written = []

    def dd(value):
        body = bytes((0xAA, 0x55, 0xDD, mode - 1, value, value if mode == 1 else 3))
        return bytearray(body + bytes((sum(body) & 255,)))

    initial = 3 if mode == 1 else 22

    async def reply(char, packet, *, response):
        if packet == QUERY:
            c._notification_callback(0, dd(initial + delta if written and confirmed else initial))
        else:
            written.append(bytes(packet))
            c._notification_callback(0, bytearray(ACK))

    client.write_gatt_char.side_effect = reply
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        assert await c.async_fdik_control(5, delta) is confirmed
    assert len(written) == 1


def test_abba_preserves_zero_level_from_captured_standby():
    frame = bytearray.fromhex("abba11cc00000000000d002900160000000000008e")
    assert ProtocolABBA().parse(frame)["set_level"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_blf_poll_failure_arms_recovery_and_clears_client(monkeypatch, release):
    from .test_blf import FakeClient, install_fake

    c = install_fake(monkeypatch, FakeClient(), FakeClient())
    c._release_between_polls = release
    c.data = await c._async_update_data()
    c._consecutive_failures = 3
    c._ensure_connected_with_timeout = AsyncMock(side_effect=TimeoutError("connect"))
    c._should_auto_recover = MagicMock(return_value=True)
    c._async_recover_internally = AsyncMock()
    tasks = []
    c.create_background_task = lambda coroutine: tasks.append(coroutine)
    with pytest.raises(Exception, match="BLF status failed"):
        await c._async_update_data()
    assert c._consecutive_failures == 4
    assert not c.data["connected"]
    assert c._blf_session is None
    assert tasks
    for task in tasks:
        task.close()


@pytest.mark.parametrize("known", [None, 4, 8, 9])
def test_first_setup_can_repair_stored_neo_password_without_showing_foreign_options(known):
    from .test_heater_options import flow

    data = {"neo_password": 123456789}
    if known is not None:
        data["validated_protocol_mode"] = known
    f = flow(None, data=data)
    f._config_entry.runtime_data = None
    keys = f._applicable_options()
    assert ("neo_password" in keys) is (known is None)
    assert "cronus_heater_model" not in keys or known == 9


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["enumerate", "recover"])
@pytest.mark.parametrize("cancelled", [False, True])
async def test_recovery_errors_and_cancellation_always_cleanup(stage, cancelled):
    import sys

    from custom_components.diesel_heater import adapter_recovery as recovery

    error = asyncio.CancelledError() if cancelled else RuntimeError("adapter gone")
    cleanup = AsyncMock()
    manager = SimpleNamespace(
        refresh=AsyncMock(side_effect=error if stage == "enumerate" else None),
        adapters={"hci0": {"address": "AA:BB:CC:DD:EE:FF"}},
    )
    adapters = SimpleNamespace(get_adapters=lambda: manager)
    auto = SimpleNamespace(recover_adapter=AsyncMock(side_effect=error))
    hass = MagicMock()
    hass.data = {}
    with (
        patch.dict(sys.modules, bluetooth_adapters=adapters, bluetooth_auto_recovery=auto),
        patch.object(recovery, "recent_advertisement", return_value=True),
        patch.object(recovery, "matching_esphome_entries", return_value=[]),
    ):
        call = recovery.recover_recorded_source(hass, MagicMock(), "AA:BB:CC:DD:EE:00", "HCI0", 4, cleanup)
        if cancelled:
            with pytest.raises(asyncio.CancelledError):
                await call
        else:
            assert not await call
    cleanup.assert_awaited_once()


@pytest.mark.parametrize("mode", [1, 2, 3, 4])
def test_unknown_aa_power_state_cannot_confirm_off(mode):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    reply = bytearray(48 if mode in (2, 4) else 20)
    reply[3] = 255
    assert not c._aa_reply_confirms_value(reply, 3, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmed", [False, True])
async def test_fdik_mode_changes_need_followup_dd(confirmed):
    c, client, writer, notifier, _ = setup_transport()
    c._client, c._characteristic, c._abba_write_char = client, notifier, writer
    c._active_char_uuid = notifier.uuid
    c._protocol_mode = source.PROTOCOL_MODE_FDIK
    c._fdik_session_verified = True
    c._protocol = c._protocols[c._protocol_mode]
    controls = []

    async def reply(char, packet, *, response):
        if packet == QUERY:
            mode = int(bool(controls) and confirmed)
            body = bytes((0xAA, 0x55, 0xDD, mode, 22 if mode else 3, 3))
            c._notification_callback(0, bytearray(body + bytes((sum(body) & 255,))))
        else:
            controls.append(bytes(packet))
            c._notification_callback(0, bytearray(ACK))

    client.write_gatt_char.side_effect = reply
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        assert await c.async_fdik_control(2, 2) is confirmed
    assert controls == [bytes.fromhex("aa5503bb06c3")]


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_failed_mvp2_setup_auth_closes_link_without_wakeup(release):
    c = create_mock_coordinator()
    c._protocols[7] = ProtocolHcalory()
    c._release_between_polls = release
    c._client = None
    c._ble_device = SimpleNamespace(address="AA:BB:CC:DD:EE:FF")
    writer = SimpleNamespace(uuid=source.HCALORY_MVP2_WRITE_UUID, properties=["write"])
    notifier = SimpleNamespace(uuid=source.HCALORY_MVP2_NOTIFY_UUID, properties=["notify"])
    client = SimpleNamespace(
        is_connected=True,
        services=[SimpleNamespace(uuid=source.HCALORY_MVP2_SERVICE_UUID, characteristics=[writer, notifier])],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    c._async_password_handshake = AsyncMock(return_value=False)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.bluetooth, "async_last_service_info", return_value=None),
        pytest.raises(source.BleakError, match="password authentication failed"),
    ):
        await c._ensure_connected_with_timeout()
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()
    assert c._client is None
