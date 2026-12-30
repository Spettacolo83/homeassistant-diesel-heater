"""Tests for heater service targeting and named adapter recovery."""

from __future__ import annotations

import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError

from custom_components.diesel_heater import (
    SERVICE_RECOVER_BLUETOOTH_SCHEMA,
    _select_service_heaters,
    async_setup,
)
from custom_components.diesel_heater.coordinator import VevorHeaterCoordinator

from . import conftest  # noqa: F401


async def _run_admin_job(job, call):
    """Execute the admin-service HassJob against a mocked Home Assistant."""
    result = job.target(call)
    if hasattr(result, "__await__"):
        return await result
    return result



def _heater(address: str, protocol_mode: int = 4) -> MagicMock:
    coordinator = MagicMock()
    coordinator.__class__ = VevorHeaterCoordinator
    coordinator.address = address
    coordinator.protocol_mode = protocol_mode
    coordinator.async_send_raw_command = AsyncMock(return_value=True)
    return coordinator


def _hass_with_heaters(*heaters: MagicMock) -> MagicMock:
    hass = MagicMock()
    entries = []
    for heater in heaters:
        entry = MagicMock()
        entry.runtime_data = heater
        entries.append(entry)
    hass.config_entries.async_entries.return_value = entries
    return hass


def test_single_heater_can_omit_device_id():
    heater = _heater("AA:BB:CC:DD:EE:FF")
    assert _select_service_heaters(_hass_with_heaters(heater), None) == [heater]


def test_two_heaters_require_device_id():
    hass = _hass_with_heaters(
        _heater("AA:BB:CC:DD:EE:FF"),
        _heater("11:22:33:44:55:66"),
    )
    with pytest.raises(ServiceValidationError):
        _select_service_heaters(hass, None)


def test_full_mac_selects_one_heater():
    first = _heater("AA:BB:CC:DD:EE:FF")
    second = _heater("11:22:33:44:55:66")
    hass = _hass_with_heaters(first, second)
    assert _select_service_heaters(hass, "11:22:33:44:55:66") == [second]


def test_unique_suffix_selects_one_heater():
    first = _heater("AA:BB:CC:DD:EE:FF")
    second = _heater("11:22:33:44:55:66")
    hass = _hass_with_heaters(first, second)
    assert _select_service_heaters(hass, "EE:FF") == [first]


def test_ambiguous_suffix_is_rejected():
    hass = _hass_with_heaters(
        _heater("AA:BB:CC:DD:EE:FF"),
        _heater("11:22:33:44:EE:FF"),
    )
    with pytest.raises(ServiceValidationError):
        _select_service_heaters(hass, "EE:FF")


def test_substring_no_longer_matches_unrelated_heater():
    heater = _heater("AA:BB:CC:DD:EE:FF")
    with pytest.raises(ServiceValidationError):
        _select_service_heaters(_hass_with_heaters(heater), "BB:CC")


def test_timer_targeting_ignores_unsupported_families():
    supported = _heater("AA:BB:CC:DD:EE:FF", protocol_mode=4)
    unsupported = _heater("11:22:33:44:55:66", protocol_mode=1)
    hass = _hass_with_heaters(supported, unsupported)
    assert _select_service_heaters(hass, None, timer_only=True) == [supported]


def test_recover_schema_requires_adapter():
    with pytest.raises(vol.Invalid):
        SERVICE_RECOVER_BLUETOOTH_SCHEMA({})
    assert "adapter" in SERVICE_RECOVER_BLUETOOTH_SCHEMA({"adapter": "hci0"})


@pytest.mark.asyncio
async def test_recover_bluetooth_resets_only_named_adapter():
    hass = MagicMock()
    hass.services.has_service.return_value = False
    hass.async_run_hass_job = _run_admin_job
    hass.async_add_executor_job = AsyncMock()
    handlers = {}

    def capture(domain, service, handler, schema=None, *args, **kwargs):
        handlers[service] = handler

    hass.services.async_register = capture
    await async_setup(hass, {})

    adapters_mgr = MagicMock()
    adapters_mgr.refresh = AsyncMock()
    adapters_mgr.adapters = {
        "hci0": {"address": "AA:AA:AA:AA:AA:AA"},
        "hci1": {"address": "BB:BB:BB:BB:BB:BB"},
    }
    recover_adapter = AsyncMock(return_value=True)
    bt_adapters = types.ModuleType("bluetooth_adapters")
    bt_adapters.get_adapters = MagicMock(return_value=adapters_mgr)
    bt_recovery = types.ModuleType("bluetooth_auto_recovery")
    bt_recovery.recover_adapter = recover_adapter

    call = MagicMock()
    call.data = {"adapter": "hci1"}
    call.context.user_id = None
    with patch.dict(
        sys.modules,
        {
            "bluetooth_adapters": bt_adapters,
            "bluetooth_auto_recovery": bt_recovery,
        },
    ):
        result = await handlers["recover_bluetooth"](call)

    recover_adapter.assert_awaited_once_with(1, "BB:BB:BB:BB:BB:BB", True)
    assert result["adapters"] == [
        {"adapter": "hci1", "mac": "BB:BB:BB:BB:BB:BB", "recovered": True}
    ]


@pytest.mark.asyncio
async def test_recover_bluetooth_rejects_unknown_adapter():
    hass = MagicMock()
    hass.services.has_service.return_value = False
    hass.async_run_hass_job = _run_admin_job
    hass.async_add_executor_job = AsyncMock()
    handlers = {}

    def capture(domain, service, handler, schema=None, *args, **kwargs):
        handlers[service] = handler

    hass.services.async_register = capture
    await async_setup(hass, {})

    adapters_mgr = MagicMock()
    adapters_mgr.refresh = AsyncMock()
    adapters_mgr.adapters = {"hci0": {"address": "AA:AA:AA:AA:AA:AA"}}
    bt_adapters = types.ModuleType("bluetooth_adapters")
    bt_adapters.get_adapters = MagicMock(return_value=adapters_mgr)
    bt_recovery = types.ModuleType("bluetooth_auto_recovery")
    bt_recovery.recover_adapter = AsyncMock(return_value=True)

    call = MagicMock()
    call.data = {"adapter": "hci9"}
    call.context.user_id = None
    with (
        patch.dict(
            sys.modules,
            {
                "bluetooth_adapters": bt_adapters,
                "bluetooth_auto_recovery": bt_recovery,
            },
        ),
        pytest.raises(ServiceValidationError),
    ):
        await handlers["recover_bluetooth"](call)


def test_colon_free_suffix_matches_colonated_mac():
    heater = _heater("A4:C1:37:24:B8:64")
    assert _select_service_heaters(_hass_with_heaters(heater), "B864") == [heater]
