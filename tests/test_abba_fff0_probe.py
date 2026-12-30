"""A shared ECB/FFF0 advertisement must not hide a validated ABBA response."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.diesel_heater import coordinator as source
from custom_components.diesel_heater.hcalory import HcaloryVariant
from diesel_heater_ble import ProtocolHcalory
from tests.test_audit_repairs import abba_status
from tests.test_coordinator import create_mock_coordinator
from tests.test_pr_readiness_review import hcalory_status


def candidate(name=None):
    coordinator = create_mock_coordinator()
    coordinator._ble_device.name = name
    coordinator._hcalory_variant = HcaloryVariant.MVP1
    coordinator._protocols[7] = ProtocolHcalory()
    notify = SimpleNamespace(uuid=source.HCALORY_MVP1_NOTIFY_UUID, properties=["notify"])
    write = SimpleNamespace(uuid=source.HCALORY_MVP1_WRITE_UUID, properties=["write"])
    client = SimpleNamespace(
        is_connected=True,
        services=[SimpleNamespace(uuid=source.HCALORY_MVP1_SERVICE_UUID, characteristics=[notify, write])],
        start_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    return coordinator, client


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [None, "Heater5593", "Vevor Heater", "Heater5593-EC:B1:D2:00:9C:F8"])
async def test_connect_confirms_abba_without_relying_on_full_name(name):
    coordinator, client = candidate(name)

    async def respond(char, packet, response):
        assert packet[:4] in (bytes.fromhex("baab04cc"), bytes.fromhex("baab05ea"))
        if packet[:4] == bytes.fromhex("baab04cc"):
            coordinator._notification_callback(0, abba_status(unit=0, target=20))

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    assert coordinator.protocol_mode == 5
    assert coordinator._is_abba_device and not coordinator._is_hcalory_device
    assert coordinator._hcalory_variant is None
    assert coordinator.data["set_temp"] == 20
    assert not coordinator._legacy_fff0_candidate
    packets = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert all(packet[:4] in (bytes.fromhex("baab04cc"), bytes.fromhex("baab05ea")) for packet in packets)
    assert sum(packet[:4] == bytes.fromhex("baab05ea") for packet in packets) == 1


@pytest.mark.asyncio
async def test_real_mvp1_still_uses_its_query_after_unanswered_abba_read():
    coordinator, client = candidate("Heater5816")

    async def respond(char, packet, response):
        if packet[:2] == bytes((0, 2)):
            coordinator._notification_callback(0, hcalory_status(0, 0))

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    assert coordinator.protocol_mode == 7
    assert coordinator._is_hcalory_device and not coordinator._is_abba_device
    assert coordinator._notification_data is not None
    assert client.write_gatt_char.await_args_list[0].args[1][:4] == bytes.fromhex("baab04cc")
    assert client.write_gatt_char.await_args_list[-1].args[1][:2] == bytes((0, 2))


@pytest.mark.asyncio
async def test_short_abba_reply_does_not_confirm_identity():
    coordinator, client = candidate()

    async def respond(char, packet, response):
        if packet[:2] == bytes.fromhex("baab"):
            coordinator._notification_callback(0, bytearray.fromhex("abba000000000000"))

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    assert coordinator.protocol_mode == 7
    assert not coordinator.data["connected"]
    assert coordinator._notification_data is None


@pytest.mark.asyncio
async def test_probe_flag_is_cleared_on_cancellation():
    import asyncio

    coordinator, _ = candidate()
    coordinator._is_hcalory_device = True
    coordinator._protocol_mode = 7
    coordinator._write_gatt = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await coordinator._identify_legacy_fff0_response()
    assert not coordinator._legacy_fff0_candidate


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", [v for v in HcaloryVariant if v != HcaloryVariant.MVP1])
async def test_versioned_hcalory_does_not_use_legacy_probe(variant):
    coordinator, client = candidate("Hcalory")
    coordinator._hcalory_variant = variant
    coordinator._async_password_handshake = AsyncMock(return_value=True)
    coordinator._send_wake_up_ping = AsyncMock()
    coordinator._identify_legacy_fff0_response = AsyncMock()
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    coordinator._identify_legacy_fff0_response.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_hybrid_service", [False, True])
async def test_dedicated_bd39_transport_does_not_use_legacy_probe(with_hybrid_service):
    coordinator, client = candidate("Hcalory")
    notify = SimpleNamespace(uuid=source.HCALORY_MVP2_NOTIFY_UUID, properties=["notify"])
    write = SimpleNamespace(uuid=source.HCALORY_MVP2_WRITE_UUID, properties=["write"])
    client.services = [SimpleNamespace(uuid=source.HCALORY_MVP2_SERVICE_UUID, characteristics=[notify, write])]
    if with_hybrid_service:
        hybrid_notify = SimpleNamespace(uuid=notify.uuid, properties=notify.properties)
        hybrid_write = SimpleNamespace(uuid=write.uuid, properties=write.properties)
        client.services.insert(
            0,
            SimpleNamespace(
                uuid=source.SERVICE_UUID,
                characteristics=[hybrid_notify, hybrid_write],
            ),
        )
    coordinator._async_password_handshake = AsyncMock(return_value=True)
    coordinator._send_wake_up_ping = AsyncMock()
    coordinator._identify_legacy_fff0_response = AsyncMock()
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    coordinator._identify_legacy_fff0_response.assert_not_awaited()
    assert coordinator._hcalory_mvp2_device
    assert coordinator._characteristic is notify
    client.start_notify.assert_awaited_once_with(notify, coordinator._notification_callback)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("write_properties", "response"),
    [(["write", "write-without-response"], False), (["write"], True)],
)
async def test_ffe0_hcalory_connects_using_the_bdf7_bdf8_pair(write_properties, response):
    coordinator, client = candidate("Heater5024")
    coordinator._hcalory_variant = None
    coordinator._passkey = 0
    notify = SimpleNamespace(uuid=source.HCALORY_MVP2_NOTIFY_UUID, properties=["notify"])
    write = SimpleNamespace(
        uuid=source.HCALORY_MVP2_WRITE_UUID,
        service_uuid=source.SERVICE_UUID,
        properties=write_properties,
    )
    service_marker = SimpleNamespace(uuid=source.HCALORY_MVP2_SERVICE_UUID, properties=["read"])
    client.services = [
        SimpleNamespace(uuid=source.SERVICE_UUID, characteristics=[service_marker, write, notify]),
    ]
    coordinator._identify_legacy_fff0_response = AsyncMock()
    status = hcalory_status(0x85, 0)

    async def respond(characteristic, packet, *, response):
        assert characteristic is write
        if packet[7:9] == bytes.fromhex("0a0c"):
            coordinator._notification_callback(
                0,
                bytearray.fromhex("000300010001000B0C00000601000000000114"),
            )
        elif packet[7:9] == bytes.fromhex("0a0a"):
            coordinator._notification_callback(0, status)

    client.write_gatt_char = AsyncMock(side_effect=respond)
    client.stop_notify = AsyncMock()
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()

    assert coordinator.protocol_mode == 7
    assert coordinator._hcalory_mvp2_device
    assert coordinator._notification_data == status
    assert not coordinator._protocol.needs_password_handshake
    coordinator._identify_legacy_fff0_response.assert_not_awaited()
    client.start_notify.assert_awaited_once_with(notify, coordinator._notification_callback)
    calls = client.write_gatt_char.await_args_list
    assert [call.args[1][7:9] for call in calls] == [bytes.fromhex("0a0c"), bytes.fromhex("0a0a")]
    assert all(call.kwargs == {"response": response} for call in calls)

    await coordinator._cleanup_connection()
    client.stop_notify.assert_awaited_once_with(notify)
    assert coordinator._protocol.needs_password_handshake


@pytest.mark.asyncio
@pytest.mark.parametrize("notify_properties", [None, ["read"]])
async def test_incomplete_bdf_pair_leaves_normal_ffe0_transport_available(notify_properties):
    coordinator, client = candidate("Heater5024")
    normal = SimpleNamespace(uuid=source.CHARACTERISTIC_UUID, properties=["notify", "write"])
    write = SimpleNamespace(uuid=source.HCALORY_MVP2_WRITE_UUID, properties=["write"])
    characteristics = [normal, write]
    if notify_properties is not None:
        characteristics.append(SimpleNamespace(uuid=source.HCALORY_MVP2_NOTIFY_UUID, properties=notify_properties))
    client.services = [SimpleNamespace(uuid=source.SERVICE_UUID, characteristics=characteristics)]
    coordinator._send_wake_up_ping = AsyncMock()

    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()

    assert not coordinator._is_hcalory_device
    assert coordinator._characteristic is normal
    client.start_notify.assert_awaited_once_with(normal.uuid, coordinator._notification_callback)


@pytest.mark.asyncio
async def test_late_abba_status_during_mvp1_wake_still_selects_abba():
    coordinator, client = candidate("Heater5593")
    writes = 0

    async def respond(char, packet, response):
        nonlocal writes
        writes += 1
        if writes > 1:
            coordinator._notification_callback(0, abba_status(unit=0, target=20))

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
        assert coordinator.protocol_mode == 5
        assert coordinator._is_abba_device and not coordinator._is_hcalory_device
        assert await coordinator._send_command(1, 0)
    packets = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert packets[0][:4] == bytes.fromhex("baab04cc")
    assert packets[1][:2] == bytes((0, 2))
    assert packets[-1][:4] == bytes.fromhex("baab04cc")
    assert not coordinator._legacy_fff0_candidate


@pytest.mark.asyncio
async def test_valid_hcalory_report_resolves_candidate_without_abba_promotion():
    coordinator, client = candidate("Heater5816")

    async def respond(char, packet, response):
        coordinator._notification_callback(0, hcalory_status(0, 0))

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    assert coordinator.protocol_mode == 7
    assert not coordinator._legacy_fff0_candidate
    assert coordinator._is_hcalory_device and not coordinator._is_abba_device


@pytest.mark.asyncio
async def test_cached_mvp1_does_not_override_split_neo_characteristic_directions():
    coordinator, client = candidate("Air Heater")
    client.services[0].characteristics[0].properties = ["write"]
    client.services[0].characteristics[1].properties = ["notify"]
    coordinator._send_dz06_neo_run_settings = AsyncMock(return_value=True)
    coordinator._send_dz06_neo_configuration = AsyncMock(return_value=True)
    coordinator._send_dz06_neo_board_info = AsyncMock()
    coordinator._identify_legacy_fff0_response = AsyncMock()
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
    assert coordinator.is_dz06_neo
    assert not coordinator._is_hcalory_device
    coordinator._identify_legacy_fff0_response.assert_not_awaited()
    client.start_notify.assert_awaited_once_with(source.DZ06_NEO_NOTIFY_UUID, coordinator._notification_callback)


@pytest.mark.asyncio
async def test_confirmed_abba_reconnect_does_not_reuse_mvp1_candidate():
    coordinator, client = candidate(None)

    async def respond(char, packet, response):
        coordinator._notification_callback(0, abba_status(unit=0, target=20))

    client.write_gatt_char = AsyncMock(side_effect=respond)

    async def connect(*args, **kwargs):
        client.is_connected = True
        return client

    coordinator._identify_legacy_fff0_response = AsyncMock(wraps=coordinator._identify_legacy_fff0_response)
    with (
        patch.object(source, "establish_connection", AsyncMock(side_effect=connect)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()
        client.is_connected = False
        await coordinator._ensure_connected()
    assert coordinator.protocol_mode == 5
    assert coordinator._is_abba_device and not coordinator._is_hcalory_device
    assert coordinator._identify_legacy_fff0_response.await_count == 1
    packets = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert all(packet[:4] in (bytes.fromhex("baab04cc"), bytes.fromhex("baab05ea")) for packet in packets)
    assert sum(packet[:4] == bytes.fromhex("baab05ea") for packet in packets) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("bd39_writer_role", [None, "notify"])
async def test_incomplete_bd39_uses_valid_hcalory_fff0(bd39_writer_role):
    coordinator, client = candidate("Hcalory")
    notify = SimpleNamespace(uuid=source.HCALORY_MVP2_NOTIFY_UUID, properties=["notify"])
    bd39 = SimpleNamespace(uuid=source.HCALORY_MVP2_SERVICE_UUID, characteristics=[notify])
    if bd39_writer_role is not None:
        bd39.characteristics.append(SimpleNamespace(uuid=source.HCALORY_MVP2_WRITE_UUID, properties=[bd39_writer_role]))
    client.services.insert(0, bd39)

    async def respond(char, packet, response):
        if packet[:2] == bytes((0, 2)):
            coordinator._notification_callback(0, hcalory_status(0, 0))

    client.write_gatt_char = AsyncMock(side_effect=respond)
    with (
        patch.object(source, "establish_connection", AsyncMock(return_value=client)),
        patch.object(source.asyncio, "sleep", AsyncMock()),
    ):
        await coordinator._ensure_connected()

    assert coordinator.protocol_mode == 7
    assert not coordinator._hcalory_mvp2_device
    assert coordinator._hcalory_write_char is client.services[1].characteristics[1]
    client.start_notify.assert_awaited_once_with(source.HCALORY_MVP1_NOTIFY_UUID, coordinator._notification_callback)
