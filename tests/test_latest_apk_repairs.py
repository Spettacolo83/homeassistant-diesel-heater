"""Regressions tied to the latest-APK audit A01-A10, without live hardware."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.diesel_heater import blf
from custom_components.diesel_heater.burnoff import BurnoffPhase
from custom_components.diesel_heater.config_flow import VevorHeaterConfigFlow, _default_pin_for_discovery
from custom_components.diesel_heater.const import CONF_NEO_PASSWORD, CONF_PIN, RUNNING_MODE_VENTILATION
from custom_components.diesel_heater.fan import VevorHeaterFan
from custom_components.diesel_heater.select import VevorBacklightSelect, VevorHeaterModeSelect
from diesel_heater_ble import ProtocolAA55Encrypted, ProtocolAA66Encrypted, ProtocolHeatGenie

from .test_blf import identity_reply
from .test_config_flow import _make_ble_discovery
from .test_coordinator import create_mock_coordinator
from .test_dz06_neo import coordinator_for_layout, neo_config_response
from .test_heatgenie_priming import heater, report
from .test_protocol import _make_aa55enc_data, _make_aa66enc_data


@pytest.mark.parametrize(
    "protocol,builder", [(ProtocolAA55Encrypted, _make_aa55enc_data), (ProtocolAA66Encrypted, _make_aa66enc_data)]
)
@pytest.mark.parametrize("unit,writable", [(0x01, True), (0x81, True), (0xF1, False)])
def test_packed_units_and_native_celsius(protocol, builder, unit, writable):
    frame = builder()
    frame[27], frame[26], frame[30], frame[9] = unit, 0x84, 0x81, 68
    data = protocol().parse(frame)
    assert data["temp_unit"] == 1
    assert data["supports_temp_unit"] is writable
    assert data["set_temp"] == 20
    assert data["language"] == 4
    assert data["altitude_unit"] == 1
    assert data["supports_language"] and data["supports_altitude_unit"]
    frame[26] = frame[30] = 0xF1
    fixed = protocol().parse(frame)
    assert fixed["language"] == fixed["altitude_unit"] == 1
    assert not fixed["supports_language"] and not fixed["supports_altitude_unit"]


@pytest.mark.parametrize(
    "protocol,builder", [(ProtocolAA55Encrypted, _make_aa55enc_data), (ProtocolAA66Encrypted, _make_aa66enc_data)]
)
def test_unit_override_and_unspecified_unit(protocol, builder):
    frame = builder()
    frame[27], frame[9] = 0xFF, 20
    parser = protocol()
    assert parser.parse(frame)["set_temp"] == 20
    parser.set_temperature_unit_override(1)
    frame[9] = 68
    assert parser.parse(frame)["set_temp"] == 20
    parser.set_temperature_unit_override(None)
    assert parser.parse(frame)["temp_unit"] == 0
    with pytest.raises(ValueError):
        parser.set_temperature_unit_override(2)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [2, 4])
async def test_extended_aa_encodes_fahrenheit_target_without_changing_telemetry(mode):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    c._protocol = c._protocols[mode]
    c.data.update(running_mode=2, connected=True)
    c._aa66_uses_fahrenheit_display = True
    c._send_command = AsyncMock(return_value=True)
    c._refresh_after_control_command = AsyncMock()
    await c.async_set_temperature(20)
    c._send_command.assert_awaited_once_with(4, 68)
    assert not c._heater_uses_fahrenheit


@pytest.mark.parametrize("mode", [2, 4])
@pytest.mark.parametrize("board,offered", [(0, False), (3, True), (4, True), (5, True), (6, False)])
def test_aa_ventilation_keeps_board_gate(mode, board, offered):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    c.data["motherboard_version"] = board
    assert c.supports_aa66_ventilation is offered
    assert ("ventilation" in VevorHeaterModeSelect(c)._writable_options()) is offered


@pytest.mark.parametrize("mode", [2, 4])
@pytest.mark.parametrize(
    "value,supported,label",
    [
        (0, False, None),
        (255, True, "backlight_off"),
        (200, True, "backlight_off"),
        (201, True, "1"),
        (208, True, "8"),
        (100, True, "100"),
    ],
)
def test_aa_backlight_encoding_and_presence(mode, value, supported, label):
    parser = ProtocolAA55Encrypted() if mode == 2 else ProtocolAA66Encrypted()
    frame = _make_aa55enc_data() if mode == 2 else _make_aa66enc_data()
    frame[36] = value
    data = parser.parse(frame)
    assert data["supports_backlight"] is supported
    c = create_mock_coordinator()
    c._protocol_mode = mode
    c.data.update(data)
    entity = VevorBacklightSelect(c)
    assert entity.current_option == label
    if label is not None:
        assert label in entity.options


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,current,value,accepted",
    [
        (2, 255, 255, True),
        (4, 201, 200, True),
        (4, 201, 208, True),
        (6, 3, 0, True),
        (6, 3, 10, True),
        (6, 3, 20, False),
        (2, 255, 0, False),
        (4, 201, 100, False),
    ],
)
async def test_backlight_writes_keep_wire_encoding(mode, current, value, accepted):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    c.data["backlight"] = current
    c._send_command = AsyncMock(return_value=True)
    c.async_request_refresh = AsyncMock()
    await c.async_set_backlight(value)
    if accepted:
        c._send_command.assert_awaited_once_with(21, value)
    else:
        c._send_command.assert_not_awaited()


@pytest.mark.parametrize("service", ["fff0", "bd39", "ffe0"])
@pytest.mark.parametrize(
    "prefix",
    [b"\x06\xbd\x01", b"\x01\x02", b"\x01\x03", b"\x02\x02", b"\x02\x03", b"\x03\x01", b"\x03\x02", b"\x03\x03"],
)
def test_hcalory_factory_default_follows_positive_identity(service, prefix):
    info = _make_ble_discovery(
        name="Heater1234",
        service_uuids=[f"0000{service}-0000-1000-8000-00805f9b34fb"],
        manufacturer_data={0xFFFF: prefix.ljust(14, b"\0")},
    )
    assert _default_pin_for_discovery(info) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("name,service", [("BOYGU", "181a"), ("C1:12:34:56:FE:78", "181a"), ("CRONUS", "1800")])
async def test_no_pin_families_do_not_request_or_store_unused_credentials(name, service):
    flow = VevorHeaterConfigFlow()
    flow._discovery_info = _make_ble_discovery(name=name, service_uuids=[f"0000{service}-0000-1000-8000-00805f9b34fb"])
    flow._validate_credentials = AsyncMock(return_value=True)
    form = await flow.async_step_confirm()
    assert not form["data_schema"].schema
    entry = await flow.async_step_confirm({})
    assert CONF_PIN not in entry["data"] and CONF_NEO_PASSWORD not in entry["data"]


@pytest.mark.asyncio
@pytest.mark.parametrize("product", [6, 8, 10, 12, 19, 21, 23, 25, 2, 4, 14, 16, 17, 28, 29, 33, 34, 40, 42, 43])
async def test_blf_lost_first_read_retries_on_same_session(monkeypatch, product):
    original = asyncio.timeout
    monkeypatch.setattr(blf.asyncio, "timeout", lambda _seconds: original(0.001))
    writes = []

    async def write(packet):
        writes.append(packet)
        if len(writes) == 2:
            session.receive(None, bytearray(identity_reply(product)))

    session = blf.Session(write)
    assert (await session.identify()).product == product
    assert writes == [blf.frame(blf.IDENTITY)] * 2
    assert session._pending is None and session._expected is None


@pytest.mark.asyncio
async def test_blf_retry_exhaustion_falls_back_once_and_cancellation_cleans_up(monkeypatch):
    original = asyncio.timeout
    monkeypatch.setattr(blf.asyncio, "timeout", lambda _seconds: original(0.001))
    writes = []

    async def write(packet):
        writes.append(packet)

    session = blf.Session(write)
    with pytest.raises(blf.BLFError, match="No BLF identity"):
        await session.identify()
    assert writes == [blf.frame(blf.IDENTITY)] * 5 + [blf.LEGACY_IDENTITY]
    session._write = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await session.identify()
    assert session._pending is None and session._expected is None


@pytest.mark.asyncio
@pytest.mark.parametrize("returned,accepted", [(100000000, True), (123456789, True), (0, False), (987654321, False)])
async def test_neo_startup_validates_code_before_caching_configuration(returned, accepted):
    c = coordinator_for_layout(True)
    c._neo_password = 123456789
    frame = neo_config_response()
    frame[17:21] = returned.to_bytes(4, "big")

    async def write(_packet):
        c._notification_callback(0, frame)

    c._write_gatt = AsyncMock(side_effect=write)
    assert await c._send_dz06_neo_configuration(validate_code=True) is accepted
    assert not c._neo_validate_code
    assert c._neo_config_received is accepted
    assert ("neo_min_target" in c.data) is accepted


@pytest.mark.asyncio
async def test_neo_code_validation_flag_clears_on_cancel():
    c = coordinator_for_layout(True)
    c._write_gatt = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await c._send_dz06_neo_configuration(validate_code=True)
    assert not c._neo_validate_code


@pytest.mark.parametrize("kind", ["air", "water"])
def test_confirmed_neo_legacy_direction_uses_native_status(kind):
    c = coordinator_for_layout(False)
    c._neo_legacy_transport = True
    c.data["neo_controller_type"] = kind
    assert c.is_dz06_neo
    assert c._abba_write_char.uuid.endswith("fff2-0000-1000-8000-00805f9b34fb")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state,fault,allowed",
    [
        (5, 0, True),
        (5, 128, True),
        (5, 512, True),
        (5, 1, False),
        (1, 0, False),
        (4, 0, False),
        (7, 0, False),
        (8, 0, True),
    ],
)
async def test_heatgenie_ventilation_requires_fresh_state_and_never_starts_heat(state, fault, allowed):
    c = heater()
    c._characteristic = MagicMock()
    report(c, state=5)
    writes = []

    async def wait(_timeout):
        if not writes:
            report(c, state=state, fault=fault)
        return True

    async def write(packet):
        writes.append(packet)
        frame = bytearray(50)
        frame[0], frame[1], frame[7], frame[8], frame[9] = 0xAA, 9, 0xF2, 8, 4
        frame[42:44] = packet[3:5]
        frame[-2:] = ProtocolHeatGenie.crc16(frame[:-2]).to_bytes(2, "big")
        c._notification_callback(0, frame)

    c._wait_for_heatgenie_status = AsyncMock(side_effect=wait)
    c._write_gatt = AsyncMock(side_effect=write)
    c._refresh_after_control_command = AsyncMock()
    assert await c.async_set_mode(RUNNING_MODE_VENTILATION) is allowed
    assert len(writes) == int(allowed and state != 8)
    assert all(packet[2:4] == bytes((0x61, 9)) for packet in writes)


@pytest.mark.asyncio
async def test_heatgenie_ventilation_ack_alone_is_not_success_and_burnoff_blocks_entry():
    c = heater()
    c._characteristic = MagicMock()
    c.data["heatgenie_raw_state"] = 5
    c._heatgenie_acknowledged_button = (9, 3)
    assert not c._heatgenie_command_confirmed(101, 0, (9, 3))
    c._burnoff.cycle.phase = BurnoffPhase.RUNNING
    c._send_command = AsyncMock()
    assert not await c.async_set_mode(RUNNING_MODE_VENTILATION)
    c._send_command.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
async def test_heatgenie_fan_speed_maps_to_even_wire_values(level):
    c = heater()
    c._characteristic = MagicMock()
    report(c, state=8, flags=4)
    writes = []

    async def wait(_timeout):
        if not writes:
            report(c, state=8, flags=4)
        return True

    async def write(packet):
        writes.append(packet)
        frame = bytearray(50)
        frame[0], frame[1], frame[7], frame[8], frame[9], frame[40] = 0xAA, 9, 0xF2, 8, 4, level * 2
        frame[-2:] = ProtocolHeatGenie.crc16(frame[:-2]).to_bytes(2, "big")
        c._notification_callback(0, frame)

    c._wait_for_heatgenie_status = AsyncMock(side_effect=wait)
    c._write_gatt = AsyncMock(side_effect=write)
    c._refresh_after_control_command = AsyncMock()
    assert await c.async_set_level(level)
    assert writes[0][2:6] == bytes((0x66, 2, 0, level * 2))
    entity = VevorHeaterFan(c)
    assert entity.available and entity.is_on and entity.speed_count == 5
    assert c.data["set_level"] == level


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["air", "water"])
@pytest.mark.parametrize("legacy", [False, True])
async def test_neo_both_app_transports_reach_native_initialization(monkeypatch, kind, legacy):
    from custom_components.diesel_heater import coordinator as source

    from .test_ble_operations import characteristic, client_for
    from .test_ble_operations import heater as connection_heater

    c = connection_heater()
    c._ble_device.name = "Air Heater"
    c.config_entry.data["neo_controller_type"] = kind
    c.data["neo_controller_type"] = kind
    notify = source.DZ06_NEO_WRITE_UUID if legacy else source.DZ06_NEO_NOTIFY_UUID
    writer = source.DZ06_NEO_NOTIFY_UUID if legacy else source.DZ06_NEO_WRITE_UUID
    client = client_for(source.ABBA_SERVICE_UUID, characteristic(notify, "notify"), characteristic(writer, "write"))
    monkeypatch.setattr(source, "establish_connection", AsyncMock(return_value=client))
    c._send_dz06_neo_configuration = AsyncMock(return_value=True)
    c._send_dz06_neo_run_settings = AsyncMock(return_value=True)
    c._send_dz06_neo_board_info = AsyncMock()
    c._initialize_abba_session = AsyncMock()
    await c._ensure_connected()
    assert c.is_dz06_neo
    assert c._abba_write_char.uuid == writer and c._characteristic.uuid == notify
    c._send_dz06_neo_configuration.assert_awaited_once_with(validate_code=True)
    c._send_dz06_neo_run_settings.assert_awaited_once()
    c._initialize_abba_session.assert_not_awaited()
    client.start_notify.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disconnect", "replacement", "burnoff", "cancel"])
async def test_heatgenie_fresh_precondition_cannot_survive_session_or_burnoff_change(change):
    c = heater()
    c._characteristic = MagicMock()
    report(c)

    async def wait(_timeout):
        report(c)
        if change == "disconnect":
            c._client.is_connected = False
        elif change == "replacement":
            c._client = SimpleNamespace(is_connected=True)
        elif change == "burnoff":
            c._burnoff.cycle.phase = BurnoffPhase.RUNNING
        else:
            raise asyncio.CancelledError
        return True

    c._wait_for_heatgenie_status = AsyncMock(side_effect=wait)
    c._write_gatt = AsyncMock()
    if change == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await c.async_set_mode(RUNNING_MODE_VENTILATION)
    else:
        assert not await c.async_set_mode(RUNNING_MODE_VENTILATION)
    c._write_gatt.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("level", [1, 6, 10])
async def test_heatgenie_heat_levels_keep_original_wire_values(level):
    c = heater()
    c._characteristic = MagicMock()
    report(c, state=3, flags=0x20)
    writes = []

    async def wait(_timeout):
        if not writes:
            report(c, state=3, flags=0x20)
        return True

    async def write(packet):
        writes.append(packet)
        frame = bytearray(50)
        frame[0], frame[1], frame[7], frame[8], frame[9], frame[40] = 0xAA, 9, 0xF2, 3, 0x20, level
        frame[-2:] = ProtocolHeatGenie.crc16(frame[:-2]).to_bytes(2, "big")
        c._notification_callback(0, frame)

    c._wait_for_heatgenie_status = AsyncMock(side_effect=wait)
    c._write_gatt = AsyncMock(side_effect=write)
    c._refresh_after_control_command = AsyncMock()
    assert await c.async_set_level(level)
    assert writes[0][5] == level
    assert c.data["set_level"] == level


@pytest.mark.parametrize("mode", [2, 4])
def test_extended_aa_confirmed_ventilation_renders_in_selector(mode):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    c.data.update(connected=True, motherboard_version=3, running_mode=3, running_state=1, running_step=6)
    entity = VevorHeaterModeSelect(c)
    assert entity.current_option == "ventilation"
    assert entity.current_option in entity.options
