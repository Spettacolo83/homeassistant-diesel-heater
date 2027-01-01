"""Full production methods retain protocol-owned persistent BLE sessions."""

import ast
import asyncio
import inspect
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater import coordinator as source
from custom_components.diesel_heater.ble_operation import BleOperationLock, ble_transaction
from diesel_heater_ble import ProtocolHcalory

from .test_coordinator import create_mock_coordinator


def heater():
    h = create_mock_coordinator()
    h._last_update_time = h._last_save_time = time.time()
    return h


def client_for(service_uuid, *characteristics):
    return SimpleNamespace(
        is_connected=True,
        services=[SimpleNamespace(uuid=service_uuid, characteristics=list(characteristics))],
        start_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )


def characteristic(uuid, *properties):
    return SimpleNamespace(uuid=uuid, properties=list(properties))


@pytest.mark.asyncio
async def test_heatgenie_second_and_third_poll_use_passive_f2_without_reconnect():
    h = heater()
    h._protocol_mode = 8
    h._is_heatgenie_device = True
    h._protocol = h._protocols[8]
    client = SimpleNamespace(is_connected=True)

    async def connect():
        h._client = client

    h._ensure_connected = AsyncMock(side_effect=connect)
    h._send_command = AsyncMock(return_value=True)
    h._cleanup_connection = AsyncMock()
    await h._async_update_data()
    for state, expected_running in [(1, 1), (4, 0)]:
        h._heatgenie_last_status_at = 0
        poll = asyncio.create_task(h._async_update_data())
        await asyncio.sleep(0)
        assert not poll.done()  # Actual passive wait has no recent report.
        frame = bytearray(50)
        frame[0], frame[1], frame[7], frame[8] = 0xAA, 9, 0xF2, state
        frame[-2:] = h._protocol.crc16(frame[:-2]).to_bytes(2, "big")
        h._notification_callback(0, frame)
        await asyncio.wait_for(poll, 1)
        assert h.data["running_state"] == expected_running
        assert h._heatgenie_status_event.is_set()
    h._ensure_connected.assert_awaited_once()
    assert h._send_command.await_count == 2  # Initial status + app clock only.
    assert h._client is client
    h._cleanup_connection.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_hcalory_authentication_and_notifications_across_polls(release):
    h = heater()
    h._release_between_polls = release
    h._protocols[7] = ProtocolHcalory()
    c = client_for(
        source.HCALORY_MVP2_SERVICE_UUID,
        characteristic(source.HCALORY_MVP2_NOTIFY_UUID, "notify"),
        characteristic(source.HCALORY_MVP2_WRITE_UUID, "write"),
    )
    h._async_password_handshake = AsyncMock(return_value=True)
    h._send_wake_up_ping = AsyncMock()
    h._send_command = AsyncMock(return_value=True)
    c.stop_notify = AsyncMock()

    async def disconnect():
        c.is_connected = False

    async def establish(*args, **kwargs):
        c.is_connected = True
        return c

    c.disconnect.side_effect = disconnect
    with patch.object(source, "establish_connection", AsyncMock(side_effect=establish)) as connect:
        for _ in range(3):
            await h._async_update_data()
    sessions = 3 if release else 1
    assert connect.await_count == sessions
    assert h._async_password_handshake.await_count == sessions
    assert c.start_notify.await_count == sessions
    assert c.disconnect.await_count == (3 if release else 0)
    assert h._client is (None if release else c)


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_warm_drive_startup_reads_and_configuration_cache_across_polls(release):
    h = heater()
    h._release_between_polls = release
    h._ble_device.name = "Air Heater"
    c = client_for(
        source.ABBA_SERVICE_UUID,
        characteristic(source.DZ06_NEO_WRITE_UUID, "write"),
        characteristic(source.DZ06_NEO_NOTIFY_UUID, "notify"),
    )
    config = bytearray(range(20))

    async def read_config(**_kwargs):
        h._warm_drive_board_config = config
        return True

    h._send_dz06_neo_run_settings = AsyncMock(return_value=True)
    h._send_dz06_neo_configuration = AsyncMock(side_effect=read_config)
    h._send_dz06_neo_board_info = AsyncMock()
    h._send_command = AsyncMock(return_value=True)
    c.stop_notify = AsyncMock()

    async def disconnect():
        c.is_connected = False

    async def establish(*args, **kwargs):
        c.is_connected = True
        return c

    c.disconnect.side_effect = disconnect
    with patch.object(source, "establish_connection", AsyncMock(side_effect=establish)) as connect:
        for _ in range(3):
            await h._async_update_data()
    sessions = 3 if release else 1
    assert connect.await_count == sessions
    assert h._send_dz06_neo_run_settings.await_count == sessions
    assert h._send_dz06_neo_configuration.await_count == sessions + 3
    assert h._send_dz06_neo_board_info.await_count == 3
    assert h._warm_drive_board_config is (None if release else config)
    assert c.disconnect.await_count == (3 if release else 0)
    assert h._client is (None if release else c)


@pytest.mark.asyncio
async def test_cbff_recovery_retains_separate_connect_and_query_deadlines():
    h = heater()
    h._protocol_mode = 6
    h._client = SimpleNamespace(is_connected=True)
    h._send_command_unlocked = AsyncMock(side_effect=[False, False, False, True])
    h._ensure_connected = AsyncMock()
    h._cleanup_connection = AsyncMock()
    h._send_v21_time_sync = AsyncMock(return_value=True)
    deadlines = []

    @asynccontextmanager
    async def timeout(seconds):
        deadlines.append(seconds)
        yield

    with patch.object(source.asyncio, "timeout", timeout), patch.object(source.asyncio, "sleep", AsyncMock()):
        await asyncio.wait_for(h._async_update_data(), 1)
    assert deadlines == [15.0, 15.0, 15.0, 20.0, 15.0]
    h._cleanup_connection.assert_awaited_once()
    h._ensure_connected.assert_awaited_once()
    assert h._consecutive_failures == 0


def test_all_async_methods_are_full_production_coroutines():
    tree = ast.parse(Path(source.__file__).read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "VevorHeaterCoordinator")
    for method in cls.body:
        if isinstance(method, ast.AsyncFunctionDef):
            assert inspect.iscoroutinefunction(getattr(source.VevorHeaterCoordinator, method.name)), method.name


@pytest.mark.asyncio
async def test_different_heaters_operate_concurrently():
    first, second = heater(), heater()
    entered = asyncio.Event()

    async def second_operation():
        async with second.ble_operation():
            entered.set()

    async with first.ble_operation():
        task = asyncio.create_task(second_operation())
        await asyncio.wait_for(entered.wait(), 1)
        await task
        assert first._ble_operation_lock.owned_by_current_task()


@pytest.mark.asyncio
async def test_cancelled_waiter_and_owner_release_without_connection_side_effects():
    scheduler = BleOperationLock()
    async with scheduler.operation():
        waiter = asyncio.create_task(scheduled_wait(scheduler))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert scheduler.owned_by_current_task()
    entered = asyncio.Event()

    async def owner():
        async with scheduler.operation():
            entered.set()
            await asyncio.sleep(60)

    task = asyncio.create_task(owner())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert scheduler.owner is None
    assert not scheduler._lock.locked()


async def scheduled_wait(scheduler):
    async with scheduler.operation():
        pass


@pytest.mark.asyncio
async def test_same_task_reentry_and_callback_task_independent_ownership():
    scheduler = BleOperationLock()
    async with scheduler.operation():
        async with scheduler.operation():
            assert scheduler.owned_by_current_task()
        task = asyncio.create_task(scheduled_wait(scheduler))
        await asyncio.sleep(0)
        assert not task.done()
    await task


@pytest.mark.asyncio
async def test_cross_task_coordinator_refresh_runs_after_operation_release():
    h = heater()
    h.async_request_refresh = source.VevorHeaterCoordinator.async_request_refresh.__get__(h)
    h._async_update_data = AsyncMock(return_value={})
    tasks = []

    def spawn(coro):
        task = asyncio.create_task(coro)
        tasks.append(task)
        return task

    h.hass.async_create_task = spawn

    async def base_refresh(host):
        await asyncio.create_task(host._async_update_data())

    @ble_transaction
    async def command(host):
        await host.async_request_refresh()
        host._async_update_data.assert_not_awaited()

    with patch.object(source.VevorHeaterCoordinator.__bases__[0], "async_request_refresh", base_refresh):
        await asyncio.wait_for(command(h), 1)
        await asyncio.wait_for(asyncio.gather(*tasks), 1)
    h._async_update_data.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
@pytest.mark.parametrize("blf", [False, True])
async def test_recovery_and_shutdown_wait_for_operation_without_connecting(release, blf):
    h = heater()
    scheduler = h._ble_operation_lock
    h._release_between_polls = release
    h._blf_candidate = blf
    h._blf_lock = asyncio.Lock()
    h._ensure_connected = AsyncMock()

    async def assert_cleanup_lock():
        assert scheduler.owned_by_current_task()
        assert h._blf_lock.locked() is blf

    h._cleanup_connection = AsyncMock(side_effect=assert_cleanup_lock)
    h._auto_offset_unsub = None
    async with scheduler.operation():
        task = asyncio.create_task(h.async_shutdown())
        await asyncio.sleep(0)
        assert not task.done()
        h._cleanup_connection.assert_not_awaited()
    await task
    h._cleanup_connection.assert_awaited_once()
    h._ensure_connected.assert_not_awaited()
    # Recovery keeps the original adapter logic, entered only after scheduling.
    with patch.dict(
        "sys.modules",
        {
            "bluetooth_adapters": SimpleNamespace(
                get_adapters=lambda: SimpleNamespace(refresh=AsyncMock(), adapters={})
            ),
            "bluetooth_auto_recovery": SimpleNamespace(recover_adapter=AsyncMock()),
        },
    ):
        h._resolve_local_hci_for_heater = lambda adapters: None
        h.config_entry.data["automatic_adapter_recovery"] = True
        async with scheduler.operation():
            task = asyncio.create_task(h._async_recover_internally())
            await asyncio.sleep(0)
            assert not task.done()
        assert await task is False
    h._ensure_connected.assert_not_awaited()


@pytest.mark.asyncio
async def test_burnoff_restore_and_off_are_atomic_and_retry_failed_shutdown():
    from custom_components.diesel_heater.burnoff import BurnoffCycle, BurnoffPhase

    h = heater()
    burn = h._burnoff
    burn.cycle = BurnoffCycle(phase=BurnoffPhase.RUNNING, shutdown_after=True, saved_mode=2)
    burn.ecu_shutdown_observed = lambda: False
    burn.ecu_can_restore = lambda: True
    burn.reset_accumulator = lambda: None
    h.async_save_data = AsyncMock(return_value=True)
    burn.notify_state = lambda: None
    h.data["running_state"] = 1
    order = []
    restoring = asyncio.Event()
    resume = asyncio.Event()

    async def restore():
        assert burn.lock.locked()
        assert h._ble_operation_lock.owned_by_current_task()
        order.append("restore")
        restoring.set()
        await resume.wait()
        return True

    async def off():
        assert h._ble_operation_lock.owned_by_current_task()
        order.append("off")
        return order.count("off") > 1

    burn.restore_saved_mode = restore
    h._power_off = off
    task = asyncio.create_task(burn.complete())
    await asyncio.wait_for(restoring.wait(), 1)

    async def control():
        async with h.ble_operation():
            order.append("control")

    control_task = asyncio.create_task(control())
    await asyncio.sleep(0)
    assert order == ["restore"]
    resume.set()
    await asyncio.wait_for(asyncio.gather(task, control_task), 1)
    assert order == ["restore", "off", "control"]
    assert burn.cycle.phase == BurnoffPhase.RESTORING
    assert burn.cycle.shutdown_after is True

    burn.restore_saved_mode = AsyncMock(return_value=True)
    await asyncio.wait_for(burn.try_snapshot_write(), 1)
    assert order == ["restore", "off", "control", "off"]
    assert not burn.active


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,field,index", [("tank", "tank_volume", 15), ("pump", "pump_type", 16)])
async def test_select_direct_configuration_write_waits_for_scheduled_poll(kind, field, index):
    from custom_components.diesel_heater import select as platform

    h = heater()
    scheduler = h._ble_operation_lock
    h._ble_device.name = "Air Heater"
    h._is_abba_device = True
    h._characteristic = characteristic(source.DZ06_NEO_NOTIFY_UUID, "notify")
    h._abba_write_char = characteristic(source.DZ06_NEO_WRITE_UUID, "write")
    h._warm_drive_board_config = bytearray(range(24))
    h._warm_drive_board_config[:3] = bytes((0x5C, 0x16, 1))
    h._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())

    async def confirm_configuration():
        frame = h._warm_drive_board_config.copy()
        frame[index] = 2
        h._notification_callback(0, frame)
        return True

    h._send_dz06_neo_configuration = AsyncMock(side_effect=confirm_configuration)
    h._send_command = AsyncMock(side_effect=AssertionError("Must exercise direct configuration write"))
    from custom_components.diesel_heater.state_keys import (
        WARM_DRIVE_PUMP_FLOW_OPTION_KEYS,
        WARM_DRIVE_TANK_VOLUME_OPTION_KEYS,
    )

    if kind == "tank":
        entity = platform.VevorHeaterTankVolumeSelect(h)
        option = WARM_DRIVE_TANK_VOLUME_OPTION_KEYS[2]
    else:
        entity = platform.VevorHeaterPumpTypeSelect(h)
        option = WARM_DRIVE_PUMP_FLOW_OPTION_KEYS[2]
    assert h.is_warm_drive_controller
    async with scheduler.operation():
        task = asyncio.create_task(entity.async_select_option(option))
        await asyncio.sleep(0)
        assert not task.done()
        h._client.write_gatt_char.assert_not_awaited()
        h._send_dz06_neo_configuration.assert_not_awaited()
    await asyncio.wait_for(task, 1)
    h._client.write_gatt_char.assert_awaited_once()
    packet = h._client.write_gatt_char.await_args.args[1]
    assert packet[:2] == bytes((0x26, 0x12))
    assert packet[index] == 2
    h._send_dz06_neo_configuration.assert_awaited_once()
    assert h.data[field] == 2
    h._send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_consume_owners_pending_refresh():
    h = heater()
    h.async_request_refresh = source.VevorHeaterCoordinator.async_request_refresh.__get__(h)
    h._async_update_data = AsyncMock(return_value={})
    tasks = []

    def spawn(coro):
        task = asyncio.create_task(coro)
        tasks.append(task)
        return task

    h.hass.async_create_task = spawn

    async def base_refresh(host):
        await asyncio.create_task(host._async_update_data())

    async def waiting_operation():
        async with h.ble_operation():
            pass

    with patch.object(source.VevorHeaterCoordinator.__bases__[0], "async_request_refresh", base_refresh):
        async with h.ble_operation():
            await h.async_request_refresh()
            waiter = asyncio.create_task(waiting_operation())
            await asyncio.sleep(0)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert h._ble_refresh_pending
            assert tasks == []
        assert len(tasks) == 1
        await asyncio.gather(*tasks)
    h._async_update_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_bounded_gatt_write_allows_waiting_off_and_recovery():
    h = heater()
    h._protocol_mode = 4
    h._characteristic = characteristic("0000ffe1-0000-1000-8000-00805f9b34fb", "write")
    h._ensure_connected = AsyncMock()
    writing = asyncio.Event()
    order = []

    async def write(*_args, **_kwargs):
        writing.set()
        await asyncio.Event().wait()

    h._client = SimpleNamespace(is_connected=True, write_gatt_char=write)

    async def off():
        assert h._ble_operation_lock.owned_by_current_task()
        order.append("off")
        return True

    async def cleanup():
        assert h._ble_operation_lock.owned_by_current_task()
        order.append("recovery")

    h._power_off = off
    h._cleanup_connection = cleanup
    h._resolve_local_hci_for_heater = lambda _: None
    h.config_entry.data["automatic_adapter_recovery"] = True
    timeout = asyncio.timeout

    async def stalled_command():
        async with h.ble_operation():
            await h._write_gatt(bytearray(b"test"))

    with (
        patch.object(source.asyncio, "timeout", lambda seconds: timeout(0.05 if seconds == 20 else seconds)),
        patch.dict(
            "sys.modules",
            {
                "bluetooth_adapters": SimpleNamespace(
                    get_adapters=lambda: SimpleNamespace(refresh=AsyncMock(), adapters={})
                ),
                "bluetooth_auto_recovery": SimpleNamespace(recover_adapter=AsyncMock()),
            },
        ),
    ):
        started = asyncio.create_task(stalled_command())
        await asyncio.wait_for(writing.wait(), 1)
        off_task = asyncio.create_task(h.async_turn_off())
        recovery = asyncio.create_task(h._async_recover_internally())
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(started, 1)
        await asyncio.wait_for(asyncio.gather(off_task, recovery), 1)
    assert order == ["off", "recovery"]


@pytest.mark.asyncio
async def test_aa66_encrypted_keeps_session_through_multiple_polls():
    h = heater()
    h._protocol_mode = 4
    h._protocol = h._protocols[4]
    client = SimpleNamespace(is_connected=True, disconnect=AsyncMock())
    h._client = client
    h._send_command = AsyncMock(return_value=True)
    h._ensure_connected = AsyncMock()
    for _ in range(3):
        await h._async_update_data()

    assert h._send_command.await_count == 3
    assert h._client is client
    h._ensure_connected.assert_not_awaited()
    client.disconnect.assert_not_awaited()
