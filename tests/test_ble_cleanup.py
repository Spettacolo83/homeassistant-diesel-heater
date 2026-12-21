"""Client ownership survives errors and caller cancellation."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from .test_coordinator import create_mock_coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_disconnected_client_is_still_closed(release):
    coordinator = create_mock_coordinator()
    coordinator._release_between_polls = release
    client = MagicMock()
    client.is_connected = False
    client.disconnect = AsyncMock()
    coordinator._client = client
    await coordinator._cleanup_connection()
    client.disconnect.assert_awaited_once()
    assert coordinator._client is None


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_cancelled_cleanup_finishes_before_propagating(release):
    coordinator = create_mock_coordinator()
    coordinator._release_between_polls = release
    started = asyncio.Event()
    finish = asyncio.Event()
    client = MagicMock()
    client.is_connected = False

    async def disconnect():
        started.set()
        await finish.wait()

    client.disconnect = AsyncMock(side_effect=disconnect)
    coordinator._client = client
    task = asyncio.create_task(coordinator._cleanup_connection())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert coordinator._client is client
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    client.disconnect.assert_awaited_once()
    assert coordinator._client is None


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_failed_disconnect_retains_client_for_retry(release):
    coordinator = create_mock_coordinator()
    coordinator._release_between_polls = release
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock(side_effect=OSError("disconnect failed"))
    coordinator._client = client
    with pytest.raises(OSError):
        await coordinator._cleanup_connection()
    assert coordinator._client is client
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    await coordinator._cleanup_connection()
    assert coordinator._client is None


@pytest.mark.asyncio
@pytest.mark.parametrize("release", [False, True])
async def test_failed_disconnect_of_dropped_link_releases_client(release):
    """A proxy client whose link is already gone must not block reconnects.

    ESPHome proxy clients can time out in disconnect() after the proxy's API
    session was re-established; retaining such a client made every following
    _ensure_connected() fail in cleanup, so the heater never came back.
    """
    coordinator = create_mock_coordinator()
    coordinator._release_between_polls = release
    client = MagicMock()
    client.is_connected = False
    client.disconnect = AsyncMock(side_effect=TimeoutError())
    coordinator._client = client
    await coordinator._cleanup_connection()
    client.disconnect.assert_awaited_once()
    assert coordinator._client is None


@pytest.mark.asyncio
async def test_repeated_failed_disconnect_eventually_releases_client():
    coordinator = create_mock_coordinator()
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock(side_effect=TimeoutError())
    coordinator._client = client
    for _ in range(2):
        with pytest.raises(TimeoutError):
            await coordinator._cleanup_connection()
        assert coordinator._client is client
    await coordinator._cleanup_connection()
    assert coordinator._client is None
    assert client.disconnect.await_count == 3


@pytest.mark.asyncio
async def test_successful_disconnect_resets_failure_count():
    coordinator = create_mock_coordinator()
    client = MagicMock()
    client.is_connected = True
    client.disconnect = AsyncMock(side_effect=[TimeoutError(), TimeoutError(), None])
    coordinator._client = client
    for _ in range(2):
        with pytest.raises(TimeoutError):
            await coordinator._cleanup_connection()
    await coordinator._cleanup_connection()
    assert coordinator._client is None

    second = MagicMock()
    second.is_connected = True
    second.disconnect = AsyncMock(side_effect=TimeoutError())
    coordinator._client = second
    with pytest.raises(TimeoutError):
        await coordinator._cleanup_connection()
    assert coordinator._client is second
