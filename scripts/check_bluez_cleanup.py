import asyncio
import contextlib
import importlib.util
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bleak import BleakClient
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from dbus_fast import Message
from dbus_fast.aio import MessageBus

spec = importlib.util.spec_from_file_location(
    "cleanup", str(Path(__file__).resolve().parents[1] / "custom_components/diesel_heater/ble_cleanup.py")
)
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


async def main():
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address=1"], stdout=subprocess.PIPE, text=True
    )
    address = daemon.stdout.readline().strip()
    monitor = await MessageBus(bus_address=address).connect()

    async def count():
        reply = await monitor.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="ListNames",
            )
        )
        return len([name for name in reply.body[0] if name.startswith(":")])

    async def client(kind):
        backend = BleakClientBlueZDBus.__new__(BleakClientBlueZDBus)
        backend._bus = await MessageBus(bus_address=address).connect()
        backend._remove_device_watcher = None
        backend._device_path = "/fake/device"
        backend._is_connected = kind == "connected_error"
        backend._disconnecting_event = None
        backend.services = None

        async def disconnect():
            if kind == "timeout":
                await asyncio.sleep(60)
            elif kind == "error":
                raise OSError("simulated disconnect error")
            else:
                await backend.disconnect()

        return SimpleNamespace(_backend=backend, disconnect=disconnect)

    try:
        baseline = await count()
        fds = len(os.listdir("/proc/self/fd"))
        for kind in ["already_disconnected", "timeout", "error", "cancelled", "connected_error"]:
            for _ in range(50):
                c = await client(kind)
                try:
                    task = asyncio.create_task(cleanup.finish_cleanup(cleanup.disconnect_client(c, timeout=0.001)))
                    if kind == "cancelled":
                        await asyncio.sleep(0)
                        task.cancel()
                    await task
                except (Exception, asyncio.CancelledError):
                    pass
                assert c._backend._bus is None
            actual = await count()
            assert actual == baseline, (kind, baseline, actual)
            print(kind, "50 cycles; bus connections", actual, flush=True)
        for _ in range(50):
            c = cleanup.CleanupBleakClient("AA:BB:CC:DD:EE:FF")
            bus_client = await client("already_disconnected")
            c._backend = bus_client._backend

            async def fail(*args, **kwargs):
                raise OSError("simulated failed connect")

            with patch.object(BleakClient, "connect", fail), contextlib.suppress(OSError):
                await c.connect()
            assert c._backend._bus is None
        for _ in range(50):
            c = cleanup.CleanupBleakClient("AA:BB:CC:DD:EE:FF")
            bus_client = await client("already_disconnected")
            c._backend = bus_client._backend
            started = asyncio.Event()

            async def interrupted(*args, started=started, **kwargs):
                started.set()
                await asyncio.Event().wait()

            with patch.object(BleakClient, "connect", interrupted):
                task = asyncio.create_task(c.connect())
                await started.wait()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            assert c._backend._bus is None
        print("cancelled connect 50 cycles; bus connections", await count(), flush=True)
        assert await count() == baseline
        await asyncio.sleep(0.05)
        final_fds = len(os.listdir("/proc/self/fd"))
        assert final_fds <= fds + 1, (fds, final_fds)
        print(
            "failed connect 50 cycles; baseline bus count", baseline, "; final", await count(), "; FDs", fds, final_fds
        )
    finally:
        monitor.disconnect()
        await monitor.wait_for_disconnect()
        daemon.terminate()
        daemon.wait()


asyncio.run(main())
