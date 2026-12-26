"""A dead ESPHome API cannot strand recovery or unload on the old client."""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError

from custom_components.diesel_heater.adapter_recovery import recover_recorded_source
from custom_components.diesel_heater.ble_cleanup import disconnect_client
from tests.test_coordinator import create_mock_coordinator


class ConnectionNotEstablishedAPIError(Exception):
    pass


@pytest.fixture(autouse=True)
def api_error_type(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "aioesphomeapi.core",
        SimpleNamespace(ConnectionNotEstablishedAPIError=ConnectionNotEstablishedAPIError),
    )


def dead_client(wrapped=False, api_connected=False, cleanup=True):
    cls = type("ESPHomeClient", (), {"__module__": "bleak_esphome.backend.client"})
    b = cls()
    b._client = SimpleNamespace(is_connected=api_connected)
    c = SimpleNamespace(is_connected=True, _backend=b)

    def local_cleanup():
        c.is_connected = False

    if cleanup:
        b._async_ble_device_disconnected = MagicMock(side_effect=local_cleanup)

    async def disconnect():
        e = ConnectionNotEstablishedAPIError("Not connected to m5-bt-proxy-gartenhaus")
        if wrapped:
            raise BleakError(str(e)) from e
        raise e

    c.disconnect = AsyncMock(side_effect=disconnect)
    c.stop_notify = AsyncMock()
    return c


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [False, True])
async def test_dead_api_releases_local_backend_without_api_retry(wrapped):
    c = dead_client(wrapped)
    await disconnect_client(c)
    assert c.is_connected is False
    c.disconnect.assert_awaited_once()
    c._backend._async_ble_device_disconnected.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("operation", ["cleanup", "shutdown", "recovery"])
async def test_dead_api_cannot_strand_coordinator(wrapped, operation):
    h = create_mock_coordinator()
    c = dead_client(wrapped)
    h._client = c
    h._auto_offset_unsub = None
    if operation == "cleanup":
        await h._cleanup_connection()
    elif operation == "shutdown":
        await h.async_shutdown()
    else:
        assert await recover_recorded_source(h.hass, h._logger, h.address, None, 4, h._cleanup_connection) is False
    assert h._client is None
    assert c.is_connected is False
    c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("api_connected,cleanup", [(True, True), (False, False)])
async def test_unconfirmed_disconnect_still_raises(api_connected, cleanup):
    c = dead_client(api_connected=api_connected, cleanup=cleanup)
    with pytest.raises(ConnectionNotEstablishedAPIError):
        await disconnect_client(c)
    assert c.is_connected is True


@pytest.mark.asyncio
async def test_unrelated_proxy_error_is_not_hidden():
    c = dead_client()
    c.disconnect = AsyncMock(side_effect=OSError("busy"))
    with pytest.raises(OSError):
        await disconnect_client(c)
    assert c.is_connected is True
    c._backend._async_ble_device_disconnected.assert_not_called()


@pytest.mark.asyncio
async def test_cancellation_is_not_treated_as_dead_api():
    c = dead_client()
    c.disconnect = AsyncMock(side_effect=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await disconnect_client(c)
    c._backend._async_ble_device_disconnected.assert_not_called()


@pytest.mark.asyncio
async def test_non_esphome_backend_is_not_touched():
    c = dead_client()
    c._backend.__class__.__module__ = "other.backend"
    with pytest.raises(ConnectionNotEstablishedAPIError):
        await disconnect_client(c)
    assert c.is_connected is True


@pytest.mark.asyncio
async def test_api_reconnected_after_old_ble_link_was_already_cleared():
    c = dead_client(api_connected=True)
    c.is_connected = False
    await disconnect_client(c)
    assert c.is_connected is False
    c._backend._async_ble_device_disconnected.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
@pytest.mark.parametrize("version", [3, 4])
async def test_mxr_both_variants_can_close_dead_proxy(version, release):
    from custom_components.diesel_heater import mxr_protocol as wire
    from tests.test_mxr_cleanup import session

    s = session(version, wire.A201 if version == 3 else wire.FD50)
    c = dead_client(wrapped=True)
    s.client = c
    await s.close(confirm=release)
    assert s.client is None
    assert c.is_connected is False


@pytest.mark.asyncio
async def test_cancelled_coordinator_cleanup_finishes_dead_proxy_then_propagates():
    h = create_mock_coordinator()
    c = dead_client()
    h._client = c
    started, proceed = asyncio.Event(), asyncio.Event()

    async def disconnect():
        started.set()
        await proceed.wait()
        raise ConnectionNotEstablishedAPIError("API gone")

    c.disconnect = AsyncMock(side_effect=disconnect)
    task = asyncio.create_task(h._cleanup_connection())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert h._client is None
    assert c.is_connected is False


@pytest.mark.asyncio
@pytest.mark.parametrize("attempts", [1, 3, 5])
async def test_repeated_failed_disconnect_never_abandons_live_client(attempts):
    h = create_mock_coordinator()
    c = SimpleNamespace(is_connected=True, disconnect=AsyncMock(side_effect=TimeoutError("still live")))
    h._client = c
    h._active_char_uuid = None
    for _ in range(attempts):
        with pytest.raises(TimeoutError):
            await h._cleanup_connection()
        assert h._client is c
    assert c.is_connected is True


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["cleanup", "shutdown", "recovery"])
async def test_slot_settle_timeout_after_link_closed_does_not_block(operation):
    h = create_mock_coordinator()
    c = SimpleNamespace(is_connected=False, disconnect=AsyncMock(side_effect=TimeoutError("slot settle")))
    h._client = c
    h._auto_offset_unsub = None
    if operation == "cleanup":
        await h._cleanup_connection()
    elif operation == "shutdown":
        await h.async_shutdown()
    else:
        await recover_recorded_source(h.hass, h._logger, h.address, None, 4, h._cleanup_connection)
    assert h._client is None
    c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_disconnect_retry_can_finish_once_link_is_confirmed_down():
    h = create_mock_coordinator()
    c = SimpleNamespace(is_connected=True, disconnect=AsyncMock(side_effect=TimeoutError()))
    h._client = c
    h._active_char_uuid = None
    with pytest.raises(TimeoutError):
        await h._cleanup_connection()
    assert h._client is c
    c.is_connected = False
    await h._cleanup_connection()
    assert h._client is None


@pytest.mark.asyncio
async def test_cancelled_cleanup_finishes_closed_link_timeout_then_propagates():
    h = create_mock_coordinator()
    started, proceed = asyncio.Event(), asyncio.Event()
    c = SimpleNamespace(is_connected=True)

    async def disconnect():
        started.set()
        await proceed.wait()
        c.is_connected = False
        raise TimeoutError("slot settle")

    c.disconnect = AsyncMock(side_effect=disconnect)
    h._client = c
    h._active_char_uuid = None
    task = asyncio.create_task(h._cleanup_connection())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert h._client is None

