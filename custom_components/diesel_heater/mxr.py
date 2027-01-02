"""Home Assistant lifecycle for the native MaXpeedingRods Bluetooth controller."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from secrets import token_hex
from typing import Any, cast

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import mxr_protocol as wire
from .ble_cleanup import finish_cleanup
from .const import CONF_CONNECTION_POLICY, CONNECTION_RELEASE
from .mxr_session import MXRSession

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.CLIMATE, Platform.SELECT, Platform.SENSOR]
CONNECTION_ERRORS = (wire.MXRError, BleakError, OSError, TimeoutError)


def credential_store(hass, address):
    """Keep pairing material out of the config entry and its diagnostics."""
    return Store(hass, 1, f"diesel_heater.mxr.{address.replace(':', '').lower()}", private=True)


def make_session(hass, address, credentials, preferred_source=None):
    from .bluetooth_source import ble_device_for_address

    identity = wire.identity_from_advertisement(bluetooth.async_last_service_info(hass, address))
    device = ble_device_for_address(hass, address, preferred_source)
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

    @property
    def _entry(self):

        if self.config_entry is None:
            raise RuntimeError("MXR coordinator is not bound to a config entry")
        return self.config_entry

    def __init__(self, hass, entry, credentials: wire.Credentials) -> None:
        self.release_between_polls = entry.data.get(CONF_CONNECTION_POLICY) == CONNECTION_RELEASE
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="MaXpeedingRods",
            update_interval=timedelta(seconds=60 if self.release_between_polls else 30),
        )
        self.address = entry.data[CONF_ADDRESS]
        self.credentials = credentials
        self.session: MXRSession | None = None
        self._session_lock = asyncio.Lock()
        self._recovery_connection_source: str | None = None
        self._consecutive_failures = 0
        self._stopping = False
        self._recovery_task: asyncio.Task | None = None
        self._last_internal_recovery_at = 0.0
        self._internal_recovery_threshold = 2
        self._internal_recovery_cooldown_s = 60.0

    @property
    def connected(self) -> bool:
        return self.session is not None and self.session.connected

    def _received(self, session: MXRSession) -> None:
        if self.session is session and self.last_update_success and self.data is not None:
            self.data = cast(dict[str, Any], dict(session.values))
            self.async_update_listeners()

    async def _async_update_data(self) -> dict[str, Any]:
        async with self._session_lock:
            if self._stopping:
                raise UpdateFailed("The heater integration is unloading")
            try:
                async with asyncio.timeout(27):
                    if not self.connected:
                        await self._disconnect()
                        from .bluetooth_source import preferred_bluetooth_source

                        session = self.session = make_session(
                            self.hass,
                            self.address,
                            self.credentials,
                            preferred_bluetooth_source(self._entry.data),
                        )
                        await session.connect()
                        from .adapter_recovery import connection_source

                        self._recovery_connection_source = connection_source(session.client)
                    else:
                        session = await self._ensure_session()
                    await session.poll()
                    self._consecutive_failures = 0
                    values = dict(session.values)
                    if self.release_between_polls:
                        values = {**(self.data or {}), **values}
            except asyncio.CancelledError:
                await self._cleanup_failed_session()
                raise
            except CONNECTION_ERRORS as err:
                await self._cleanup_failed_session()
                self._consecutive_failures += 1
                self._schedule_recovery()
                raise UpdateFailed(str(err)) from err
            if self.release_between_polls:
                try:
                    await self._disconnect()
                except CONNECTION_ERRORS as err:
                    raise UpdateFailed(str(err)) from err
            return cast(dict[str, Any], values)

    async def _ensure_session(self) -> MXRSession:
        if self.connected:
            assert self.session is not None
            return self.session
        await self._disconnect()
        session = self.session = make_session(self.hass, self.address, self.credentials)
        await session.connect()
        from .adapter_recovery import connection_source

        self._recovery_connection_source = connection_source(session.client)
        if not self.release_between_polls:
            session.updated = lambda: self._received(session)
        return session

    def _schedule_recovery(self) -> None:
        from .const import CONF_ADAPTER_RECOVERY

        if self._stopping or not self._entry.data.get(CONF_ADAPTER_RECOVERY, False):
            return
        if self._recovery_task is not None and not self._recovery_task.done():
            return
        if self._consecutive_failures < self._internal_recovery_threshold:
            return
        if time.time() - self._last_internal_recovery_at < self._internal_recovery_cooldown_s:
            return
        self._last_internal_recovery_at = time.time()
        self._recovery_task = self.hass.async_create_task(self._async_recover_internally())

    async def _async_recover_internally(self) -> bool:
        from .adapter_recovery import recover_recorded_source
        from .const import CONF_ADAPTER_RECOVERY

        async with self._session_lock:
            # A poll/control or unload can win the lock before this queued task.
            if (
                self._stopping
                or not self._entry.data.get(CONF_ADAPTER_RECOVERY, False)
                or self._consecutive_failures < self._internal_recovery_threshold
            ):
                return False
            return await recover_recorded_source(
                self.hass,
                _LOGGER,
                self.address,
                self._recovery_connection_source,
                self._consecutive_failures,
                self._cleanup_failed_session,
            )

    async def _disconnect(self) -> None:
        session = self.session
        if session is not None:
            try:
                await session.close()
            finally:
                if session.client is None and self.session is session:
                    self.session = None

    async def _cleanup_failed_session(self) -> None:
        """Retain a wedged client for retry without suppressing recovery."""
        try:
            await self._disconnect()
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("Retaining MXR session after failed disconnect: %s", err)

    async def async_write(self, dp: int, value: int | bool) -> None:
        async with self._session_lock:
            if (
                self._stopping
                or not self.last_update_success
                or (not self.release_between_polls and not self.connected)
            ):
                raise HomeAssistantError("The heater's Bluetooth session is unavailable")
            try:
                async with asyncio.timeout(27):
                    session = await self._ensure_session()
                    if self.release_between_polls:
                        required_dp = {wire.SETPOINT: wire.UNIT, wire.LEVEL: wire.MODE}.get(dp)
                        await session.poll(required_dp=required_dp)
                        self.data = cast(dict[str, Any], {**(self.data or {}), **session.values})
                        self.async_update_listeners()
                    if dp == wire.SETPOINT and session.values.get(wire.UNIT, 0) != 0:
                        raise HomeAssistantError("The heater must report Celsius before setting temperature")
                    if dp == wire.LEVEL and session.values.get(wire.MODE) != 0:
                        raise HomeAssistantError("Select Manual mode before setting the heat level")
                    await session.write(dp, value)
                    if self.release_between_polls:
                        self.data = cast(dict[str, Any], {**(self.data or {}), **session.values})
                        self.async_update_listeners()
            except (*CONNECTION_ERRORS, ValueError) as err:
                raise HomeAssistantError("The heater did not confirm the requested setting") from err
            finally:
                if self.release_between_polls:
                    try:
                        await self._disconnect()
                    except CONNECTION_ERRORS as err:
                        raise HomeAssistantError("The heater Bluetooth connection did not close") from err

    async def async_shutdown(self) -> None:
        self._stopping = True
        recovery = self._recovery_task
        if recovery is not None and not recovery.done():
            recovery.cancel()
            await asyncio.gather(recovery, return_exceptions=True)
        self._recovery_task = None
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
    forwarding_started = False
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        forwarding_started = True
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except (Exception, asyncio.CancelledError):

        async def rollback():
            try:
                if forwarding_started:
                    await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
            except Exception:
                _LOGGER.exception("Failed to unload MaXpeedingRods platforms after setup failed")
            finally:
                try:
                    await coordinator.async_shutdown()
                finally:
                    if getattr(entry, "runtime_data", None) is coordinator:
                        del entry.runtime_data

        await finish_cleanup(rollback())
        raise
    return True


async def async_unload_entry(hass, entry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_shutdown()
    return True
