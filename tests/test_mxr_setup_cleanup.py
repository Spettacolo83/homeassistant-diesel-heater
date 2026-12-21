"""Failed setup must release MXR resources before propagating cancellation."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.diesel_heater import mxr
from custom_components.diesel_heater import mxr_protocol as wire

from . import conftest  # noqa: F401
from .test_mxr import ADDRESS, SAVED


def setup(monkeypatch, service):
    coordinator = SimpleNamespace(
        session=SimpleNamespace(identity=SimpleNamespace(service=service)),
        async_config_entry_first_refresh=AsyncMock(),
        async_shutdown=AsyncMock(),
    )
    manager = SimpleNamespace(
        async_forward_entry_setups=AsyncMock(side_effect=ValueError("platform setup failed")),
        async_unload_platforms=AsyncMock(return_value=True),
    )
    hass = SimpleNamespace(config_entries=manager)
    entry = SimpleNamespace(data={"address": ADDRESS, wire.MXR_CONFIG: True})
    monkeypatch.setattr(mxr, "MXRCoordinator", lambda *_: coordinator)
    monkeypatch.setattr(mxr, "credential_store", lambda *_: SimpleNamespace(async_load=AsyncMock(return_value=SAVED)))
    return hass, entry, coordinator, manager


@pytest.mark.parametrize("service", [wire.A201, wire.FD50])
async def test_cancelled_platform_rollback_still_shuts_down(monkeypatch, service):
    hass, entry, coordinator, manager = setup(monkeypatch, service)
    manager.async_unload_platforms.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await mxr.async_setup_entry(hass, entry)
    coordinator.async_shutdown.assert_awaited_once()
    assert not hasattr(entry, "runtime_data")


@pytest.mark.parametrize("service", [wire.A201, wire.FD50])
async def test_first_refresh_failure_does_not_unload_unstarted_platforms(monkeypatch, service):
    hass, entry, coordinator, manager = setup(monkeypatch, service)
    coordinator.async_config_entry_first_refresh.side_effect = OSError("offline")
    with pytest.raises(OSError):
        await mxr.async_setup_entry(hass, entry)
    manager.async_unload_platforms.assert_not_awaited()
    coordinator.async_shutdown.assert_awaited_once()
    assert not hasattr(entry, "runtime_data")


@pytest.mark.parametrize("service", [wire.A201, wire.FD50])
async def test_unload_error_cannot_skip_shutdown(monkeypatch, service):
    hass, entry, coordinator, manager = setup(monkeypatch, service)
    manager.async_unload_platforms.side_effect = RuntimeError("unload error")
    with pytest.raises(ValueError, match="platform setup failed"):
        await mxr.async_setup_entry(hass, entry)
    coordinator.async_shutdown.assert_awaited_once()
    assert not hasattr(entry, "runtime_data")


@pytest.mark.parametrize("service", [wire.A201, wire.FD50])
async def test_shutdown_error_cannot_leave_runtime_data(monkeypatch, service):
    hass, entry, coordinator, manager = setup(monkeypatch, service)
    coordinator.async_shutdown.side_effect = OSError("shutdown failed")
    with pytest.raises(OSError, match="shutdown failed"):
        await mxr.async_setup_entry(hass, entry)
    assert not hasattr(entry, "runtime_data")


@pytest.mark.parametrize("service", [wire.A201, wire.FD50])
async def test_repeated_caller_cancel_waits_for_complete_rollback(monkeypatch, service):
    hass, entry, coordinator, manager = setup(monkeypatch, service)
    forwarding, rolling_back, proceed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def forward(*args):
        forwarding.set()
        await asyncio.Event().wait()

    async def unload(*args):
        rolling_back.set()
        await proceed.wait()

    manager.async_forward_entry_setups.side_effect = forward
    manager.async_unload_platforms.side_effect = unload
    task = asyncio.create_task(mxr.async_setup_entry(hass, entry))
    await forwarding.wait()
    task.cancel()
    await rolling_back.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    proceed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    coordinator.async_shutdown.assert_awaited_once()
    assert not hasattr(entry, "runtime_data")
