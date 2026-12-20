"""Home Assistant lifecycle for the native MaXpeedingRods Bluetooth controller."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from secrets import token_hex

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import mxr_protocol as wire
from .mxr_session import MXRSession

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.CLIMATE, Platform.SELECT, Platform.SENSOR]
CONNECTION_ERRORS = (wire.MXRError, BleakError, OSError, TimeoutError)


def credential_store(hass, address):
    """Keep pairing material out of the config entry and its diagnostics."""
    return Store(hass, 1, f"diesel_heater.mxr.{address.replace(':', '').lower()}", private=True)


def make_session(hass, address, credentials):
    identity = wire.identity_from_advertisement(bluetooth.async_last_service_info(hass, address))
    device = bluetooth.async_ble_device_from_address(hass, address)
    if identity is None or device is None:
        raise wire.MXRError("No matching MaXpeedingRods Bluetooth advertisement is in range")
    return MXRSession(device, identity, credentials)


async def async_enroll(hass, address, identity, supplied) -> None:
    """Verify saved pairing data or provision an unbound controller over BLE."""
    store = credential_store(hass, address)
    saved = await store.async_load()
    eligible = not identity.bound and identity.version == 3 and identity.service == wire.A201
    if supplied:
        saved = {"uuid": identity.uuid, **supplied}
    elif not saved and eligible:
        saved = {
            "uuid": identity.uuid,
            "device_id": token_hex(11),
            "local_key_hex": token_hex(6),
        }
    elif not saved:
        raise wire.MXRError("This Bluetooth controller requires existing pairing credentials")

    credentials = wire.Credentials.load(saved)
    session = make_session(hass, address, credentials)
    # Retry an interrupted enrollment with the same key only while still unbound.
    provision = eligible and "local_key_hex" in saved and not session.identity.bound
    async with asyncio.timeout(50):
        if provision:
            await store.async_save(saved)
            try:
                await session.provision()
            finally:
                await session.close()
            await asyncio.sleep(1)
            session = make_session(hass, address, credentials)
        try:
            await session.connect()
            await session.poll()
        finally:
            await session.close()
        await store.async_save(saved)


class MXRCoordinator(DataUpdateCoordinator):
    """Own the persistent heater session, with no replay of failed controls."""

    def __init__(self, hass, entry, credentials: wire.Credentials) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="MaXpeedingRods",
            update_interval=timedelta(seconds=30),
        )
        self.address = entry.data[CONF_ADDRESS]
        self.credentials = credentials
        self.session: MXRSession | None = None
        self._session_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self.session is not None and self.session.connected

    def _received(self, session: MXRSession) -> None:
        if self.session is session and self.last_update_success and self.data is not None:
            self.data = dict(session.values)
            self.async_update_listeners()

    async def _async_update_data(self) -> dict[int, int | bool]:
        async with self._session_lock:
            try:
                async with asyncio.timeout(27):
                    if not self.connected:
                        await self._disconnect()
                        session = self.session = make_session(self.hass, self.address, self.credentials)
                        await session.connect()
                        session.updated = lambda: self._received(session)
                    else:
                        session = self.session
                    assert session is not None
                    await session.poll()
                    return dict(session.values)
            except asyncio.CancelledError:
                await self._disconnect()
                raise
            except CONNECTION_ERRORS as err:
                await self._disconnect()
                raise UpdateFailed(str(err)) from err

    async def _disconnect(self) -> None:
        session, self.session = self.session, None
        if session is not None:
            await session.close()

    async def async_write(self, dp: int, value: int | bool) -> None:
        async with self._session_lock:
            session = self.session
            if session is None or not session.connected or not self.last_update_success:
                raise HomeAssistantError("The heater's Bluetooth session is unavailable")
            if dp == wire.SETPOINT and session.values.get(wire.UNIT, 0) != 0:
                raise HomeAssistantError("The heater must report Celsius before setting temperature")
            if dp == wire.LEVEL and session.values.get(wire.MODE) != 0:
                raise HomeAssistantError("Select Manual mode before setting the heat level")
            try:
                await session.write(dp, value)
            except (*CONNECTION_ERRORS, ValueError) as err:
                raise HomeAssistantError("The heater did not confirm the requested setting") from err

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        async with self._session_lock:
            await self._disconnect()


async def async_setup_entry(hass, entry) -> bool:
    saved = await credential_store(hass, entry.data[CONF_ADDRESS]).async_load()
    try:
        credentials = wire.Credentials.load(saved or {})
    except (KeyError, ValueError, TypeError) as err:
        raise ConfigEntryNotReady("Missing or invalid MaXpeedingRods pairing data") from err
    coordinator = MXRCoordinator(hass, entry, credentials)
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except (Exception, asyncio.CancelledError):
        try:
            await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        except Exception:
            _LOGGER.exception("Failed to unload MaXpeedingRods platforms after setup failed")
        await coordinator.async_shutdown()
        if getattr(entry, "runtime_data", None) is coordinator:
            del entry.runtime_data
        raise
    return True


async def async_unload_entry(hass, entry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_shutdown()
    return True
