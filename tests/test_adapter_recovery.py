"""Tests for recorded-source Bluetooth recovery."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.diesel_heater.adapter_recovery import (
    claim_recovery,
    connection_source,
    recover_proxy,
    recover_recorded_source,
    resolve_local_hci,
)

from . import conftest  # noqa: F401


def test_connection_source_prefers_backend_details():
    client = SimpleNamespace(
        _backend=SimpleNamespace(
            _ble_device=SimpleNamespace(details={"source": "aa:bb:cc:dd:ee:ff"}),
            _adapter="hci0",
        )
    )
    assert connection_source(client) == "AA:BB:CC:DD:EE:FF"


def test_connection_source_falls_back_to_hci_adapter():
    client = SimpleNamespace(_backend=SimpleNamespace(_adapter="hci1"))
    assert connection_source(client) == "HCI1"


def test_resolve_local_hci_matches_mac_or_name():
    adapters = {
        "hci0": {"address": "AA:AA:AA:AA:AA:AA"},
        "hci1": {"address": "BB:BB:BB:BB:BB:BB"},
    }
    assert resolve_local_hci(adapters, "BB:BB:BB:BB:BB:BB") == (1, "BB:BB:BB:BB:BB:BB")
    assert resolve_local_hci(adapters, "HCI0") == (0, "AA:AA:AA:AA:AA:AA")
    assert resolve_local_hci(adapters, "ESP-PROXY") is None


def test_claim_recovery_shares_cooldown():
    hass = SimpleNamespace(data={})
    assert claim_recovery(hass, "AA:BB:CC:DD:EE:FF") is True
    assert claim_recovery(hass, "AA:BB:CC:DD:EE:FF") is False
    assert claim_recovery(hass, "11:22:33:44:55:66") is True


@pytest.mark.asyncio
async def test_recover_proxy_presses_unique_restart_button():
    hass = MagicMock()
    hass.data = {}
    entry = SimpleNamespace(
        entry_id="proxy",
        runtime_data=SimpleNamespace(device_info=SimpleNamespace(bluetooth_mac_address="11:22:33:44:55:66")),
    )
    hass.config_entries.async_entries.return_value = [entry]
    button = SimpleNamespace(
        domain="button",
        platform="esphome",
        disabled_by=None,
        device_class="restart",
        original_device_class="restart",
        original_icon="mdi:restart",
        entity_id="button.shed_proxy_restart",
    )
    hass.states.get.return_value = SimpleNamespace(state="unknown")
    hass.services.async_call = AsyncMock()

    with (
        patch(
            "custom_components.diesel_heater.adapter_recovery.er.async_get",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.diesel_heater.adapter_recovery.er.async_entries_for_config_entry",
            return_value=[button],
        ),
    ):
        assert await recover_proxy(hass, "11:22:33:44:55:66") is True

    hass.services.async_call.assert_awaited_once_with(
        "button",
        "press",
        {"entity_id": "button.shed_proxy_restart"},
        blocking=True,
    )


@pytest.mark.asyncio
async def test_recover_recorded_source_skips_stale_advertisement():
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_entries.return_value = []
    cleanup = AsyncMock()
    with patch(
        "custom_components.diesel_heater.adapter_recovery.bluetooth.async_last_service_info",
        return_value=None,
    ):
        assert (
            await recover_recorded_source(
                hass,
                MagicMock(),
                "AA:BB:CC:DD:EE:FF",
                "11:22:33:44:55:66",
                2,
                cleanup,
            )
            is False
        )
    cleanup.assert_awaited_once()
