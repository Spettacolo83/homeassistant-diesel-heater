"""Opt-in release policy, exercising production transaction and session methods."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.diesel_heater.ble_operation import transaction_context
from custom_components.diesel_heater.const import CONF_CONNECTION_POLICY, CONNECTION_RELEASE

from .test_ble_operations import heater


def releasing_heater(mode=4):
    h = heater()
    h._protocol_mode = mode
    h.config_entry.data[CONF_CONNECTION_POLICY] = CONNECTION_RELEASE
    h._release_between_polls = True
    h._stopping = False
    h._ble_release_pending = False
    h._active_char_uuid = "aa66-notify"
    c = SimpleNamespace(is_connected=True, stop_notify=AsyncMock())

    async def disconnect():
        c.is_connected = False

    c.disconnect = AsyncMock(side_effect=disconnect)
    h._client = c
    return h, c


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(10))
async def test_each_protocol_releases_with_stored_option(mode):
    h, c = releasing_heater(mode)
    await h._finish_ble_operation()
    c.disconnect.assert_awaited_once()
    if mode == 4:
        c.stop_notify.assert_not_awaited()
    else:
        c.stop_notify.assert_awaited_once()
    assert h._client is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(10))
async def test_default_persistent_for_every_protocol(mode):
    h, c = releasing_heater(mode)
    h.config_entry.data.pop(CONF_CONNECTION_POLICY)
    h._release_between_polls = False
    await h._finish_ble_operation()
    c.disconnect.assert_not_awaited()


@pytest.mark.asyncio
async def test_idle_release_retains_validated_status_and_clock():
    h, c = releasing_heater()
    h.data.update(connected=True, current_temp=21, running_state=1)
    before = dict(h.data)
    h._time_synced_this_connection = True
    await h._finish_ble_operation()
    assert h._client is None
    assert h.data == before
    assert h._time_synced_this_connection
    assert h.update_interval.total_seconds() == 60
    c.stop_notify.assert_not_awaited()
    c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_nested_writes_have_one_release_after_all_writes():
    h, c = releasing_heater()
    h._ensure_connected_with_timeout = AsyncMock()
    h._send_command = AsyncMock(return_value=True)
    async with h.ble_operation():
        async with h.ble_operation():
            c.disconnect.assert_not_awaited()
        c.disconnect.assert_not_awaited()
    c.disconnect.assert_awaited_once()
    h._send_command.assert_awaited_once_with(1, 0)


@pytest.mark.asyncio
async def test_new_control_requires_reconnect_and_fresh_status_before_write():
    h, c = releasing_heater()
    h._client = None
    order = []

    async def connect():
        order.append("connect")
        c.is_connected = True
        h._client = c

    async def send(command, argument):
        order.append((command, argument))
        return True

    h._ensure_connected_with_timeout = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(side_effect=send)
    h._refresh_after_control_command = AsyncMock()
    h._burnoff.cancel = AsyncMock()
    await h.async_turn_on()
    assert order == ["connect", (1, 0), (3, 1)]
    c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_control_refused_without_fresh_status():
    h, c = releasing_heater()
    h._time_synced_this_connection = True
    h._ensure_connected_with_timeout = AsyncMock()
    h._send_command = AsyncMock(return_value=False)
    with pytest.raises(Exception, match="fresh status"):
        await h.async_turn_on()
    h._send_command.assert_awaited_once_with(1, 0)
    assert not h._time_synced_this_connection
    # A failed entry must still release a transport opened during preparation.
    assert h._client is None


@pytest.mark.asyncio
async def test_unconfirmed_disconnect_retains_client_and_prevents_new_connection():
    h, c = releasing_heater()
    c.disconnect = AsyncMock()  # Returns but transport still reports connected.
    with pytest.raises(Exception, match="did not release"):
        await h._finish_ble_operation()
    assert h._client is c
    assert h._ble_release_pending
    h._ensure_connected_with_timeout = AsyncMock()
    with pytest.raises(Exception, match="did not release"):
        await h._prepare_ble_operation("async_set_level")
    h._ensure_connected_with_timeout.assert_not_awaited()
    assert h._client is c


@pytest.mark.asyncio
async def test_cancellation_waits_for_bounded_disconnect_before_unlock():
    h, c = releasing_heater()
    started, finish = asyncio.Event(), asyncio.Event()

    async def disconnect():
        started.set()
        await finish.wait()
        c.is_connected = False

    c.disconnect.side_effect = disconnect
    task = asyncio.create_task(h._release_ble_connection())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    assert h._client is c
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert h._client is None


@pytest.mark.asyncio
async def test_failed_poll_is_not_converted_into_success_by_release():
    h, c = releasing_heater()
    h._send_command = AsyncMock(return_value=False)
    h._consecutive_failures = h._max_stale_cycles
    h._handle_connection_failure = lambda err: setattr(h, "_consecutive_failures", h._consecutive_failures + 1)
    with pytest.raises(Exception, match="No status"):
        await h._async_update_data()
    assert h._client is None


@pytest.mark.asyncio
async def test_repeated_cancel_does_not_unlock_before_disconnect_finishes():
    h, c = releasing_heater()
    started, finish = asyncio.Event(), asyncio.Event()

    async def disconnect():
        started.set()
        await finish.wait()
        c.is_connected = False

    c.disconnect.side_effect = disconnect

    async def operation():
        async with transaction_context(h, "maintenance"):
            await h._cleanup_connection()

    task = asyncio.create_task(operation())
    await started.wait()
    for _ in range(3):
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert h._ble_operation_lock.owner is task
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert h._ble_operation_lock.owner is None
    assert h._client is None


@pytest.mark.asyncio
async def test_disconnect_timeout_retains_handle_until_retry_confirms_release():
    from unittest.mock import patch

    from custom_components.diesel_heater import coordinator as source

    h, c = releasing_heater()

    async def hanging_disconnect():
        await asyncio.sleep(1)

    c.disconnect.side_effect = hanging_disconnect
    timeout = asyncio.timeout
    with patch.object(source.asyncio, "timeout", lambda duration: timeout(0.01)), pytest.raises(TimeoutError):
        await h._release_ble_connection()
    assert h._client is c
    assert h._ble_release_pending

    async def disconnected():
        c.is_connected = False

    c.disconnect.side_effect = disconnected
    await h._release_ble_connection()
    assert h._client is None
    assert not h._ble_release_pending


@pytest.mark.asyncio
async def test_clock_is_preserved_only_for_intentional_release():
    h, _ = releasing_heater()
    h._time_synced_this_connection = True
    await h._release_ble_connection(intentional=True)
    assert h._time_synced_this_connection
    h._handle_connection_failure(Exception("no fresh status"))
    assert not h._time_synced_this_connection


@pytest.mark.asyncio
async def test_options_default_roundtrip_survives_new_coordinator_policy_read():
    from custom_components.diesel_heater.const import CONNECTION_PERSISTENT

    from .test_config_flow import TestOptionsFlow

    flow = TestOptionsFlow()._create_flow()
    flow._config_entry.runtime_data.protocol_mode = 4
    from unittest.mock import patch
    from custom_components.diesel_heater import config_flow

    with patch.object(config_flow, "section", side_effect=lambda schema, options: schema):
        form = await flow.async_step_init()
    connection = next(
        value for key, value in form["data_schema"].schema.items()
        if key.schema == "connection_settings"
    )
    field = next(k for k in connection.schema if k.schema == CONF_CONNECTION_POLICY)
    assert field.default() == CONNECTION_PERSISTENT
    await flow.async_step_init({"connection_settings": {CONF_CONNECTION_POLICY: CONNECTION_RELEASE}})
    updated = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    from custom_components.diesel_heater.coordinator import VevorHeaterCoordinator

    flow.hass.config_entries.async_schedule_reload.assert_called_once()
    fixture = heater()
    fixture.config_entry.data = updated
    h = VevorHeaterCoordinator(fixture.hass, fixture._ble_device, fixture.config_entry)
    h._protocol_mode = 4
    assert h.release_between_polls
    h._protocol_mode = 8
    assert h.release_between_polls


@pytest.mark.asyncio
async def test_multiple_short_polls_do_not_repeat_native_clock_write():
    h, _ = releasing_heater()
    h._client = None
    h._time_synced_this_connection = False
    clients = []

    async def connect():
        _, c = releasing_heater()
        h._client = c
        clients.append(c)

    h._ensure_connected = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(return_value=True)
    for _ in range(3):
        await h._async_update_data()
    assert h._ensure_connected.await_count == 3
    assert h._send_command.await_count == 4  # Three fresh polls + one native clock write.
    assert h._time_synced_this_connection
    assert h.data["connected"]
    assert h._consecutive_failures == 0
    assert h._client is None
    for c in clients:
        c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_shutdown_cancels_owned_lock_waiter_before_waiting_for_lock():
    h = heater()
    h._auto_offset_unsub = None
    h._cleanup_connection = AsyncMock()
    cancelled = asyncio.Event()

    async def waiting_writer():
        try:
            async with h.ble_operation():
                raise AssertionError("Unloaded writer must not execute")
        finally:
            cancelled.set()

    h.hass.async_create_task = asyncio.create_task
    async with h.ble_operation():
        writer = h.create_background_task(waiting_writer())
        await asyncio.sleep(0)
        shutdown = asyncio.create_task(h.async_shutdown())
        await asyncio.wait_for(cancelled.wait(), 0.5)
        assert writer.cancelled()
        assert not shutdown.done()  # Final cleanup waits, cancellation did not.
    await asyncio.wait_for(shutdown, 0.5)
    h._cleanup_connection.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("unexpected_disconnect", [False, True])
async def test_actual_connect_preserves_clock_only_after_intentional_idle_release(unexpected_disconnect):
    from unittest.mock import patch

    from custom_components.diesel_heater import coordinator as source

    from .test_ble_operations import characteristic, client_for

    h, old = releasing_heater()
    h._time_synced_this_connection = True
    if unexpected_disconnect:
        old.is_connected = False
    else:
        await h._release_ble_connection(intentional=True)
    new = client_for(source.SERVICE_UUID, characteristic(source.CHARACTERISTIC_UUID, "notify", "write"))
    h._send_wake_up_ping = AsyncMock()
    with patch.object(source, "establish_connection", AsyncMock(return_value=new)):
        await h._ensure_connected()
    assert h._time_synced_this_connection is not unexpected_disconnect
    assert h._client is new
    new.start_notify.assert_awaited_once()
    if unexpected_disconnect:
        h._send_wake_up_ping.assert_awaited_once()
    else:
        h._send_wake_up_ping.assert_not_awaited()


@pytest.mark.asyncio
async def test_active_burnoff_keeps_connection_until_completion():
    from custom_components.diesel_heater.burnoff import BurnoffCycle, BurnoffPhase

    h, client = releasing_heater()
    h._burnoff.cycle = BurnoffCycle(phase=BurnoffPhase.RUNNING)
    await h._finish_ble_operation()
    client.disconnect.assert_not_awaited()
    h._burnoff.cycle = BurnoffCycle()
    await h._finish_ble_operation()
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("command_byte", [0, 1, 2, 10])
@pytest.mark.parametrize(("mode", "header", "length"), [(1, 0x55, 20), (2, 0x55, 48), (3, 0x66, 20), (4, 0x66, 48)])
async def test_read_only_probe_requires_aa_status_frame(mode, header, length, command_byte):
    from diesel_heater_ble.protocol import _encrypt_data

    from custom_components.diesel_heater import coordinator as source

    h, _ = releasing_heater(mode)
    h._protocol = h._protocols[mode]
    h._characteristic = SimpleNamespace()
    h._build_command_packet = lambda *_: bytearray(b"status")
    reply = bytearray(length)
    reply[:3] = bytes((0xAA, header, command_byte))

    async def write(_packet):
        h._notification_data = _encrypt_data(reply) if length == 48 else reply

    h._write_gatt = write
    assert await source.VevorHeaterCoordinator._send_command_unlocked(h, 1, 0, timeout=0.1) is (command_byte in (0, 1))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(1, 10))
async def test_control_reconnects_checks_native_status_and_releases_for_each_protocol(mode):
    h, client = releasing_heater(mode)
    h._client = None
    h._is_cronus_device = mode == 9
    order = []

    async def connect():
        order.append("connect")
        h._client = client

    async def status(*_):
        order.append("status")
        return True

    h._ensure_connected_with_timeout = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(side_effect=status)
    h._async_update_cronus_data = AsyncMock(side_effect=status)
    async with h.ble_operation():
        order.append("control")
    assert order == ["connect", "status", "control"]
    assert h._send_command.await_count == (mode != 9)
    assert h._async_update_cronus_data.await_count == (mode == 9)
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("warm_drive", [False, True])
async def test_released_neo_recognizes_same_native_transport_on_next_control(warm_drive):
    from custom_components.diesel_heater import coordinator as source

    from .test_ble_operations import characteristic

    h, client = releasing_heater(0)
    h.data["neo_raw_state"] = 0
    h._ble_device.name = "Air Heater" if warm_drive else "Neo"
    h._ble_idle_released = True
    h._client = None
    assert h.is_dz06_neo

    async def connect():
        h._ble_idle_released = False
        h._client = client
        h._is_abba_device = True
        h._characteristic = characteristic(source.DZ06_NEO_NOTIFY_UUID, "notify")
        h._abba_write_char = characteristic(source.DZ06_NEO_WRITE_UUID, "write")

    h._ensure_connected_with_timeout = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(return_value=True)
    async with h.ble_operation():
        assert h.is_dz06_neo
        assert h.is_warm_drive_controller == warm_drive
    assert h.is_dz06_neo
    h._send_command.assert_awaited_once_with(1, 0)
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_idle_release_clears_auth_and_passive_status_for_next_connection():
    from diesel_heater_ble import ProtocolHcalory

    h, _ = releasing_heater(7)
    h._protocol = ProtocolHcalory()
    from unittest.mock import Mock

    h._protocol.reset_password_state = Mock()
    h._v21_handshake_sent = True
    h._v21_handshake_authenticated = True
    h._heatgenie_status_event.set()
    h._heatgenie_last_status_at = 1.0
    h._warm_drive_board_config = bytearray(b"previous-session")
    await h._finish_ble_operation()
    h._protocol.reset_password_state.assert_called_once()
    assert not h._heatgenie_status_event.is_set()
    assert h._heatgenie_last_status_at == 0
    assert h._v21_handshake_authenticated is None
    assert not h._v21_handshake_sent
    assert h._warm_drive_board_config is None


@pytest.mark.asyncio
async def test_release_during_cooldown_retains_normal_poll_interval():
    from custom_components.diesel_heater.const import RUNNING_STEP_COOLDOWN, UPDATE_INTERVAL

    h, client = releasing_heater(5)
    h.data["running_step"] = RUNNING_STEP_COOLDOWN
    await h._finish_ble_operation()
    client.disconnect.assert_awaited_once()
    assert h.update_interval.total_seconds() == UPDATE_INTERVAL


@pytest.mark.asyncio
async def test_reject_control_when_reconnect_identifies_different_protocol():
    h, _ = releasing_heater(4)
    h._ensure_connected_with_timeout = AsyncMock()

    async def status(*_):
        h._protocol_mode = 6
        return True

    h._send_command = AsyncMock(side_effect=status)
    with pytest.raises(Exception, match="same protocol"):
        async with h.ble_operation():
            pytest.fail("A control must not reach a different protocol")


@pytest.mark.asyncio
async def test_heatgenie_reconnect_requires_fresh_f2_and_ignores_released_client(monkeypatch):
    from custom_components.diesel_heater import coordinator as source

    from .test_ble_operations import characteristic, client_for

    h, _ = releasing_heater(8)
    h._client = None
    h._ble_device.name = "Boygu"
    h._protocol = h._protocols[8]
    h.async_sync_time = AsyncMock(return_value=True)
    clients = []
    callbacks = []

    async def connect(*_args, **_kwargs):
        client = client_for(
            source.HEATGENIE_SERVICE_UUID,
            characteristic("heatgenie-notify", "notify"),
            characteristic("heatgenie-write", "write"),
        )

        async def disconnect():
            client.is_connected = False

        client.disconnect.side_effect = disconnect
        client.stop_notify = AsyncMock()
        client.start_notify.side_effect = lambda _, callback: callbacks.append(callback)
        clients.append(client)
        return client

    def frame(state):
        data = bytearray(50)
        data[0], data[1], data[7], data[8] = 0xAA, 9, 0xF2, state
        data[-2:] = h._protocol.crc16(data[:-2]).to_bytes(2, "big")
        return data

    async def write(_):
        # A queued callback from the previous BLE session must not satisfy
        # the new session's F2 wait, even with a valid frame.
        if len(callbacks) > 1:
            callbacks[-2](0, frame(5))
            assert not h._heatgenie_status_event.is_set()
        callbacks[-1](0, frame(3))

    monkeypatch.setattr(source, "establish_connection", connect)
    h._write_gatt = write
    for _ in range(2):
        await h._async_update_data()
        assert h.data["heatgenie_raw_state"] == 3
        assert h.data["connected"]
        assert h._client is None
    assert len(clients) == 2
    assert all(client.disconnect.await_count == 1 for client in clients)
    h.async_sync_time.assert_awaited_once()


@pytest.mark.asyncio
async def test_control_readback_keeps_same_link_until_first_cooldown_read():
    from custom_components.diesel_heater.const import RUNNING_STEP_COOLDOWN, UPDATE_INTERVAL

    h, client = releasing_heater()
    h._ble_refresh_pending = True
    await h._finish_ble_operation()
    client.disconnect.assert_not_awaited()

    h._ble_refresh_pending = False
    h.data["running_step"] = RUNNING_STEP_COOLDOWN
    await h._finish_ble_operation()
    client.disconnect.assert_awaited_once()
    assert h.update_interval.total_seconds() == UPDATE_INTERVAL


@pytest.mark.asyncio
async def test_cronus_preflight_refuses_cached_mode_without_rediscovered_gatt():
    h, client = releasing_heater(9)
    h._is_cronus_device = False
    h._ensure_connected_with_timeout = AsyncMock()
    h._async_update_cronus_data = AsyncMock()
    with pytest.raises(Exception, match="Cronus transport was not rediscovered"):
        async with h.ble_operation():
            pytest.fail("A cached mode must not authorize writes on a different GATT layout")
    h._async_update_cronus_data.assert_not_awaited()
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_retained_heatgenie_link_requires_new_f2_without_resending_reporting_command():
    h, _ = releasing_heater(8)
    h._is_heatgenie_device = True
    h._ensure_connected_with_timeout = AsyncMock()
    h._send_command = AsyncMock()
    h._heatgenie_status_event.set()

    async def wait_for_report(timeout):
        assert timeout == 10
        assert not h._heatgenie_status_event.is_set()
        return True

    h._wait_for_heatgenie_status = AsyncMock(side_effect=wait_for_report)
    async with h.ble_operation():
        pass
    h._wait_for_heatgenie_status.assert_awaited_once()
    h._send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_is_not_blocked_by_the_client_it_needs_to_recover():
    h, client = releasing_heater()
    h._ble_release_pending = True
    h._release_ble_connection = AsyncMock()
    async with transaction_context(h, "_async_recover_internally"):
        # Recovery's body gets a chance to recover the local adapter first.
        h._release_ble_connection.assert_not_awaited()
        assert h._client is client
    h._release_ble_connection.assert_not_awaited()


@pytest.mark.asyncio
async def test_neo_control_uses_last_validated_identity_after_an_unexpected_disconnect():
    from custom_components.diesel_heater import coordinator as source

    from .test_ble_operations import characteristic

    h, client = releasing_heater(0)
    h.data["neo_raw_state"] = 0
    h._client = None
    assert not h.is_dz06_neo

    async def connect():
        h._client = client
        h._is_abba_device = True
        h._characteristic = characteristic(source.DZ06_NEO_NOTIFY_UUID, "notify")
        h._abba_write_char = characteristic(source.DZ06_NEO_WRITE_UUID, "write")

    h._ensure_connected_with_timeout = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(return_value=True)
    async with h.ble_operation():
        assert h.is_dz06_neo
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_normal_poll_cleans_up_failed_release_before_reusing_transport():
    h, client = releasing_heater()
    h._ble_release_pending = True
    _, replacement = releasing_heater()

    async def connect():
        await h._release_ble_connection()
        h._client = replacement

    async def status(*_):
        client.disconnect.assert_awaited_once()
        assert h._client is replacement
        return True

    h._ensure_connected_with_timeout = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(side_effect=status)
    await h._async_update_data()
    h._ensure_connected_with_timeout.assert_awaited_once()
    replacement.disconnect.assert_awaited_once()
    assert h._client is None


@pytest.mark.asyncio
async def test_first_release_preserves_neo_identity_through_entry_setup_and_unload(monkeypatch):
    from unittest.mock import Mock

    from custom_components import diesel_heater as integration
    from custom_components.diesel_heater import coordinator as source

    from .test_ble_operations import characteristic

    h, client = releasing_heater(0)
    h._client = None
    h._stopping = False
    h._auto_offset_unsub = None
    entry = h.config_entry
    entry.data["address"] = "AA:BB:CC:DD:EE:FF"

    async def connect():
        h._client = client
        h._is_abba_device = True
        h._characteristic = characteristic(source.DZ06_NEO_NOTIFY_UUID, "notify")
        h._abba_write_char = characteristic(source.DZ06_NEO_WRITE_UUID, "write")

    async def status(*_):
        h.data["neo_raw_state"] = 0
        return True

    h._ensure_connected_with_timeout = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(side_effect=status)
    async def metadata():
        assert h._client is client and client.is_connected
        return True

    h._send_dz06_neo_configuration = AsyncMock(side_effect=metadata)
    h._send_dz06_neo_board_info = AsyncMock(side_effect=metadata)
    h.async_load_data = AsyncMock()
    h.async_config_entry_first_refresh = h._async_update_data
    h.hass.services.has_service = Mock(return_value=True)
    h.hass.config_entries.async_forward_entry_setups = AsyncMock()
    h.hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

    monkeypatch.setattr(integration, "_migrate_entity_unique_ids", Mock())
    monkeypatch.setattr(integration.bluetooth, "async_ble_device_from_address", Mock(return_value=h._ble_device))
    monkeypatch.setattr(integration, "VevorHeaterCoordinator", Mock(return_value=h))

    assert await integration.async_setup_entry(h.hass, entry)
    h._send_dz06_neo_configuration.assert_awaited_once()
    h._send_dz06_neo_board_info.assert_awaited_once()
    assert h._neo_receive_buffer == bytearray()
    assert h._neo_poll_reply is None
    assert entry.runtime_data is h
    h.hass.config_entries.async_forward_entry_setups.assert_awaited_once()
    assert h.is_dz06_neo
    assert h.data["connected"]
    assert h._client is None

    assert await integration.async_unload_entry(h.hass, entry)
    assert h._stopping
    client.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_options_reload_retains_old_client_until_disconnect_is_confirmed():
    from custom_components.diesel_heater.const import CONNECTION_PERSISTENT

    h, client = releasing_heater()
    h.config_entry.data[CONF_CONNECTION_POLICY] = CONNECTION_PERSISTENT
    assert h.release_between_polls
    client.disconnect = AsyncMock()  # The old client still reports connected.

    with pytest.raises(Exception, match="did not release"):
        async with transaction_context(h, "maintenance"):
            await h._cleanup_connection()

    # No blind second attempt in the transaction finalizer, and no client
    # replacement until cleanup can confirm the old link really closed.
    client.disconnect.assert_awaited_once()
    assert h._client is client
    assert h._ble_release_pending


@pytest.mark.asyncio
async def test_saving_default_policy_does_not_reload_existing_persistent_entry():
    from custom_components.diesel_heater.const import CONNECTION_PERSISTENT

    from .test_config_flow import TestOptionsFlow

    flow = TestOptionsFlow()._create_flow()
    flow._config_entry.runtime_data.protocol_mode = 4
    await flow.async_step_init({CONF_CONNECTION_POLICY: CONNECTION_PERSISTENT})
    flow.hass.config_entries.async_schedule_reload.assert_not_called()


@pytest.mark.asyncio
async def test_persistent_disconnect_failure_reaches_poll_recovery_threshold(monkeypatch):
    from custom_components.diesel_heater import coordinator as source

    h, client = releasing_heater()
    h._ble_release_pending = True
    h._internal_recovery_threshold = 2
    h._last_internal_recovery_at = 0
    h._async_recover_internally = AsyncMock(return_value=False)
    h._send_command = AsyncMock()
    client.disconnect = AsyncMock()
    connect = AsyncMock()
    monkeypatch.setattr(source, "establish_connection", connect)

    for count in (1, 2):
        with pytest.raises(source.UpdateFailed, match="did not release"):
            await h._async_update_data()
        assert h._consecutive_failures == count
        assert client.disconnect.await_count == count
        assert h._client is client

    await asyncio.sleep(0)
    h._async_recover_internally.assert_awaited_once()
    h._send_command.assert_not_awaited()
    connect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("already_closed", [False, True])
async def test_discard_client_when_transport_confirms_link_closed(already_closed):
    h, client = releasing_heater()

    async def disconnect():
        client.is_connected = False
        raise OSError("Backend already discarded the connection")

    client.is_connected = not already_closed
    client.disconnect.side_effect = disconnect
    await h._release_ble_connection()
    assert h._client is None
    assert not h._ble_release_pending
    assert client.disconnect.await_count == (not already_closed)


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
@pytest.mark.parametrize(("mode", "length"), [(1, 18), (1, 20), (2, 48), (3, 20), (4, 48)])
@pytest.mark.parametrize(
    ("reply_state", "reply_step", "opcode", "responds", "send_off"),
    [
        (0, 0, 1, True, False),
        (1, 3, 1, True, True),
        (0, 4, 1, True, True),
        (0, 0, 10, True, True),
        (0, 0, 1, False, True),
    ],
)
async def test_aa_only_skips_off_after_fresh_standby(
    release, mode, length, reply_state, reply_step, opcode, responds, send_off
):
    from unittest.mock import call

    from diesel_heater_ble.protocol import _encrypt_data

    h, _ = releasing_heater()
    h._release_between_polls = release
    h.data.update(running_state=0, running_step=0)
    h._prepare_ble_operation = AsyncMock()
    h._refresh_after_control_command = AsyncMock()
    h._protocol_mode = mode
    frame = bytearray(length)
    frame[:6] = bytes((0xAA, 0x55 if mode in (1, 2) else 0x66, opcode, reply_state, 0, reply_step))
    reply = _encrypt_data(frame) if mode in (2, 4) else frame

    async def send(command, argument):
        if command == 1:
            h._notification_data = reply if responds else None
            return responds
        return True

    h._send_command = AsyncMock(side_effect=send)
    assert await h._power_off()
    expected = [call(1, 0)]
    if send_off:
        expected.append(call(3, 0))
    assert h._send_command.await_args_list == expected
    assert h._burnoff.ha_power_off is send_off
    assert h._refresh_after_control_command.await_count == int(send_off)


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
@pytest.mark.parametrize("mode", [0, 7, 8])
@pytest.mark.parametrize("state", ["standby", "active", "ambiguous", "missing"])
async def test_native_only_skips_off_after_fresh_standby(release, mode, state):
    h, _ = releasing_heater(mode)
    h._release_between_polls = release
    h._ble_idle_released = mode == 0
    h.data.update(running_state=0, running_step=0, neo_raw_state=0)
    h._prepare_ble_operation = AsyncMock()
    h._refresh_after_control_command = AsyncMock()
    h._send_dz06_neo_power = AsyncMock(return_value=True)
    raw_state = {"standby": 0, "active": 3, "ambiguous": 5, "missing": 0}[state]
    if mode == 0:
        reply = bytearray(39)
        reply[:2] = bytes((0x5A, 0x25))
        reply[3] = raw_state
    else:
        reply = bytearray(38)
        reply[8] = 3
        reply[20] = {"standby": 0, "active": 0x85, "ambiguous": 0xF0, "missing": 0}[state]
        reply[-1] = sum(reply[8:-1]) & 255

    async def send(command, argument):
        if command == 1:
            h._notification_data = None if state == "missing" else reply
            return state != "missing"
        return True

    async def wait_for_report(timeout):
        if state == "missing":
            # An ACK can signal the event without supplying fresh F2 telemetry.
            return True
        h._heatgenie_last_status_at += 1
        h.data["heatgenie_raw_state"] = raw_state
        return True

    h._heatgenie_last_status_at = 1
    h._heatgenie_status_event = asyncio.Event()
    h._wait_for_heatgenie_status = AsyncMock(side_effect=wait_for_report)
    h._send_command = AsyncMock(side_effect=send)

    assert await h._power_off()
    sent_off = state != "standby"
    if mode == 0:
        assert h._send_dz06_neo_power.await_count == int(sent_off)
    else:
        assert ((3, 0) in [item.args for item in h._send_command.await_args_list]) is sent_off
    assert h._burnoff.ha_power_off is sent_off


@pytest.mark.asyncio
@pytest.mark.parametrize("encrypted", [False, True])
@pytest.mark.parametrize(
    ("state", "mode", "step", "opcode", "confirmed"),
    [
        (1, 1, 0, 0x80, True),
        (1, 2, 0, 0x80, True),
        (1, 3, 0, 0x80, False),
        (5, 1, 0, 0x80, False),
        (3, 1, 4, 0x80, False),
        (1, 1, 0, 0x81, False),
        (1, 1, 0, 0, False),
    ],
)
async def test_cbff_off_requires_fresh_powered_off_status(encrypted, state, mode, step, opcode, confirmed):
    from diesel_heater_ble import ProtocolCBFF

    from .test_cbff_ventilation_clock import status

    h, _ = releasing_heater(6)
    h.data.update(running_state=0, running_step=0)
    h._prepare_ble_operation = AsyncMock()
    h._refresh_after_control_command = AsyncMock()
    protocol = h._protocol = ProtocolCBFF()
    serial = "E466E5BC086D"
    protocol.set_device_sn(serial)
    payload = status(mode=mode, power=state)[8:-1]
    payload[6] = step
    reply = protocol._build_feaa(opcode, 0, payload) if opcode else None
    if encrypted and reply is not None:
        reply = protocol._encrypt_cbff(reply, serial)

    async def send(command, argument):
        if command == 1:
            h._notification_data = reply
            return reply is not None
        return True

    h._send_command = AsyncMock(side_effect=send)
    assert await h._power_off()
    assert [item.args for item in h._send_command.await_args_list] == (
        [(1, 0)] if confirmed else [(1, 0), (3, 0)]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["air", "water"])
@pytest.mark.parametrize(
    ("state", "actual", "confirmed"), [(6, 6, True), (6, 5, False), (5, 6, False), (6, None, False)]
)
async def test_cronus_off_requires_fresh_requested_and_actual_off(prefix, state, actual, confirmed):
    h, _ = releasing_heater(9)
    h.data.update(cronus_state=6, cronus_state_real=6, cronus_controller_type=prefix)
    h._prepare_ble_operation = AsyncMock()
    h._cronus_transaction_lock = asyncio.Lock()
    h._cronus_records = {f"{prefix}_state_real": bytes((6,))}
    h._async_write_cronus_record = AsyncMock(return_value=True)

    async def read(name):
        value = state if name == f"{prefix}_state" else actual
        if value is None:
            return False
        h._cronus_records[name] = bytes((value,))
        return True

    h._async_read_cronus_record = AsyncMock(side_effect=read)
    h.async_request_refresh = AsyncMock()
    await h.async_turn_off()
    assert h._async_write_cronus_record.await_count == int(not confirmed)
    if not confirmed:
        h._async_write_cronus_record.assert_awaited_once_with("power", bytes((1, 0)))


@pytest.mark.asyncio
async def test_aa66_clock_retries_one_reverted_setting():
    from diesel_heater_ble.protocol import _encrypt_data

    h, _ = releasing_heater()
    h._aa66_clock_confirmation = (570, True)
    frame = bytearray(48)
    frame[:3] = b"\xaa\x66\x01"
    frame[19:21] = (1047).to_bytes(2, "big")
    h._notification_data = _encrypt_data(frame)

    async def sync():
        h._aa66_clock_confirmation = (571, True)
        return True

    h.async_sync_time = AsyncMock(side_effect=sync)
    await h._confirm_aa66_clock()
    assert h._aa66_clock_confirmation == (571, False)
    await h._confirm_aa66_clock()
    assert h._aa66_clock_confirmation is None
    await h._confirm_aa66_clock()
    h.async_sync_time.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(("opcode", "confirmed"), [(10, False), (1, True)])
async def test_aa66_clock_requires_status_readback(opcode, confirmed):
    from diesel_heater_ble.protocol import _encrypt_data

    h, _ = releasing_heater()
    h._aa66_clock_confirmation = (570, True)
    frame = bytearray(48)
    frame[:3] = bytes((0xAA, 0x66, opcode))
    frame[19:21] = (570).to_bytes(2, "big")
    h._notification_data = _encrypt_data(frame)
    h.async_sync_time = AsyncMock()
    await h._confirm_aa66_clock()
    assert (h._aa66_clock_confirmation is None) is confirmed
    h.async_sync_time.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [1, 2, 3, 4, 6, 7, 8])
@pytest.mark.parametrize("step", [0, 3, 4])
async def test_armed_or_running_heater_never_uses_standby_shortcut(mode, step):
    h, _ = releasing_heater(mode)
    h.data.update(running_state=1, running_step=step)
    h._send_command = AsyncMock()
    assert not await h._confirm_aa_standby()
    assert not await h._confirm_native_standby()
    h._send_command.assert_not_awaited()
