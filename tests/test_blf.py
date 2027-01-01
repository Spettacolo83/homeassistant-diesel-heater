"""Belief 1.069 and JP Heater 1.074 APK-derived frames and simulated BLE sessions."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.diesel_heater import blf, blf_entities
from custom_components.diesel_heater.coordinator import VevorHeaterCoordinator

# Each payload comes from both versions of the corresponding activity/service.
# Offsets are the control body, with the shared header, padding and CRC tested separately.
COMMANDS = (
    (6, (10,), blf.TEMPERATURE, {"target": 22}, (1, 22, 0), (10,)),
    (8, (2, 0, 15), blf.LEVEL, {"level": 5}, (2, 0, 25), (10,)),
    (10, (10,), blf.VENTILATION, {"level": 7}, (3, 0, 35), (10,)),
    (2, (1, 65, 3), blf.COOLANT, {"target": 75, "level": 5}, (1, 75, 5), (10, 25, 3)),
    (28, (4, 0, 24, 2, 1), blf.COMBINED, {"target": 23, "water_preset": 2}, (3, 2, 23, 2, 1, 5), (10,)),
    (29, (4, 0, 24, 2, 1), blf.WATER, {"water_preset": 3}, (5, 3, 0, 2, 0, 5), (10,)),
    (29, (4, 0, 24, 2, 1), blf.VENTILATION, {"level": 3}, (6, 0, 0, 0, 7, 5), (10,)),
    (33, (1, 23), blf.TEMPERATURE, {"target": 20}, (1, 20, 0), (10,)),
    (42, (1, 55, 0, 2), blf.WATER, {"target": 52}, (1, 52, 0, 2), (10, 55, 19)),
    (43, (1, 22, 0, 1), blf.WATER, {"target": 52}, (1, 52, 0, 1), (10,)),
    (43, (1, 55, 0, 1), blf.AIR, {"target": 22}, (1, 22, 0, 1), (10,)),
)


def wire(opcode, *body):
    """Generate a fixture checksum independently using the reflected CRC polynomial."""
    packet = bytes((1, opcode, 12, *body)).ljust(15, b"\0")
    remainder = 0xFFFF
    for octet in packet:
        for bit in range(8):
            low_bit = ((octet >> bit) ^ remainder) & 1
            remainder >>= 1
            if low_bit:
                remainder ^= 0xA001
    return packet + remainder.to_bytes(2, "little")


def identity_reply(product, operating=0xAA):
    return wire(blf.IDENTITY, product, 12, 0, 0, 7, 8, operating)


def status(product, work, sensors=()):
    return blf.Status(
        blf.Identity.from_reply(identity_reply(product)), wire(blf.WORK, *work), wire(blf.SENSORS, *sensors)
    )


@pytest.mark.parametrize("product,work,mode,kwargs,expected,stop", COMMANDS)
def test_apk_control_payloads(product, work, mode, kwargs, expected, stop):
    current = status(product, work)
    assert current.command(mode, **kwargs) == wire(blf.CONTROL, *expected)
    assert current.command(blf.STANDBY) == wire(blf.CONTROL, *stop)


@pytest.mark.parametrize(
    "profile,products",
    [
        (blf.Profile.AIR, (6, 8, 10, 12, 19, 21, 23, 25)),
        (blf.Profile.COOLANT, (2, 4, 14, 16, 17)),
        (blf.Profile.CR12, (28, 29)),
        (blf.Profile.CR14, (33, 34, 40)),
        (blf.Profile.CR17_WATER, (42,)),
        (blf.Profile.CR17_COMBI, (43,)),
    ],
)
def test_both_apk_identity_routes(profile, products):
    for product in products:
        identity = blf.Identity.from_reply(identity_reply(product))
        assert identity.profile == profile
        assert identity.firmware == 12
        assert (identity.controller, identity.controller_firmware) == (7, 8)


def test_wire_reference():
    assert blf.crc(b"123456789") == bytes.fromhex("374b")
    assert blf.frame(blf.IDENTITY).hex() == "01030c0000000000000000000000009370"
    assert blf.frame(blf.WORK).hex() == "01050c0000000000000000000000009576"
    assert blf.frame(blf.SENSORS).hex() == "01060c0000000000000000000000009675"


@pytest.mark.parametrize("product", [1, 5, 26, 32, 36, 37, 38, 39, 44, 45, 46, 47])
def test_unknown_or_non_diesel_product_has_no_profile(product):
    with pytest.raises(blf.BLFError, match="Unsupported BLF"):
        blf.Identity.from_reply(identity_reply(product))


@pytest.mark.parametrize(
    "product,mode,offset,temperature",
    [(6, blf.TEMPERATURE, 9, -6), (2, blf.COOLANT, 4, 71), (28, blf.AIR, 5, 20)],
)
def test_profile_specific_temperature_and_runtime(product, mode, offset, temperature):
    sensor_body = [0] * 12
    sensor_body[offset - 3] = temperature + 50
    sensor_body[10:12] = [9, 1]
    work = [1 if product != 28 else 4, 23, 3, 0, 0, 0, 1, 1, 23]
    data = status(product, work, sensor_body)
    assert data.mode == mode
    assert data.power is True
    assert data.temperature == temperature
    assert data.runtime == 257 * 60 + 23
    assert data.error == "Fault 9"


def test_cr14_does_not_start_or_switch_modes_remotely():
    with pytest.raises(blf.BLFError, match="active warm-air"):
        status(33, (10,)).command(blf.TEMPERATURE, target=20)
    with pytest.raises(blf.BLFError, match="active warm-air"):
        status(33, (2, 0, 20)).command(blf.TEMPERATURE, target=20)
    with pytest.raises(blf.BLFError, match="active warm-air"):
        status(40, (2, 0, 35)).command(blf.LEVEL, level=3)
    assert status(40, (2,)).mode == blf.COOKING
    assert status(40, (10,)).modes == ()
    assert status(33, (10,), (0,) * 8 + (102,)).modes == ()


def test_cr17_variants_do_not_share_air_capability():
    assert status(42, (1, 52)).modes == (blf.WATER,)
    assert status(43, (1, 52)).mode == blf.WATER
    assert status(43, (1, 19)).mode == blf.AIR
    assert status(43, (1, 39)).mode is None


def test_cooldown_and_priming():
    assert status(28, (8,)).mode == blf.COOLDOWN
    assert status(28, (7,)).mode == blf.PRIMING
    assert status(6, (10,) + (0,) * 10 + (8,)).mode == blf.COOLDOWN
    assert status(2, (10,) + (0,) * 10 + (5,)).mode == blf.PRIMING


class FakeClient:
    """Simulate the FFF0 transport, independently encoding replies."""

    def __init__(self, product=6, *, layout=True, legacy=None):
        self.product = product
        self.legacy = legacy
        self.is_connected = True
        self.work = [10] + [0] * 11
        self.sensor_data = [63] + [0] * 11
        self.writes = []
        self.notification = None
        self.ignore_control = False
        self.suppress_ack = False
        self.allow_status = True
        self.chars = {
            blf.NOTIFY: SimpleNamespace(uuid=blf.NOTIFY, properties=["notify"]),
            blf.WRITE: SimpleNamespace(uuid=blf.WRITE, properties=["write", "write-without-response"]),
        }
        self.services = SimpleNamespace(
            get_service=lambda uuid: (
                SimpleNamespace(get_characteristic=self.chars.get) if layout and uuid == blf.SERVICE else None
            )
        )

    async def start_notify(self, uuid, callback):
        assert uuid == blf.NOTIFY
        self.notification = callback

    async def stop_notify(self, uuid):
        assert uuid == blf.NOTIFY
        self.notification = None

    async def disconnect(self):
        self.is_connected = False

    async def write_gatt_char(self, characteristic, packet, *, response):
        assert characteristic.uuid == blf.WRITE
        assert response
        assert self.notification
        self.writes.append(packet)
        if packet == blf.LEGACY_IDENTITY:
            if self.legacy:
                self.notification(None, bytearray(self.legacy))
            return
        operation = packet[1]
        reply = None
        if operation == blf.IDENTITY and not self.legacy:
            reply = identity_reply(self.product)
        elif operation == blf.WORK and self.allow_status:
            reply = wire(blf.WORK, *self.work)
        elif operation == blf.SENSORS and self.allow_status:
            reply = wire(blf.SENSORS, *self.sensor_data)
        elif operation == blf.CONTROL:
            if not self.ignore_control:
                self.work[:6] = list(packet[3:9])
            if not self.suppress_ack:
                reply = wire(blf.CONTROL)
        if reply is not None:
            self.notification(None, bytearray(reply[:7]))
            self.notification(None, bytearray(reply[7:]))


def install_fake(monkeypatch, *clients):
    connector = AsyncMock(side_effect=clients)
    monkeypatch.setattr("custom_components.diesel_heater.coordinator.establish_connection", connector)
    entry = MagicMock()
    entry.title = "207@BLF"
    entry.data = {blf.CONF_BLF: True}
    device = SimpleNamespace(address="12:34:56:78:90:AB", name="207@BLF")
    coordinator = VevorHeaterCoordinator(MagicMock(), device, entry)
    coordinator.async_set_updated_data = lambda data: setattr(coordinator, "data", data)
    coordinator._cleanup_connection = AsyncMock(wraps=coordinator._cleanup_connection)
    return coordinator


@pytest.mark.parametrize("product", (6, 2, 28, 33, 42, 43))
async def test_coordinator_profiles_on_normal_entry_point(monkeypatch, product):
    client = FakeClient(product)
    coordinator = install_fake(monkeypatch, client)
    coordinator.data = await coordinator._async_update_data()
    assert coordinator.protocol_mode == blf.BLF_PROTOCOL
    assert coordinator.data["connected"]
    assert [packet[1] for packet in client.writes] == [3, 5, 6]
    assert blf_entities.entities_for("sensor", coordinator)
    assert blf_entities.entities_for("number", coordinator)
    if product == 33:
        assert blf_entities.entities_for("button", coordinator)
        assert not blf_entities.entities_for("switch", coordinator)
        with pytest.raises(blf.BLFError, match="control panel"):
            await coordinator.async_control_blf(power=True)
        assert all(packet[1] != blf.CONTROL for packet in client.writes)
        client.work[0:2] = [1, 20]  # Started at the panel.
    else:
        (switch,) = blf_entities.entities_for("switch", coordinator)
        await switch.async_turn_on()
        assert switch.is_on
    await coordinator.async_control_blf(power=False)
    assert coordinator.data["blf_status"].mode == blf.STANDBY
    assert not await coordinator.async_send_raw_command(3, 1)
    assert client.writes[-1][1] == blf.SENSORS


async def test_standby_settings_do_not_start_heater_and_apply_on_explicit_start(monkeypatch):
    client = FakeClient()
    coordinator = install_fake(monkeypatch, client)
    coordinator.data = await coordinator._async_update_data()
    (running_mode,) = blf_entities.entities_for("select", coordinator)
    assert running_mode._attr_translation_key == "blf_running_mode"
    assert running_mode.options == ["temperature", "level", "ventilation", "standby"]
    await running_mode.async_select_option("level")
    level = next(entity for entity in blf_entities.entities_for("number", coordinator) if entity._key == "level")
    assert level.available
    await level.async_set_native_value(4)
    assert level.native_value == 4
    assert all(packet[1] != 4 for packet in client.writes)
    await coordinator.async_control_blf(power=True)
    assert coordinator.data["blf_status"].level == 4


async def test_reconnect_resubscribes_revalidates_and_never_replays_control(monkeypatch):
    first, second = FakeClient(), FakeClient()
    coordinator = install_fake(monkeypatch, first, second)
    coordinator.data = await coordinator._async_update_data()
    await coordinator.async_control_blf(power=True)
    first.is_connected = False
    coordinator.data = await coordinator._async_update_data()
    assert [packet[1] for packet in second.writes] == [3, 5, 6]
    assert coordinator.data["blf_status"].mode == blf.STANDBY


async def test_reconnect_refuses_different_identity(monkeypatch):
    first, second = FakeClient(), FakeClient(42)
    coordinator = install_fake(monkeypatch, first, second)
    coordinator.data = await coordinator._async_update_data()
    first.is_connected = False
    with pytest.raises(UpdateFailed, match="identity changed"):
        await coordinator._async_update_data()
    assert [packet[1] for packet in second.writes] == [3]
    assert not coordinator.data["connected"]


async def test_missing_layout_never_falls_through_to_another_protocol(monkeypatch):
    client = FakeClient(layout=False)
    coordinator = install_fake(monkeypatch, client)
    with pytest.raises(UpdateFailed, match="missing its notify/write pair"):
        await coordinator._async_update_data()
    assert not client.writes


async def test_failed_control_requires_work_confirmation_and_is_not_repeated(monkeypatch):
    client = FakeClient()
    client.ignore_control = True
    coordinator = install_fake(monkeypatch, client)
    coordinator.data = await coordinator._async_update_data()
    with pytest.raises(blf.BLFError, match="did not confirm"):
        await coordinator.async_control_blf(power=True)
    assert sum(packet[1] == blf.CONTROL for packet in client.writes) == 1
    assert coordinator.data["blf_status"].mode == blf.STANDBY


async def test_legacy_fallback_records_identity_without_enabling_writes(monkeypatch):
    body = bytes.fromhex("b1fef0cc11aa000000")
    client = FakeClient(legacy=body + bytes((sum(body) & 255,)))
    coordinator = install_fake(monkeypatch, client)
    with pytest.raises(UpdateFailed, match="Legacy BLF panel 0xcc"):
        await coordinator._async_update_data()
    assert client.writes == [blf.frame(blf.IDENTITY)] * 5 + [blf.LEGACY_IDENTITY]


async def test_session_disregards_bad_crc_and_unrelated_packet():
    client = FakeClient()
    session = blf.Session(lambda _: asyncio.sleep(0))
    task = asyncio.create_task(session.identify())
    await asyncio.sleep(0)
    valid = identity_reply(client.product)
    session.receive(None, bytearray(wire(blf.WORK, 10) + valid[:-1] + bytes((valid[-1] ^ 1,))))
    assert not task.done()
    session.receive(None, bytearray(valid))
    assert (await task).product == client.product


def test_blf_app_name_marker_does_not_guess_products():
    assert blf.is_blf_name("207@BLF")
    assert blf.is_blf_name("renamed@blf heater")
    assert not blf.is_blf_name("Heater207")


@pytest.mark.parametrize("name", ["204@BLF", "207@blf", "210@BLF", "renamed@blf heater"])
async def test_discovery_stores_transport_without_requesting_pin(name):
    from custom_components.diesel_heater.config_flow import VevorHeaterConfigFlow

    flow = VevorHeaterConfigFlow()
    discovery = SimpleNamespace(name=name, address="12:34:56:78:90:AB")
    form = await flow.async_step_bluetooth(discovery)
    assert form["step_id"] == "confirm"
    assert form.get("data_schema") is None
    result = await flow.async_step_confirm(user_input={})
    assert result["data"] == {"address": discovery.address, blf.CONF_BLF: True}


async def test_cooldown_blocks_explicit_restart(monkeypatch):
    client = FakeClient()
    client.work[11] = 8
    coordinator = install_fake(monkeypatch, client)
    coordinator.data = await coordinator._async_update_data()
    with pytest.raises(blf.BLFError, match="cooldown"):
        await coordinator.async_control_blf(power=True)
    assert all(packet[1] != blf.CONTROL for packet in client.writes)


async def test_read_timeout_disconnects_and_blocks_control_until_next_valid_poll(monkeypatch):
    first, second = FakeClient(), FakeClient()
    coordinator = install_fake(monkeypatch, first, second)
    coordinator.data = await coordinator._async_update_data()
    first.allow_status = False
    with pytest.raises(UpdateFailed, match="BLF status failed"):
        await coordinator._async_update_data()
    assert not first.is_connected
    with pytest.raises(blf.BLFError, match="unavailable"):
        await coordinator.async_control_blf(power=True)
    coordinator._connection_attempts = 0
    coordinator.data = await coordinator._async_update_data()
    assert coordinator.data["connected"]
    assert [packet[1] for packet in second.writes] == [3, 5, 6]


async def test_manual_setup_selects_blf_without_pin():
    from custom_components.diesel_heater.config_flow import VevorHeaterConfigFlow

    flow = VevorHeaterConfigFlow()
    result = await flow.async_step_manual({"address": "12:34:56:78:90:AB", blf.CONF_BLF: True, "pin": 1234})
    assert result["data"] == {"address": "12:34:56:78:90:AB", blf.CONF_BLF: True}


async def test_control_read_timeout_invalidates_session(monkeypatch):
    client = FakeClient()
    coordinator = install_fake(monkeypatch, client)
    coordinator.data = await coordinator._async_update_data()
    operation = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(coordinator._blf_session, "status", operation)
    with pytest.raises(TimeoutError):
        await coordinator.async_control_blf(power=True)
    assert not coordinator.data["connected"]
    assert coordinator._blf_session is None
    assert not any(packet[1] == blf.CONTROL for packet in client.writes)


@pytest.mark.parametrize("product", tuple(blf.PRODUCTS))
async def test_release_resubscribes_and_validates_each_profile(monkeypatch, product):
    first, second = FakeClient(product), FakeClient(product)
    coordinator = install_fake(monkeypatch, first, second)
    coordinator._release_between_polls = True

    coordinator.data = await coordinator._async_update_data()
    assert coordinator.data["connected"]
    assert not first.is_connected
    await coordinator.async_control_blf(power=False)
    assert [packet[1] for packet in second.writes[:3]] == [blf.IDENTITY, blf.WORK, blf.SENSORS]
    assert not second.is_connected
