"""BLE writes follow the characteristic and active transport protocol."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater import coordinator as source
from tests.test_abba_fff0_probe import candidate
from tests.test_audit_repairs import abba_status
from tests.test_coordinator import create_mock_coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "properties,expected",
    [(["write"], True), (["write-without-response"], False), (["write", "write-without-response"], False)],
)
@pytest.mark.parametrize(
    "command,argument,expected_packet",
    [(1, 0, "baab04cc00000035"), (4, 23, "baab04db1700005b"), (10, 0x0C223801, "baab05ea0c223801bb")],
)
async def test_abba_status_roundtrip_uses_supported_write_type(
    properties, expected, command, argument, expected_packet
):
    h = create_mock_coordinator()
    h._protocol_mode = 5
    h._protocol = h._protocols[5]
    h._is_abba_device = True
    h._abba_write_char = SimpleNamespace(uuid=source.ABBA_WRITE_UUID, properties=properties)
    h._characteristic = SimpleNamespace(uuid=source.ABBA_NOTIFY_UUID, properties=["notify"])

    async def write(char, packet, response):
        assert char is h._abba_write_char
        assert response is expected
        assert packet.hex() in (expected_packet, "baab04cc00000035")
        h._notification_callback(0, abba_status(unit=0, target=20))

    h._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock(side_effect=write))
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        assert await h._send_command(command, argument)
    packets = [call.args[1].hex() for call in h._client.write_gatt_char.await_args_list]
    assert packets == [expected_packet] + (["baab04cc00000035"] if command != 1 else [])
    assert h.data["set_temp"] == 20


@pytest.mark.asyncio
async def test_write_only_abba_identity_probe_works_before_hcalory_hint_is_resolved():
    h, client = candidate(None)

    async def write(char, packet, response):
        assert response is True
        h._notification_callback(0, abba_status(unit=0, target=20))

    client.write_gatt_char = AsyncMock(side_effect=write)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await h._ensure_connected()
    assert h.protocol_mode == 5
    assert not h._is_hcalory_device


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "family,uuid,packet",
    [
        ("AA55", source.CHARACTERISTIC_UUID, "aa550c220100002f"),
        ("AA55 Encrypted", source.CHARACTERISTIC_UUID, "aa550c220100002f"),
        ("AA66", source.CHARACTERISTIC_UUID, "aa550c220100002f"),
        ("CBFF", source.CHARACTERISTIC_UUID, "feaa030100000000"),
        ("HeatGenie", "heatgenie-write", "aa00610101000000"),
        ("Cronus", "cronus-write", "550100"),
        ("DZ06 Neo", source.DZ06_NEO_WRITE_UUID, "a50901000114000001"),
        ("Warm Drive", source.DZ06_NEO_WRITE_UUID, "2612010108230f37060e1193050100000101ea86"),
        ("Hcalory MVP1", source.HCALORY_MVP1_WRITE_UUID, "000200010001000e040000090000000000000000000d"),
        ("Hcalory MVP2", source.HCALORY_MVP2_WRITE_UUID, "000200010001000a0a00000600000000000000"),
        ("Hcalory numbered", source.HCALORY_MVP1_WRITE_UUID, "000200010001000a0a00000600000000000000"),
    ],
)
async def test_other_protocol_write_types_are_unchanged(family, uuid, packet):
    h = create_mock_coordinator()
    h._characteristic = SimpleNamespace(uuid=uuid, properties=["write"])
    aa_mode = {"AA55": 1, "AA55 Encrypted": 2, "AA66": 3}.get(family)
    if aa_mode is not None:
        h._protocol_mode = aa_mode
    if family.startswith("Hcalory"):
        h._is_hcalory_device = True
        h._hcalory_write_char = h._characteristic
    elif family == "HeatGenie":
        h._is_heatgenie_device = True
        h._heatgenie_write_char = h._characteristic
    elif family == "Cronus":
        h._is_cronus_device = True
        h._cronus_write_char = h._characteristic
    elif family in ("DZ06 Neo", "Warm Drive"):
        h._is_abba_device = True
        h._abba_write_char = h._characteristic
    h._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())
    await h._write_gatt(bytearray.fromhex(packet))
    h._client.write_gatt_char.assert_awaited_once_with(h._characteristic, bytearray.fromhex(packet), response=False)


@pytest.mark.parametrize("mode", [4, 5])
@pytest.mark.asyncio
async def test_gatt_ack_without_status_does_not_confirm_heater_command(mode):
    h = create_mock_coordinator()
    h._protocol_mode = mode
    h._protocol = h._protocols[mode]
    if mode == 5:
        h._is_abba_device = True
        h._abba_write_char = SimpleNamespace(uuid=source.ABBA_WRITE_UUID, properties=["write"])
        h._characteristic = SimpleNamespace(uuid=source.ABBA_NOTIFY_UUID, properties=["notify"])
    else:
        h._characteristic = SimpleNamespace(uuid=source.CHARACTERISTIC_UUID, properties=["read", "write", "notify"])
    h._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())
    assert not await h._send_command(1, 0, timeout=0)
    assert h._client.write_gatt_char.await_args.kwargs["response"] is True
    assert not h.data["connected"]


@pytest.mark.asyncio
async def test_cancelled_acknowledged_write_does_not_retry_or_report_success():
    h = create_mock_coordinator()
    h._protocol_mode = 5
    h._protocol = h._protocols[5]
    h._is_abba_device = True
    h._abba_write_char = SimpleNamespace(uuid=source.ABBA_WRITE_UUID, properties=["write"])
    h._characteristic = SimpleNamespace(uuid=source.ABBA_NOTIFY_UUID, properties=["notify"])
    entered = asyncio.Event()

    async def write(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    h._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock(side_effect=write))
    task = asyncio.create_task(h._send_command(4, 23))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    h._client.write_gatt_char.assert_awaited_once()
    assert h._notification_data is None
    assert not h.data["connected"]


@pytest.mark.parametrize(
    ("mode", "characteristic", "properties", "response"),
    [
        (0, "ffe1", ("read", "write", "notify"), True),
        (4, "ffe1", ("read", "write", "notify"), True),
        (4, "ffe1", ("write", "write-without-response", "notify"), True),
        (4, "ffe1", ("write-without-response", "notify"), False),
        (4, "fff1", ("write", "notify"), False),
        (1, "ffe1", ("write", "notify"), False),
        (6, "ffe1", ("write", "notify"), False),
    ],
)
@pytest.mark.asyncio
async def test_aa66_ffe1_write_with_response(mode, characteristic, properties, response):
    coordinator = create_mock_coordinator()
    coordinator._protocol_mode = mode
    coordinator._client = SimpleNamespace(write_gatt_char=AsyncMock())
    char = SimpleNamespace(uuid=f"0000{characteristic}-0000-1000-8000-00805f9b34fb", properties=properties)
    coordinator._characteristic = char
    status_query = bytearray.fromhex("aa550c220100002f")

    await coordinator._write_gatt(status_query)

    coordinator._client.write_gatt_char.assert_awaited_once_with(char, status_query, response=response)


@pytest.mark.parametrize("command,argument", [(255, 0), (5, 0)])
async def test_abba_invalid_command_never_reaches_gatt(command, argument):
    heater = create_mock_coordinator()
    heater._protocol_mode = 5
    heater._protocol = heater._protocols[5]
    heater._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())
    heater._characteristic = SimpleNamespace(uuid=source.ABBA_NOTIFY_UUID, properties=["notify"])

    assert not await heater._send_command(command, argument)
    heater._client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("fahrenheit,requested,encoded", [
    (False, -2, 0), (False, 42, 40), (True, 29, 32), (True, 108, 104),
])
async def test_abba_temperature_preserves_native_range(fahrenheit, requested, encoded):
    heater = create_mock_coordinator()
    heater._protocol_mode = 5
    heater._heater_uses_fahrenheit = fahrenheit
    heater._send_command = AsyncMock(return_value=True)
    heater.async_request_refresh = AsyncMock()

    await heater.async_set_temperature(requested)

    heater._send_command.assert_awaited_once_with(4, encoded)


async def test_abba_delayed_level_confirmation_uses_only_read_retries():
    heater = create_mock_coordinator()
    heater._protocol_mode = 5
    heater._protocol = heater._protocols[5]
    heater._is_abba_device = True
    heater._abba_write_char = SimpleNamespace(uuid=source.ABBA_WRITE_UUID, properties=["write"])
    heater._characteristic = SimpleNamespace(uuid=source.ABBA_NOTIFY_UUID, properties=["notify"])
    heater.async_request_refresh = AsyncMock()
    levels = iter((3, 3, 4, 5))
    opcodes = []

    async def write(_char, packet, *, response):
        opcodes.append(packet[3:5].hex())
        if packet[3] == 0xCC:
            reply = bytearray.fromhex("abba11cc01000405000c002400d20000000000004e")
            reply[6] = next(levels)
            reply[-1] = sum(reply[:-1]) & 255
            heater._notification_callback(0, reply)

    heater._client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock(side_effect=write))
    with patch.object(source.asyncio, "sleep", AsyncMock()):
        assert await heater.async_set_level(5)
    assert opcodes == ["cc00", "bba2", "cc00", "cc00", "bba2", "cc00"]
    assert heater.data["set_level"] == 5
