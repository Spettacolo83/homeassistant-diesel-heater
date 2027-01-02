"""Dedicated Bluetooth session for a positively identified MaXpeedingRods heater."""

from __future__ import annotations

import asyncio
from datetime import datetime
from struct import pack
from time import time_ns

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection

from . import mxr_protocol as wire
from .ble_cleanup import CleanupBleakClient as BleakClient
from .ble_cleanup import disconnect_client, finish_cleanup


class MXRSession:
    """Keep one authenticated BLE link and use only confirmed datapoint reports."""

    def __init__(self, device, identity: wire.Identity, credentials: wire.Credentials) -> None:
        if identity.uuid != credentials.uuid:
            raise wire.MXRError("Tuya BLE credentials belong to another controller")
        self.device = device
        self.identity = identity
        self.credentials = credentials
        self.version = identity.version
        self.client: BleakClient | None = None
        self.writer: BleakGATTCharacteristic | None = None
        self.values: dict[int, int | bool] = {}
        self._reported: dict[int, int] = {}
        self.key: bytes | None = None
        self.login_flag, self.session_flag = (14, 15) if credentials.enhanced else (4, 5)
        self.frames = wire.Fragments()
        self.pending: dict[tuple[int, int], asyncio.Future[bytes]] = {}
        self.changed = asyncio.Event()
        self.serial = 0
        self.sequence = 0
        self.authenticated = False
        self.updated = None
        self.write_lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()

    @property
    def connected(self) -> bool:
        return bool(self.client and self.client.is_connected and self.authenticated)

    async def open(self) -> None:
        self.client = await establish_connection(BleakClient, self.device, self.device.address)
        service = self.client.services.get_service(self.identity.service)
        if service is None:
            raise wire.MXRError("The heater's advertised Tuya service was missing")
        notify_uuid, write_uuid = wire.CHARACTERISTICS[self.identity.service]
        notify = service.get_characteristic(notify_uuid)
        self.writer = service.get_characteristic(write_uuid)
        if (
            notify is None
            or "notify" not in notify.properties
            or self.writer is None
            or "write-without-response" not in self.writer.properties
        ):
            raise wire.MXRError("The heater's Tuya notify/write characteristics were missing")
        await self.client.start_notify(notify, self.receive)  # type: ignore[arg-type]

    def next_sequence(self) -> int:
        self.sequence = (self.sequence % 0xFFFFFFFF) + 1
        return self.sequence

    async def send(self, sequence, command, payload, *, key, flag, reply=0) -> None:
        async with self.write_lock:
            client = self.client
            if not client or not client.is_connected:
                raise wire.MXRError("The heater disconnected")
            for chunk in wire.packets(self.version, sequence, command, payload, key=key, flag=flag, reply=reply):
                assert self.writer is not None
                await client.write_gatt_char(self.writer, chunk, response=False)
                if flag == 0:
                    await asyncio.sleep(0.05)

    async def request(self, command: int, payload: bytes = b"") -> bytes:
        sequence = self.next_sequence()
        request = (sequence, command)
        response = self.pending[request] = asyncio.get_running_loop().create_future()
        key = self.credentials.key() if command == wire.DEVICE_INFO else self.key
        flag = self.login_flag if command == wire.DEVICE_INFO else self.session_flag
        try:
            async with asyncio.timeout(5):
                await self.send(sequence, command, payload, key=key, flag=flag)
                return await response
        finally:
            self.pending.pop(request)
            response.cancel()

    async def connect(self) -> None:
        await self.open()
        response = await self.request(wire.DEVICE_INFO)
        if len(response) < 46 or response[2] not in (3, 4) or not response[5]:
            raise wire.MXRError("The heater did not confirm a supported bound Tuya session")
        self.version = response[2]
        self.key = self.credentials.key(response[6:12])
        if await self.request(wire.PAIR, self.credentials.pair_payload) not in (b"\0", b"\2"):
            raise wire.MXRError("The heater rejected its saved Bluetooth credentials")
        self.authenticated = True

    async def provision(self) -> None:
        """Enroll the unbound classic controller with generated local credentials."""
        if self.identity.bound or self.identity.version != 3 or self.identity.service != wire.A201:
            raise wire.MXRError("Local enrollment requires an unbound classic Tuya controller")
        await self.open()
        await self.send(self.next_sequence(), wire.DEVICE_INFO, b"", key=None, flag=0)
        await asyncio.sleep(1)
        await self.send(self.next_sequence(), wire.PAIR, self.credentials.pair_payload, key=None, flag=0)
        await asyncio.sleep(2)

    async def close(self, *, confirm: bool = False) -> None:
        """Finish owned-resource cleanup before propagating cancellation."""

        async def cleanup():
            self.authenticated = False
            self.updated = None
            pending_tasks = list(self.tasks)
            for task in pending_tasks:
                task.cancel()
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)
            client = self.client
            if client is None:
                return
            try:
                # A down radio link can still own an open BlueZ D-Bus socket.
                await disconnect_client(client)
            except (BleakError, OSError, TimeoutError):
                if client.is_connected:
                    raise
            if client.is_connected:
                raise wire.MXRError("The heater Bluetooth connection did not close")
            if self.client is client:
                self.client = None

        await finish_cleanup(cleanup())

    def receive(self, _characteristic, data: bytes) -> None:
        if (envelope := self.frames.feed(data)) is None:
            return
        flag = envelope[0]
        key = self.credentials.key() if flag == self.login_flag else self.key if flag == self.session_flag else None
        if key is None:
            return
        try:
            sequence, reply, command, payload = wire.decode(envelope, key)
            if reply:
                if (flag == self.login_flag) != (command == wire.DEVICE_INFO):
                    return
                response = self.pending.get((reply, command))
                if response is not None and not response.done():
                    response.set_result(payload)
            elif flag == self.session_flag and self.authenticated:
                self.handle_report(sequence, command, payload)
        except (ValueError, IndexError, OverflowError):
            return

    def handle_report(self, sequence: int, command: int, payload: bytes) -> None:
        data: bytes
        if command == 0x8001:
            values, data = wire.datapoints(payload, 1), b""
        elif command == 0x8003:
            values, data = wire.datapoints(payload[self.timestamp_end(payload, 0) :], 1), b""
        elif command in (0x8004, 0x8005):
            start = self.timestamp_end(payload, 3) if command == 0x8005 else 3
            if len(payload) < start:
                raise ValueError("Invalid signed Tuya report")
            values, data = wire.datapoints(payload[start:], 1), payload[:3] + b"\0"
        elif command in (0x8006, 0x8007):
            if len(payload) < 7 or payload[0] != 0:
                raise ValueError("Invalid Tuya BLE v4 report")
            start = self.timestamp_end(payload, 7) if command == 0x8007 else 7
            values, data = wire.datapoints(payload[start:], 2), payload[:7] + b"\0"
        elif command in (0x8011, 0x8012) and not payload:
            now = datetime.now().astimezone()
            utc_offset = now.utcoffset()
            offset = int((utc_offset.total_seconds() if utc_offset is not None else 0) / 36)
            data = (
                str(time_ns() // 1_000_000).encode() + pack(">h", offset)
                if command == 0x8011
                else pack(
                    ">BBBBBBBh",
                    now.year % 100,
                    now.month,
                    now.day,
                    now.hour,
                    now.minute,
                    now.second,
                    now.weekday(),
                    offset,
                )
            )
            values = {}
        else:
            return
        if command not in (0x8006, 0x8007) or not payload[5] & 128:
            task = asyncio.create_task(self.acknowledge(sequence, command, data))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        if values:
            self.serial += 1
            if wire.POWER in values and (values[wire.POWER] is False or self.values.get(wire.POWER) is False):
                self.values.pop(wire.EXCHANGER, None)
            self.values.update(values)
            self._reported.update(dict.fromkeys(values, self.serial))
            self.changed.set()
            if self.updated is not None:
                self.updated()

    @staticmethod
    def timestamp_end(payload: bytes, start: int) -> int:
        kind = payload[start]
        size = {0: 13, 1: 4}.get(kind)
        if size is None or start + 1 + size > len(payload):
            raise ValueError("Invalid Tuya BLE timestamp")
        return start + 1 + size

    async def acknowledge(self, sequence: int, command: int, data: bytes) -> None:
        try:
            await self.send(self.next_sequence(), command, data, key=self.key, flag=self.session_flag, reply=sequence)
        except Exception:  # Responses are best effort if the link just dropped.
            return

    async def await_report(self, dp: int, after: int, value=None) -> None:
        async with asyncio.timeout(8):
            while self._reported.get(dp, 0) <= after or (value is not None and self.values.get(dp) != value):
                self.changed.clear()
                await self.changed.wait()

    async def poll(self, *, required_dp: int | None = None) -> None:
        before = self.serial
        response = await self.request(wire.QUERY)
        if response != b"\0":
            raise wire.MXRError("The heater rejected its status query")
        await self.await_report(wire.POWER, before)
        if required_dp is not None:
            await self.await_report(required_dp, before)

    async def write(self, dp: int, value: int | bool) -> None:
        before = self.serial
        sequence = self.next_sequence() if self.version == 4 else 0
        command, payload = wire.encode_write(dp, value, self.version, sequence)
        response = await self.request(command, payload)
        if self.version == 4 and (len(response) != 6 or response[5] != 0):
            raise wire.MXRError("The heater rejected its datapoint write")
        if self.version == 3 and response not in (b"", b"\0"):
            raise wire.MXRError("The heater rejected its datapoint write")
        await self.await_report(dp, before, value)
