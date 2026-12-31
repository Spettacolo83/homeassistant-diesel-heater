"""Bounded notification teardown across shared heater session paths."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater import coordinator as source
from tests.test_connection_policy import releasing_heater


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(12))
@pytest.mark.parametrize("intentional", [False, True])
async def test_notifications_stop_before_disconnect_for_each_shared_protocol(mode, intentional):
    h, client = releasing_heater(mode)
    order = []

    async def stop(*args):
        assert h._client is client and h._ble_release_pending
        order.append("unsubscribe")

    async def disconnect():
        assert h._client is client
        order.append("disconnect")
        client.is_connected = False

    client.stop_notify.side_effect = stop
    client.disconnect.side_effect = disconnect
    before = dict(h.data)
    await h._release_ble_connection(intentional=intentional)
    assert order == ["unsubscribe", "disconnect"]
    assert h._client is None and not h._ble_release_pending
    assert h.data == before


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(12))
@pytest.mark.parametrize("failure", ["error", "timeout"])
async def test_failed_notification_disable_still_disconnects(mode, failure):
    h, client = releasing_heater(mode)
    order = []
    timeout = asyncio.timeout

    async def stop(*args):
        order.append("unsubscribe")
        if failure == "error":
            raise OSError("dead notify subscription")
        await asyncio.Event().wait()

    async def disconnect():
        order.append("disconnect")
        client.is_connected = False

    client.stop_notify.side_effect = stop
    client.disconnect.side_effect = disconnect
    with patch.object(source.asyncio, "timeout", lambda n: timeout(0.01 if n == 3 else n)):
        await h._release_ble_connection(intentional=True)
    assert order == ["unsubscribe", "disconnect"]
    assert h._client is None and not h._ble_release_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(12))
@pytest.mark.parametrize("failure", ["error", "timeout", "still_connected"])
async def test_failed_disconnect_keeps_owner_and_blocks_new_connections(mode, failure):
    h, client = releasing_heater(mode)

    async def disconnect():
        if failure == "error":
            raise OSError("disconnect failed")
        if failure == "timeout":
            raise TimeoutError("disconnect timed out")
        # No exception is not proof of release.

    client.disconnect.side_effect = disconnect
    with pytest.raises((OSError, TimeoutError, source.UpdateFailed)):
        await h._release_ble_connection(intentional=True)
    assert h._client is client and h._ble_release_pending
    h._ensure_connected_with_timeout = AsyncMock()
    with pytest.raises((OSError, TimeoutError, source.UpdateFailed)):
        await h._prepare_ble_operation("async_set_level")
    h._ensure_connected_with_timeout.assert_not_awaited()
    assert h._client is client and h._ble_release_pending
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    await h._release_ble_connection()
    assert h._client is None and not h._ble_release_pending


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", range(12))
@pytest.mark.parametrize("stage", ["unsubscribe", "disconnect"])
async def test_caller_cancellation_cannot_skip_or_abandon_cleanup(mode, stage):
    h, client = releasing_heater(mode)
    entered, proceed = asyncio.Event(), asyncio.Event()
    order = []

    async def stop(*args):
        order.append("unsubscribe")
        if stage == "unsubscribe":
            entered.set()
            await proceed.wait()

    async def disconnect():
        order.append("disconnect")
        if stage == "disconnect":
            entered.set()
            await proceed.wait()
        client.is_connected = False

    client.stop_notify.side_effect = stop
    client.disconnect.side_effect = disconnect
    task = asyncio.create_task(h._release_ble_connection(intentional=True))
    await entered.wait()
    for _ in range(2):
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert h._client is client and h._ble_release_pending
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert order == ["unsubscribe", "disconnect"]
    assert h._client is None and not h._ble_release_pending


@pytest.mark.asyncio
async def test_notification_timeout_and_disconnect_failure_keep_retry_handle():
    h, client = releasing_heater(4)
    timeout = asyncio.timeout

    async def stop(*args):
        await asyncio.Event().wait()

    client.stop_notify.side_effect = stop
    client.disconnect.side_effect = OSError("proxy lost")
    with (
        patch.object(source.asyncio, "timeout", lambda n: timeout(0.01 if n == 3 else n)),
        pytest.raises(OSError, match="proxy lost"),
    ):
        await h._release_ble_connection(intentional=True)
    assert h._client is client and h._ble_release_pending


@pytest.mark.asyncio
async def test_disconnected_client_closes_without_notification_request():
    h, client = releasing_heater(4)
    client.is_connected = False
    await h._release_ble_connection(intentional=True)
    client.stop_notify.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    assert h._client is None


@pytest.mark.asyncio
async def test_active_burnoff_still_keeps_healthy_session():
    h, client = releasing_heater(4)
    with patch.object(type(h), "burnoff_active", property(lambda _: True)):
        await h._finish_ble_operation()
    client.stop_notify.assert_not_awaited()
    client.disconnect.assert_not_awaited()
    assert h._client is client


@pytest.mark.asyncio
async def test_hcalory_mvp2_stops_the_discovered_characteristic_object():
    from types import SimpleNamespace

    h, client = releasing_heater(7)
    h._hcalory_mvp2_device = True
    target = SimpleNamespace(uuid=source.HCALORY_MVP2_NOTIFY_UUID)
    h._characteristic = target
    await h._release_ble_connection(intentional=True)
    client.stop_notify.assert_awaited_once_with(target)
    client.disconnect.assert_awaited_once()
