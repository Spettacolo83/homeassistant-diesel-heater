"""Serialize, recheck and cancel MaXpeedingRods recovery."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.diesel_heater import adapter_recovery, mxr

from . import conftest  # noqa: F401


def coordinator():
    c = mxr.MXRCoordinator.__new__(mxr.MXRCoordinator)
    c.hass = SimpleNamespace(async_create_task=asyncio.create_task)
    c.config_entry = SimpleNamespace(data={})
    c.address = "AA:BB:CC:DD:EE:FF"
    c._session_lock = asyncio.Lock()
    c._stopping = False
    c._consecutive_failures = 2
    c._internal_recovery_threshold = 2
    c._internal_recovery_cooldown_s = 60
    c._last_internal_recovery_at = 0
    c._recovery_task = None
    c._recovery_connection_source = "11:22:33:44:55:66"
    c.session = None
    return c


async def test_recovery_waits_for_controls_and_rechecks_success(monkeypatch):
    c = coordinator()
    recover = AsyncMock(return_value=True)
    monkeypatch.setattr(adapter_recovery, "recover_recorded_source", recover)
    async with c._session_lock:
        c._schedule_recovery()
        await asyncio.sleep(0)
        recover.assert_not_awaited()
        c._consecutive_failures = 0
    assert await c._recovery_task is False
    recover.assert_not_awaited()


async def test_only_one_recovery_task_is_scheduled(monkeypatch):
    c = coordinator()
    recover = AsyncMock(return_value=True)
    monkeypatch.setattr(adapter_recovery, "recover_recorded_source", recover)
    async with c._session_lock:
        c._schedule_recovery()
        first = c._recovery_task
        c._last_internal_recovery_at = 0
        c._schedule_recovery()
        assert c._recovery_task is first
    assert await first is True
    recover.assert_awaited_once()


async def test_shutdown_cancels_queued_recovery(monkeypatch):
    c = coordinator()
    recover = AsyncMock(return_value=True)
    monkeypatch.setattr(adapter_recovery, "recover_recorded_source", recover)
    await c._session_lock.acquire()
    c._schedule_recovery()
    await asyncio.sleep(0)
    stopping = asyncio.create_task(c.async_shutdown())
    await asyncio.sleep(0)
    c._session_lock.release()
    await stopping
    recover.assert_not_awaited()
    assert c._stopping
    assert c._recovery_task is None


async def test_shutdown_cancels_running_recovery_and_closes_session(monkeypatch):
    c = coordinator()
    started = asyncio.Event()
    async def recover(*args):
        started.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(adapter_recovery, "recover_recorded_source", recover)
    s = SimpleNamespace(client=object())
    async def close():
        s.client = None
    s.close = AsyncMock(side_effect=close)
    c.session = s
    c._schedule_recovery()
    await started.wait()
    await c.async_shutdown()
    s.close.assert_awaited_once()
    assert c.session is None


@pytest.mark.parametrize("stopping", [False, True])
async def test_disabled_or_unloaded_coordinator_cannot_reset(monkeypatch, stopping):
    c = coordinator()
    c._stopping = stopping
    c.config_entry.data["automatic_adapter_recovery"] = False
    recover = AsyncMock()
    monkeypatch.setattr(adapter_recovery, "recover_recorded_source", recover)
    c._schedule_recovery()
    assert c._recovery_task is None
    assert await c._async_recover_internally() is False
    recover.assert_not_awaited()
