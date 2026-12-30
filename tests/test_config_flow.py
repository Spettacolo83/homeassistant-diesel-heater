"""Tests for Diesel Heater config flow.

Tests cover all flow paths: bluetooth discovery, user selection,
manual MAC entry, and options flow.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.diesel_heater.config_flow import (
    VevorHeaterConfigFlow,
    VevorHeaterOptionsFlowHandler,
)
from custom_components.diesel_heater.const import (
    CONF_AUTO_OFFSET_MAX,
    CONF_BURNOFF_DURATION,
    CONF_BURNOFF_ENABLED,
    CONF_CRONUS_HEATER_MODEL,
    CONF_EXTERNAL_TEMP_SENSOR,
    CONF_HCALORY_VARIANT,
    CONF_NEO_CONTROLLER_TYPE,
    CONF_NEO_PASSWORD,
    CONF_PIN,
    CONF_PRESET_AWAY_TEMP,
    CONF_PRESET_COMFORT_TEMP,
    DEFAULT_PIN,
    DEFAULT_PRESET_AWAY_TEMP,
    DEFAULT_PRESET_COMFORT_TEMP,
    HCALORY_MVP1_SERVICE_UUID,
    HCALORY_MVP2_SERVICE_UUID,
    HEATGENIE_SERVICE_UUID,
    SERVICE_UUID,
)
from custom_components.diesel_heater.hcalory import (
    HcaloryVariant,
    classify_hcalory_manufacturer_data,
)
from tests.conftest import _AbortFlow

CONF_ADDRESS = "address"  # matches homeassistant.const.CONF_ADDRESS stub
MOCK_ADDRESS = "AA:BB:CC:DD:EE:FF"


def _make_ble_discovery(
    address=MOCK_ADDRESS,
    name="BYD-DC32623528D3",
    service_uuids=None,
    manufacturer_data=None,
):
    """Create a mock BluetoothServiceInfoBleak."""
    info = MagicMock()
    info.address = address
    info.name = name
    info.service_uuids = service_uuids if service_uuids is not None else [SERVICE_UUID]
    info.manufacturer_data = manufacturer_data or {}
    return info



VALIDATE_CREDENTIALS = VevorHeaterConfigFlow._validate_credentials

@pytest.fixture(autouse=True)
def successful_connection_probe(monkeypatch):
    monkeypatch.setattr(VevorHeaterConfigFlow, "_validate_credentials", AsyncMock(return_value=True))



class TestHcaloryAdvertisementClassification:
    """Tests that mirror every Hcalory Android-app classification branch."""

    @pytest.mark.parametrize(
        ("payload", "variant"),
        [
            (b"\x06\xbd\x01" + b"\x00" * 11, HcaloryVariant.MVP2),
            (b"\x01\x02" + b"\x00" * 12, HcaloryVariant.MVP1_2),
            (b"\x01\x03" + b"\x00" * 12, HcaloryVariant.MVP1_3),
            (b"\x02\x02" + b"\x00" * 12, HcaloryVariant.MVP2_2),
            (b"\x02\x03" + b"\x00" * 12, HcaloryVariant.MVP2_3),
            (b"\x03\x01" + b"\x00" * 12, HcaloryVariant.MVP3),
            (b"\x03\x02" + b"\x00" * 12, HcaloryVariant.MVP3_2),
            (b"\x03\x03" + b"\x00" * 12, HcaloryVariant.MVP3_3),
        ],
    )
    def test_apk_variant_record_is_classified(self, payload, variant):
        assert classify_hcalory_manufacturer_data({65294: payload}) is variant

    def test_legacy_mvp1_record_is_classified(self):
        # This is the Android app's short ECB... legacy record branch.
        assert classify_hcalory_manufacturer_data(
            {0xB0EC: b"\x00\x00\x00\x00"}
        ) is HcaloryVariant.MVP1

    @pytest.mark.parametrize(
        ("variant", "command_id"),
        [
            (HcaloryVariant.MVP1, bytearray((0x0E, 0x04))),
            (HcaloryVariant.MVP2, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP1_2, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP1_3, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP2_2, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP2_3, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP3, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP3_2, bytearray((0x0A, 0x0A))),
            (HcaloryVariant.MVP3_3, bytearray((0x0A, 0x0A))),
        ],
    )
    def test_each_apk_variant_selects_its_command_family(self, variant, command_id):
        from diesel_heater_ble import ProtocolHcalory
        from custom_components.diesel_heater.hcalory import uses_mvp2_commands

        protocol = ProtocolHcalory()
        protocol.set_mvp_version(uses_mvp2_commands(variant))

        assert protocol.build_command(1, 0, 0)[7:9] == command_id

    async def test_variant_is_discovered_and_persisted(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="",
            service_uuids=[HCALORY_MVP1_SERVICE_UUID],
            manufacturer_data={65294: b"\x01\x02" + b"\x00" * 12},
        )

        result = await flow.async_step_bluetooth(discovery)
        assert result["type"] == "form"

        result = await flow.async_step_confirm(user_input={})
        assert result["data"][CONF_HCALORY_VARIANT] == HcaloryVariant.MVP1_2.value


# ---------------------------------------------------------------------------
# Bluetooth discovery flow
# ---------------------------------------------------------------------------

class TestBluetoothDiscovery:
    """Test async_step_bluetooth → async_step_confirm."""

    async def test_discovery_proceeds_to_confirm(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery()

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"

    async def test_discovery_sets_unique_id(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery()

        await flow.async_step_bluetooth(discovery)

        assert flow._unique_id == MOCK_ADDRESS

    async def test_discovery_already_configured_aborts(self):
        flow = VevorHeaterConfigFlow()
        flow._existing_unique_ids = {MOCK_ADDRESS}
        discovery = _make_ble_discovery()

        with pytest.raises(_AbortFlow, match="already_configured"):
            await flow.async_step_bluetooth(discovery)

    async def test_warm_drive_discovery_requires_exact_app_name(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_bluetooth(
            _make_ble_discovery(name="Air Heater", service_uuids=[])
        )

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"

        result = await flow.async_step_bluetooth(
            _make_ble_discovery(name="Air Heater Pro", service_uuids=[])
        )

        assert result["type"] == "abort"
        assert result["reason"] == "not_supported"

    async def test_heatgenie_discovery_requires_app_identity_and_service(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="C1:12:34:56:FE:78",
            service_uuids=[HEATGENIE_SERVICE_UUID],
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"

    async def test_heatgenie_boygu_identity_requires_service(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name='cab-boygu-controller',
            service_uuids=[HEATGENIE_SERVICE_UUID],
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result['type'] == 'form'
        assert result['step_id'] == 'confirm'

    async def test_heatgenie_boygu_identity_without_service_is_ignored(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name='cab-boygu-controller',
            service_uuids=[SERVICE_UUID],
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result['type'] == 'abort'
        assert result['reason'] == 'not_supported'

    async def test_generic_environmental_sensing_device_is_ignored(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name='WeatherSensor',
            service_uuids=[HEATGENIE_SERVICE_UUID],
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result['type'] == 'abort'
        assert result['reason'] == 'not_supported'

    async def test_heatgenie_like_name_without_service_is_ignored(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="C1:12:34:56:FE:78",
            service_uuids=[SERVICE_UUID],
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "abort"
        assert result["reason"] == "not_supported"

    async def test_discovery_ignores_unknown_device(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Unknown",
            service_uuids=[SERVICE_UUID],
            manufacturer_data={65535: b"\x01\x02"},
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "abort"
        assert result["reason"] == "not_supported"


# ---------------------------------------------------------------------------

    async def test_cronus_discovery_accepts_the_app_name_pattern(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(name="Webasto CRONUS Smart")

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"

    async def test_cronus_discovery_requires_the_app_case_sensitive_pattern(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(name="Webasto cronus Smart")

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "abort"
        assert result["reason"] == "not_supported"
# Confirm step (after bluetooth discovery)
# ---------------------------------------------------------------------------

class TestConfirmStep:
    """Test async_step_confirm."""

    async def test_shows_form_when_no_input(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery()

        result = await flow.async_step_confirm()

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"

    async def test_creates_entry_with_default_pin(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery()

        result = await flow.async_step_confirm(user_input={})

        assert result["type"] == "create_entry"
        assert result["data"][CONF_ADDRESS] == MOCK_ADDRESS
        assert result["data"][CONF_PIN] == DEFAULT_PIN

    async def test_hcalory_discovery_uses_app_default_pin(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery(
            name="Heater5816",
            service_uuids=[HCALORY_MVP2_SERVICE_UUID],
        )

        result = await flow.async_step_confirm(user_input={})

        assert result["type"] == "create_entry"
        assert result["data"][CONF_PIN] == 0

    async def test_hcalory_discovery_preserves_explicit_pin(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery(
            name="Heater5816",
            service_uuids=[HCALORY_MVP2_SERVICE_UUID],
        )

        result = await flow.async_step_confirm(user_input={CONF_PIN: 1234})

        assert result["type"] == "create_entry"
        assert result["data"][CONF_PIN] == 1234

    async def test_warm_drive_discovery_uses_factory_controller_code(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery(
            name="Air Heater",
            manufacturer_data={0xFFFF: b"\x00\x00\x01" + b"\x00" * 11},
        )

        result = await flow.async_step_confirm(user_input={})

        assert result["type"] == "create_entry"
        assert result["data"][CONF_NEO_PASSWORD] == 100000000
        assert result["data"][CONF_NEO_CONTROLLER_TYPE] == "air"

    async def test_warm_drive_discovery_records_water_controller_type(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery(
            name="Air Heater",
            manufacturer_data={0xFFFF: b"\x00\x00\x02" + b"\x00" * 11},
        )

        result = await flow.async_step_confirm(user_input={})

        assert result["type"] == "create_entry"
        assert result["data"][CONF_NEO_CONTROLLER_TYPE] == "water"

    async def test_creates_entry_with_custom_pin(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery()

        result = await flow.async_step_confirm(user_input={CONF_PIN: 5678})

        assert result["type"] == "create_entry"
        assert result["data"][CONF_PIN] == 5678

    async def test_title_uses_last_chars_of_address(self):
        flow = VevorHeaterConfigFlow()
        flow._discovery_info = _make_ble_discovery(address="AA:BB:CC:DD:EE:FF")

        result = await flow.async_step_confirm(user_input={})

        # address[-5:] = "EE:FF" → replace ":" → "EEFF"
        assert "EEFF" in result["title"]


# ---------------------------------------------------------------------------
# User step (manual device selection)
# ---------------------------------------------------------------------------

class TestUserStep:
    """Test async_step_user."""

    async def test_no_devices_redirects_to_manual(self):
        flow = VevorHeaterConfigFlow()

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = []
            result = await flow.async_step_user()

        assert result["type"] == "form"
        assert result["step_id"] == "manual"

    async def test_skips_service_uuid_without_heater_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Unknown",
            service_uuids=[SERVICE_UUID],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["type"] == "form"
        assert result["step_id"] == "manual"
        assert MOCK_ADDRESS not in flow._discovered_devices

    async def test_detects_device_by_byd_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="BYD-DC32623528D3",
            service_uuids=[],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "user"
        assert MOCK_ADDRESS in flow._discovered_devices

    async def test_detects_device_by_bac_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="BAC-123456",
            service_uuids=[],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            await flow.async_step_user()

        assert MOCK_ADDRESS in flow._discovered_devices

    async def test_detects_hc_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="HC-123456",
            service_uuids=[HCALORY_MVP2_SERVICE_UUID],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "user"
        assert MOCK_ADDRESS in flow._discovered_devices

    async def test_detects_airheatercc_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Heater5097",
            service_uuids=[],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "user"
        assert MOCK_ADDRESS in flow._discovered_devices

    async def test_detects_hcalory_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Hcalory5140",
            service_uuids=[],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "user"
        assert MOCK_ADDRESS in flow._discovered_devices

    async def test_detects_lowercase_hcalory_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="hcalory5140",
            service_uuids=[],
            manufacturer_data={},
        )

        result = await flow.async_step_bluetooth(discovery)

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"

    async def test_skips_generic_heater_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Heater 1",
            service_uuids=[SERVICE_UUID],
            manufacturer_data={},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "manual"
        assert MOCK_ADDRESS not in flow._discovered_devices

    async def test_skips_manufacturer_id_without_heater_name(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Unknown",
            service_uuids=[],
            manufacturer_data={65535: b"\x01\x02"},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "manual"
        assert MOCK_ADDRESS not in flow._discovered_devices

    async def test_skips_non_vevor_device(self):
        flow = VevorHeaterConfigFlow()
        discovery = _make_ble_discovery(
            name="Some speaker",
            service_uuids=["0000180a-0000-1000-8000-00805f9b34fb"],
            manufacturer_data={76: b"\x01"},  # Apple
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        assert result["step_id"] == "manual"

    async def test_filters_already_configured_addresses(self):
        flow = VevorHeaterConfigFlow()
        flow._current_ids = {MOCK_ADDRESS}
        discovery = _make_ble_discovery(service_uuids=[SERVICE_UUID])

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [discovery]
            result = await flow.async_step_user()

        # Only device was filtered → falls through to manual
        assert result["step_id"] == "manual"

    async def test_skips_already_discovered_devices(self):
        """Test that devices already discovered in this flow are skipped."""
        flow = VevorHeaterConfigFlow()
        # Pre-populate _discovered_devices with a mock discovery info
        existing_discovery = _make_ble_discovery(service_uuids=[SERVICE_UUID])
        flow._discovered_devices = {MOCK_ADDRESS: existing_discovery}
        # Create a new discovery with the same address
        new_discovery = _make_ble_discovery(service_uuids=[SERVICE_UUID])

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [new_discovery]
            result = await flow.async_step_user()

        # Device was already discovered → shows form with existing device
        assert result["step_id"] == "user"
        # The device should still be in _discovered_devices (not added again)
        assert len(flow._discovered_devices) == 1

    async def test_select_warm_drive_device_uses_confirm_step_default(self):
        """A selected Warm Drive device must retain the factory controller-code default."""
        flow = VevorHeaterConfigFlow()
        flow._discovered_devices[MOCK_ADDRESS] = _make_ble_discovery(name="Air Heater")

        result = await flow.async_step_user(user_input={CONF_ADDRESS: MOCK_ADDRESS})

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"
        result = await flow.async_step_confirm(user_input={})
        assert result["data"][CONF_NEO_PASSWORD] == 100000000


    async def test_discovered_device_keeps_picker_credentials(self):
        flow = VevorHeaterConfigFlow()
        flow._discovered_devices[MOCK_ADDRESS] = _make_ble_discovery(name="Air Heater")

        form = await flow.async_step_user(
            {CONF_ADDRESS: MOCK_ADDRESS, CONF_PIN: 0, CONF_NEO_PASSWORD: 12345678}
        )
        assert form["step_id"] == "confirm"
        entry = await flow.async_step_confirm({})
        assert CONF_PIN not in entry["data"]
        assert entry["data"][CONF_NEO_PASSWORD] == 12345678

    async def test_discovered_device_uses_its_pin_default_if_picker_omits_pin(self):
        flow = VevorHeaterConfigFlow()
        flow._discovered_devices[MOCK_ADDRESS] = _make_ble_discovery(
            name="Heater5816", service_uuids=[HCALORY_MVP2_SERVICE_UUID]
        )
        await flow.async_step_user({CONF_ADDRESS: MOCK_ADDRESS})
        entry = await flow.async_step_confirm({})
        assert entry["data"][CONF_PIN] == 0

    async def test_select_device_creates_entry(self):
        flow = VevorHeaterConfigFlow()
        flow._discovered_devices[MOCK_ADDRESS] = _make_ble_discovery()

        result = await flow.async_step_user(
            user_input={CONF_ADDRESS: MOCK_ADDRESS, CONF_PIN: DEFAULT_PIN}
        )

        assert result["type"] == "form"
        assert result["step_id"] == "confirm"
        entry = await flow.async_step_confirm({CONF_PIN: DEFAULT_PIN})
        assert entry["type"] == "create_entry"
        assert entry["data"][CONF_ADDRESS] == MOCK_ADDRESS
        assert entry["data"][CONF_PIN] == DEFAULT_PIN

    async def test_select_device_default_pin(self):
        flow = VevorHeaterConfigFlow()
        flow._discovered_devices[MOCK_ADDRESS] = _make_ble_discovery()

        result = await flow.async_step_user(
            user_input={CONF_ADDRESS: MOCK_ADDRESS}
        )

        assert result["step_id"] == "confirm"
        entry = await flow.async_step_confirm({})
        assert entry["data"][CONF_PIN] == DEFAULT_PIN

    async def test_select_device_already_configured_aborts(self):
        flow = VevorHeaterConfigFlow()
        flow._existing_unique_ids = {MOCK_ADDRESS}

        with pytest.raises(_AbortFlow, match="already_configured"):
            await flow.async_step_user(
                user_input={CONF_ADDRESS: MOCK_ADDRESS}
            )

    async def test_shows_multiple_devices(self):
        flow = VevorHeaterConfigFlow()
        d1 = _make_ble_discovery(
            address="11:22:33:44:55:66",
            name="BYD-123456",
            service_uuids=[SERVICE_UUID],
        )
        d2 = _make_ble_discovery(
            address="77:88:99:AA:BB:CC",
            name="HC-123456",
            manufacturer_data={65535: b"\x00"},
        )

        with patch(
            "custom_components.diesel_heater.config_flow.bluetooth"
        ) as mock_bt:
            mock_bt.async_discovered_service_info.return_value = [d1, d2]
            result = await flow.async_step_user()

        assert result["step_id"] == "user"
        assert len(flow._discovered_devices) == 2


# ---------------------------------------------------------------------------
# Manual MAC entry
# ---------------------------------------------------------------------------

class TestManualStep:
    """Test async_step_manual."""

    async def test_shows_form_when_no_input(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual()

        assert result["type"] == "form"
        assert result["step_id"] == "manual"

    async def test_valid_mac_creates_entry(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "aa:bb:cc:dd:ee:ff", CONF_PIN: DEFAULT_PIN}
        )

        assert result["type"] == "create_entry"
        assert result["data"][CONF_ADDRESS] == "AA:BB:CC:DD:EE:FF"
        assert result["data"][CONF_PIN] == DEFAULT_PIN

    async def test_mac_uppercased(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "aa:bb:cc:dd:ee:ff"}
        )

        assert result["data"][CONF_ADDRESS] == "AA:BB:CC:DD:EE:FF"

    async def test_mac_with_hyphens_accepted(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "AA-BB-CC-DD-EE-FF"}
        )

        assert result["type"] == "create_entry"
        assert result["data"][CONF_ADDRESS] == "AA:BB:CC:DD:EE:FF"

    async def test_invalid_mac_shows_error(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "not-a-mac"}
        )

        assert result["type"] == "form"
        assert result["step_id"] == "manual"
        assert result["errors"][CONF_ADDRESS] == "invalid_mac"

    async def test_short_mac_shows_error(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "AA:BB:CC"}
        )

        assert result["errors"][CONF_ADDRESS] == "invalid_mac"

    async def test_mac_without_separators_shows_error(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "AABBCCDDEEFF"}
        )

        assert result["errors"][CONF_ADDRESS] == "invalid_mac"

    async def test_already_configured_aborts(self):
        flow = VevorHeaterConfigFlow()
        flow._existing_unique_ids = {"AA:BB:CC:DD:EE:FF"}

        with pytest.raises(_AbortFlow, match="already_configured"):
            await flow.async_step_manual(
                user_input={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF"}
            )

    async def test_title_format(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF"}
        )

        assert "EEFF" in result["title"]

    async def test_default_pin_when_not_provided(self):
        flow = VevorHeaterConfigFlow()

        result = await flow.async_step_manual(
            user_input={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF"}
        )

        assert result["data"][CONF_PIN] == DEFAULT_PIN


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------

class TestGetOptionsFlow:
    """Test async_get_options_flow static method."""

    def test_returns_options_handler(self):
        handler = VevorHeaterConfigFlow.async_get_options_flow(MagicMock())
        assert isinstance(handler, VevorHeaterOptionsFlowHandler)


class TestOptionsFlow:
    """Test VevorHeaterOptionsFlowHandler.async_step_init."""

    def _create_flow(self, data=None):
        """Create an options flow with a mock config entry."""
        flow = VevorHeaterOptionsFlowHandler()
        entry = MagicMock()
        entry.data = data if data is not None else {
            CONF_ADDRESS: MOCK_ADDRESS,
            CONF_PIN: DEFAULT_PIN,
        }
        entry.runtime_data.protocol_mode = 4
        entry.runtime_data.is_dz06_neo = False
        flow._config_entry = entry
        return flow

    async def test_shows_form_when_no_input(self):
        flow = self._create_flow()

        result = await flow.async_step_init()

        assert result["type"] == "form"
        assert result["step_id"] == "init"

    async def test_schema_has_cronus_heater_model_field(self):
        flow = self._create_flow()
        flow._config_entry.runtime_data.protocol_mode = 9

        result = await flow.async_step_init()

        schema_keys = {
            key.schema for key in result["data_schema"].schema.keys()
            if hasattr(key, "schema")
        }
        assert CONF_CRONUS_HEATER_MODEL in schema_keys

    async def test_schema_has_pin_field(self):
        flow = self._create_flow()

        result = await flow.async_step_init()

        schema_keys = {
            k.schema for k in result["data_schema"].schema.keys()
            if hasattr(k, "schema")
        }
        assert "connection_settings" in schema_keys
        assert CONF_PIN not in schema_keys

    async def test_schema_has_preset_fields(self):
        flow = self._create_flow()

        result = await flow.async_step_init()

        schema_keys = {
            k.schema for k in result["data_schema"].schema.keys()
            if hasattr(k, "schema")
        }
        assert CONF_PRESET_AWAY_TEMP in schema_keys
        assert CONF_PRESET_COMFORT_TEMP in schema_keys

    async def test_schema_has_external_sensor_field(self):
        flow = self._create_flow()

        result = await flow.async_step_init()

        schema_keys = {
            k.schema for k in result["data_schema"].schema.keys()
            if hasattr(k, "schema")
        }
        assert CONF_EXTERNAL_TEMP_SENSOR in schema_keys

    async def test_auto_offset_hidden_without_external_sensor(self):
        flow = self._create_flow()

        result = await flow.async_step_init()

        schema_keys = {
            k.schema for k in result["data_schema"].schema.keys()
            if hasattr(k, "schema")
        }
        assert CONF_AUTO_OFFSET_MAX not in schema_keys

    async def test_auto_offset_shown_with_external_sensor(self):
        flow = self._create_flow(data={
            CONF_ADDRESS: MOCK_ADDRESS,
            CONF_PIN: DEFAULT_PIN,
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.outside_temp",
        })

        result = await flow.async_step_init()

        schema_keys = {
            k.schema for k in result["data_schema"].schema.keys()
            if hasattr(k, "schema")
        }
        assert CONF_AUTO_OFFSET_MAX in schema_keys

    async def test_updates_pin(self):
        flow = self._create_flow()

        result = await flow.async_step_init(user_input={
            CONF_PIN: 9999,
            CONF_PRESET_AWAY_TEMP: DEFAULT_PRESET_AWAY_TEMP,
            CONF_PRESET_COMFORT_TEMP: DEFAULT_PRESET_COMFORT_TEMP,
        })

        assert result["type"] == "create_entry"
        call_kwargs = flow.hass.config_entries.async_update_entry.call_args
        new_data = call_kwargs[1]["data"]
        assert new_data[CONF_PIN] == 9999

    async def test_updates_preset_temperatures(self):
        flow = self._create_flow()

        result = await flow.async_step_init(user_input={
            CONF_PIN: DEFAULT_PIN,
            CONF_PRESET_AWAY_TEMP: 10,
            CONF_PRESET_COMFORT_TEMP: 25,
        })

        assert result["type"] == "create_entry"
        call_kwargs = flow.hass.config_entries.async_update_entry.call_args
        new_data = call_kwargs[1]["data"]
        assert new_data[CONF_PRESET_AWAY_TEMP] == 10
        assert new_data[CONF_PRESET_COMFORT_TEMP] == 25

    async def test_sets_external_sensor(self):
        flow = self._create_flow()

        result = await flow.async_step_init(user_input={
            CONF_PIN: DEFAULT_PIN,
            CONF_PRESET_AWAY_TEMP: DEFAULT_PRESET_AWAY_TEMP,
            CONF_PRESET_COMFORT_TEMP: DEFAULT_PRESET_COMFORT_TEMP,
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.outside_temp",
        })

        assert result["type"] == "create_entry"
        call_kwargs = flow.hass.config_entries.async_update_entry.call_args
        new_data = call_kwargs[1]["data"]
        assert new_data[CONF_EXTERNAL_TEMP_SENSOR] == "sensor.outside_temp"

    async def test_clears_external_sensor(self):
        flow = self._create_flow(data={
            CONF_ADDRESS: MOCK_ADDRESS,
            CONF_PIN: DEFAULT_PIN,
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.outside_temp",
        })

        result = await flow.async_step_init(user_input={
            CONF_PIN: DEFAULT_PIN,
            CONF_PRESET_AWAY_TEMP: DEFAULT_PRESET_AWAY_TEMP,
            CONF_PRESET_COMFORT_TEMP: DEFAULT_PRESET_COMFORT_TEMP,
            # No external sensor → cleared
        })

        assert result["type"] == "create_entry"
        call_kwargs = flow.hass.config_entries.async_update_entry.call_args
        new_data = call_kwargs[1]["data"]
        assert CONF_EXTERNAL_TEMP_SENSOR not in new_data

    async def test_clears_external_sensor_when_none(self):
        flow = self._create_flow(data={
            CONF_ADDRESS: MOCK_ADDRESS,
            CONF_PIN: DEFAULT_PIN,
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.outside_temp",
        })

        result = await flow.async_step_init(user_input={
            CONF_PIN: DEFAULT_PIN,
            CONF_PRESET_AWAY_TEMP: DEFAULT_PRESET_AWAY_TEMP,
            CONF_PRESET_COMFORT_TEMP: DEFAULT_PRESET_COMFORT_TEMP,
            CONF_EXTERNAL_TEMP_SENSOR: None,
        })

        assert result["type"] == "create_entry"
        call_kwargs = flow.hass.config_entries.async_update_entry.call_args
        new_data = call_kwargs[1]["data"]
        assert CONF_EXTERNAL_TEMP_SENSOR not in new_data

    async def test_preserves_existing_data(self):
        """Options update should preserve data keys not in user_input, including entity-persisted burn-off settings."""
        flow = self._create_flow(data={
            CONF_ADDRESS: MOCK_ADDRESS,
            CONF_PIN: DEFAULT_PIN,
            CONF_BURNOFF_ENABLED: False,
            CONF_BURNOFF_DURATION: 15,
        })

        await flow.async_step_init(user_input={
            CONF_PIN: 5678,
            CONF_PRESET_AWAY_TEMP: DEFAULT_PRESET_AWAY_TEMP,
            CONF_PRESET_COMFORT_TEMP: DEFAULT_PRESET_COMFORT_TEMP,
        })

        call_kwargs = flow.hass.config_entries.async_update_entry.call_args
        new_data = call_kwargs[1]["data"]
        # Address should still be there (from original data)
        assert new_data[CONF_ADDRESS] == MOCK_ADDRESS
        assert new_data[CONF_BURNOFF_ENABLED] is False
        assert new_data[CONF_BURNOFF_DURATION] == 15


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "credential"),
    [("BYD-9342", CONF_PIN), ("Air Heater", CONF_NEO_PASSWORD)],
)
async def test_discovery_only_offers_its_protocol_credential(name, credential):
    flow = VevorHeaterConfigFlow()
    flow._discovery_info = MagicMock(name=name)
    flow._discovery_info.name = name
    flow._discovery_info.manufacturer_data = {}
    flow._discovery_info.service_data = {}
    flow._discovery_info.service_uuids = []
    flow._discovery_info.address = MOCK_ADDRESS
    result = await flow.async_step_confirm()
    assert {str(key) for key in result["data_schema"].schema} == {credential}
    flow._validate_credentials = AsyncMock(return_value=False)
    retry = await flow.async_step_confirm({})
    assert {str(key) for key in retry["data_schema"].schema} == {credential}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [True, False])
async def test_credential_probe_requires_native_reply_and_always_disconnects(status):
    from types import SimpleNamespace

    flow = VevorHeaterConfigFlow()
    flow.hass = MagicMock()
    device = SimpleNamespace(address=MOCK_ADDRESS)
    coordinator = MagicMock()
    coordinator._ensure_connected_with_timeout = AsyncMock()
    coordinator._send_command = AsyncMock(return_value=status)
    coordinator.async_shutdown = AsyncMock()
    with (
        patch(
            "custom_components.diesel_heater.config_flow.bluetooth.async_ble_device_from_address",
            return_value=device,
        ),
        patch("custom_components.diesel_heater.config_flow.config_entries.ConfigEntry"),
        patch("custom_components.diesel_heater.coordinator.VevorHeaterCoordinator", return_value=coordinator),
    ):
        assert await VALIDATE_CREDENTIALS(flow, {CONF_ADDRESS: MOCK_ADDRESS}) is status
    coordinator._send_command.assert_awaited_once_with(1, 0)
    coordinator.async_shutdown.assert_awaited_once()
    assert coordinator._configuration_probe is True


@pytest.mark.asyncio
async def test_connection_section_saves_only_applicable_credentials():
    flow = VevorHeaterOptionsFlowHandler()
    flow._config_entry = MagicMock()
    flow._config_entry.data = {CONF_ADDRESS: MOCK_ADDRESS, CONF_PIN: DEFAULT_PIN}
    flow._config_entry.runtime_data.protocol_mode = 4
    flow._config_entry.runtime_data.is_dz06_neo = False
    await flow.async_step_init({"connection_settings": {CONF_PIN: 4321, CONF_NEO_PASSWORD: 12345678}})
    data = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert data[CONF_PIN] == 4321
    assert CONF_NEO_PASSWORD not in data


@pytest.mark.asyncio
async def test_credential_probe_cleans_up_failed_connection():
    from types import SimpleNamespace

    flow = VevorHeaterConfigFlow()
    flow.hass = MagicMock()
    coordinator = MagicMock()
    coordinator._ensure_connected_with_timeout = AsyncMock(side_effect=TimeoutError)
    coordinator._send_command = AsyncMock()
    coordinator.async_shutdown = AsyncMock()
    with (
        patch("custom_components.diesel_heater.config_flow.bluetooth.async_ble_device_from_address",
              return_value=SimpleNamespace(address=MOCK_ADDRESS)),
        patch("custom_components.diesel_heater.config_flow.config_entries.ConfigEntry"),
        patch("custom_components.diesel_heater.coordinator.VevorHeaterCoordinator", return_value=coordinator),
    ):
        assert not await VALIDATE_CREDENTIALS(flow, {CONF_ADDRESS: MOCK_ADDRESS})
    coordinator._send_command.assert_not_awaited()
    coordinator.async_shutdown.assert_awaited_once()


@pytest.mark.asyncio
async def test_user_step_does_not_create_unvalidated_entry():
    flow = VevorHeaterConfigFlow()
    flow.hass = MagicMock()
    flow.context = {}
    with patch(
        "custom_components.diesel_heater.config_flow.bluetooth"
    ) as mock_bt:
        mock_bt.async_last_service_info.return_value = None
        result = await flow.async_step_user({CONF_ADDRESS: MOCK_ADDRESS})
    assert result["type"] == "form"
    assert result["step_id"] == "manual"
