"""Integration checks for overlapping setup and recovery changes."""

import asyncio
from unittest.mock import AsyncMock

from custom_components.diesel_heater import coordinator as module

from . import conftest  # noqa: F401
from .test_coordinator import create_mock_coordinator
from .test_heater_options import flow


async def test_credential_repair_survives_recovery_option():
    f = flow(None, data={"pin": 4321})
    f._config_entry.runtime_data = None
    assert {"pin", "automatic_adapter_recovery", "bluetooth_source"} <= f._applicable_options()
    await f.async_step_init({"connection_settings": {"pin": 1234, "automatic_adapter_recovery": False}})
    saved = f.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved["pin"] == 1234
    assert saved["automatic_adapter_recovery"] is False


async def test_recorded_source_recovery_uses_blf_cleanup_lock(monkeypatch):
    c = create_mock_coordinator()
    c._stopping = False
    c._blf_candidate = True
    c._blf_lock = asyncio.Lock()
    c._recovery_connection_source = "11:22:33:44:55:66"
    c.config_entry.data = {"automatic_adapter_recovery": True}
    cleanup = AsyncMock()
    c._cleanup_connection = cleanup

    async def recover(*args, **kwargs):
        await args[-1]()
        return True

    monkeypatch.setattr(module, "recover_recorded_source", recover)
    await c._blf_lock.acquire()
    task = asyncio.create_task(c._async_recover_internally())
    await asyncio.sleep(0)
    cleanup.assert_not_awaited()
    c._blf_lock.release()
    assert await task is True
    cleanup.assert_awaited_once()
