"""Tuya BLE framing for the MaXpeedingRods vmdizama controller."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import md5
from secrets import token_bytes
from struct import pack, unpack_from

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MXR_CONFIG = "mxr_ble"
PRODUCT = b"vmdizama"
A201 = "0000a201-0000-1000-8000-00805f9b34fb"
FD50 = "0000fd50-0000-1000-8000-00805f9b34fb"
CHARACTERISTICS = {
    A201: ("00002b10-0000-1000-8000-00805f9b34fb", "00002b11-0000-1000-8000-00805f9b34fb"),
    FD50: ("00000002-0000-1001-8001-00805f9b07d0", "00000001-0000-1001-8001-00805f9b07d0"),
}

DEVICE_INFO, PAIR, WRITE_V3, QUERY, WRITE_V4 = 0, 1, 2, 3, 0x27
POWER, SETPOINT, EXCHANGER, MODE, LEVEL, WORK_STATE, UNIT = 1, 2, 3, 4, 5, 11, 13
BOOL, INTEGER, ENUM = 1, 2, 4
TYPES = {POWER: BOOL, SETPOINT: INTEGER, EXCHANGER: INTEGER, MODE: ENUM, LEVEL: ENUM, WORK_STATE: ENUM, UNIT: ENUM}


class MXRError(Exception):
    """A connection or confirmed-control failure."""


def aes(data: bytes, key: bytes, iv: bytes, *, decrypt: bool = False) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    context = cipher.decryptor() if decrypt else cipher.encryptor()
    return context.update(data) + context.finalize()


@dataclass(frozen=True, slots=True)
class Identity:
    uuid: str
    version: int
    bound: bool
    service: str


def is_tuya_advertisement(info) -> bool:
    return bool(CHARACTERISTICS.keys() & getattr(info, "service_data", {}).keys())


def identity_from_advertisement(info) -> Identity | None:
    """Accept only an explicit product ID and decodable UUID."""
    if not is_tuya_advertisement(info):
        return None
    for service in CHARACTERISTICS:
        if info.service_data.get(service) != b"\0" + PRODUCT:
            continue
        manufacturer = info.manufacturer_data.get(0x07D0, b"")
        if len(manufacturer) != 22 or manufacturer[1] not in (3, 4):
            continue
        key = md5(PRODUCT, usedforsecurity=False).digest()
        uuid = aes(manufacturer[6:], key, key, decrypt=True)
        if all(32 <= char < 127 for char in uuid):
            return Identity(uuid.decode("ascii"), manufacturer[1], bool(manufacturer[0] & 128), service)
    return None


@dataclass(frozen=True, slots=True)
class Credentials:
    uuid: str
    device_id: str
    login_value: bytes = field(repr=False)
    derivation: bytes = field(repr=False)
    enhanced: bool = False

    @classmethod
    def load(cls, data: dict) -> Credentials:
        uuid, device_id = data["uuid"], data["device_id"]
        if len(uuid) != 16 or len(device_id) != 22 or any(not 32 <= ord(char) < 127 for char in uuid + device_id):
            raise ValueError("Invalid Tuya device identifiers")
        if "local_key_hex" in data:
            value = bytes.fromhex(data["local_key_hex"])
            if len(value) != 6:
                raise ValueError("Invalid saved Tuya pairing key")
            return cls(uuid, device_id, value, value)
        key = data["local_key"].encode("ascii")
        sec_key = data.get("sec_key", "").encode("ascii")
        if len(key) != 16 or (sec_key and len(sec_key) != 16):
            raise ValueError("Invalid Tuya key length")
        return cls(uuid, device_id, key[:6], key + sec_key if sec_key else key[:6], bool(sec_key))

    def key(self, random: bytes = b"") -> bytes:
        return md5(self.derivation + random, usedforsecurity=False).digest()

    @property
    def pair_payload(self) -> bytes:
        return self.uuid.encode("ascii") + self.login_value + self.device_id.encode("ascii")


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def varint(value: int) -> bytes:
    encoded = bytearray()
    while value >= 128:
        encoded.append(128 | (value & 127))
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def read_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 28, 7):
        if offset >= len(data):
            break
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError("Invalid Tuya BLE fragment header")


def packets(
    version: int,
    sequence: int,
    command: int,
    payload: bytes,
    *,
    key: bytes | None = None,
    flag: int = 0,
    reply: int = 0,
) -> list[bytes]:
    message = pack(">IIHH", sequence, reply, command, len(payload)) + payload
    message += pack(">H", crc16(message))
    message += b"\0" * (-len(message) % 16)
    if key:
        iv = token_bytes(16)
        envelope = bytes((flag,)) + iv + aes(message, key, iv)
    else:
        envelope = b"\0" + message
    chunks: list[bytes] = []
    while envelope:
        header = varint(len(chunks))
        if not chunks:
            header += varint(len(envelope)) + bytes((version << 4,))
        size = 20 - len(header)
        chunks.append(header + envelope[:size])
        envelope = envelope[size:]
    return chunks


class Fragments:
    """Reassemble bounded, consecutively numbered notification fragments."""

    def __init__(self) -> None:
        self._data = bytearray()
        self._length = self._next = 0

    def feed(self, data: bytes) -> bytes | None:
        try:
            number, pos = read_varint(data, 0)
            if number == 0:
                self._data.clear()
                self._next = 0
                self._length, pos = read_varint(data, pos)
                pos += 1
            if number != self._next or not 1 <= self._length <= 4096 or pos >= len(data):
                raise ValueError
            self._data.extend(data[pos:])
            self._next += 1
            if len(self._data) > self._length:
                raise ValueError
            if len(self._data) == self._length:
                self._length = 0
                return bytes(self._data)
        except ValueError:
            self._length = 0
        return None


def decode(envelope: bytes, key: bytes) -> tuple[int, int, int, bytes]:
    if len(envelope) < 33 or (len(envelope) - 17) % 16:
        raise ValueError("Invalid Tuya BLE encrypted payload")
    raw = aes(envelope[17:], key, envelope[1:17], decrypt=True)
    sequence, reply, command, size = unpack_from(">IIHH", raw)
    end = 12 + size
    if end + 2 > len(raw) or crc16(raw[:end]) != int.from_bytes(raw[end : end + 2], "big"):
        raise ValueError("Invalid Tuya BLE checksum")
    return sequence, reply, command, raw[12:end]


def datapoints(payload: bytes, length_width: int) -> dict[int, int | bool]:
    """Decode the known heater fields, rejecting malformed reports atomically."""
    values = {}
    while payload:
        head = 2 + length_width
        if len(payload) < head:
            raise ValueError("Truncated Tuya datapoint header")
        dp, kind = payload[:2]
        length = int.from_bytes(payload[2:head], "big")
        if head + length > len(payload):
            raise ValueError("Truncated Tuya datapoint value")
        value, payload = payload[head : head + length], payload[head + length :]
        if TYPES.get(dp) != kind:
            continue
        if length != (4 if kind == INTEGER else 1) or (kind == BOOL and value[0] not in (0, 1)):
            raise ValueError("Invalid MaXpeedingRods datapoint value")
        values[dp] = bool(value[0]) if kind == BOOL else int.from_bytes(value, "big", signed=kind == INTEGER)
    return values


def encode_write(dp: int, value: int | bool, version: int, sequence: int) -> tuple[int, bytes]:
    """Encode only writes supported by the published vmdizama function schema."""
    valid = (
        (dp == POWER and type(value) is bool)
        or (dp == SETPOINT and type(value) is int and 0 <= value <= 40)
        or (dp in (MODE, LEVEL) and type(value) is int and 0 <= value <= (1 if dp == MODE else 2))
    )
    if not valid:
        raise ValueError("Unsupported MaXpeedingRods datapoint write")
    size = 4 if dp == SETPOINT else 1
    value_bytes = int(value).to_bytes(size, "big")
    if version == 3:
        return WRITE_V3, bytes((dp, TYPES[dp], size)) + value_bytes
    return WRITE_V4, pack(">BIBBH", 0, sequence, dp, TYPES[dp], size) + value_bytes
