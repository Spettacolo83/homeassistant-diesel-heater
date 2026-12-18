"""Check discovery, authenticated traffic and readback for the MXR controller."""

import asyncio
from hashlib import md5
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.diesel_heater import mxr
from custom_components.diesel_heater import mxr_protocol as wire
from custom_components.diesel_heater import mxr_session as transport
from custom_components.diesel_heater.config_flow import VevorHeaterConfigFlow, _is_likely_heater

UUID = "1234567890abcdef"
ADDRESS = "11:22:33:44:55:66"
SAVED = {"uuid": UUID, "device_id": "d" * 22, "local_key_hex": "0123456789ab"}
KEY = wire.Credentials.load(SAVED)
RANDOM = b"random"


def advertisement(product=wire.PRODUCT):
    key = md5(product, usedforsecurity=False).digest()
    return SimpleNamespace(
        address=ADDRESS,
        name="Heater1234",
        service_data={wire.A201: b"\0" + product},
        manufacturer_data={2000: b"\x80\x03" + bytes(4) + wire.aes(UUID.encode(), key, key)},
    )


def test_only_exact_product_discovers():
    assert wire.identity_from_advertisement(advertisement()) == wire.Identity(UUID, 3, True, wire.A201)
    assert _is_likely_heater(advertisement())
    assert not _is_likely_heater(advertisement(b"12345678"))
    incomplete = advertisement()
    incomplete.manufacturer_data[2000] = bytes(21)
    assert not _is_likely_heater(incomplete)


def test_app_datapoint_contract():
    assert wire.encode_write(wire.POWER, True, 3, 0) == (2, bytes.fromhex("01010101"))
    assert wire.encode_write(wire.SETPOINT, 19, 3, 0) == (2, bytes.fromhex("02020400000013"))
    assert wire.encode_write(wire.MODE, 1, 4, 9) == (0x27, bytes.fromhex("00000000090404000101"))
    assert wire.encode_write(wire.LEVEL, 2, 3, 0) == (2, bytes.fromhex("05040102"))
    assert wire.datapoints(bytes.fromhex("030204FFFFFFFC05040104"), 1) == {3: -4, 5: 4}
    with pytest.raises(ValueError):
        wire.datapoints(bytes.fromhex("010100"), 1)
    with pytest.raises(ValueError):
        wire.encode_write(wire.LEVEL, 3, 3, 0)


def test_rejects_corrupted_or_interrupted_frame():
    fragments = wire.Fragments()
    key = KEY.key()
    chunks = wire.packets(3, 1, 0, b"", flag=4, key=key)
    assert fragments.feed(chunks[0]) is None
    assert fragments.feed(b"\x04old") is None
    assert fragments.feed(chunks[1]) is None
    tampered = bytearray(chunks[-1])
    tampered[-1] ^= 8
    for chunk in [*chunks[:-1], tampered]:
        frame = fragments.feed(chunk)
    with pytest.raises(ValueError):
        wire.decode(frame, key)


class HeaterPeer:
    """Model controller replies without bypassing the transport."""

    def __init__(self, identity):
        self.identity = identity
        self.is_connected = True
        self.frames = wire.Fragments()
        self.sequence = 30
        self.power = b"\0"
        self.commands = []
        self.report_writes = True
        self.report_power_on_query = True
        self.delayed_query_report = None
        notify, write = wire.CHARACTERISTICS[identity.service]
        self.notify = SimpleNamespace(properties=["notify"])
        self.write = SimpleNamespace(properties=["write-without-response"])
        service = SimpleNamespace(get_characteristic={notify: self.notify, write: self.write}.get)
        self.services = SimpleNamespace(get_service={identity.service: service}.get)

    async def start_notify(self, characteristic, callback):
        assert characteristic is self.notify
        self.receive = callback

    async def disconnect(self):
        self.is_connected = False

    def emit(self, command, payload, *, reply=0, key=None, flag=5):
        self.sequence += 1
        for packet in wire.packets(
            self.identity.version,
            self.sequence,
            command,
            payload,
            reply=reply,
            key=key or KEY.key(RANDOM),
            flag=flag,
        ):
            self.receive(self.notify, packet)

    def report(self, dp=wire.POWER, kind=wire.BOOL, value=None):
        value = self.power if value is None else value
        record = bytes((dp, kind))
        if self.identity.version == 3:
            self.emit(0x8001, record + bytes((len(value),)) + value)
        else:
            self.emit(0x8006, bytes(7) + record + len(value).to_bytes(2, "big") + value)

    async def write_gatt_char(self, characteristic, packet, response):
        assert characteristic is self.write and not response
        frame = self.frames.feed(packet)
        if frame is None:
            return
        key = KEY.key() if frame[0] == 4 else KEY.key(RANDOM)
        seq, reply, command, payload = wire.decode(frame, key)
        if reply:
            return
        self.commands.append(command)
        if command == 0:
            data = bytes((1, 0, self.identity.version, 0, 0, 1)) + RANDOM + bytes(34)
            self.emit(0, data, reply=seq, key=key, flag=4)
        elif command == 1:
            assert payload == UUID.encode() + bytes.fromhex(SAVED["local_key_hex"]) + b"d" * 22
            self.emit(1, b"\0", reply=seq)
        elif command == 3:
            self.emit(3, b"\0", reply=seq)
            if self.report_power_on_query:
                self.report()
            else:
                self.report(wire.LEVEL, wire.ENUM, b"\x02")
            if self.delayed_query_report is not None:
                asyncio.get_running_loop().call_soon(self.report, *self.delayed_query_report)
        else:
            record = payload[5:] if command == 0x27 else payload
            value = record[4:] if command == 0x27 else record[3:]
            if record[0] == wire.POWER:
                self.power = value
            self.emit(command, payload[:5] + b"\0" if command == 0x27 else b"\0", reply=seq)
            if self.report_writes:
                self.report(record[0], record[1], value)


@pytest.mark.asyncio
@pytest.mark.parametrize(("version", "service"), [(3, wire.A201), (4, wire.FD50)])
async def test_production_session_reads_controls_and_reconnects(monkeypatch, version, service):
    identity = wire.Identity(UUID, version, True, service)
    peers = [HeaterPeer(identity), HeaterPeer(identity)]
    monkeypatch.setattr(transport, "establish_connection", AsyncMock(side_effect=peers))
    device = SimpleNamespace(address=ADDRESS)
    session = transport.MXRSession(device, identity, KEY)
    await session.connect()
    await session.poll()
    assert session.values == {wire.POWER: False}
    await session.write(wire.POWER, True)
    assert session.values[wire.POWER] is True
    await session.write(wire.SETPOINT, 20)
    await session.write(wire.MODE, 0)
    await session.write(wire.LEVEL, 2)
    assert session.values == {wire.POWER: True, wire.SETPOINT: 20, wire.MODE: 0, wire.LEVEL: 2}
    assert peers[0].commands == [0, 1, 3] + [2 if version == 3 else 0x27] * 4
    peers[0].report_power_on_query = False
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await session.poll()
    assert session.values[wire.POWER] is True
    peers[0].report_writes = False
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await session.write(wire.SETPOINT, 25)
    assert session.values[wire.SETPOINT] == 20
    await session.close()
    assert not session.connected
    session = transport.MXRSession(device, identity, KEY)
    await session.connect()
    await session.poll()
    assert session.values == {wire.POWER: False}
    assert peers[1].commands == [0, 1, 3]
    await session.close()


@pytest.mark.asyncio
async def test_config_flow_does_not_store_secrets(monkeypatch):
    from custom_components.diesel_heater import config_flow, mxr

    info = advertisement()
    monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lambda *args: info)
    enroll = AsyncMock()
    monkeypatch.setattr(mxr, "async_enroll", enroll)
    flow = VevorHeaterConfigFlow()
    flow.hass = SimpleNamespace()
    assert (await flow.async_step_bluetooth(info))["step_id"] == "mxr"
    result = await flow.async_step_mxr({"device_id": "c" * 22, "local_key": "k" * 16})
    assert result["data"] == {"address": ADDRESS, wire.MXR_CONFIG: True}
    enroll.assert_awaited_once()


def test_credentials_cannot_address_another_heater():
    with pytest.raises(wire.MXRError, match="another controller"):
        transport.MXRSession(None, wire.Identity("a" * 16, 3, True, wire.A201), KEY)


@pytest.mark.asyncio
@pytest.mark.parametrize("previously_saved", [None, SAVED])
async def test_local_enrollment_persists_credentials_before_binding(monkeypatch, previously_saved):
    from custom_components.diesel_heater import mxr

    initial = wire.Identity(UUID, 3, False, wire.A201)
    established = wire.Identity(UUID, 3, True, wire.A201)
    attempts = []

    async def save(data):
        attempts.append(("save", dict(data)))

    async def provision():
        assert attempts[0] == ("save", SAVED)
        attempts.append(("provision", None))

    store = SimpleNamespace(async_load=AsyncMock(return_value=previously_saved), async_save=save)
    binder = SimpleNamespace(identity=initial, provision=provision, close=AsyncMock())
    verifier = SimpleNamespace(identity=established, connect=AsyncMock(), poll=AsyncMock(), close=AsyncMock())
    sessions = iter((binder, verifier))
    monkeypatch.setattr(mxr, "credential_store", lambda *args: store)
    monkeypatch.setattr(mxr, "make_session", lambda *args: next(sessions))
    monkeypatch.setattr(mxr, "token_hex", lambda length: SAVED["device_id"] if length == 11 else SAVED["local_key_hex"])
    await mxr.async_enroll(None, ADDRESS, initial, {})
    assert attempts == [("save", SAVED), ("provision", None), ("save", SAVED)]
    binder.close.assert_awaited_once()
    verifier.connect.assert_awaited_once()
    verifier.poll.assert_awaited_once()
    verifier.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_integration_lifecycle_routes_to_mxr(monkeypatch):
    from custom_components import diesel_heater
    from custom_components.diesel_heater import mxr

    coordinator = SimpleNamespace(
        async_config_entry_first_refresh=AsyncMock(),
        async_shutdown=AsyncMock(),
    )
    store = SimpleNamespace(async_load=AsyncMock(return_value=SAVED), async_remove=AsyncMock())
    manager = SimpleNamespace(
        async_forward_entry_setups=AsyncMock(), async_unload_platforms=AsyncMock(return_value=True)
    )
    hass = SimpleNamespace(config_entries=manager)
    entry = SimpleNamespace(data={"address": ADDRESS, wire.MXR_CONFIG: True})
    monkeypatch.setattr(mxr, "MXRCoordinator", lambda *_: coordinator)
    monkeypatch.setattr(mxr, "credential_store", lambda *_: store)

    assert await diesel_heater.async_setup_entry(hass, entry)
    coordinator.async_config_entry_first_refresh.assert_awaited_once()
    assert entry.runtime_data is coordinator
    manager.async_forward_entry_setups.assert_awaited_once_with(entry, mxr.PLATFORMS)
    assert await diesel_heater.async_unload_entry(hass, entry)
    manager.async_unload_platforms.assert_awaited_once_with(entry, mxr.PLATFORMS)
    coordinator.async_shutdown.assert_awaited_once()
    await diesel_heater.async_remove_entry(hass, entry)
    store.async_remove.assert_awaited_once()


def release_coordinator(monkeypatch, version, service):
    identity = wire.Identity(UUID, version, True, service)
    peers = [HeaterPeer(identity), HeaterPeer(identity)]
    monkeypatch.setattr(transport, "establish_connection", AsyncMock(side_effect=peers))
    device = SimpleNamespace(address=ADDRESS)
    monkeypatch.setattr(mxr, "make_session", lambda *args: transport.MXRSession(device, identity, KEY))
    coordinator = object.__new__(mxr.MXRCoordinator)
    coordinator.hass = None
    coordinator.address = ADDRESS
    coordinator.credentials = KEY
    coordinator.release_between_polls = True
    coordinator.session = None
    coordinator._session_lock = asyncio.Lock()
    coordinator.last_update_success = True
    coordinator.data = None
    coordinator.async_update_listeners = lambda: None

    return coordinator, peers


@pytest.mark.parametrize(("version", "service"), [(3, wire.A201), (4, wire.FD50)])
async def test_release_reauthenticates_reads_status_and_confirms_control(monkeypatch, version, service):
    coordinator, peers = release_coordinator(monkeypatch, version, service)
    coordinator.data = await coordinator._async_update_data()
    assert coordinator.data == {wire.POWER: False}
    assert coordinator.session is None
    await coordinator.async_write(wire.POWER, True)
    assert coordinator.data[wire.POWER] is True
    assert coordinator.session is None
    assert peers[0].commands == [0, 1, 3]
    assert peers[1].commands == [0, 1, 3, 2 if version == 3 else 0x27]


@pytest.mark.parametrize(("version", "service"), [(3, wire.A201), (4, wire.FD50)])
@pytest.mark.parametrize(("dp", "guard", "target"), [(wire.SETPOINT, wire.UNIT, 20), (wire.LEVEL, wire.MODE, 2)])
@pytest.mark.parametrize("fresh", [None, 0, 1])
async def test_release_requires_fresh_control_feedback(monkeypatch, version, service, dp, guard, target, fresh):
    coordinator, peers = release_coordinator(monkeypatch, version, service)
    saved = {wire.POWER: True, wire.MODE: 0, wire.UNIT: 0, wire.SETPOINT: 22, wire.EXCHANGER: 160}
    coordinator.data = saved
    coordinator.data = await coordinator._async_update_data()
    assert coordinator.data == {**saved, wire.POWER: False}

    if fresh is not None:
        peers[1].delayed_query_report = (guard, wire.ENUM, bytes((fresh,)))
    if fresh == 0:
        await coordinator.async_write(dp, target)
        assert peers[1].commands == [0, 1, 3, 2 if version == 3 else 0x27]
        assert coordinator.data[dp] == target
    else:
        if fresh is None:
            await_report = transport.MXRSession.await_report

            async def bounded_report(session, datapoint, after, value=None):
                async with asyncio.timeout(0.05):
                    await await_report(session, datapoint, after, value)

            monkeypatch.setattr(transport.MXRSession, "await_report", bounded_report)
        with pytest.raises(HomeAssistantError):
            await coordinator.async_write(dp, target)
        assert peers[1].commands == [0, 1, 3]
    assert coordinator.session is None
    assert coordinator.data[wire.EXCHANGER] == 160
    assert coordinator.data[guard] == (fresh if fresh is not None else saved[guard])
