"""MXR teardown regression coverage for both BLE variants and policies."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.diesel_heater import mxr_protocol as wire
from custom_components.diesel_heater import mxr_session as transport
from custom_components.diesel_heater.ble_cleanup import disconnect_client

from . import conftest  # noqa: F401
from .test_mxr import ADDRESS, KEY, UUID, HeaterPeer

VARIANTS = [(3, wire.A201), (4, wire.FD50)]


def session(version, service):
    return transport.MXRSession(
        SimpleNamespace(address=ADDRESS),
        wire.Identity(UUID, version, True, service),
        KEY,
    )


@pytest.mark.parametrize(("version", "service"), VARIANTS)
@pytest.mark.parametrize("release", [False, True])
@pytest.mark.parametrize("failure", ["down", "error", "timeout"])
async def test_close_releases_owned_bus(monkeypatch, version, service, release, failure):
    s = session(version, service)
    bus = SimpleNamespace(disconnect=MagicMock(), wait_for_disconnect=AsyncMock())
    backend_type = type("Backend", (), {"__module__": "bleak.backends.bluezdbus.client"})
    backend = backend_type()
    backend._bus = bus
    client = SimpleNamespace(is_connected=failure != "down", _backend=backend)

    def cleanup():
        client.is_connected = False
        backend._bus = None

    backend._cleanup_all = cleanup

    async def disconnect():
        if failure == "error":
            raise OSError("disconnect failed")
        if failure == "timeout":
            await asyncio.Event().wait()

    client.disconnect = AsyncMock(side_effect=disconnect)
    s.client = client

    async def bounded(c):
        await disconnect_client(c, timeout=0.01)

    monkeypatch.setattr(transport, "disconnect_client", bounded)
    await s.close(confirm=release)
    assert s.client is None
    client.disconnect.assert_awaited_once()
    bus.disconnect.assert_called_once()
    bus.wait_for_disconnect.assert_awaited_once()
    await s.close(confirm=release)
    bus.disconnect.assert_called_once()


@pytest.mark.parametrize(("version", "service"), VARIANTS)
@pytest.mark.parametrize("release", [False, True])
async def test_cancelled_close_finishes_before_return(monkeypatch, version, service, release):
    s = session(version, service)
    started, proceed = asyncio.Event(), asyncio.Event()
    client = SimpleNamespace(is_connected=True)

    async def disconnect(c):
        started.set()
        await proceed.wait()
        c.is_connected = False

    monkeypatch.setattr(transport, "disconnect_client", disconnect)
    s.client = client
    task = asyncio.create_task(s.close(confirm=release))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert s.client is None


@pytest.mark.parametrize(("version", "service"), VARIANTS)
@pytest.mark.parametrize("release", [False, True])
async def test_failed_proxy_disconnect_retains_retry_handle(version, service, release):
    s = session(version, service)
    client = SimpleNamespace(is_connected=True, disconnect=AsyncMock(side_effect=OSError("busy")))
    s.client = client
    with pytest.raises(OSError):
        await s.close(confirm=release)
    assert s.client is client

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    await s.close(confirm=release)
    assert s.client is None


@pytest.mark.parametrize(("version", "service"), VARIANTS)
@pytest.mark.parametrize("release", [False, True])
async def test_real_session_reconnect_after_close(monkeypatch, version, service, release):
    s = session(version, service)
    peers = [HeaterPeer(s.identity), HeaterPeer(s.identity)]
    monkeypatch.setattr(transport, "establish_connection", AsyncMock(side_effect=peers))
    for peer in peers:
        await s.connect()
        await s.poll()
        await s.write(wire.POWER, True)
        assert s.values[wire.POWER] is True
        await s.close(confirm=release)
        assert not peer.is_connected
        assert s.client is None
    from custom_components.diesel_heater.ble_cleanup import CleanupBleakClient

    assert transport.BleakClient is CleanupBleakClient


@pytest.mark.parametrize("cancelled", [False, True])
async def test_poll_failure_retains_wedged_session_without_masking_error(cancelled):
    from custom_components.diesel_heater import mxr

    c = mxr.MXRCoordinator.__new__(mxr.MXRCoordinator)
    c._session_lock = asyncio.Lock()
    c._stopping = False
    c._consecutive_failures = 0
    c._schedule_recovery = lambda: None
    c.release_between_polls = False
    s = SimpleNamespace(client=object(), connected=False)

    async def fail_close():
        if cancelled:
            raise asyncio.CancelledError
        raise OSError("busy")

    calls = 0

    async def close():
        nonlocal calls
        calls += 1
        if calls == 1:
            await fail_close()
        raise OSError("cleanup also busy")

    s.close = close
    c.session = s
    expected = asyncio.CancelledError if cancelled else mxr.UpdateFailed
    with pytest.raises(expected):
        await c._async_update_data()
    assert c.session is s
