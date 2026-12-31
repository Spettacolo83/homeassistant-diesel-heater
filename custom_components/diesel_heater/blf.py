"""Belief and JP Heater operating protocol, from the 1.069 and 1.074 apps."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

BLF_PROTOCOL: Final = 11
CONF_BLF: Final = "blf"
SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff2-0000-1000-8000-00805f9b34fb"
LEGACY_IDENTITY: Final = bytes.fromhex("feb1f0ffffffffffff99")
IDENTITY, CONTROL, WORK, SENSORS = 3, 4, 5, 6


class Profile(StrEnum):
    AIR = "Air"
    COOLANT = "Coolant"
    CR12 = "CR12"
    CR14 = "CR14"
    CR17_WATER = "CR17"
    CR17_COMBI = "CR17 variant 2"


PRODUCTS: Final = {
    **dict.fromkeys((6, 8, 10, 12, 19, 21, 23, 25), Profile.AIR),
    **dict.fromkeys((2, 4, 14, 16, 17), Profile.COOLANT),
    **dict.fromkeys((28, 29), Profile.CR12),
    **dict.fromkeys((33, 34, 40), Profile.CR14),
    42: Profile.CR17_WATER,
    43: Profile.CR17_COMBI,
}

TEMPERATURE, LEVEL, VENTILATION = "Temperature", "Level", "Ventilation"
COOLANT, AIR, WATER, COMBINED = "Coolant heat", "Air heat", "Water heat", "Air and water heat"
STANDBY, COOLDOWN, PRIMING, COOKING = "Standby", "Cooldown", "Priming", "Cooking"
MODES: Final = {
    Profile.AIR: (TEMPERATURE, LEVEL, VENTILATION),
    Profile.COOLANT: (COOLANT,),
    Profile.CR12: (AIR, WATER, COMBINED, VENTILATION),
    Profile.CR14: (TEMPERATURE,),
    Profile.CR17_WATER: (WATER,),
    Profile.CR17_COMBI: (AIR, WATER),
}
TARGETS: Final = {TEMPERATURE: (5, 35), AIR: (5, 35), WATER: (40, 60), COOLANT: (35, 95)}
WORK_MODES: Final = {
    Profile.AIR: {1: TEMPERATURE, 2: LEVEL, 3: VENTILATION},
    Profile.COOLANT: {1: COOLANT, 2: COOLANT},
    Profile.CR12: {3: COMBINED, 4: AIR, 5: WATER, 6: VENTILATION, 7: PRIMING, 8: COOLDOWN},
    Profile.CR14: {1: TEMPERATURE, 2: COOKING},
    Profile.CR17_WATER: {1: WATER},
    Profile.CR17_COMBI: {},
}


def is_blf_name(name: str | None) -> bool:
    """Recognize a name suffix for discovery. The identity reply selects the profile."""
    return "@BLF" in (name or "").upper()


def crc(data: bytes) -> bytes:
    """Return the app's Modbus CRC in wire order."""
    value = 0xFFFF
    for octet in data:
        value ^= octet
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value.to_bytes(2, "little")


def frame(opcode: int, *body: int) -> bytes:
    """Build the APK's fixed-length requests."""
    return _packet(opcode, bytes(body).ljust(12, b"\0"))


def _packet(opcode: int, payload: bytes) -> bytes:
    header = bytes((1, opcode, len(payload))) + payload
    return header + crc(header)


class BLFError(Exception):
    """A controller did not provide the expected BLF reply."""


@dataclass(frozen=True)
class Identity:
    """Validated product identity and CR14 capability flag."""

    product: int
    profile: Profile
    firmware: int
    controller: int
    controller_firmware: int
    capability: int

    @classmethod
    def from_reply(cls, reply: bytes) -> Identity:
        """Reject boot firmware and products without a confirmed diesel profile."""
        if reply[9] != 0xAA:
            raise BLFError(f"BLF controller is outside operating firmware (0x{reply[9]:02x})")
        if (profile := PRODUCTS.get(reply[3])) is None:
            raise BLFError(f"Unsupported BLF product ID {reply[3]}")
        return cls(reply[3], profile, reply[4], reply[7], reply[8], reply[10])


@dataclass(frozen=True)
class Status:
    """Work and sensor replies from the same poll."""

    identity: Identity
    work: bytes
    sensors: bytes

    @property
    def modes(self) -> tuple[str, ...]:
        """Return only the modes available on the identified controller."""
        if self.identity.profile == Profile.CR14 and (
            self.sensors[11] == 102
            or (self.sensors[11] != 85 and (self.identity.product == 40 or self.identity.capability == 102))
        ):
            return ()
        return MODES[self.identity.profile]

    @property
    def mode(self) -> str | None:
        """Decode the acknowledged work mode."""
        code = self.work[3]
        profile = self.identity.profile
        if profile in (Profile.AIR, Profile.COOLANT) and self.work[14] == 5:
            return PRIMING
        if code == 10 and profile in (Profile.AIR, Profile.COOLANT) and self.work[14] in (8, 10):
            return COOLDOWN
        if code == 10:
            return STANDBY
        if self.identity.profile == Profile.CR17_COMBI and code == 1:
            target = self.work[4]
            if 5 <= target <= 35:
                return AIR
            if 40 <= target <= 60:
                return WATER
        return WORK_MODES[self.identity.profile].get(code)

    @property
    def power(self) -> bool | None:
        mode = self.mode
        if mode is None:
            return None
        return mode not in (STANDBY, COOLDOWN, PRIMING)

    @property
    def temperature(self) -> int | None:
        """Decode temperatures only where the corresponding app uses the field."""
        offset = {Profile.AIR: 9, Profile.COOLANT: 4, Profile.CR12: 5}.get(self.identity.profile)
        if offset is None or self.sensors[offset] == 255:
            return None
        return self.sensors[offset] - 50

    @property
    def room_target(self) -> int | None:
        if self.identity.profile == Profile.CR12:
            return _in_range(self.work[5], 5, 30)
        if self.mode in (TEMPERATURE, AIR):
            return _in_range(self.work[4], 5, 35)
        return None

    @property
    def water_target(self) -> int | None:
        if self.mode == COOLANT:
            return _in_range(self.work[4], 35, 95)
        if self.mode == WATER and self.identity.profile != Profile.CR12:
            return _in_range(self.work[4], 40, 60)
        return None

    @property
    def water_preset(self) -> int | None:
        if self.identity.profile == Profile.CR12 and self.mode in (COMBINED, WATER):
            return _in_range(self.work[4], 1, 3)
        return None

    @property
    def level(self) -> int | None:
        if self.mode in (LEVEL, VENTILATION) and self.identity.profile != Profile.CR12:
            return _in_range(self.work[5] // 5, 1, 7)
        if self.mode == COOLANT:
            return _in_range(self.work[5], 1, 6)
        if self.mode == VENTILATION and (raw := self.work[7]) <= 10:
            return min(raw // 3 + 1, 4)
        return None

    @property
    def runtime(self) -> int:
        return int.from_bytes(self.work[9:11], "little") * 60 + self.work[11]

    @property
    def error(self) -> str:
        code = self.sensors[13]
        if code in (0, 255):
            return "No fault"
        kind = "Fault" if self.sensors[14] else "Alarm"
        return f"{kind} {code}"

    def command(
        self,
        mode: str,
        *,
        target: int | None = None,
        level: int | None = None,
        water_preset: int | None = None,
    ) -> bytes:
        """Build the selected profile's APK-backed control, preserving reported settings."""
        profile = self.identity.profile
        if profile == Profile.CR14 and (self.mode == COOKING or mode not in (STANDBY, self.mode)):
            raise BLFError("CR14 supports remote adjustment and shutdown of active warm-air heat only")
        if mode == STANDBY:
            if profile == Profile.COOLANT:
                return frame(CONTROL, 10, 25, self.level or 1)
            if profile == Profile.CR17_WATER:
                target = self.water_target or 50
                return frame(CONTROL, 10, target, (target * 5) & 255)
            return frame(CONTROL, 10)

        if mode not in self.modes:
            raise BLFError(f"{mode} is unsupported on BLF product {self.identity.product}")

        if mode in (TEMPERATURE, AIR, COMBINED):
            target = target if target is not None else self.room_target or (25 if profile == Profile.CR12 else 20)
            target = _require_range(target, 5, 30 if profile == Profile.CR12 else 35)
        elif mode == COOLANT or (mode == WATER and profile != Profile.CR12):
            low, high = TARGETS[mode]
            target = _require_range(target if target is not None else self.water_target or low, low, high)

        if profile == Profile.CR12:
            water = _require_range(water_preset, 1, 3) if water_preset is not None else self.water_preset or 1
            energy = 0 if mode == VENTILATION else _require_range(self.work[6], 0, 4)
            fan = self.work[7] if self.work[3] in (3, 4, 5) and self.work[7] <= 3 else 0
            if mode == VENTILATION:
                fan = (1, 4, 7, 10)[_require_range(level if level is not None else self.level or 1, 1, 4) - 1]
            elif mode == WATER:
                fan = 0
            mode_code = {COMBINED: 3, AIR: 4, WATER: 5, VENTILATION: 6}[mode]
            return frame(
                CONTROL,
                mode_code,
                water if mode_code in (3, 5) else 0,
                (target or 25) if mode_code in (3, 4) else 0,
                energy,
                fan,
                5,
            )

        if profile in (Profile.CR17_WATER, Profile.CR17_COMBI):
            return frame(CONTROL, 1, target or 0, 0, _require_range(self.work[6], 0, 2))
        if profile == Profile.COOLANT:
            return frame(CONTROL, 1, target or 0, _require_range(level if level is not None else self.level or 1, 1, 6))
        if mode == TEMPERATURE:
            return frame(CONTROL, 1, target or 0)
        mode_code = 2 if mode == LEVEL else 3
        return frame(CONTROL, mode_code, 0, _require_range(level if level is not None else self.level or 1, 1, 7) * 5)


def parameters_for(status: Status, mode: str) -> dict[str, str]:
    """Map the active mode's settings onto the supported control parameters."""
    parameters = {}
    if mode in (TEMPERATURE, AIR, COMBINED):
        parameters["room_target"] = "target"
    if mode == COOLANT or (mode == WATER and status.identity.profile != Profile.CR12):
        parameters["water_target"] = "target"
    if mode in (COOLANT, LEVEL, VENTILATION):
        parameters["level"] = "level"
    if mode in (WATER, COMBINED) and status.identity.profile == Profile.CR12:
        parameters["water_preset"] = "water_preset"
    return parameters


def _in_range(value: int, low: int, high: int) -> int | None:
    return value if low <= value <= high else None


def _require_range(value: int, low: int, high: int) -> int:
    if _in_range(value, low, high) is None:
        raise BLFError(f"Value {value} is outside the controller range {low}–{high}")
    return value


class Session:
    """Correlate CRC-verified replies with one request at a time."""

    def __init__(self, write: Callable[[bytes], Awaitable[None]]) -> None:
        self._write = write
        self._buffer = bytearray()
        self._pending: asyncio.Future[bytes] | None = None
        self._expected: int | None = None
        self.identity: Identity | None = None
        self._lock = asyncio.Lock()

    def receive(self, _sender: object, data: bytearray) -> None:
        """Reassemble notifications and ignore malformed or unrelated frames."""
        self._buffer.extend(data)
        while self._buffer:
            if self._buffer[0] == 0xB1:
                if len(self._buffer) < 2:
                    return
                if self._buffer[1] == 0xFE:
                    if len(self._buffer) < 10:
                        return
                    packet = bytes(self._buffer[:10])
                    if sum(packet[:9]) & 255 == packet[9]:
                        del self._buffer[:10]
                        self._deliver(0xB1, packet)
                        continue
            elif self._buffer[0] == 1:
                if len(self._buffer) < 3:
                    return
                opcode, length = self._buffer[1:3]
                if opcode in (IDENTITY, CONTROL, WORK, SENSORS) and (
                    length == 12 or (opcode == CONTROL and length < 12)
                ):
                    size = length + 5
                    if len(self._buffer) < size:
                        return
                    packet = bytes(self._buffer[:size])
                    if packet[-2:] == crc(packet[:-2]):
                        del self._buffer[:size]
                        self._deliver(opcode, packet)
                        continue
            del self._buffer[0]

    def _deliver(self, opcode: int, packet: bytes) -> None:
        if opcode == self._expected and self._pending is not None and not self._pending.done():
            self._pending.set_result(packet)

    async def _exchange(self, command: bytes, opcode: int, *, timeout: float = 3) -> bytes:
        self._buffer.clear()
        self._expected = opcode
        self._pending = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(timeout):
                await self._write(command)
                return await self._pending
        finally:
            self._pending.cancel()
            self._pending = None
            self._expected = None

    async def identify(self) -> Identity:
        """Read the modern identity with the APK's legacy fallback."""
        async with self._lock:
            last_error: TimeoutError | None = None
            for _ in range(5):
                try:
                    reply = await self._exchange(frame(IDENTITY), IDENTITY, timeout=2)
                    self.identity = Identity.from_reply(reply)
                    return self.identity
                except TimeoutError as err:
                    last_error = err
            try:
                legacy = await self._exchange(LEGACY_IDENTITY, 0xB1)
            except TimeoutError:
                raise BLFError("No BLF identity reply") from last_error
            if legacy[5] != 0xAA:
                raise BLFError(f"Legacy BLF panel is outside operating firmware (0x{legacy[5]:02x})")
            raise BLFError(f"Legacy BLF panel 0x{legacy[3]:02x} needs a verified diesel profile")

    async def _status(self) -> Status:
        if self.identity is None:
            raise BLFError("BLF identity has not been validated")
        work = await self._exchange(frame(WORK), WORK)
        sensors = await self._exchange(frame(SENSORS), SENSORS)
        return Status(self.identity, work, sensors)

    async def status(self) -> Status:
        async with self._lock:
            return await self._status()

    async def control(
        self,
        current: Status,
        mode: str,
        *,
        target: int | None = None,
        level: int | None = None,
        water_preset: int | None = None,
    ) -> Status:
        """Read current settings, write once, and confirm against fresh work state."""
        async with self._lock:
            if current.power is None or current.mode == PRIMING:
                raise BLFError("Current BLF operating mode does not allow remote control")
            if mode != STANDBY and current.mode == COOLDOWN:
                raise BLFError("Wait for heater cooldown to finish")
            if mode == STANDBY and not current.power:
                return current
            command = current.command(mode, target=target, level=level, water_preset=water_preset)
            # A missing acknowledgement does not justify repeating a control write.
            with suppress(TimeoutError):
                await self._exchange(command, CONTROL)
            confirmed = await self._status()
            for _ in range(2):
                if _confirmed(confirmed, mode, target, level, water_preset):
                    return confirmed
                await asyncio.sleep(0.4)
                confirmed = await self._status()
            if _confirmed(confirmed, mode, target, level, water_preset):
                return confirmed
            raise BLFError(f"Controller did not confirm {mode}")


def _confirmed(status: Status, mode: str, target: int | None, level: int | None, water_preset: int | None) -> bool:
    if mode == STANDBY:
        return status.mode in (STANDBY, COOLDOWN)
    readback = status.water_target if mode in (WATER, COOLANT) else status.room_target
    return (
        status.mode == mode
        and (target is None or target == readback)
        and (level is None or level == status.level)
        and (water_preset is None or water_preset == status.water_preset)
    )
