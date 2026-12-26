"""Failed burn-off polling releases transport, preserving the live cycle."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.diesel_heater.burnoff import BurnoffPhase
from custom_components.diesel_heater.const import RUNNING_MODE_LEVEL
from custom_components.diesel_heater.coordinator import UpdateFailed

from .test_connection_policy import releasing_heater


def active_heater(mode=7, *, release=True):
    heater, client = releasing_heater(mode)
    heater._release_between_polls = release
    heater.data.update(connected=True, running_state=1, running_step=3, running_mode=RUNNING_MODE_LEVEL)
    heater._time_synced_this_connection = True
    cycle = heater._burnoff.cycle
    cycle.phase = BurnoffPhase.RUNNING
    cycle.ends_at = datetime.now(UTC) + timedelta(minutes=10)
    cycle.saved_mode = RUNNING_MODE_LEVEL
    cycle.saved_level = 2
    cycle.shutdown_after = True
    heater._burnoff.accumulator.pending = True
    heater._handle_connection_failure = MagicMock()
    heater._send_command = AsyncMock(return_value=False)
    heater._ensure_connected_with_timeout = AsyncMock()
    heater.async_request_refresh = AsyncMock()
    return heater, client


def cycle_state(heater):
    cycle = heater._burnoff.cycle
    return cycle.phase, cycle.ends_at, cycle.saved_mode, cycle.saved_level, cycle.shutdown_after


@pytest.mark.parametrize("mode", [1, 2, 3, 4, 5, 6, 7, 8])
async def test_silent_burnoff_poll_releases_without_restoring_or_powering_off(mode):
    heater, client = active_heater(mode)
    # Exercise the common failure path; protocol-owned status exchanges have
    # their own tests. HeatGenie and CBFF have distinct poll dispatchers.
    heater._await_heatgenie_status = AsyncMock(return_value=False)
    heater._ensure_connected_with_timeout = AsyncMock(side_effect=OSError("no reply")) if mode == 6 else AsyncMock()
    before = cycle_state(heater)
    await heater._async_update_data()
    assert heater._client is None and not client.is_connected
    assert cycle_state(heater) == before
    assert heater._burnoff.accumulator.pending
    assert heater.burnoff_active
    assert heater.update_interval.total_seconds() == (5 if mode == 7 else 15)
    assert not heater._time_synced_this_connection
    assert all(call.args[0] in (1,) for call in heater._send_command.await_args_list)
    assert heater._handle_connection_failure.call_count == 1


@pytest.mark.parametrize("exception", [OSError("lost status"), TimeoutError("write stalled")])
async def test_poll_exception_releases_failed_burnoff_session(exception):
    heater, client = active_heater()
    heater._send_command.side_effect = exception
    before = cycle_state(heater)
    await heater._async_update_data()
    assert heater._client is None and not client.is_connected
    assert cycle_state(heater) == before
    heater._handle_connection_failure.assert_called_once()


async def test_healthy_poll_keeps_burnoff_session_open():
    heater, client = active_heater()
    heater._send_command.return_value = True
    before = cycle_state(heater)
    await heater._async_update_data()
    assert heater._client is client and client.is_connected
    client.disconnect.assert_not_awaited()
    assert cycle_state(heater) == before
    assert heater.update_interval.total_seconds() == 5


async def test_persistent_policy_retains_existing_poll_failure_behavior():
    heater, client = active_heater(release=False)
    await heater._async_update_data()
    assert heater._client is client
    client.disconnect.assert_not_awaited()


@pytest.mark.parametrize("failure", ["timeout", "still_connected", "exception_plus_timeout"])
async def test_unconfirmed_cleanup_retains_handle_and_blocks_next_control(failure):
    heater, client = active_heater()
    client.disconnect = AsyncMock(side_effect=TimeoutError if "timeout" in failure else None)
    if failure == "exception_plus_timeout":
        heater._send_command.side_effect = OSError("no response")
    before = cycle_state(heater)
    await heater._async_update_data()
    assert heater._client is client and client.is_connected
    assert heater._ble_release_pending
    assert cycle_state(heater) == before
    heater._handle_connection_failure.assert_called_once()
    heater._send_command.reset_mock()
    with pytest.raises((TimeoutError, UpdateFailed)):
        await heater.async_set_level(3)
    heater._send_command.assert_not_awaited()
    assert heater._client is client


async def test_next_poll_reconnects_without_replaying_burnoff_controls():
    heater, first = active_heater()
    before = cycle_state(heater)
    await heater._async_update_data()
    assert not first.is_connected and heater._client is None
    second = SimpleNamespace(is_connected=True, stop_notify=AsyncMock(), disconnect=AsyncMock())

    async def reconnect():
        heater._client = second
        heater._time_synced_this_connection = True

    heater._ensure_connected_with_timeout.side_effect = reconnect
    heater._send_command.return_value = True
    await heater._async_update_data()
    assert heater._client is second and second.is_connected
    assert cycle_state(heater) == before
    assert all(call.args[0] == 1 for call in heater._send_command.await_args_list)


async def test_cancel_during_failed_poll_disconnect_settles_before_unlock():
    heater, client = active_heater()
    started, finish = asyncio.Event(), asyncio.Event()

    async def disconnect():
        started.set()
        await finish.wait()
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    before = cycle_state(heater)
    task = asyncio.create_task(heater._async_update_data())
    await asyncio.wait_for(started.wait(), 4)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    assert heater._ble_operation_lock.owner is task
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert heater._client is None
    assert heater._ble_operation_lock.owner is None
    assert cycle_state(heater) == before
