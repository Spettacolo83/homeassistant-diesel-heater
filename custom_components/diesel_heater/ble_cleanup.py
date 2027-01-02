"""Close client-owned BlueZ buses even when BLE teardown fails."""

from __future__ import annotations

import asyncio

from bleak import BleakClient


async def _close_owned_bluez_bus(client, bus) -> None:
    """Release only a bus owned by this client's BlueZ backend."""
    backend = getattr(client, "_backend", None)
    if bus is None:
        return
    cleanup = getattr(backend, "_cleanup_all", None)
    try:
        if callable(cleanup):
            cleanup()
    finally:
        bus.disconnect()
    async with asyncio.timeout(3):
        await bus.wait_for_disconnect()
    if backend is not None and getattr(backend, "_bus", None) is bus:
        backend._bus = None


def _owned_bluez_bus(client):
    backend = getattr(client, "_backend", None)
    if backend is None or not type(backend).__module__.startswith("bleak.backends.bluezdbus."):
        return None
    return getattr(backend, "_bus", None)


def _finish_dead_esphome_connection(client, error: Exception) -> bool:
    """Release local ownership only when this ESPHome API connection is gone."""
    backend = getattr(client, "_backend", None)
    if backend is None or not type(backend).__module__.startswith("bleak_esphome."):
        return False
    api = getattr(backend, "_client", None)
    if getattr(api, "is_connected", None) is not False and client.is_connected:
        return False
    try:
        from aioesphomeapi.core import ConnectionNotEstablishedAPIError
    except ImportError:
        return False
    cause: BaseException | None = error
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, ConnectionNotEstablishedAPIError):
            break
        cause = cause.__cause__
    else:
        return False
    cleanup = getattr(backend, "_async_ble_device_disconnected", None)
    if not callable(cleanup):
        return False
    # ESPHome's API disconnect handler clears notifications, tracked clients,
    # connection callbacks and the connected flag without another API request.
    cleanup()
    return not client.is_connected


async def disconnect_client(client, *, timeout: float = 5) -> None:
    """Always disconnect, including clients whose radio link is already down."""
    bus = _owned_bluez_bus(client)
    try:
        async with asyncio.timeout(timeout):
            await client.disconnect()
    except Exception as err:
        if not _finish_dead_esphome_connection(client, err):
            raise
    finally:
        # Bleak 3.0.2 skips bus release when Disconnect raises or is cancelled.
        # Capture it before disconnect, which may clear backend references.
        await _close_owned_bluez_bus(client, bus)


async def finish_cleanup(awaitable):
    """Finish bounded teardown before propagating caller cancellation."""
    task = asyncio.create_task(awaitable)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


class CleanupBleakClient(BleakClient):
    """Cover failed connects before establish_connection returns the client."""

    async def connect(self, *args, **kwargs):
        try:
            return await super().connect(*args, **kwargs)
        except BaseException:
            await finish_cleanup(disconnect_client(self))
            raise
