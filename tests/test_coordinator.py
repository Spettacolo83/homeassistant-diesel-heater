"""Tests for Diesel Heater Coordinator.

Tests the coordinator logic without requiring actual BLE connections.
Focuses on data processing, fuel/runtime tracking, and protocol handling.
"""
from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from bleak.exc import BleakError

# Import stubs first
from . import conftest  # noqa: F401

# Now we can import the coordinator
from custom_components.diesel_heater.burnoff import BurnoffController, BurnoffPhase
from custom_components.diesel_heater.coordinator import UpdateFailed, VevorHeaterCoordinator
from custom_components.diesel_heater.hcalory import HcaloryVariant
from custom_components.diesel_heater.const import (
    ABBA_MAX_LEVEL,
    CONF_CRONUS_HEATER_MODEL,
    CONF_FORCE_TEMP_UNIT,
    CRONUS_FUEL_PROFILES,
    FORCE_TEMP_UNIT_CELSIUS,
    FUEL_CONSUMPTION_TABLE,
    MAX_LEVEL,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_MODE_VENTILATION,
    RUNNING_STATE_OFF,
    RUNNING_STATE_ON,
    RUNNING_STEP_COOLDOWN,
    RUNNING_STEP_IGNITION,
    RUNNING_STEP_RUNNING,
    RUNNING_STEP_SELF_TEST,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
    STORAGE_KEY_TOTAL_FUEL,
    STORAGE_KEY_DAILY_FUEL,
    STORAGE_KEY_DAILY_DATE,
    STORAGE_KEY_DAILY_HISTORY,
    STORAGE_KEY_TOTAL_RUNTIME,
    STORAGE_KEY_DAILY_RUNTIME,
    STORAGE_KEY_DAILY_RUNTIME_DATE,
    STORAGE_KEY_DAILY_RUNTIME_HISTORY,
    STORAGE_KEY_FUEL_SINCE_RESET,
    STORAGE_KEY_TANK_CAPACITY,
    STORAGE_KEY_LAST_REFUELED,
    STORAGE_KEY_AUTO_OFFSET_ENABLED,
    STORAGE_KEY_BURNOFF,
    STORAGE_KEY_BURNOFF_ACCUMULATOR,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_HCALORY,
    CONF_BURNOFF_AFTER_CYCLES,
    CONF_BURNOFF_AFTER_HOURS,
    CONF_BURNOFF_DURATION,
    CONF_BURNOFF_ENABLED,
)


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

def create_mock_coordinator() -> VevorHeaterCoordinator:
    """Create a mock coordinator for testing without calling __init__."""
    from diesel_heater_ble import (
        ProtocolAA55, ProtocolAA66, ProtocolAA55Encrypted,
        ProtocolAA66Encrypted, ProtocolABBA, ProtocolCBFF, ProtocolCronus,
        ProtocolHeatGenie,
    )

    hass = MagicMock()
    hass.loop = asyncio.new_event_loop()
    hass.async_create_background_task = MagicMock(
        side_effect=lambda coro, name=None, eager_start=True: asyncio.create_task(coro)
    )

    def create_task(coro, name=None, eager_start=False):
        """Schedule in async tests and close intentionally skipped sync work."""
        try:
            return asyncio.get_running_loop().create_task(coro, name=name)
        except RuntimeError:
            coro.close()
            return MagicMock()

    hass.async_create_task = MagicMock(side_effect=create_task)
    entry = MagicMock()
    entry.data = {"address": "AA:BB:CC:DD:EE:FF"}
    entry.options = {}
    entry.entry_id = "test_entry"

    ble_device = MagicMock()
    ble_device.address = "AA:BB:CC:DD:EE:FF"

    # Create coordinator without calling __init__ using object.__new__
    coordinator = object.__new__(VevorHeaterCoordinator)
    coordinator._stopping = False
    coordinator._background_tasks = set()
    from custom_components.diesel_heater.ble_operation import BleOperationLock
    coordinator._ble_operation_lock = BleOperationLock()
    coordinator._ble_refresh_pending = False
    coordinator._release_between_polls = False

    # Set up minimum required attributes
    coordinator.hass = hass
    coordinator.config_entry = entry
    coordinator._address = "AA:BB:CC:DD:EE:FF"
    coordinator._heater_id = "EE:FF"
    coordinator._logger = MagicMock()
    coordinator._store = MagicMock()
    coordinator._store.async_save = AsyncMock()
    coordinator._protocol = None
    coordinator._protocol_mode = 0
    coordinator._passkey = 1234
    coordinator._hcalory_auth_response = None
    coordinator._legacy_fff0_candidate = False
    coordinator._hcalory_last_set_temp = None
    coordinator._hcalory_last_set_level = None

    # Protocol handlers dict (mode -> protocol instance)
    coordinator._protocols = {
        1: ProtocolAA55(),
        2: ProtocolAA55Encrypted(),
        3: ProtocolAA66(),
        4: ProtocolAA66Encrypted(),
        5: ProtocolABBA(),
        6: ProtocolCBFF(),
        8: ProtocolHeatGenie(),
        9: ProtocolCronus(),
    }

    # Data dict
    coordinator.data = {
        "connected": False,
        "running_state": 0,
        "running_step": 0,
        "running_mode": 0,
        "set_level": 1,
        "set_temp": 22,
        "cab_temperature": 20.0,
        "case_temperature": 50,
        "supply_voltage": 12.5,
        "error_code": 0,
        "altitude": 0,
        "hourly_fuel_consumption": 0.0,
        "daily_fuel_consumed": 0.0,
        "total_fuel_consumed": 0.0,
        "fuel_remaining": None,
        "fuel_consumed_since_reset": 0.0,
        "tank_capacity": 5,
        "daily_runtime_hours": 0.0,
        "total_runtime_hours": 0.0,
        "daily_fuel_history": {},
        "daily_runtime_history": {},
    }

    # Fuel tracking state (correct attribute names)
    coordinator._daily_fuel_consumed = 0.0
    coordinator._total_fuel_consumed = 0.0
    coordinator._daily_fuel_history = {}
    coordinator._fuel_consumed_since_reset = 0.0
    coordinator._last_reset_date = datetime.now().strftime("%Y-%m-%d")

    # Runtime tracking state (correct attribute names)
    coordinator._daily_runtime_seconds = 0.0
    coordinator._total_runtime_seconds = 0.0
    coordinator._daily_runtime_history = {}
    coordinator._last_runtime_reset_date = datetime.now().strftime("%Y-%m-%d")

    # Connection state
    coordinator.update_interval = timedelta(seconds=15)
    coordinator._last_update_time = None
    coordinator._last_airheaterble_write = None
    coordinator._command_lock = asyncio.Lock()
    coordinator._warm_drive_config_lock = asyncio.Lock()
    coordinator._neo_poll_native = None
    coordinator._last_save_time = 0.0
    coordinator._last_valid_data = {}
    coordinator._consecutive_failures = 0
    coordinator._max_stale_cycles = 3
    coordinator._last_internal_recovery_at = 0.0
    coordinator._internal_recovery_threshold = 2
    coordinator._internal_recovery_cooldown_s = 60.0
    coordinator._is_abba_device = False
    coordinator._is_hcalory_device = False
    coordinator._hcalory_mvp2_device = False
    coordinator._hcalory_variant = None
    coordinator._is_heatgenie_device = False
    coordinator._heatgenie_write_char = None
    coordinator._v21_handshake_sent = False
    coordinator._v21_handshake_event = asyncio.Event()
    coordinator._v21_handshake_authenticated = None
    coordinator._feaa_command_lock = asyncio.Lock()
    coordinator._heatgenie_status_event = asyncio.Event()
    coordinator._heatgenie_command_lock = asyncio.Lock()
    coordinator._heatgenie_last_status_at = 0.0
    coordinator._heatgenie_pending_button = None
    coordinator._heatgenie_acknowledged_button = None
    coordinator._time_synced_this_connection = False
    coordinator._time_synced_this_session = False
    coordinator._hcalory_write_char = None
    coordinator._connection_attempts = 0
    coordinator._last_connection_attempt = 0.0
    coordinator._client = None
    coordinator._ble_device = ble_device
    coordinator._characteristic = None
    coordinator._active_char_uuid = None
    coordinator._abba_write_char = None
    coordinator._notification_data = None
    coordinator._is_cronus_device = False
    coordinator._cronus_write_char = None
    coordinator._cronus_records = {}
    coordinator._cronus_pending_id = None
    coordinator._cronus_pending_write_id = None
    coordinator._cronus_write_succeeded = False
    coordinator._cronus_pending_data = bytearray()
    coordinator._cronus_expected_length = 0
    coordinator._cronus_response_event = asyncio.Event()
    coordinator._cronus_write_event = asyncio.Event()
    coordinator._cronus_transaction_lock = asyncio.Lock()

    # Volatile fields for clear/restore/save
    coordinator._VOLATILE_FIELDS = VevorHeaterCoordinator._VOLATILE_FIELDS

    # Auto offset related
    coordinator._auto_offset_unsub = None
    coordinator._auto_offset_enabled = False
    coordinator._external_temp_sensor = None
    coordinator._auto_offset_max = 5
    coordinator._heater_uses_fahrenheit = False
    coordinator._aa66_uses_fahrenheit_display = False
    coordinator._force_temp_unit = "auto"

    # Add address property (used by statistics import)
    coordinator.address = "AA:BB:CC:DD:EE:FF"

    # Add async_set_updated_data method (from DataUpdateCoordinator parent)
    coordinator.async_set_updated_data = MagicMock()
    coordinator.async_update_listeners = MagicMock()
    coordinator.async_request_refresh = AsyncMock()

    # Max-power burn-off (normally constructed in __init__; seeds entity fields)
    coordinator._burnoff = BurnoffController(coordinator)

    return coordinator


# ---------------------------------------------------------------------------
# AA66 encrypted temperature-unit override tests
# ---------------------------------------------------------------------------

class TestAA66TemperatureUnitOverride:
    """Tests AA66 temperature-unit override wiring."""

    def test_coordinator_configures_aa66_before_parsing(self):
        hass = MagicMock()
        ble_device = MagicMock()
        ble_device.address = "AA:BB:CC:DD:EE:FF"
        entry = MagicMock()
        entry.data = {
            "address": ble_device.address,
            CONF_FORCE_TEMP_UNIT: FORCE_TEMP_UNIT_CELSIUS,
        }

        coordinator = VevorHeaterCoordinator(hass, ble_device, entry)

        assert coordinator._protocols[4]._temperature_unit_override == 0
        assert coordinator._time_synced_this_session is False


# ---------------------------------------------------------------------------
# Fuel consumption calculation tests
# ---------------------------------------------------------------------------

class TestFuelConsumption:
    """Tests for fuel consumption calculations."""

    def test_calculate_fuel_consumption_level_1(self):
        """Test fuel consumption at level 1."""
        coordinator = create_mock_coordinator()
        coordinator.data["set_level"] = 1
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        # 1 hour = 3600 seconds
        consumption = coordinator._calculate_fuel_consumption(3600)

        # Level 1 consumption from table
        expected = FUEL_CONSUMPTION_TABLE.get(1, 0.1)
        assert abs(consumption - expected) < 0.001

    def test_calculate_fuel_consumption_level_10(self):
        """Test fuel consumption at maximum level."""
        coordinator = create_mock_coordinator()
        coordinator.data["set_level"] = 10
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        consumption = coordinator._calculate_fuel_consumption(3600)
        expected = FUEL_CONSUMPTION_TABLE.get(10, 0.5)
        assert abs(consumption - expected) < 0.001

    def test_calculate_fuel_consumption_fractional_hour(self):
        """Test fuel consumption for partial hour."""
        coordinator = create_mock_coordinator()
        coordinator.data["set_level"] = 5
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        # 30 minutes = 1800 seconds
        consumption = coordinator._calculate_fuel_consumption(1800)
        expected = FUEL_CONSUMPTION_TABLE.get(5, 0.25) / 2
        assert abs(consumption - expected) < 0.001

    def test_calculate_fuel_consumption_zero_time(self):
        """Test fuel consumption with zero elapsed time."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        consumption = coordinator._calculate_fuel_consumption(0)
        assert consumption == 0.0

    def test_calculate_fuel_consumption_when_not_running(self):
        """Test fuel consumption returns 0 when heater not running."""
        coordinator = create_mock_coordinator()
        coordinator.data["set_level"] = 10
        coordinator.data["running_step"] = 0  # Standby

        consumption = coordinator._calculate_fuel_consumption(3600)
        assert consumption == 0.0


class TestCronusFuelProfiles:
    """Tests for documented Webasto Cronus fuel-estimate profiles."""

    @staticmethod
    def _cronus_coordinator(profile: str, controller_type: str, mode: str):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator.config_entry.data[CONF_CRONUS_HEATER_MODEL] = profile
        coordinator.data.update(
            cronus_controller_type=controller_type,
            cronus_mode=mode,
            running_state=1,
            running_step=0,
        )
        return coordinator

    def test_air_boost_uses_selected_model_rate(self):
        coordinator = self._cronus_coordinator(
            "air_top_evo_55_diesel", "air", "boost"
        )

        assert coordinator._calculate_fuel_consumption(3600) == CRONUS_FUEL_PROFILES[
            "air_top_evo_55_diesel"
        ]["boost"]

    def test_air_ventilation_uses_no_fuel(self):
        coordinator = self._cronus_coordinator(
            "air_top_evo_40_diesel", "air", "ventilation"
        )

        assert coordinator._calculate_fuel_consumption(3600) == 0.0
        coordinator._update_fuel_tracking(3600)
        assert coordinator.data["hourly_fuel_consumption"] == 0.0

    def test_water_heating_uses_water_model_rate(self):
        coordinator = self._cronus_coordinator(
            "thermo_top_evo_5_diesel", "water", "heating"
        )

        assert coordinator._calculate_fuel_consumption(3600) == CRONUS_FUEL_PROFILES[
            "thermo_top_evo_5_diesel"
        ]["heating"]

    def test_mismatched_profile_disables_estimate(self):
        coordinator = self._cronus_coordinator(
            "air_top_evo_40_diesel", "water", "heating"
        )

        assert coordinator.has_cronus_fuel_estimate is False
        assert coordinator._calculate_fuel_consumption(3600) == 0.0

    def test_cronus_active_state_counts_runtime(self):
        coordinator = self._cronus_coordinator(
            "thermo_top_evo_4_diesel", "water", "heating"
        )

        coordinator._update_runtime_tracking(3600)

        assert coordinator.data["daily_runtime_hours"] == 1.0
        assert coordinator.data["total_runtime_hours"] == 1.0


class TestFuelTracking:
    """Tests for fuel tracking logic."""

    def test_update_fuel_tracking_when_running(self):
        """Test fuel tracking updates when heater is running."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["set_level"] = 5

        initial_daily = coordinator._daily_fuel_consumed
        initial_total = coordinator._total_fuel_consumed

        coordinator._update_fuel_tracking(3600)  # 1 hour

        expected = FUEL_CONSUMPTION_TABLE.get(5, 0.25)
        assert coordinator._daily_fuel_consumed > initial_daily
        assert coordinator._total_fuel_consumed > initial_total
        assert abs(coordinator._daily_fuel_consumed - expected) < 0.01

    def test_update_fuel_tracking_when_not_running(self):
        """Test fuel tracking doesn't update when heater is off."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = 0  # Standby

        initial_daily = coordinator._daily_fuel_consumed
        initial_total = coordinator._total_fuel_consumed

        coordinator._update_fuel_tracking(3600)

        assert coordinator._daily_fuel_consumed == initial_daily
        assert coordinator._total_fuel_consumed == initial_total

    def test_update_fuel_remaining(self):
        """Test fuel remaining calculation."""
        coordinator = create_mock_coordinator()
        coordinator.data["tank_capacity"] = 10
        coordinator._fuel_consumed_since_reset = 3.5

        coordinator._update_fuel_remaining()

        assert coordinator.data["fuel_remaining"] == 6.5

    def test_update_fuel_remaining_negative_clamped(self):
        """Test fuel remaining is clamped to zero."""
        coordinator = create_mock_coordinator()
        coordinator.data["tank_capacity"] = 5
        coordinator._fuel_consumed_since_reset = 10.0

        coordinator._update_fuel_remaining()

        assert coordinator.data["fuel_remaining"] == 0.0


# ---------------------------------------------------------------------------
# Runtime tracking tests
# ---------------------------------------------------------------------------

class TestRuntimeTracking:
    """Tests for runtime tracking logic."""

    def test_update_runtime_when_running(self):
        """Test runtime updates when heater is running."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        initial_daily = coordinator._daily_runtime_seconds
        initial_total = coordinator._total_runtime_seconds

        coordinator._update_runtime_tracking(3600)  # 1 hour

        # Runtime is tracked in seconds internally
        assert coordinator._daily_runtime_seconds == initial_daily + 3600
        assert coordinator._total_runtime_seconds == initial_total + 3600

    def test_update_runtime_when_not_running(self):
        """Test runtime doesn't update when heater is off."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = 0

        initial_daily = coordinator._daily_runtime_seconds

        coordinator._update_runtime_tracking(3600)

        assert coordinator._daily_runtime_seconds == initial_daily


# ---------------------------------------------------------------------------
# Data management tests
# ---------------------------------------------------------------------------

class TestDataManagement:
    """Tests for data clearing, saving, and restoring."""

    def test_clear_sensor_values(self):
        """Test that sensor values are cleared correctly."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 25.0
        coordinator.data["supply_voltage"] = 12.5

        coordinator._clear_sensor_values()

        assert coordinator.data["cab_temperature"] is None
        assert coordinator.data["supply_voltage"] is None

    def test_save_valid_data(self):
        """Test that valid data is saved for restoration."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 25.0
        coordinator.data["supply_voltage"] = 12.5

        coordinator._save_valid_data()

        assert coordinator._last_valid_data["cab_temperature"] == 25.0
        assert coordinator._last_valid_data["supply_voltage"] == 12.5

    def test_restore_stale_data(self):
        """Test that stale data is restored correctly."""
        coordinator = create_mock_coordinator()
        coordinator._last_valid_data = {
            "cab_temperature": 25.0,
            "supply_voltage": 12.5,
        }
        coordinator.data["cab_temperature"] = None
        coordinator.data["supply_voltage"] = None

        coordinator._restore_stale_data()

        assert coordinator.data["cab_temperature"] == 25.0
        assert coordinator.data["supply_voltage"] == 12.5


# ---------------------------------------------------------------------------
# Protocol detection tests
# ---------------------------------------------------------------------------

class TestProtocolDetection:
    """Tests for protocol detection logic."""

    def test_detect_protocol_aa55_unencrypted(self):
        """Test detection of AA55 unencrypted protocol."""
        coordinator = create_mock_coordinator()

        # AA55 header, 20 bytes
        data = bytearray([0xAA, 0x55] + [0x00] * 18)
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is not None
        assert protocol.protocol_mode == 1  # AA55 unencrypted

    def test_detect_protocol_aa55_encrypted(self):
        """Test detection of AA55 encrypted protocol (48 bytes)."""
        coordinator = create_mock_coordinator()

        # 48 bytes, after decryption should have AA55 or AA66 header
        # Create encrypted data that decrypts to AA55
        from diesel_heater_ble import _encrypt_data
        plain = bytearray([0xAA, 0x55] + [0x00] * 46)
        data = _encrypt_data(plain)
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is not None
        assert protocol.protocol_mode in [2, 4]  # Encrypted variants

    def test_detect_protocol_abba(self):
        """Test detection of ABBA/HeaterCC protocol."""
        coordinator = create_mock_coordinator()

        # ABBA header 0xABBA, 21+ bytes
        data = bytearray([0xAB, 0xBA] + [0x00] * 19)
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is not None
        assert protocol.protocol_mode == 5  # ABBA

    def test_detect_protocol_heatgenie_uses_selected_transport(self):
        """HeatGenie notifications bypass AAXX header detection."""
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        data = bytearray((0xAA, 0x09, 0, 0, 0, 0, 0, 0xF2))

        protocol, parsed_data = coordinator._detect_protocol(data, 0xAA09)

        assert protocol is coordinator._protocols[8]
        assert parsed_data is data

    def test_heatgenie_extended_status_updates_and_wakes_waiter(self):
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        frame = bytearray.fromhex(
            "aa09ff06000000f2332572002003d2001c08210000008b0bf87ff87f00000"
            "440b1145942000000000510000000000000af0c6409"
        )

        coordinator._parse_response(frame)

        assert coordinator._heatgenie_status_event.is_set()
        assert coordinator.data["supply_voltage"] == 11.4
        assert coordinator.data["cab_temperature"] == 21.0
        assert coordinator.data["set_level"] == 5
        assert coordinator.data["set_temp"] == 16

    def test_detect_protocol_cbff(self):
        """Test detection of CBFF/Sunster protocol."""
        coordinator = create_mock_coordinator()

        # CBFF header 0xCBFF, 47 bytes
        data = bytearray([0xCB, 0xFF] + [0x00] * 45)
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is not None
        assert protocol.protocol_mode == 6  # CBFF

    def test_detect_protocol_cbff_encrypted_variant_header(self):
        """Test detection of encrypted CBFF/Sunster protocol."""
        coordinator = create_mock_coordinator()
        coordinator._protocols[6].set_device_sn("DC32623528D3")

        data = bytearray.fromhex(
            "ca8840416e5dc151720a71037d136442574153425cae2c0d7677"
            "030b660b4254414b335cc9d8780200030a65f1c948"
        )
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is not None
        assert protocol.protocol_mode == 6  # CBFF
        assert parsed_data is data

    def test_detect_protocol_unknown_returns_none(self):
        """Test that unknown data returns None."""
        coordinator = create_mock_coordinator()

        # Random data with no valid header
        data = bytearray([0x12, 0x34] + [0x00] * 10)
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is None


# ---------------------------------------------------------------------------
# Command building tests
# ---------------------------------------------------------------------------

class TestCommandBuilding:
    """Tests for command packet building."""

    def test_build_command_packet_aa55(self):
        """Test building AA55 command packet."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1  # AA55
        coordinator._passkey = 1234

        packet = coordinator._build_command_packet(1, 0)  # Status request

        assert len(packet) == 8
        assert packet[0] == 0xAA
        assert packet[1] == 0x55

    def test_build_command_packet_abba(self):
        """Test building ABBA command packet."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5  # ABBA
        coordinator._is_abba_device = True

        # Need to set protocol to ABBA
        from diesel_heater_ble import ProtocolABBA
        coordinator._protocol = ProtocolABBA()

        packet = coordinator._build_command_packet(1, 0)  # Status request

        # ABBA status request is "baab04cc000000"
        assert packet[0] == 0xBA
        assert packet[1] == 0xAB


# ---------------------------------------------------------------------------
# UI temperature offset tests
# ---------------------------------------------------------------------------

class TestUITemperatureOffset:
    """Tests for UI temperature offset application."""

    def test_apply_positive_offset(self):
        """Test applying positive temperature offset."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 20.0
        coordinator.data["heater_offset"] = 0
        # Set manual offset via config_entry.data
        coordinator.config_entry.data = {"temperature_offset": 2.0}

        coordinator._apply_ui_temperature_offset()

        assert coordinator.data["cab_temperature"] == 22.0
        assert coordinator.data["cab_temperature_raw"] == 20.0

    def test_apply_negative_offset(self):
        """Test applying negative temperature offset."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 20.0
        coordinator.data["heater_offset"] = 0
        coordinator.config_entry.data = {"temperature_offset": -3.0}

        coordinator._apply_ui_temperature_offset()

        assert coordinator.data["cab_temperature"] == 17.0
        assert coordinator.data["cab_temperature_raw"] == 20.0

    def test_no_offset_when_none(self):
        """Test no offset applied when cab_temperature is None."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = None
        coordinator.config_entry.data = {"temperature_offset": 5.0}

        coordinator._apply_ui_temperature_offset()

        assert coordinator.data["cab_temperature"] is None


# ---------------------------------------------------------------------------
# Connection failure handling tests
# ---------------------------------------------------------------------------

class TestConnectionFailureHandling:
    """Tests for connection failure handling."""

    def test_handle_connection_failure_increments_counter(self):
        """Test that connection failures increment the counter."""
        coordinator = create_mock_coordinator()
        coordinator._consecutive_failures = 0

        coordinator._handle_connection_failure(Exception("Test error"))

        assert coordinator._consecutive_failures == 1

    def test_handle_connection_failure_clears_data_after_threshold(self):
        """Test that data is cleared after consecutive failures exceed threshold."""
        coordinator = create_mock_coordinator()
        coordinator._consecutive_failures = 2  # After 3rd failure, data should clear
        coordinator.data["cab_temperature"] = 25.0
        coordinator._stale_cycles = 3  # Exceed stale tolerance

        coordinator._handle_connection_failure(Exception("Test error"))

        # After threshold, connected should be false
        assert coordinator.data["connected"] is False


# ---------------------------------------------------------------------------
# History cleaning tests
# ---------------------------------------------------------------------------

class TestHistoryCleaning:
    """Tests for history data cleanup."""

    def test_clean_old_history_removes_old_entries(self):
        """Test that entries older than MAX_HISTORY_DAYS are removed."""
        coordinator = create_mock_coordinator()

        # Add old and new entries
        old_date = (datetime.now() - timedelta(days=100)).strftime("%Y-%m-%d")
        recent_date = datetime.now().strftime("%Y-%m-%d")

        coordinator._daily_fuel_history = {
            old_date: 1.5,
            recent_date: 0.5,
        }

        coordinator._clean_old_history()

        assert old_date not in coordinator._daily_fuel_history
        assert recent_date in coordinator._daily_fuel_history

    def test_clean_old_runtime_history(self):
        """Test that old runtime history is cleaned."""
        coordinator = create_mock_coordinator()

        old_date = (datetime.now() - timedelta(days=100)).strftime("%Y-%m-%d")
        recent_date = datetime.now().strftime("%Y-%m-%d")

        coordinator._daily_runtime_history = {
            old_date: 5.0,
            recent_date: 2.0,
        }

        coordinator._clean_old_runtime_history()

        assert old_date not in coordinator._daily_runtime_history
        assert recent_date in coordinator._daily_runtime_history

    def test_clean_old_history_empty(self):
        """Test cleaning empty history doesn't crash."""
        coordinator = create_mock_coordinator()
        coordinator._daily_fuel_history = {}

        coordinator._clean_old_history()

        assert coordinator._daily_fuel_history == {}

    def test_clean_old_runtime_history_empty(self):
        """Test cleaning empty runtime history doesn't crash."""
        coordinator = create_mock_coordinator()
        coordinator._daily_runtime_history = {}

        coordinator._clean_old_runtime_history()

        assert coordinator._daily_runtime_history == {}


# ---------------------------------------------------------------------------
# Protocol mode property tests
# ---------------------------------------------------------------------------

class TestProtocolMode:
    """Tests for protocol_mode property."""

    def test_protocol_mode_returns_value(self):
        """Test protocol_mode returns current mode."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 3

        assert coordinator.protocol_mode == 3

    def test_protocol_mode_default(self):
        """Test protocol_mode default is 0."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 0

        assert coordinator.protocol_mode == 0


# ---------------------------------------------------------------------------
# Notification callback tests
# ---------------------------------------------------------------------------

class TestNotificationCallback:
    """Tests for BLE notification callback."""

    def test_notification_callback_method_exists(self):
        """Test notification callback method exists."""
        coordinator = create_mock_coordinator()

        # Method should exist and be callable
        assert hasattr(coordinator, '_notification_callback')
        assert callable(coordinator._notification_callback)

    @pytest.mark.asyncio
    async def test_v21_handshake_ack_is_required_before_status(self):
        """The APK's 86/00 success response completes the V2.1 handshake."""
        coordinator = create_mock_coordinator()
        protocol = coordinator._protocols[6]
        protocol.set_device_sn("AABBCCDDEEFF")
        coordinator._protocol = protocol
        coordinator._protocol_mode = 6
        coordinator._v21_handshake_sent = True

        raw_ack = protocol._build_feaa(0x86, 0x00, b"\x01")
        encrypted_ack = protocol._encrypt_cbff(raw_ack, "AABBCCDDEEFF")
        coordinator._notification_callback(0, encrypted_ack)

        await coordinator._wait_for_v21_handshake()
        assert coordinator._v21_handshake_authenticated is True

    @pytest.mark.asyncio
    async def test_non_feaa_initial_status_does_not_auto_sync_time(self):
        """Only CBFF performs an automatic post-connect time sync."""
        coordinator = create_mock_coordinator()
        client = MagicMock()
        client.is_connected = True
        coordinator._client = None
        coordinator._protocol_mode = 1
        coordinator._protocol = coordinator._protocols[1]
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._ensure_connected = AsyncMock(
            side_effect=lambda: setattr(coordinator, "_client", client)
        )
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()
        coordinator.async_sync_time = AsyncMock()

        await coordinator._async_update_data()

        coordinator.async_sync_time.assert_not_awaited()
    @pytest.mark.asyncio
    async def test_feaa_initial_status_does_not_auto_sync_time(self):
        """FEAA must not receive AA55-style automatic command 10."""
        coordinator = create_mock_coordinator()
        client = MagicMock()
        client.is_connected = True
        coordinator._client = None
        coordinator._protocol_mode = 6
        coordinator._protocol = coordinator._protocols[6]
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._ensure_connected = AsyncMock(
            side_effect=lambda: setattr(coordinator, "_client", client)
        )
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()

        await coordinator._async_update_data()

        coordinator._ensure_connected.assert_awaited_once()
        coordinator._send_command.assert_awaited_once_with(1, 0)

    @pytest.mark.asyncio
    async def test_feaa_manual_time_sync_uses_settings_write(self):
        """The Sunster app uses a 03/01 settings write rather than command 10."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 6
        coordinator._send_v21_time_sync = AsyncMock(return_value=True)

        await coordinator.async_sync_time()

        coordinator._send_v21_time_sync.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_v21_time_sync_waits_for_settings_ack(self):
        """An encrypted 83/01 acknowledgement completes the settings write."""
        coordinator = create_mock_coordinator()
        protocol = coordinator._protocols[6]
        protocol.set_device_sn("AABBCCDDEEFF")
        protocol._remember_v21_settings(bytearray(47))
        coordinator._protocol = protocol
        coordinator._protocol_mode = 6

        async def acknowledge_settings_write(_packet):
            raw_ack = protocol._build_feaa(0x83, 0x01, b"\x01")
            coordinator._notification_callback(
                0, protocol._encrypt_cbff(raw_ack, "AABBCCDDEEFF")
            )

        coordinator._write_gatt = AsyncMock(side_effect=acknowledge_settings_write)

        assert await coordinator._send_v21_time_sync(datetime(2026, 10, 14, 9, 30))
        coordinator._write_gatt.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_v21_initial_settings_sync_does_not_repeat_after_reconnect(self):
        """The V2.1 app writes settings once, then only refreshes status on reconnect."""
        coordinator = create_mock_coordinator()
        protocol = coordinator._protocols[6]
        serial = "AABBCCDDEEFF"
        protocol.set_device_sn(serial)
        coordinator._protocol = protocol
        coordinator._protocol_mode = 6

        client = MagicMock()
        client.is_connected = True
        client.disconnect = AsyncMock()
        coordinator._client = None
        coordinator._ensure_connected = AsyncMock(
            side_effect=lambda: setattr(coordinator, "_client", client)
        )
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()
        sent_commands = []

        async def respond_to_write(packet):
            decoded = protocol._decrypt_cbff(packet, serial)
            sent_commands.append(tuple(decoded[6:8]))
            if decoded[6:8] == bytearray((0x00, 0x00)):
                status_payload = bytearray(38)
                status_payload[3] = 1
                status_payload[4] = 4
                status_payload[15] = 120
                coordinator._notification_callback(
                    0,
                    protocol._encrypt_cbff(
                        protocol._build_feaa(0x80, 0x00, status_payload), serial
                    ),
                )
            elif decoded[6:8] == bytearray((0x03, 0x01)):
                coordinator._notification_callback(
                    0,
                    protocol._encrypt_cbff(
                        protocol._build_feaa(0x83, 0x01, b"\x01"), serial
                    ),
                )

        coordinator._write_gatt = AsyncMock(side_effect=respond_to_write)

        with patch(
            "custom_components.diesel_heater.coordinator.dt_util.now",
            return_value=datetime(2026, 10, 14, 9, 30, tzinfo=UTC),
        ):
            data = await coordinator._async_update_data()

        assert data["connected"] is True
        assert sent_commands == [(0x00, 0x00), (0x03, 0x01)]
        time_sync = protocol._decrypt_cbff(
            coordinator._write_gatt.await_args_list[1].args[0], serial
        )
        assert time_sync[10:12] == bytearray((0x3A, 0x82))

        await coordinator._cleanup_connection()
        assert coordinator._time_synced_this_session is True

        with patch(
            "custom_components.diesel_heater.coordinator.dt_util.now",
            return_value=datetime(2026, 10, 14, 9, 30, tzinfo=UTC),
        ):
            data = await coordinator._async_update_data()

        assert data["connected"] is True
        assert sent_commands == [(0x00, 0x00), (0x03, 0x01), (0x00, 0x00)]

# ---------------------------------------------------------------------------
# Additional fuel tracking tests
# ---------------------------------------------------------------------------

class TestFuelTrackingAdvanced:
    """Advanced tests for fuel tracking."""

    def test_fuel_consumption_all_levels(self):
        """Test fuel consumption calculation for all levels 1-10."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        for level in range(1, 11):
            coordinator.data["set_level"] = level
            consumption = coordinator._calculate_fuel_consumption(3600)
            expected = FUEL_CONSUMPTION_TABLE.get(level, 0.1)
            assert abs(consumption - expected) < 0.001, f"Level {level} failed"

    def test_fuel_tracking_accumulates(self):
        """Test fuel tracking accumulates over multiple updates."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["set_level"] = 1

        # First update
        coordinator._update_fuel_tracking(1800)  # 30 min
        first_total = coordinator._total_fuel_consumed

        # Second update
        coordinator._update_fuel_tracking(1800)  # 30 min
        second_total = coordinator._total_fuel_consumed

        assert second_total > first_total
        assert abs(second_total - first_total * 2) < 0.01

    def test_fuel_remaining_with_zero_capacity(self):
        """Test fuel remaining when tank capacity is 0."""
        coordinator = create_mock_coordinator()
        coordinator.data["tank_capacity"] = 0
        coordinator._fuel_consumed_since_reset = 0.0

        coordinator._update_fuel_remaining()

        # With 0 capacity, fuel remaining stays None or 0
        assert coordinator.data["fuel_remaining"] is None or coordinator.data["fuel_remaining"] == 0.0

    def test_fuel_remaining_exact_empty(self):
        """Test fuel remaining when exactly empty."""
        coordinator = create_mock_coordinator()
        coordinator.data["tank_capacity"] = 5
        coordinator._fuel_consumed_since_reset = 5.0

        coordinator._update_fuel_remaining()

        assert coordinator.data["fuel_remaining"] == 0.0


# ---------------------------------------------------------------------------
# Additional runtime tracking tests
# ---------------------------------------------------------------------------

class TestRuntimeTrackingAdvanced:
    """Advanced tests for runtime tracking."""

    def test_runtime_tracking_accumulates(self):
        """Test runtime tracking accumulates over multiple updates."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        # First update
        coordinator._update_runtime_tracking(1800)  # 30 min
        first_total = coordinator._total_runtime_seconds

        # Second update
        coordinator._update_runtime_tracking(1800)  # 30 min
        second_total = coordinator._total_runtime_seconds

        assert second_total == first_total + 1800

    def test_runtime_updates_data_dict(self):
        """Test runtime tracking updates data dict."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        coordinator._update_runtime_tracking(3600)  # 1 hour

        # Data dict should have updated values
        assert coordinator.data["daily_runtime_hours"] == 1.0
        assert coordinator.data["total_runtime_hours"] == 1.0


# ---------------------------------------------------------------------------
# Additional command building tests
# ---------------------------------------------------------------------------

class TestCommandBuildingAdvanced:
    """Advanced tests for command building."""

    def test_build_command_packet_with_argument(self):
        """Test building command packet with argument."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1  # AA55
        coordinator._passkey = 1234

        # Set level command (cmd 4) with argument 5
        packet = coordinator._build_command_packet(4, 5)

        assert len(packet) == 8
        assert packet[0] == 0xAA
        assert packet[1] == 0x55

    def test_build_command_packet_encrypted(self):
        """Test building command packet for encrypted protocol."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 2  # AA55 Encrypted
        coordinator._passkey = 1234

        packet = coordinator._build_command_packet(1, 0)

        # Command packets start with AA55 regardless of protocol
        assert packet[0] == 0xAA
        assert packet[1] == 0x55

    def test_build_command_packet_aa66(self):
        """Test building AA66 command packet."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 3  # AA66
        coordinator._passkey = 1234

        packet = coordinator._build_command_packet(1, 0)

        # AA66 devices use AA55 command format
        assert len(packet) == 8
        assert packet[0] == 0xAA

    def test_build_command_packet_cbff(self):
        """Test building CBFF command packet (uses AA55 format)."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 6  # CBFF
        coordinator._passkey = 1234

        packet = coordinator._build_command_packet(1, 0)

        # CBFF uses AA55 command format
        assert packet[0] == 0xAA
        assert packet[1] == 0x55


# ---------------------------------------------------------------------------
# Additional protocol detection tests
# ---------------------------------------------------------------------------

class TestProtocolDetectionAdvanced:
    """Advanced tests for protocol detection."""

    def test_detect_protocol_aa66_unencrypted(self):
        """Test detection of AA66 unencrypted protocol."""
        coordinator = create_mock_coordinator()

        # AA66 header, 20 bytes
        data = bytearray([0xAA, 0x66] + [0x00] * 18)
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        assert protocol is not None
        assert protocol.protocol_mode == 3  # AA66 unencrypted

    def test_detect_protocol_short_data(self):
        """Test protocol detection with too short data."""
        coordinator = create_mock_coordinator()

        # Only 5 bytes - too short for any protocol
        data = bytearray([0xAA, 0x55, 0x00, 0x00, 0x00])
        header = (data[0] << 8) | data[1]

        protocol, parsed_data = coordinator._detect_protocol(data, header)

        # Should not match any protocol due to length
        assert protocol is None or parsed_data is None


# ---------------------------------------------------------------------------
# Data persistence format tests
# ---------------------------------------------------------------------------

class TestDataFormat:
    """Tests for data format and rounding."""

    def test_hourly_consumption_rounded(self):
        """Test hourly consumption is rounded to 2 decimals."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["set_level"] = 5

        coordinator._update_fuel_tracking(3600)

        # Check rounding in data dict
        daily = coordinator.data["daily_fuel_consumed"]
        assert daily == round(daily, 2)

    def test_runtime_hours_rounded(self):
        """Test runtime hours are rounded to 2 decimals."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING

        coordinator._update_runtime_tracking(3661)  # 1 hour and 1 second

        hours = coordinator.data["daily_runtime_hours"]
        assert hours == round(hours, 2)


# ---------------------------------------------------------------------------
# Edge case tests
# ---------------------------------------------------------------------------

class TestEdgeCases:
    """Tests for edge cases and boundary conditions."""

    def test_fuel_consumption_invalid_level(self):
        """Test fuel consumption with invalid level (defaults)."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["set_level"] = 99  # Invalid

        # Should use default consumption rate
        consumption = coordinator._calculate_fuel_consumption(3600)
        assert consumption >= 0

    def test_clear_sensor_values_preserves_non_volatile(self):
        """Test clearing sensor values preserves non-volatile data."""
        coordinator = create_mock_coordinator()
        coordinator.data["daily_fuel_consumed"] = 5.0
        coordinator.data["total_fuel_consumed"] = 100.0
        coordinator.data["cab_temperature"] = 25.0

        coordinator._clear_sensor_values()

        # Volatile should be cleared
        assert coordinator.data["cab_temperature"] is None
        # Non-volatile should remain
        assert coordinator.data["daily_fuel_consumed"] == 5.0
        assert coordinator.data["total_fuel_consumed"] == 100.0

    def test_restore_stale_data_partial(self):
        """Test restoring partial stale data."""
        coordinator = create_mock_coordinator()
        coordinator._last_valid_data = {
            "cab_temperature": 25.0,
            # supply_voltage not saved
        }
        coordinator.data["cab_temperature"] = None
        coordinator.data["supply_voltage"] = None

        coordinator._restore_stale_data()

        # Should restore what we have
        assert coordinator.data["cab_temperature"] == 25.0
        # Should remain None
        assert coordinator.data["supply_voltage"] is None

    def test_connection_failure_first_failure(self):
        """Test first connection failure behavior."""
        coordinator = create_mock_coordinator()
        coordinator._consecutive_failures = 0
        coordinator._last_valid_data = {"cab_temperature": 20.0}
        coordinator.data["cab_temperature"] = 20.0

        coordinator._handle_connection_failure(Exception("Network error"))

        # After first failure, should restore stale data
        assert coordinator._consecutive_failures == 1

    def test_save_valid_data_filters_none(self):
        """Test that save_valid_data doesn't save None values."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 25.0
        coordinator.data["supply_voltage"] = None

        coordinator._save_valid_data()

        assert coordinator._last_valid_data.get("cab_temperature") == 25.0
        # None values should not overwrite existing saved data
        assert coordinator._last_valid_data.get("supply_voltage") is None


# ---------------------------------------------------------------------------
# Temperature offset advanced tests
# ---------------------------------------------------------------------------

class TestTemperatureOffsetAdvanced:
    """Advanced tests for temperature offset."""

    def test_offset_with_heater_offset(self):
        """Test UI offset calculation with heater's own offset."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 20.0
        coordinator.data["heater_offset"] = 2  # Heater reports +2 offset
        coordinator.config_entry.data = {"temperature_offset": 0.0}

        coordinator._apply_ui_temperature_offset()

        # Raw should be 20 - 2 = 18 (sensor reading before heater offset)
        assert coordinator.data["cab_temperature_raw"] == 18.0

    def test_missing_controller_offset_does_not_create_raw_reading(self):
        coordinator = create_mock_coordinator()
        coordinator.data.update(cab_temperature=20.0, heater_offset=None)
        coordinator.config_entry.data = {"temperature_offset": 2.0}

        coordinator._apply_ui_temperature_offset()

        assert coordinator.data["cab_temperature"] == 22.0
        assert coordinator.data["cab_temperature_raw"] is None

    def test_offset_applies_correctly(self):
        """Test temperature offset applies correctly."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 25.0
        coordinator.data["heater_offset"] = 0
        coordinator.config_entry.data = {"temperature_offset": 5.0}

        coordinator._apply_ui_temperature_offset()

        assert coordinator.data["cab_temperature"] == 30.0

    def test_offset_zero_no_change(self):
        """Test zero offset doesn't change temperature."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 25.0
        coordinator.data["heater_offset"] = 0
        coordinator.config_entry.data = {"temperature_offset": 0.0}

        coordinator._apply_ui_temperature_offset()

        assert coordinator.data["cab_temperature"] == 25.0


# ---------------------------------------------------------------------------
# Async data persistence tests
# ---------------------------------------------------------------------------

class TestAsyncDataPersistence:
    """Tests for async data persistence methods."""

    @pytest.mark.asyncio
    async def test_async_save_data_calls_store(self):
        """Test async_save_data calls the store."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0

        await coordinator.async_save_data()

        coordinator._store.async_save.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_save_data_includes_fuel_data(self):
        """Test async_save_data includes fuel tracking data."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0
        coordinator._total_fuel_consumed = 50.5
        coordinator._daily_fuel_consumed = 2.5

        await coordinator.async_save_data()

        # Check the saved data contains fuel info
        call_args = coordinator._store.async_save.call_args
        saved_data = call_args[0][0]
        assert STORAGE_KEY_TOTAL_FUEL in saved_data
        assert STORAGE_KEY_DAILY_FUEL in saved_data

    @pytest.mark.asyncio
    async def test_async_save_data_includes_runtime_data(self):
        """Test async_save_data includes runtime tracking data."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0
        coordinator._total_runtime_seconds = 36000.0
        coordinator._daily_runtime_seconds = 3600.0

        await coordinator.async_save_data()

        call_args = coordinator._store.async_save.call_args
        saved_data = call_args[0][0]
        assert STORAGE_KEY_TOTAL_RUNTIME in saved_data
        assert STORAGE_KEY_DAILY_RUNTIME in saved_data

    @pytest.mark.asyncio
    async def test_async_load_data_restores_fuel(self):
        """Test async_load_data calls store and processes data."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        # Use today's date to avoid daily reset
        today = datetime.now().date().isoformat()
        stored_data = {
            STORAGE_KEY_TOTAL_FUEL: 100.5,
            STORAGE_KEY_DAILY_FUEL: 5.0,
            STORAGE_KEY_DAILY_HISTORY: {"2024-01-01": 3.0},
            STORAGE_KEY_DAILY_DATE: today,  # Use today to avoid reset
            STORAGE_KEY_TOTAL_RUNTIME: 7200.0,
            STORAGE_KEY_DAILY_RUNTIME: 1800.0,
            STORAGE_KEY_DAILY_RUNTIME_HISTORY: {},
            STORAGE_KEY_DAILY_RUNTIME_DATE: today,  # Use today to avoid reset
        }
        coordinator._store.async_load = AsyncMock(return_value=stored_data)

        await coordinator.async_load_data()

        # Verify store was called
        coordinator._store.async_load.assert_called_once()
        # After load, total fuel should be restored from stored data
        # The actual restoration depends on the coordinator implementation
        # Check that data dict has the values (they are synced to data dict)
        assert coordinator.data["total_fuel_consumed"] == 100.5
        assert coordinator.data["daily_fuel_consumed"] == 5.0

    @pytest.mark.asyncio
    async def test_async_load_data_handles_missing_data(self):
        """Test async_load_data handles missing/None data gracefully."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_load = AsyncMock(return_value=None)

        # Should not raise
        await coordinator.async_load_data()

        # Values should remain at defaults
        assert coordinator._total_fuel_consumed == 0.0


# ---------------------------------------------------------------------------
# Async fuel management tests
# ---------------------------------------------------------------------------

class TestAsyncFuelManagement:
    """Tests for async fuel management methods."""

    @pytest.mark.asyncio
    async def test_async_reset_fuel_level(self):
        """Test async_reset_fuel_level resets fuel tracking."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._fuel_consumed_since_reset = 10.0
        coordinator._last_save_time = 0

        await coordinator.async_reset_fuel_level()

        assert coordinator._fuel_consumed_since_reset == 0.0
        assert coordinator.data["fuel_consumed_since_reset"] == 0.0

    @pytest.mark.asyncio
    async def test_async_set_tank_capacity(self):
        """Test async_set_tank_capacity updates capacity."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0

        await coordinator.async_set_tank_capacity(15)

        assert coordinator.data["tank_capacity"] == 15

    @pytest.mark.asyncio
    async def test_async_set_current_fuel_level_updates_remaining_only(self):
        """Manual tank level updates fuel since refill, not lifetime consumption."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0
        coordinator.data["tank_capacity"] = 5.0
        coordinator._total_fuel_consumed = 12.3
        coordinator.data["total_fuel_consumed"] = 12.3

        await coordinator.async_set_current_fuel_level(4.6)

        assert coordinator._fuel_consumed_since_reset == 0.4
        assert coordinator.data["fuel_consumed_since_reset"] == 0.4
        assert coordinator.data["fuel_remaining"] == 4.6
        assert coordinator._total_fuel_consumed == 12.3
        assert coordinator.data["total_fuel_consumed"] == 12.3


# ---------------------------------------------------------------------------
# Daily reset tests
# ---------------------------------------------------------------------------

class TestDailyReset:
    """Tests for daily reset functionality."""

    @pytest.mark.asyncio
    async def test_check_daily_reset_same_day(self):
        """Test _check_daily_reset doesn't reset on same day."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        today = datetime.now().strftime("%Y-%m-%d")
        coordinator._last_reset_date = today
        coordinator._daily_fuel_consumed = 5.0

        await coordinator._check_daily_reset()

        # Should not reset since it's the same day
        assert coordinator._daily_fuel_consumed == 5.0

    @pytest.mark.asyncio
    async def test_check_daily_reset_new_day(self):
        """Test _check_daily_reset resets on new day."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        coordinator._last_reset_date = yesterday
        coordinator._daily_fuel_consumed = 5.0
        coordinator._daily_fuel_history = {}

        await coordinator._check_daily_reset()

        # Should reset for new day
        assert coordinator._daily_fuel_consumed == 0.0
        # Yesterday's value should be in history
        assert yesterday in coordinator._daily_fuel_history

    @pytest.mark.asyncio
    async def test_check_daily_runtime_reset_same_day(self):
        """Test _check_daily_runtime_reset doesn't reset on same day."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        today = datetime.now().strftime("%Y-%m-%d")
        coordinator._last_runtime_reset_date = today
        coordinator._daily_runtime_seconds = 3600.0

        await coordinator._check_daily_runtime_reset()

        # Should not reset
        assert coordinator._daily_runtime_seconds == 3600.0

    @pytest.mark.asyncio
    async def test_check_daily_runtime_reset_new_day(self):
        """Test _check_daily_runtime_reset resets on new day."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        coordinator._last_runtime_reset_date = yesterday
        coordinator._daily_runtime_seconds = 7200.0
        coordinator._daily_runtime_history = {}

        await coordinator._check_daily_runtime_reset()

        # Should reset for new day
        assert coordinator._daily_runtime_seconds == 0.0
        # Yesterday's hours should be in history
        assert yesterday in coordinator._daily_runtime_history


# ---------------------------------------------------------------------------
# Async command tests
# ---------------------------------------------------------------------------

class TestAsyncCommands:
    """Tests for async command methods."""

    @pytest.mark.asyncio
    async def test_async_turn_on(self):
        """Test async_turn_on sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_on()

        coordinator._send_command.assert_called_once()
        # Command 3 with arg 1 is turn on
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 3
        assert call_args[0][1] == 1

    @pytest.mark.asyncio
    async def test_async_turn_off(self):
        """Test async_turn_off sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.data["running_state"] = 1  # Must be running to turn off

        await coordinator.async_turn_off(immediate=True)

        coordinator._send_command.assert_called_once()
        # Command 3 with arg 0 is turn off
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 3
        assert call_args[0][1] == 0

    @pytest.mark.asyncio
    async def test_async_set_level(self):
        """Test async_set_level sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_level(7)

        coordinator._send_command.assert_called_once()
        # Command 4 is set level
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 4
        assert call_args[0][1] == 7

    @pytest.mark.asyncio
    async def test_async_set_level_abba_steps_up(self):
        """ABBA level changes use repeated level-up button commands."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["set_level"] = 3
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        with patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()) as sleep_mock:
            await coordinator.async_set_level(6)

        assert coordinator._send_command.call_args_list == [call(5, 1), call(5, 1), call(5, 1)]
        assert sleep_mock.await_count == 2
        coordinator.async_request_refresh.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_set_level_abba_steps_down(self):
        """ABBA level changes use repeated level-down button commands."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["set_level"] = 6
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        with patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()) as sleep_mock:
            await coordinator.async_set_level(4)

        assert coordinator._send_command.call_args_list == [call(5, -1), call(5, -1)]
        assert sleep_mock.await_count == 1
        coordinator.async_request_refresh.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_set_level_abba_clamps_to_six_steps(self):
        """ABBA never requests levels above the app-backed sixth step."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["set_level"] = 3
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        with patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()):
            await coordinator.async_set_level(MAX_LEVEL)

        assert coordinator._send_command.call_args_list == [
            call(5, 1),
            call(5, 1),
            call(5, 1),
        ]
        coordinator.async_request_refresh.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_set_level_abba_skips_when_current_level_unknown(self):
        """ABBA level changes require a known current level."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["set_level"] = None
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_set_level(4)

        coordinator._send_command.assert_not_called()
        coordinator.async_request_refresh.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_temperature(self):
        """Test async_set_temperature sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temperature(25)

        coordinator._send_command.assert_called_once()
        # Command 4 is used for both level and temperature
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 4
        assert call_args[0][1] == 25

    @pytest.mark.asyncio
    async def test_heatgenie_connection_skips_generic_wake_up_ping(self):
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        coordinator._client = MagicMock(is_connected=True)
        coordinator._write_gatt = AsyncMock()

        await coordinator._send_wake_up_ping()

        coordinator._write_gatt.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heatgenie_update_waits_for_automatic_status(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._client = MagicMock(is_connected=True)
        coordinator._await_heatgenie_status = AsyncMock(return_value=True)
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator._async_update_data()

        coordinator._await_heatgenie_status.assert_awaited_once()
        coordinator._send_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heatgenie_initial_update_configures_automatic_status(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._client = None
        coordinator._send_command = AsyncMock(return_value=True)

        async def connect() -> None:
            coordinator._client = MagicMock(is_connected=True)

        coordinator._ensure_connected = AsyncMock(side_effect=connect)
        coordinator._await_heatgenie_status = AsyncMock(return_value=True)

        await coordinator._async_update_data()

        assert coordinator._send_command.await_args_list[0] == call(1, 0)
        assert coordinator._send_command.await_args_list[1].args[0] == 10
        assert coordinator._send_command.await_count == 2
        coordinator._await_heatgenie_status.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heatgenie_controls_wait_for_automatic_reports(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_on()
        coordinator.async_request_refresh.assert_not_awaited()

        coordinator._send_command.reset_mock()
        await coordinator.async_set_level(5)
        coordinator.async_request_refresh.assert_not_awaited()

        coordinator._send_command.reset_mock()
        await coordinator.async_set_temperature(22)
        coordinator.async_request_refresh.assert_not_awaited()

        coordinator._send_command.reset_mock()
        await coordinator.async_set_mode(RUNNING_MODE_LEVEL)
        coordinator.async_request_refresh.assert_not_awaited()

        coordinator._send_command.reset_mock()
        await coordinator.async_set_temp_unit(True)
        coordinator.async_request_refresh.assert_not_awaited()

        coordinator._send_command.reset_mock()
        coordinator.data["running_state"] = RUNNING_STATE_ON
        await coordinator.async_turn_off(immediate=True)
        coordinator.async_request_refresh.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_async_set_temperature_heatgenie_uses_native_limits(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temperature(1)

        coordinator._send_command.assert_awaited_once_with(4, 10)
        coordinator._send_command.reset_mock()
        coordinator.data["temp_unit"] = 1

        await coordinator.async_set_temperature(1)

        coordinator._send_command.assert_awaited_once_with(4, 50)

    @pytest.mark.asyncio
    async def test_heatgenie_temperature_mode_uses_raw_auto_mode(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_mode(RUNNING_MODE_TEMPERATURE)

        coordinator._send_command.assert_awaited_once_with(2, 0)

    @pytest.mark.asyncio
    async def test_heatgenie_command_waits_for_reported_effect(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._client = MagicMock(is_connected=True)
        coordinator._characteristic = MagicMock()
        coordinator._protocol = coordinator._protocols[8]

        async def write(_packet):
            coordinator.data["set_level"] = 5
            coordinator._heatgenie_status_event.set()

        coordinator._write_gatt = AsyncMock(side_effect=write)

        assert await coordinator._send_command(5, 5) is True
        coordinator._write_gatt.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_async_set_mode(self):
        """Test async_set_mode sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_mode(2)  # Temperature mode

        coordinator._send_command.assert_called_once()
        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 2

    @pytest.mark.asyncio
    async def test_async_set_auto_start_stop(self):
        """Test async_set_auto_start_stop sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_auto_start_stop(True)

        coordinator._send_command.assert_called_once()
    @pytest.mark.asyncio
    async def test_async_set_auto_start_stop_skips_unsupported_cbff(self):
        """CBFF capability markers must prevent a no-op settings command."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 6
        coordinator._protocol = coordinator._protocols[6]
        coordinator._protocol._settings_payload = bytes((*([0] * 12), 255))
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_auto_start_stop(True)

        coordinator._send_command.assert_not_awaited()


    @pytest.mark.asyncio
    async def test_async_sync_time(self):
        """Test async_sync_time sends time sync command."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_sync_time()

        coordinator._send_command.assert_called_once()
        # Command 10 is time sync
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 10

    @pytest.mark.asyncio
    async def test_async_set_heater_offset(self):
        """Test async_set_heater_offset sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_heater_offset(3)

        coordinator._send_command.assert_called_once()
        # Command 12 is set offset (or 20 for newer protocol)
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] in [12, 20]

    @pytest.mark.asyncio
    async def test_async_set_backlight(self):
        """Test async_set_backlight sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_backlight(5)

        coordinator._send_command.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_set_auto_offset_enabled(self):
        """Test async_set_auto_offset_enabled updates state."""
        coordinator = create_mock_coordinator()
        coordinator._store = MagicMock()
        coordinator._store.async_save = AsyncMock()
        coordinator._last_save_time = 0
        coordinator._setup_external_temp_listener = AsyncMock()
        coordinator._auto_offset_unsub = None

        await coordinator.async_set_auto_offset_enabled(True)

        assert coordinator.data["auto_offset_enabled"] is True

    @pytest.mark.asyncio
    async def test_async_send_raw_command(self):
        """Test async_send_raw_command sends arbitrary command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        result = await coordinator.async_send_raw_command(99, 42)

        assert result is True
        coordinator._send_command.assert_called_once_with(99, 42)


# ---------------------------------------------------------------------------
# Address and heater ID tests
# ---------------------------------------------------------------------------

class TestAddressProperties:
    """Tests for address-related properties."""

    def test_address_property(self):
        """Test address property returns BLE address."""
        coordinator = create_mock_coordinator()
        coordinator._address = "AA:BB:CC:DD:EE:FF"

        # Check if address property exists and works
        assert hasattr(coordinator, '_address')
        assert coordinator._address == "AA:BB:CC:DD:EE:FF"

    def test_heater_id_format(self):
        """Test heater_id is last 2 bytes of address."""
        coordinator = create_mock_coordinator()
        coordinator._heater_id = "EE:FF"

        assert coordinator._heater_id == "EE:FF"


# ---------------------------------------------------------------------------
# ABBA protocol specific tests
# ---------------------------------------------------------------------------

class TestABBAProtocol:
    """Tests for ABBA protocol specific behavior."""

    def test_is_abba_device_flag(self):
        """Test _is_abba_device flag."""
        coordinator = create_mock_coordinator()
        coordinator._is_abba_device = True

        assert coordinator._is_abba_device is True

    def test_build_command_abba_uses_protocol(self):
        """Test ABBA command building uses protocol handler."""
        from diesel_heater_ble import ProtocolABBA

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator._is_abba_device = True
        coordinator._protocol = ProtocolABBA()

        packet = coordinator._build_command_packet(1, 0)

        # ABBA packets start with BA AB
        assert packet[0] == 0xBA
        assert packet[1] == 0xAB


# ---------------------------------------------------------------------------
# Statistics import tests
# ---------------------------------------------------------------------------

class TestStatisticsImport:
    """Tests for statistics import functionality."""

    def test_has_import_statistics_method(self):
        """Test _import_statistics method exists."""
        coordinator = create_mock_coordinator()

        assert hasattr(coordinator, '_import_statistics')
        assert callable(coordinator._import_statistics)

    def test_has_import_runtime_statistics_method(self):
        """Test _import_runtime_statistics method exists."""
        coordinator = create_mock_coordinator()

        assert hasattr(coordinator, '_import_runtime_statistics')
        assert callable(coordinator._import_runtime_statistics)


# ---------------------------------------------------------------------------
# Additional async command tests
# ---------------------------------------------------------------------------

class TestAsyncConfigurationCommands:
    """Tests for async configuration commands."""

    @pytest.mark.asyncio
    async def test_async_set_language(self):
        """Test async_set_language sends correct command."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_language(2)  # German

        coordinator._send_command.assert_called_once()
        # Command 14 is set language
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 14
        assert call_args[0][1] == 2

    @pytest.mark.asyncio
    async def test_async_set_temp_unit_celsius(self):
        """Test async_set_temp_unit sets Celsius."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temp_unit(False)  # Celsius

        coordinator._send_command.assert_called_once()
        # Command 15 is set temp unit
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 15
        assert call_args[0][1] == 0  # 0 = Celsius

    @pytest.mark.asyncio
    async def test_async_set_temp_unit_fahrenheit(self):
        """Test async_set_temp_unit sets Fahrenheit."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temp_unit(True)  # Fahrenheit

        coordinator._send_command.assert_called_once()
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 15
        assert call_args[0][1] == 1  # 1 = Fahrenheit

    @pytest.mark.asyncio
    async def test_aa66_temp_unit_change_preserves_celsius_telemetry(self):
        """AA66's Fahrenheit setting changes command encoding, not telemetry."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._refresh_after_control_command = AsyncMock()

        await coordinator.async_set_temp_unit(True)

        assert coordinator._aa66_uses_fahrenheit_display is True
        assert coordinator._heater_uses_fahrenheit is False

    @pytest.mark.asyncio
    async def test_async_set_altitude_unit_meters(self):
        """Test async_set_altitude_unit sets meters."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_altitude_unit(False)  # Meters

        coordinator._send_command.assert_called_once()
        # Command 19 is set altitude unit
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 19
        assert call_args[0][1] == 0  # 0 = Meters

    @pytest.mark.asyncio
    async def test_async_set_altitude_unit_feet(self):
        """Test async_set_altitude_unit sets feet."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_altitude_unit(True)  # Feet

        coordinator._send_command.assert_called_once()
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 19
        assert call_args[0][1] == 1  # 1 = Feet

    @pytest.mark.asyncio
    async def test_async_set_high_altitude_enabled_abba(self):
        """Test async_set_high_altitude enables high altitude mode for ABBA."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._is_abba_device = True  # Must be ABBA device
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_set_high_altitude(True)

        coordinator._send_command.assert_called_once()
        # Command 99 is high altitude toggle
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 99

    @pytest.mark.asyncio
    async def test_async_set_high_altitude_skipped_non_abba(self):
        """Test async_set_high_altitude does nothing for non-ABBA devices."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._is_abba_device = False  # Not ABBA device

        await coordinator.async_set_high_altitude(True)

        # Should not call _send_command for non-ABBA devices
        coordinator._send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_tank_volume(self):
        """Test async_set_tank_volume sets tank volume index."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_tank_volume(5)  # Index 5 = 25L

        coordinator._send_command.assert_called_once()
        # Command 16 is set tank volume
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 16
        assert call_args[0][1] == 5

    @pytest.mark.asyncio
    async def test_async_set_pump_type(self):
        """Test async_set_pump_type sets pump type."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_pump_type(2)  # 28µl pump

        coordinator._send_command.assert_called_once()
        # Command 17 is set pump type
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 17
        assert call_args[0][1] == 2


# ---------------------------------------------------------------------------
# Response parsing tests
# ---------------------------------------------------------------------------

class TestResponseParsing:
    """Tests for response parsing functionality."""

    def test_parse_response_aa55_updates_data(self):
        """Test parsing AA55 response updates data dict."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1  # AA55
        coordinator._protocol = coordinator._protocols[1]

        # Create a valid 20-byte AA55 response
        data = bytearray([0xAA, 0x55] + [0x00] * 18)

        # Parse the response (actual byte positions depend on protocol)
        coordinator._parse_response(data)

        # After parsing, data dict should have some values updated
        # (not checking specific values since protocol layout is complex)
        assert "running_state" in coordinator.data

    def test_parse_response_method_exists(self):
        """Test _parse_response method exists."""
        coordinator = create_mock_coordinator()

        assert hasattr(coordinator, '_parse_response')
        assert callable(coordinator._parse_response)

    def test_parse_response_processes_data(self):
        """Test parsing response processes the data without error."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1  # AA55
        coordinator._protocol = coordinator._protocols[1]

        # Create a valid response
        data = bytearray([0xAA, 0x55] + [0x00] * 18)

        # Should not raise an exception
        coordinator._parse_response(data)

        # Data dict should still be accessible
        assert coordinator.data is not None


# ---------------------------------------------------------------------------
# Utility methods tests
# ---------------------------------------------------------------------------

class TestUtilityMethods:
    """Tests for utility methods."""

    def test_protocol_mode_property(self):
        """Test protocol_mode property getter."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5

        assert coordinator.protocol_mode == 5

    def test_clear_sensor_values_all_volatile(self):
        """Test clearing all volatile sensor values."""
        coordinator = create_mock_coordinator()
        # Set all volatile fields
        coordinator.data["case_temperature"] = 50
        coordinator.data["cab_temperature"] = 20
        coordinator.data["supply_voltage"] = 12.5
        coordinator.data["running_state"] = 1
        coordinator.data["running_step"] = 3
        coordinator.data["set_level"] = 5
        coordinator.data["set_temp"] = 22

        coordinator._clear_sensor_values()

        # All volatile fields should be None
        assert coordinator.data["case_temperature"] is None
        assert coordinator.data["cab_temperature"] is None
        assert coordinator.data["supply_voltage"] is None

    def test_save_valid_data_all_fields(self):
        """Test saving all valid data fields."""
        coordinator = create_mock_coordinator()
        coordinator.data["cab_temperature"] = 25.0
        coordinator.data["case_temperature"] = 60
        coordinator.data["supply_voltage"] = 13.2
        coordinator._last_valid_data = {}

        coordinator._save_valid_data()

        assert coordinator._last_valid_data["cab_temperature"] == 25.0
        assert coordinator._last_valid_data["case_temperature"] == 60
        assert coordinator._last_valid_data["supply_voltage"] == 13.2


# ---------------------------------------------------------------------------
# Temperature clamp tests
# ---------------------------------------------------------------------------

class TestTemperatureClamp:
    """Tests for temperature clamping logic."""

    @pytest.mark.asyncio
    async def test_set_temperature_clamps_below_min(self):
        """Test temperature below 8 is clamped to 8."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temperature(5)  # Below min

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 8  # Clamped to min

    @pytest.mark.asyncio
    async def test_set_temperature_clamps_above_max(self):
        """Test temperature above 36 is clamped to 36."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temperature(40)  # Above max

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 36  # Clamped to max


# ---------------------------------------------------------------------------
# Level clamp tests
# ---------------------------------------------------------------------------

class TestLevelClamp:
    """Tests for level clamping logic."""

    @pytest.mark.asyncio
    async def test_set_level_clamps_below_min(self):
        """Test level below 1 is clamped to 1."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_level(0)  # Below min

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 1  # Clamped to min

    @pytest.mark.asyncio
    async def test_set_level_clamps_above_max(self):
        """Test level above 10 is clamped to 10."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_level(15)  # Above max

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 10  # Clamped to max

    @pytest.mark.asyncio
    async def test_set_level_in_range(self):
        """Test level in valid range is not clamped."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_level(5)  # In range

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 5  # Not clamped


# ---------------------------------------------------------------------------
# Mode command tests
# ---------------------------------------------------------------------------

class TestModeCommands:
    """Tests for mode switching commands."""

    @pytest.mark.parametrize("motherboard_version", [3, 4, 5])
    def test_aa66_advertised_ventilation_revisions(self, motherboard_version):
        """Only the revisions enumerated by the Sunster app advertise fan-only."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["motherboard_version"] = motherboard_version

        assert coordinator.supports_aa66_ventilation is True

    def test_aa66_unadvertised_ventilation_is_not_supported(self):
        """AA66 without the app's capability marker remains two-mode."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["motherboard_version"] = 2

        assert coordinator.supports_aa66_ventilation is False

    def test_aa66_reported_ventilation_remains_selectable(self):
        """Preserve an already-reported fan-only mode from an older frame."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["running_mode"] = RUNNING_MODE_VENTILATION

        assert coordinator.supports_aa66_ventilation is True

    @pytest.mark.asyncio
    async def test_set_mode_level(self):
        """Test setting level mode (1)."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_mode(1)  # Level mode

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 1

    @pytest.mark.asyncio
    async def test_set_mode_temperature(self):
        """Test setting temperature mode (2)."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_mode(2)  # Temperature mode

        call_args = coordinator._send_command.call_args
        assert call_args[0][1] == 2

    @pytest.mark.asyncio
    async def test_aa66_ventilation_uses_set_mode_three_when_advertised(self):
        """Sunster's AA66 app uses the standard set-mode command for fan-only."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["motherboard_version"] = 3
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._refresh_after_control_command = AsyncMock()

        assert await coordinator.async_set_mode(RUNNING_MODE_VENTILATION) is True

        coordinator._send_command.assert_awaited_once_with(2, RUNNING_MODE_VENTILATION)
        coordinator._refresh_after_control_command.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_aa66_ventilation_is_blocked_without_advertised_capability(self):
        """AA66 alone is not evidence that the controller supports fan-only."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator._send_command = AsyncMock(return_value=True)

        assert await coordinator.async_set_mode(RUNNING_MODE_VENTILATION) is False

        coordinator._send_command.assert_not_awaited()


# ---------------------------------------------------------------------------
# HeaterLoggerAdapter tests
# ---------------------------------------------------------------------------

class TestHeaterLoggerAdapter:
    """Tests for the HeaterLoggerAdapter class."""

    def test_process_prefixes_message(self):
        """Test that process() prefixes messages with heater ID."""
        from custom_components.diesel_heater.coordinator import _HeaterLoggerAdapter
        import logging

        base_logger = logging.getLogger("test")
        adapter = _HeaterLoggerAdapter(base_logger, {"heater_id": "EE:FF"})

        msg, kwargs = adapter.process("Test message", {})

        assert msg == "[EE:FF] Test message"
        assert kwargs == {}

    def test_process_preserves_kwargs(self):
        """Test that process() preserves kwargs."""
        from custom_components.diesel_heater.coordinator import _HeaterLoggerAdapter
        import logging

        base_logger = logging.getLogger("test")
        adapter = _HeaterLoggerAdapter(base_logger, {"heater_id": "AA:BB"})

        msg, kwargs = adapter.process("Message", {"extra": "value"})

        assert msg == "[AA:BB] Message"
        assert kwargs == {"extra": "value"}


# ---------------------------------------------------------------------------
# async_load_data tests (edge cases)
# ---------------------------------------------------------------------------

class TestAsyncLoadDataEdgeCases:
    """Tests for async_load_data edge cases."""

    @pytest.mark.asyncio
    async def test_load_data_new_day_resets_daily_fuel(self):
        """Test that loading data on a new day resets daily fuel counter."""
        coordinator = create_mock_coordinator()
        yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()

        stored_data = {
            STORAGE_KEY_TOTAL_FUEL: 100.0,
            STORAGE_KEY_DAILY_FUEL: 5.0,  # Yesterday's consumption
            STORAGE_KEY_DAILY_DATE: yesterday,
            STORAGE_KEY_DAILY_HISTORY: {},
            STORAGE_KEY_TOTAL_RUNTIME: 3600.0,
            STORAGE_KEY_DAILY_RUNTIME: 1800.0,
            STORAGE_KEY_DAILY_RUNTIME_DATE: yesterday,
            STORAGE_KEY_DAILY_RUNTIME_HISTORY: {},
        }
        coordinator._store.async_load = AsyncMock(return_value=stored_data)
        coordinator._import_all_history_statistics = AsyncMock()
        coordinator._import_all_runtime_history_statistics = AsyncMock()
        coordinator._setup_external_temp_listener = AsyncMock()

        await coordinator.async_load_data()

        # Daily counter should be reset
        assert coordinator._daily_fuel_consumed == 0.0
        # Yesterday's value saved to history
        assert yesterday in coordinator._daily_fuel_history

    @pytest.mark.asyncio
    async def test_load_data_same_day_preserves_daily(self):
        """Test that loading data on same day preserves daily counters."""
        coordinator = create_mock_coordinator()
        today = datetime.now().date().isoformat()

        stored_data = {
            STORAGE_KEY_TOTAL_FUEL: 50.0,
            STORAGE_KEY_DAILY_FUEL: 2.5,
            STORAGE_KEY_DAILY_DATE: today,
            STORAGE_KEY_DAILY_HISTORY: {},
            STORAGE_KEY_TOTAL_RUNTIME: 1800.0,
            STORAGE_KEY_DAILY_RUNTIME: 900.0,
            STORAGE_KEY_DAILY_RUNTIME_DATE: today,
            STORAGE_KEY_DAILY_RUNTIME_HISTORY: {},
        }
        coordinator._store.async_load = AsyncMock(return_value=stored_data)
        coordinator._import_all_history_statistics = AsyncMock()
        coordinator._import_all_runtime_history_statistics = AsyncMock()
        coordinator._setup_external_temp_listener = AsyncMock()

        await coordinator.async_load_data()

        # Daily counter should be preserved
        assert coordinator._daily_fuel_consumed == 2.5
        assert coordinator._daily_runtime_seconds == 900.0

    @pytest.mark.asyncio
    async def test_load_data_with_tank_capacity(self):
        """Test loading data with tank capacity."""
        coordinator = create_mock_coordinator()
        today = datetime.now().date().isoformat()

        stored_data = {
            STORAGE_KEY_TOTAL_FUEL: 10.0,
            STORAGE_KEY_DAILY_FUEL: 1.0,
            STORAGE_KEY_DAILY_DATE: today,
            STORAGE_KEY_DAILY_HISTORY: {},
            STORAGE_KEY_TOTAL_RUNTIME: 0.0,
            STORAGE_KEY_DAILY_RUNTIME: 0.0,
            STORAGE_KEY_DAILY_RUNTIME_DATE: today,
            STORAGE_KEY_DAILY_RUNTIME_HISTORY: {},
            STORAGE_KEY_TANK_CAPACITY: 15,
            STORAGE_KEY_FUEL_SINCE_RESET: 3.5,
            STORAGE_KEY_LAST_REFUELED: "2024-01-15T10:00:00",
        }
        coordinator._store.async_load = AsyncMock(return_value=stored_data)
        coordinator._import_all_history_statistics = AsyncMock()
        coordinator._import_all_runtime_history_statistics = AsyncMock()
        coordinator._setup_external_temp_listener = AsyncMock()
        coordinator._update_fuel_remaining = MagicMock()

        await coordinator.async_load_data()

        assert coordinator.data["tank_capacity"] == 15
        assert coordinator._fuel_consumed_since_reset == 3.5
        assert coordinator.data["last_refueled"] == "2024-01-15T10:00:00"

    @pytest.mark.asyncio
    async def test_load_data_with_auto_offset_enabled(self):
        """Test loading data with auto offset enabled state."""
        coordinator = create_mock_coordinator()
        today = datetime.now().date().isoformat()

        stored_data = {
            STORAGE_KEY_TOTAL_FUEL: 0.0,
            STORAGE_KEY_DAILY_FUEL: 0.0,
            STORAGE_KEY_DAILY_DATE: today,
            STORAGE_KEY_DAILY_HISTORY: {},
            STORAGE_KEY_TOTAL_RUNTIME: 0.0,
            STORAGE_KEY_DAILY_RUNTIME: 0.0,
            STORAGE_KEY_DAILY_RUNTIME_DATE: today,
            STORAGE_KEY_DAILY_RUNTIME_HISTORY: {},
            STORAGE_KEY_AUTO_OFFSET_ENABLED: True,
        }
        coordinator._store.async_load = AsyncMock(return_value=stored_data)
        coordinator._import_all_history_statistics = AsyncMock()
        coordinator._import_all_runtime_history_statistics = AsyncMock()
        coordinator._setup_external_temp_listener = AsyncMock()

        await coordinator.async_load_data()

        assert coordinator.data["auto_offset_enabled"] is True

    @pytest.mark.asyncio
    async def test_load_data_handles_exception(self):
        """Test async_load_data handles storage exceptions gracefully."""
        coordinator = create_mock_coordinator()
        coordinator._store.async_load = AsyncMock(side_effect=Exception("Storage error"))
        coordinator._setup_external_temp_listener = AsyncMock()

        # Should not raise
        await coordinator.async_load_data()

        # External temp listener should still be set up
        coordinator._setup_external_temp_listener.assert_called_once()

    @pytest.mark.asyncio
    async def test_load_data_no_saved_date_uses_today(self):
        """Test that missing saved date defaults to today."""
        coordinator = create_mock_coordinator()

        stored_data = {
            STORAGE_KEY_TOTAL_FUEL: 10.0,
            STORAGE_KEY_DAILY_FUEL: 1.0,
            # No STORAGE_KEY_DAILY_DATE
            STORAGE_KEY_DAILY_HISTORY: {},
            STORAGE_KEY_TOTAL_RUNTIME: 0.0,
            STORAGE_KEY_DAILY_RUNTIME: 0.0,
            # No STORAGE_KEY_DAILY_RUNTIME_DATE
            STORAGE_KEY_DAILY_RUNTIME_HISTORY: {},
        }
        coordinator._store.async_load = AsyncMock(return_value=stored_data)
        coordinator._import_all_history_statistics = AsyncMock()
        coordinator._import_all_runtime_history_statistics = AsyncMock()
        coordinator._setup_external_temp_listener = AsyncMock()

        await coordinator.async_load_data()

        today = datetime.now().date().isoformat()
        assert coordinator._last_reset_date == today
        assert coordinator._last_runtime_reset_date == today


# ---------------------------------------------------------------------------
# External temperature sensor tests
# ---------------------------------------------------------------------------

class TestExternalTempSensor:
    """Tests for external temperature sensor integration."""

    @pytest.mark.asyncio
    async def test_setup_external_temp_no_sensor_configured(self):
        """Test setup with no external sensor configured."""
        coordinator = create_mock_coordinator()
        coordinator.config_entry.data = {"address": "AA:BB:CC:DD:EE:FF"}  # No CONF_EXTERNAL_TEMP_SENSOR
        coordinator._auto_offset_unsub = None

        await coordinator._setup_external_temp_listener()

        # No listener should be set up
        assert coordinator._auto_offset_unsub is None

    @pytest.mark.asyncio
    async def test_setup_external_temp_with_sensor(self):
        """Test setup with external sensor configured."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR

        coordinator = create_mock_coordinator()
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.external_temp",
        }
        coordinator._auto_offset_unsub = None
        coordinator._async_calculate_auto_offset = AsyncMock()

        # Mock async_track_state_change_event
        mock_unsub = MagicMock()
        with patch("custom_components.diesel_heater.coordinator.async_track_state_change_event", return_value=mock_unsub) as mock_track:
            await coordinator._setup_external_temp_listener()

            mock_track.assert_called_once()
            assert coordinator._auto_offset_unsub == mock_unsub

    @pytest.mark.asyncio
    async def test_setup_external_temp_cleans_up_existing(self):
        """Test that setup cleans up existing listener first."""
        coordinator = create_mock_coordinator()
        coordinator.config_entry.data = {"address": "AA:BB:CC:DD:EE:FF"}
        old_unsub = MagicMock()
        coordinator._auto_offset_unsub = old_unsub

        await coordinator._setup_external_temp_listener()

        # Old listener should be cleaned up
        old_unsub.assert_called_once()
        assert coordinator._auto_offset_unsub is None


# ---------------------------------------------------------------------------
# Auto offset calculation tests
# ---------------------------------------------------------------------------

class TestAutoOffsetCalculation:
    """Tests for auto temperature offset calculation."""

    @pytest.mark.asyncio
    async def test_auto_offset_disabled(self):
        """Test that auto offset is skipped when disabled."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = False
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_no_external_sensor(self):
        """Test auto offset with no external sensor configured."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.config_entry.data = {"address": "AA:BB:CC:DD:EE:FF"}
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_throttled(self):
        """Test auto offset is throttled."""
        import time
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
        }
        coordinator._last_auto_offset_time = time.time()  # Just now
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_external_sensor_unavailable(self):
        """Test auto offset when external sensor is unavailable."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
        }
        coordinator._last_auto_offset_time = 0

        # Mock unavailable state
        mock_state = MagicMock()
        mock_state.state = "unavailable"
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_invalid_external_value(self):
        """Test auto offset with invalid external sensor value."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
        }
        coordinator._last_auto_offset_time = 0

        mock_state = MagicMock()
        mock_state.state = "not_a_number"
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_no_heater_temp(self):
        """Test auto offset when heater raw temp is not available."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = None
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
        }
        coordinator._last_auto_offset_time = 0

        mock_state = MagicMock()
        mock_state.state = "22.5"
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_small_difference_ignored(self):
        """Test auto offset ignores small temperature differences."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 22
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = 0

        mock_state = MagicMock()
        mock_state.state = "22.3"  # Only 0.3 difference
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_applies_offset(self):
        """Test auto offset applies when difference is significant."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 25  # Heater reads 25
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
            CONF_AUTO_OFFSET_MAX: 5,
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = 0

        mock_state = MagicMock()
        mock_state.state = "22"  # External reads 22, difference = -3
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        # Should apply offset of -3
        coordinator.async_set_heater_offset.assert_called_once_with(-3)

    @pytest.mark.asyncio
    async def test_auto_offset_clamped_to_max(self):
        """Test auto offset is clamped to max value."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 30  # Heater reads 30
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
            CONF_AUTO_OFFSET_MAX: 3,  # Max offset is 3
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = 0

        mock_state = MagicMock()
        mock_state.state = "20"  # External reads 20, difference = -10
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        # Should clamp to -3 (max)
        coordinator.async_set_heater_offset.assert_called_once_with(-3)

    @pytest.mark.asyncio
    async def test_auto_offset_no_change_skipped(self):
        """Test auto offset skips sending when offset unchanged."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 22
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
            CONF_AUTO_OFFSET_MAX: 5,
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = -3  # Already set to -3

        mock_state = MagicMock()
        mock_state.state = "19"  # External=19, heater=22, diff=-3
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        # Offset unchanged, should not call
        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_fahrenheit_external_sensor(self):
        """Test auto offset correctly converts Fahrenheit external sensor to Celsius.

        Issue #31: External sensor in Fahrenheit was not converted before offset calculation.
        Example: External=52.1°F (11.2°C), Heater=12°C → offset should be ~-1, not +40.
        """
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 12  # Heater reads 12°C
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
            CONF_AUTO_OFFSET_MAX: 5,
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = 0

        # External sensor reports 53.6°F which is ~12°C
        mock_state = MagicMock()
        mock_state.state = "53.6"
        mock_state.attributes = {"unit_of_measurement": "°F"}
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        # 53.6°F = 12°C, heater=12°C, difference=0 → no offset needed
        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_auto_offset_fahrenheit_with_difference(self):
        """Test auto offset with Fahrenheit sensor and significant difference."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 15  # Heater reads 15°C
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
            CONF_AUTO_OFFSET_MAX: 5,
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = 0

        # External sensor reports 50°F which is 10°C
        # 50°F = (50-32) * 5/9 = 10°C
        mock_state = MagicMock()
        mock_state.state = "50"
        mock_state.attributes = {"unit_of_measurement": "°F"}
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        # External=10°C, heater=15°C, difference=-5 → offset=-5
        coordinator.async_set_heater_offset.assert_called_once_with(-5)

    @pytest.mark.asyncio
    async def test_auto_offset_celsius_unit_explicit(self):
        """Test auto offset with explicit Celsius unit works normally."""
        from custom_components.diesel_heater.const import CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator.data["auto_offset_enabled"] = True
        coordinator.data["cab_temperature_raw"] = 25  # Heater reads 25°C
        coordinator.config_entry.data = {
            "address": "AA:BB:CC:DD:EE:FF",
            CONF_EXTERNAL_TEMP_SENSOR: "sensor.temp",
            CONF_AUTO_OFFSET_MAX: 5,
        }
        coordinator._last_auto_offset_time = 0
        coordinator._current_heater_offset = 0

        mock_state = MagicMock()
        mock_state.state = "22"  # External reads 22°C
        mock_state.attributes = {"unit_of_measurement": "°C"}
        coordinator.hass.states.get = MagicMock(return_value=mock_state)
        coordinator.async_set_heater_offset = AsyncMock()

        await coordinator._async_calculate_auto_offset()

        # External=22°C, heater=25°C, difference=-3 → offset=-3
        coordinator.async_set_heater_offset.assert_called_once_with(-3)


# ---------------------------------------------------------------------------
# Connection failure handling tests
# ---------------------------------------------------------------------------

class TestConnectionFailureHandling2:
    """Additional tests for connection failure handling."""

    def test_handle_connection_failure_marks_disconnected_after_max_stale(self):
        """Test that connection is marked disconnected after max stale cycles."""
        coordinator = create_mock_coordinator()
        coordinator._consecutive_failures = 3  # Already at max
        coordinator._max_stale_cycles = 3
        coordinator.data["connected"] = True
        coordinator.data["cab_temperature"] = 22
        coordinator._clear_sensor_values = MagicMock()

        coordinator._handle_connection_failure(Exception("Test error"))

        assert coordinator._consecutive_failures == 4
        assert coordinator.data["connected"] is False
        coordinator._clear_sensor_values.assert_called_once()

    def test_handle_connection_failure_logs_warning_once(self):
        """Test warning is logged only once when going offline."""
        coordinator = create_mock_coordinator()
        coordinator._consecutive_failures = 3  # At exactly max + 1
        coordinator._max_stale_cycles = 3
        coordinator.data["connected"] = True
        coordinator._clear_sensor_values = MagicMock()

        coordinator._handle_connection_failure(Exception("Test error"))

        # Should log warning (consecutive_failures becomes 4 = max_stale_cycles + 1)
        coordinator._logger.warning.assert_called()


# ---------------------------------------------------------------------------
# _async_update_data tests
# ---------------------------------------------------------------------------

class TestAsyncUpdateData:
    """Tests for the main _async_update_data method."""

    @pytest.mark.asyncio
    async def test_update_data_checks_daily_reset_first(self):
        """Test that daily reset is checked even if disconnected."""
        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = None  # Not connected
        coordinator._ensure_connected = AsyncMock(side_effect=Exception("Cannot connect"))
        coordinator._handle_connection_failure = MagicMock()

        from homeassistant.helpers.update_coordinator import UpdateFailed
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()

        # Daily resets should still be checked
        coordinator._check_daily_reset.assert_called_once()
        coordinator._check_daily_runtime_reset.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_data_success_resets_failure_counter(self):
        """Test successful update resets consecutive failures."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._consecutive_failures = 5
        coordinator._last_update_time = time.monotonic() - 60
        coordinator._last_save_time = time.time()
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()
        coordinator.async_save_data = AsyncMock()

        result = await coordinator._async_update_data()

        assert coordinator._consecutive_failures == 0
        assert coordinator.data["connected"] is True
        assert result == coordinator.data

    @pytest.mark.asyncio
    async def test_update_data_retries_on_timeout(self):
        """Test update data retries status request on timeout."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        # First two calls fail, third succeeds
        coordinator._send_command = AsyncMock(side_effect=[False, False, True])
        coordinator._consecutive_failures = 0
        coordinator._last_update_time = time.monotonic() - 60
        coordinator._last_save_time = time.time()
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()
        coordinator.async_save_data = AsyncMock()

        result = await coordinator._async_update_data()

        # Should have tried 3 times
        assert coordinator._send_command.call_count == 3
        assert coordinator.data["connected"] is True

    @pytest.mark.asyncio
    async def test_update_data_saves_periodically(self):
        """Test update data saves every 5 minutes."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._consecutive_failures = 0
        coordinator._last_update_time = time.monotonic() - 60
        coordinator._last_save_time = time.time() - 301  # Over 5 minutes ago
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()
        coordinator.async_save_data = AsyncMock()

        await coordinator._async_update_data()

        coordinator.async_save_data.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_data_no_status_returns_stale_during_tolerance(self):
        """Test no status returns stale data during tolerance window."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._send_command = AsyncMock(return_value=False)  # All fail
        coordinator._consecutive_failures = 1  # Within tolerance
        coordinator._max_stale_cycles = 3
        coordinator._last_update_time = time.monotonic()
        coordinator._handle_connection_failure = MagicMock()

        result = await coordinator._async_update_data()

        # Should return stale data, not raise
        assert result == coordinator.data

    @pytest.mark.asyncio
    async def test_feaa_no_status_resets_session_before_next_poll(self):
        """FEAA follows the app by reconnecting after its status query fails."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 6
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock(is_connected=True)
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator._cleanup_connection = AsyncMock()
        coordinator._ensure_connected = AsyncMock()
        coordinator._consecutive_failures = 1
        coordinator._max_stale_cycles = 3
        coordinator._last_update_time = time.monotonic()

        await coordinator._async_update_data()

        assert coordinator._consecutive_failures == 2
        assert coordinator._send_command.await_count == 4
        coordinator._cleanup_connection.assert_awaited_once()
        coordinator._ensure_connected.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_data_no_status_raises_after_tolerance(self):
        """Test no status raises UpdateFailed after tolerance exceeded."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator._consecutive_failures = 4  # Beyond tolerance
        coordinator._max_stale_cycles = 3
        coordinator._last_update_time = time.monotonic()
        coordinator._handle_connection_failure = MagicMock()

        from homeassistant.helpers.update_coordinator import UpdateFailed
        with pytest.raises(UpdateFailed) as exc_info:
            await coordinator._async_update_data()

        assert "No status received" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_update_data_exception_returns_stale_during_tolerance(self):
        """Test exception returns stale data during tolerance window."""
        import time

        coordinator = create_mock_coordinator()
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._send_command = AsyncMock(side_effect=Exception("BLE error"))
        coordinator._consecutive_failures = 2
        coordinator._max_stale_cycles = 3
        coordinator._last_update_time = time.monotonic()
        coordinator._handle_connection_failure = MagicMock()

        result = await coordinator._async_update_data()

        assert result == coordinator.data


# ---------------------------------------------------------------------------
# External temp callback tests
# ---------------------------------------------------------------------------

class TestExternalTempCallback:
    """Tests for external temperature change callback."""

    def test_external_temp_changed_schedules_task(self):
        """Test _async_external_temp_changed schedules calculation task."""
        coordinator = create_mock_coordinator()
        coordinator._async_calculate_auto_offset = AsyncMock()
        mock_task = MagicMock()
        def close_task(coro):
            coro.close()
            return mock_task

        coordinator.hass.async_create_task = MagicMock(side_effect=close_task)

        event = MagicMock()
        coordinator._async_external_temp_changed(event)

        coordinator.hass.async_create_task.assert_called_once()


# ---------------------------------------------------------------------------
# async_save_data tests
# ---------------------------------------------------------------------------

class TestAsyncSaveData:
    """Tests for async_save_data method."""

    @pytest.mark.asyncio
    async def test_save_data_handles_exception(self):
        """Test async_save_data handles storage exception gracefully."""
        coordinator = create_mock_coordinator()
        coordinator._store.async_save = AsyncMock(side_effect=Exception("Write failed"))

        # Should not raise
        await coordinator.async_save_data()

        # Warning should be logged
        coordinator._logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_save_data_success(self):
        """Test async_save_data saves data successfully."""
        coordinator = create_mock_coordinator()
        coordinator._store.async_save = AsyncMock()

        await coordinator.async_save_data()

        coordinator._store.async_save.assert_called_once()
        # Verify data includes expected keys
        call_args = coordinator._store.async_save.call_args
        saved_data = call_args[0][0]
        assert STORAGE_KEY_TOTAL_FUEL in saved_data
        assert STORAGE_KEY_DAILY_FUEL in saved_data


# ---------------------------------------------------------------------------
# Statistics import tests
# ---------------------------------------------------------------------------

class TestStatisticsImportDetailed:
    """Detailed tests for statistics import functionality."""

    @pytest.mark.asyncio
    async def test_import_statistics_no_recorder(self):
        """Test _import_statistics when recorder not available."""
        coordinator = create_mock_coordinator()

        with patch("custom_components.diesel_heater.coordinator.get_instance", return_value=None):
            await coordinator._import_statistics("2024-01-15", 2.5)

        # Should just return without error
        coordinator._logger.debug.assert_called()

    @pytest.mark.asyncio
    async def test_import_statistics_invalid_date(self):
        """Test _import_statistics with invalid date string."""
        coordinator = create_mock_coordinator()
        mock_recorder = MagicMock()

        with patch("custom_components.diesel_heater.coordinator.get_instance", return_value=mock_recorder):
            await coordinator._import_statistics("not-a-date", 2.5)

        coordinator._logger.error.assert_called()

    @pytest.mark.asyncio
    async def test_import_statistics_exception(self):
        """Test _import_statistics handles async_add_external_statistics exception."""
        coordinator = create_mock_coordinator()
        mock_recorder = MagicMock()

        with patch("custom_components.diesel_heater.coordinator.get_instance", return_value=mock_recorder):
            with patch("custom_components.diesel_heater.coordinator.async_add_external_statistics", side_effect=Exception("Stats error")):
                await coordinator._import_statistics("2024-01-15", 2.5)

        coordinator._logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_import_all_history_statistics_with_data(self):
        """Test _import_all_history_statistics with actual history."""
        coordinator = create_mock_coordinator()
        coordinator._daily_fuel_history = {
            "2024-01-14": 2.5,
            "2024-01-15": 3.0,
        }
        coordinator._import_statistics = AsyncMock()

        await coordinator._import_all_history_statistics()

        assert coordinator._import_statistics.call_count == 2

    @pytest.mark.asyncio
    async def test_import_runtime_statistics_no_recorder(self):
        """Test _import_runtime_statistics when recorder not available."""
        coordinator = create_mock_coordinator()

        with patch("custom_components.diesel_heater.coordinator.get_instance", return_value=None):
            await coordinator._import_runtime_statistics("2024-01-15", 4.5)

        coordinator._logger.debug.assert_called()

    @pytest.mark.asyncio
    async def test_import_runtime_statistics_invalid_date(self):
        """Test _import_runtime_statistics with invalid date string."""
        coordinator = create_mock_coordinator()
        mock_recorder = MagicMock()

        with patch("custom_components.diesel_heater.coordinator.get_instance", return_value=mock_recorder):
            await coordinator._import_runtime_statistics("invalid", 4.5)

        coordinator._logger.error.assert_called()

    @pytest.mark.asyncio
    async def test_import_runtime_statistics_exception(self):
        """Test _import_runtime_statistics handles exception."""
        coordinator = create_mock_coordinator()
        mock_recorder = MagicMock()

        with patch("custom_components.diesel_heater.coordinator.get_instance", return_value=mock_recorder):
            with patch("custom_components.diesel_heater.coordinator.async_add_external_statistics", side_effect=Exception("Stats error")):
                await coordinator._import_runtime_statistics("2024-01-15", 4.5)

        coordinator._logger.warning.assert_called()

    @pytest.mark.asyncio
    async def test_import_all_runtime_history_statistics_with_data(self):
        """Test _import_all_runtime_history_statistics with actual history."""
        coordinator = create_mock_coordinator()
        coordinator._daily_runtime_history = {
            "2024-01-14": 3.5,
            "2024-01-15": 5.0,
        }
        coordinator._import_runtime_statistics = AsyncMock()

        await coordinator._import_all_runtime_history_statistics()

        assert coordinator._import_runtime_statistics.call_count == 2


# ---------------------------------------------------------------------------
# BLE connection cleanup tests
# ---------------------------------------------------------------------------

class TestBLEConnectionCleanup:
    """Tests for BLE connection cleanup."""

    @pytest.mark.asyncio
    async def test_cleanup_connection_no_client(self):
        """Test cleanup_connection with no client."""
        coordinator = create_mock_coordinator()
        coordinator._client = None

        await coordinator._cleanup_connection()

        # Should not raise
        assert coordinator._client is None

    @pytest.mark.asyncio
    async def test_cleanup_connection_resets_cbff_handshake_without_client(self):
        """CBFF reconnects reset authentication but retain the learned protocol."""
        coordinator = create_mock_coordinator()
        protocol = coordinator._protocols[6]
        protocol.set_v21_mode(True)
        coordinator._client = None
        coordinator._protocol_mode = 6
        coordinator._protocol = protocol

        await coordinator._cleanup_connection()

        assert coordinator._protocol_mode == 6
        assert coordinator._protocol is protocol
        assert coordinator._v21_handshake_sent is False
        assert coordinator._v21_handshake_authenticated is None
        assert protocol.v21_mode is True

    @pytest.mark.asyncio
    async def test_cleanup_connection_disconnects(self):
        """Test cleanup_connection disconnects active client."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        mock_client.disconnect = AsyncMock()
        mock_client.stop_notify = AsyncMock()
        coordinator._client = mock_client
        coordinator._characteristic = MagicMock()
        coordinator._characteristic.properties = ["notify"]
        coordinator._active_char_uuid = "fff1"
        coordinator._time_synced_this_connection = True

        await coordinator._cleanup_connection()

        mock_client.stop_notify.assert_called_once_with("fff1")
        mock_client.disconnect.assert_called_once()
        assert coordinator._client is None
        assert coordinator._characteristic is None
        assert coordinator._time_synced_this_connection is False

    @pytest.mark.asyncio
    async def test_cleanup_connection_handles_disconnect_error(self):
        """Test cleanup_connection handles disconnect error gracefully."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        mock_client.disconnect = AsyncMock(side_effect=Exception("Disconnect failed"))
        coordinator._client = mock_client
        coordinator._characteristic = None
        coordinator._active_char_uuid = None

        await coordinator._cleanup_connection()

        # Should still clean up
        assert coordinator._client is None

    @pytest.mark.asyncio
    async def test_cleanup_connection_handles_stop_notify_error(self):
        """Test cleanup_connection handles stop_notify error gracefully."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        mock_client.disconnect = AsyncMock()
        mock_client.stop_notify = AsyncMock(side_effect=Exception("Stop notify failed"))
        coordinator._client = mock_client
        coordinator._characteristic = MagicMock()
        coordinator._characteristic.properties = ["notify"]
        coordinator._active_char_uuid = "fff1"

        await coordinator._cleanup_connection()

        # Should still disconnect and clean up
        mock_client.disconnect.assert_called_once()
        assert coordinator._client is None


# ---------------------------------------------------------------------------
# GATT write tests
# ---------------------------------------------------------------------------

class TestGATTWrite:
    """Tests for GATT write operations."""

    @pytest.mark.asyncio
    async def test_write_gatt_standard_characteristic(self):
        """Test _write_gatt uses standard characteristic."""
        coordinator = create_mock_coordinator()
        coordinator._is_abba_device = False
        mock_client = MagicMock()
        mock_client.write_gatt_char = AsyncMock()
        coordinator._client = mock_client
        standard_char = MagicMock()
        standard_char.uuid = "0000standard"
        coordinator._characteristic = standard_char
        coordinator._abba_write_char = None

        packet = bytearray([0xAA, 0x55, 0x01, 0x00])
        await coordinator._write_gatt(packet)

        mock_client.write_gatt_char.assert_called_once_with(standard_char, packet, response=False)

    @pytest.mark.asyncio
    async def test_write_gatt_abba_characteristic(self):
        """Test _write_gatt uses ABBA write characteristic for ABBA devices."""
        coordinator = create_mock_coordinator()
        coordinator._is_abba_device = True
        mock_client = MagicMock()
        mock_client.write_gatt_char = AsyncMock()
        coordinator._client = mock_client
        standard_char = MagicMock()
        standard_char.uuid = "0000standard"
        abba_write_char = MagicMock()
        abba_write_char.uuid = "0000abba"
        coordinator._characteristic = standard_char
        coordinator._abba_write_char = abba_write_char

        packet = bytearray([0xBA, 0xAB, 0x01, 0x00])
        await coordinator._write_gatt(packet)

        mock_client.write_gatt_char.assert_called_once_with(abba_write_char, packet, response=False)


# ---------------------------------------------------------------------------
# Wake up ping tests
# ---------------------------------------------------------------------------

class TestWakeUpPing:
    """Tests for wake-up ping functionality."""

    @pytest.mark.asyncio
    async def test_send_wake_up_ping_success(self):
        """Test _send_wake_up_ping sends packet successfully."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        coordinator._client = mock_client
        coordinator._characteristic = "char"
        coordinator._write_gatt = AsyncMock()
        coordinator._build_command_packet = MagicMock(return_value=bytearray([0xAA, 0x55]))

        await coordinator._send_wake_up_ping()

        coordinator._build_command_packet.assert_called_once_with(1)
        coordinator._write_gatt.assert_called_once()

    @pytest.mark.asyncio
    async def test_send_wake_up_ping_handles_error(self):
        """Test _send_wake_up_ping handles errors gracefully."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        coordinator._client = mock_client
        coordinator._characteristic = "char"
        coordinator._write_gatt = AsyncMock(side_effect=Exception("Write failed"))
        coordinator._build_command_packet = MagicMock(return_value=bytearray([0xAA, 0x55]))

        # Should not raise
        await coordinator._send_wake_up_ping()

        coordinator._logger.debug.assert_called()

    @pytest.mark.asyncio
    async def test_send_wake_up_ping_no_client(self):
        """Test _send_wake_up_ping with no client does nothing."""
        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._write_gatt = AsyncMock()

        await coordinator._send_wake_up_ping()

        coordinator._write_gatt.assert_not_called()


# ---------------------------------------------------------------------------
# Send command tests
# ---------------------------------------------------------------------------

class TestSendCommand:
    """Tests for _send_command method."""

    @pytest.mark.asyncio
    async def test_send_command_no_client(self):
        """Test _send_command returns False when no client."""
        coordinator = create_mock_coordinator()
        coordinator._client = None

        result = await coordinator._send_command(1, 0, timeout=0.1)

        assert result is False

    @pytest.mark.asyncio
    async def test_send_command_not_connected(self):
        """Test _send_command returns False when not connected."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = False
        coordinator._client = mock_client

        result = await coordinator._send_command(1, 0, timeout=0.1)

        assert result is False

    @pytest.mark.asyncio
    async def test_send_command_no_characteristic(self):
        """Test _send_command returns False when no characteristic."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        coordinator._client = mock_client
        coordinator._characteristic = None

        result = await coordinator._send_command(1, 0, timeout=0.1)

        assert result is False

    @pytest.mark.asyncio
    async def test_send_command_timeout(self):
        """Test _send_command returns False on timeout."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        coordinator._client = mock_client
        coordinator._characteristic = "char"
        coordinator._write_gatt = AsyncMock()
        coordinator._build_command_packet = MagicMock(return_value=bytearray([0xAA]))
        coordinator._notification_data = None  # No response

        result = await coordinator._send_command(1, 0, timeout=0.2)

        assert result is False

    @pytest.mark.asyncio
    async def test_send_command_success_with_response(self):
        """Test _send_command returns True when response received."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        coordinator._client = mock_client
        coordinator._characteristic = "char"
        coordinator._build_command_packet = MagicMock(return_value=bytearray([0xAA]))

        # Simulate response arriving after first iteration
        async def mock_write(packet):
            coordinator._notification_data = bytearray([0xAA, 0x55])

        coordinator._write_gatt = AsyncMock(side_effect=mock_write)

        result = await coordinator._send_command(1, 0, timeout=1.0)

        assert result is True

    @pytest.mark.asyncio
    async def test_hcalory_mvp2_status_query_is_sent_after_authentication(self):
        """Hcalory MVP2 status refresh uses the protocol-native 0A0A frame."""
        from diesel_heater_ble import ProtocolHcalory

        coordinator = create_mock_coordinator()
        coordinator._protocol = ProtocolHcalory()
        coordinator._protocol_mode = 7
        coordinator._time_synced_this_session = True
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._characteristic = "char"
        coordinator._async_password_handshake = AsyncMock(return_value=True)

        async def mock_write(packet):
            coordinator._notification_data = bytearray((0x00, 0x01))

        coordinator._write_gatt = AsyncMock(side_effect=mock_write)

        result = await coordinator._send_command(1, 0, timeout=0.2)

        assert result is True
        coordinator._write_gatt.assert_awaited_once()
        packet = coordinator._write_gatt.await_args.args[0]
        assert packet[7:9] == bytearray((0x0A, 0x0A))

    @pytest.mark.asyncio
    async def test_hcalory_mvp2_password_handshake_reads_result_byte(self):
        """MVP2 authentication succeeds when the APK-defined result is success."""
        from diesel_heater_ble import ProtocolHcalory

        coordinator = create_mock_coordinator()
        coordinator._protocol = ProtocolHcalory()

        async def mock_write(packet):
            coordinator._notification_callback(0, bytearray.fromhex(
                "000300010001000B0C0000060101020304011E"
            ))

        coordinator._write_gatt = AsyncMock(side_effect=mock_write)

        with patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()):
            result = await coordinator._async_password_handshake(max_retries=1)

        assert result is True
        assert coordinator._protocol.needs_password_handshake is False

    @pytest.mark.asyncio
    async def test_hcalory_mvp2_password_handshake_rejects_failed_result(self):
        """MVP2 authentication does not mistake a PIN digit for a result code."""
        from diesel_heater_ble import ProtocolHcalory

        coordinator = create_mock_coordinator()
        coordinator._protocol = ProtocolHcalory()
        coordinator._passkey = 1231

        async def mock_write(packet):
            coordinator._notification_callback(0, bytearray.fromhex(
                "000300010001000B0C0000060101020301021C"
            ))

        coordinator._write_gatt = AsyncMock(side_effect=mock_write)

        with patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()):
            result = await coordinator._async_password_handshake(max_retries=1)

        assert result is False
        assert coordinator._protocol.needs_password_handshake is True

    @pytest.mark.asyncio
    async def test_send_command_exception_cleans_up(self):
        """Test _send_command cleans up connection on exception."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        coordinator._client = mock_client
        coordinator._characteristic = "char"
        coordinator._write_gatt = AsyncMock(side_effect=Exception("BLE error"))
        coordinator._build_command_packet = MagicMock(return_value=bytearray([0xAA]))
        coordinator._cleanup_connection = AsyncMock()

        result = await coordinator._send_command(1, 0, timeout=0.1)

        assert result is False
        coordinator._cleanup_connection.assert_called_once()


# ---------------------------------------------------------------------------
# Build command packet edge cases
# ---------------------------------------------------------------------------

class TestBuildCommandPacketEdgeCases:
    """Edge case tests for _build_command_packet."""

    def test_build_command_uses_abba_fallback(self):
        """Test _build_command_packet uses ABBA protocol fallback."""
        coordinator = create_mock_coordinator()
        coordinator._protocol = None
        coordinator._is_abba_device = True

        packet = coordinator._build_command_packet(1, 0)

        # Should use ABBA protocol (mode 5)
        assert packet[0] == 0xBA
        assert packet[1] == 0xAB

    def test_build_command_uses_aa55_fallback(self):
        """Test _build_command_packet uses AA55 protocol fallback."""
        coordinator = create_mock_coordinator()
        coordinator._protocol = None
        coordinator._is_abba_device = False

        packet = coordinator._build_command_packet(1, 0)

        # Should use AA55 protocol (mode 1)
        assert packet[0] == 0xAA
        assert packet[1] == 0x55


# ---------------------------------------------------------------------------
# ABBA toggle guard tests
# ---------------------------------------------------------------------------

class TestABBAToggleGuard:
    """Tests for ABBA protocol toggle guard."""

    @pytest.mark.asyncio
    async def test_turn_on_skipped_when_already_on_abba(self):
        """Test async_turn_on is skipped when heater already on (ABBA mode)."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5  # ABBA
        coordinator.data["running_state"] = 1  # Already on
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, coordinator.data["running_state"]))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)

        await coordinator.async_turn_on()

        # Should not send command
        coordinator._send_command_unlocked.assert_awaited_once_with(1, 0)

    @pytest.mark.asyncio
    async def test_turn_on_proceeds_when_off_abba(self):
        """Test async_turn_on proceeds when heater is off (ABBA mode)."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5  # ABBA
        coordinator.data["running_state"] = 0  # Off
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, coordinator.data["running_state"]))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_turn_on()

        assert coordinator._send_command_unlocked.await_args_list == [call(1, 0), call(3, 1)]
        coordinator.async_request_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_turn_off_skipped_when_already_off_abba(self):
        """Test async_turn_off is skipped when heater already off (ABBA mode)."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5  # ABBA
        coordinator.data["running_state"] = 0  # Already off
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, coordinator.data["running_state"]))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        # Should not send command
        coordinator._send_command_unlocked.assert_awaited_once_with(1, 0)

    @pytest.mark.asyncio
    async def test_turn_off_proceeds_when_on_abba(self):
        """Test async_turn_off proceeds when heater is on (ABBA mode)."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5  # ABBA
        coordinator.data["running_state"] = 1  # On
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, coordinator.data["running_state"]))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_turn_off(immediate=True)

        assert coordinator._send_command_unlocked.await_args_list == [call(1, 0), call(3, 0)]
        coordinator.async_request_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_turn_on_skipped_during_cooldown_abba(self):
        """ABBA's heat toggle must not interrupt its mandatory cooldown."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["running_state"] = 1
        coordinator.data["running_step"] = 4
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, coordinator.data["running_state"]))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)

        await coordinator.async_turn_on()

        coordinator._send_command_unlocked.assert_awaited_once_with(1, 0)

    @pytest.mark.asyncio
    async def test_turn_off_skipped_during_cooldown_abba(self):
        """ABBA's heat toggle must not interrupt its mandatory cooldown."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["running_state"] = 1
        coordinator.data["running_step"] = 4
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, coordinator.data["running_state"]))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        coordinator._send_command_unlocked.assert_awaited_once_with(1, 0)

    @pytest.mark.asyncio
    async def test_turn_on_proceeds_non_abba_protocol(self):
        """Test async_turn_on always proceeds for non-ABBA protocols."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1  # AA55, not ABBA
        coordinator.data["running_state"] = 1  # Already on, but not ABBA
        coordinator._send_command_unlocked = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_turn_on()

        # Should still send command for non-ABBA
        coordinator._send_command_unlocked.assert_awaited_once_with(3, 1, 5.0, 1)


# ---------------------------------------------------------------------------
# Fahrenheit conversion tests
# ---------------------------------------------------------------------------

class TestHeatGenieGATTWrite:
    """Tests for HeatGenie's dynamically selected GATT characteristics."""

    @pytest.mark.asyncio
    async def test_write_gatt_uses_heatgenie_write_characteristic(self):
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        coordinator._heatgenie_write_char = MagicMock(uuid="0000feed-0000-1000-8000-00805f9b34fb")
        coordinator._client = MagicMock()
        coordinator._client.write_gatt_char = AsyncMock()
        packet = bytearray((0xAA, 0, 0x65, 2, 20, 30, 0, 0))

        await coordinator._write_gatt(packet)

        coordinator._client.write_gatt_char.assert_awaited_once_with(
            coordinator._heatgenie_write_char, packet, response=False
        )


class TestFahrenheitConversion:
    """Tests for Fahrenheit temperature conversion."""

    @pytest.mark.asyncio
    async def test_set_temperature_uses_fahrenheit_native_unit(self):
        """Test async_set_temperature sends Fahrenheit inputs unchanged."""
        coordinator = create_mock_coordinator()
        coordinator._heater_uses_fahrenheit = True
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        # The service input is in the heater's configured native unit.
        await coordinator.async_set_temperature(68)

        coordinator._send_command.assert_called_once()
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 4
        assert call_args[0][1] == 68

    @pytest.mark.asyncio
    async def test_set_temperature_celsius_no_conversion(self):
        """Test async_set_temperature sends Celsius when heater uses it."""
        coordinator = create_mock_coordinator()
        coordinator._heater_uses_fahrenheit = False
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        # Set 20°C, should stay as 20
        await coordinator.async_set_temperature(20)

        coordinator._send_command.assert_called_once()
        call_args = coordinator._send_command.call_args
        assert call_args[0][0] == 4
        assert call_args[0][1] == 20

    @pytest.mark.asyncio
    async def test_aa66_fahrenheit_display_encodes_only_the_setpoint(self):
        """AA66 keeps HA telemetry Celsius but sends Fahrenheit setpoints."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 4
        coordinator._heater_uses_fahrenheit = False
        coordinator._aa66_uses_fahrenheit_display = True
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._refresh_after_control_command = AsyncMock()

        await coordinator.async_set_temperature(20)

        coordinator._send_command.assert_awaited_once_with(4, 68)


# ---------------------------------------------------------------------------
# Additional async command tests
# ---------------------------------------------------------------------------

class TestAsyncCommands2:
    """Additional tests for async command methods."""

    @pytest.mark.asyncio
    async def test_turn_on_no_refresh_on_failure(self):
        """Test async_turn_on doesn't refresh on command failure."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_turn_on()

        coordinator.async_request_refresh.assert_not_called()

    @pytest.mark.asyncio
    async def test_turn_off_no_refresh_on_failure(self):
        """Test async_turn_off doesn't refresh on command failure."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_turn_off()

        coordinator.async_request_refresh.assert_not_called()

    @pytest.mark.asyncio
    async def test_set_level_no_refresh_on_failure(self):
        """Test async_set_level doesn't refresh on command failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_set_level(5)

        coordinator.async_request_refresh.assert_not_called()

    @pytest.mark.asyncio
    async def test_set_temperature_no_refresh_on_failure(self):
        """Test async_set_temperature doesn't refresh on command failure."""
        coordinator = create_mock_coordinator()
        coordinator._heater_uses_fahrenheit = False
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_set_temperature(22)

        coordinator.async_request_refresh.assert_not_called()


# ---------------------------------------------------------------------------
# Tests for _ensure_connected (lines 903-1046)
# ---------------------------------------------------------------------------

class TestEnsureConnected:
    """Tests for the _ensure_connected BLE connection method."""

    @pytest.mark.asyncio
    async def test_already_connected_returns_immediately(self):
        """Test _ensure_connected returns immediately if already connected."""
        coordinator = create_mock_coordinator()
        mock_client = MagicMock()
        mock_client.is_connected = True
        coordinator._client = mock_client
        coordinator._connection_attempts = 5

        await coordinator._ensure_connected()

        # Connection attempts should be reset
        assert coordinator._connection_attempts == 0

    @pytest.mark.asyncio
    async def test_exponential_backoff_delay(self):
        """Test exponential backoff is applied between connection attempts."""
        import time
        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._connection_attempts = 1
        coordinator._last_connection_attempt = time.time() - 2  # 2 seconds ago
        coordinator._cleanup_connection = AsyncMock()

        # Mock establish_connection to raise an exception
        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
        ) as mock_establish:
            mock_establish.side_effect = Exception("Connection failed")
            coordinator._cleanup_connection = AsyncMock()

            with pytest.raises(Exception, match="Connection failed"):
                await coordinator._ensure_connected()

    @pytest.mark.asyncio
    async def test_connection_cleanup_on_stale_client(self):
        """Test cleanup is called before new connection attempt."""
        coordinator = create_mock_coordinator()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = False  # Stale connection
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._connection_attempts = 0

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
        ) as mock_establish:
            mock_establish.side_effect = Exception("Test error")
            coordinator._cleanup_connection = AsyncMock()

            with pytest.raises(Exception):
                await coordinator._ensure_connected()

            # Cleanup should be called at least once
            assert coordinator._cleanup_connection.call_count >= 1

    @pytest.mark.asyncio
    async def test_abba_device_detection(self):
        """Test ABBA/HeaterCC device detection via fff0 service."""
        from custom_components.diesel_heater.const import (
            ABBA_SERVICE_UUID,
            ABBA_NOTIFY_UUID,
            ABBA_WRITE_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._send_wake_up_ping = AsyncMock()
        coordinator._is_abba_device = False
        coordinator._abba_write_char = None
        coordinator._characteristic = None
        coordinator._active_char_uuid = None

        # Mock BLE client with ABBA service
        mock_client = MagicMock()
        mock_client.is_connected = True

        # Create mock characteristics
        mock_notify_char = MagicMock()
        mock_notify_char.uuid = ABBA_NOTIFY_UUID
        mock_notify_char.properties = ["notify"]

        mock_write_char = MagicMock()
        mock_write_char.uuid = ABBA_WRITE_UUID
        mock_write_char.properties = ["write"]

        # Create mock service
        mock_service = MagicMock()
        mock_service.uuid = ABBA_SERVICE_UUID
        mock_service.characteristics = [mock_notify_char, mock_write_char]

        mock_client.services = [mock_service]
        mock_client.start_notify = AsyncMock()

        async def write_gatt(_char, packet, *, response):
            if packet[:4].hex() == "baab04cc":
                coordinator._notification_callback(
                    0, bytearray.fromhex("abba11cc") + bytearray(17)
                )

        mock_client.write_gatt_char = AsyncMock(side_effect=write_gatt)

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            await coordinator._ensure_connected()

        assert coordinator._is_abba_device is True
        assert coordinator._protocol_mode == 5
        assert coordinator._characteristic == mock_notify_char
        assert coordinator._abba_write_char == mock_write_char

    @pytest.mark.asyncio
    async def test_fff0_fff1_controller_is_not_forced_to_abba(self):
        """FFF0/FFF1 alone remains available for AA-family protocol detection."""
        from custom_components.diesel_heater.const import (
            ABBA_SERVICE_UUID,
            ABBA_NOTIFY_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._send_wake_up_ping = AsyncMock()
        coordinator._is_abba_device = False
        coordinator._abba_write_char = None
        coordinator._characteristic = None
        coordinator._active_char_uuid = None

        # AA55/AA66 controllers can expose a combined FFF1 notify/write
        # characteristic. That transport is not the HeaterCC FFF1/FFF2 pair.
        mock_client = MagicMock()
        mock_client.is_connected = True

        mock_char = MagicMock()
        mock_char.uuid = ABBA_NOTIFY_UUID
        mock_char.properties = ["notify", "write"]

        mock_service = MagicMock()
        mock_service.uuid = ABBA_SERVICE_UUID
        mock_service.characteristics = [mock_char]

        mock_client.services = [mock_service]
        mock_client.start_notify = AsyncMock()

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            await coordinator._ensure_connected()

        assert coordinator._is_abba_device is False
        assert coordinator._protocol_mode != 5
        assert coordinator._characteristic == mock_char
        assert coordinator._active_char_uuid == ABBA_NOTIFY_UUID
        mock_client.start_notify.assert_awaited_once_with(ABBA_NOTIFY_UUID, coordinator._notification_callback)

    @pytest.mark.asyncio
    async def test_shared_fff0_without_abba_direction_is_not_forced_to_abba(self):
        """Shared FFF0 transport must not select ABBA without its app layout."""
        from custom_components.diesel_heater.const import (
            ABBA_NOTIFY_UUID,
            ABBA_SERVICE_UUID,
            ABBA_WRITE_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._send_wake_up_ping = AsyncMock()

        mock_client = MagicMock()
        mock_client.is_connected = True
        mock_client.start_notify = AsyncMock()

        mock_fff1 = MagicMock()
        mock_fff1.uuid = ABBA_NOTIFY_UUID
        mock_fff1.properties = ["write"]
        mock_fff2 = MagicMock()
        mock_fff2.uuid = ABBA_WRITE_UUID
        mock_fff2.properties = ["write"]
        mock_service = MagicMock()
        mock_service.uuid = ABBA_SERVICE_UUID
        mock_service.characteristics = [mock_fff1, mock_fff2]
        mock_client.services = [mock_service]

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            await coordinator._ensure_connected()

        assert coordinator._is_abba_device is False
        assert coordinator._protocol_mode != 5

    @pytest.mark.asyncio
    async def test_vevor_service_discovery(self):
        """Test standard Vevor service/characteristic discovery."""
        from custom_components.diesel_heater.const import (
            SERVICE_UUID,
            CHARACTERISTIC_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._send_wake_up_ping = AsyncMock()
        coordinator._is_abba_device = False
        coordinator._abba_write_char = None
        coordinator._characteristic = None
        coordinator._active_char_uuid = None

        mock_client = MagicMock()
        mock_client.is_connected = True

        mock_char = MagicMock()
        mock_char.uuid = CHARACTERISTIC_UUID
        mock_char.properties = ["notify", "write"]

        mock_service = MagicMock()
        mock_service.uuid = SERVICE_UUID
        mock_service.characteristics = [mock_char]

        mock_client.services = [mock_service]
        mock_client.start_notify = AsyncMock()

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            await coordinator._ensure_connected()

        assert coordinator._is_abba_device is False
        assert coordinator._characteristic == mock_char
        assert coordinator._active_char_uuid == CHARACTERISTIC_UUID

    @pytest.mark.asyncio
    @pytest.mark.parametrize("v21", [False, True])
    async def test_cbff_reconnect_only_authenticates_v21(self, v21):
        """Only a known V2.1 controller sends its handshake after reconnecting."""
        from custom_components.diesel_heater.const import (
            SERVICE_UUID,
            CHARACTERISTIC_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._protocol_mode = 6
        coordinator._protocol = coordinator._protocols[6]
        coordinator._protocol.set_v21_mode(v21)
        coordinator._send_wake_up_ping = AsyncMock()
        coordinator._queue_v21_handshake = MagicMock()
        coordinator._wait_for_v21_handshake = AsyncMock()

        mock_char = MagicMock()
        mock_char.uuid = CHARACTERISTIC_UUID
        mock_char.properties = ["notify", "write"]
        mock_service = MagicMock()
        mock_service.uuid = SERVICE_UUID
        mock_service.characteristics = [mock_char]
        mock_client = MagicMock(is_connected=True, services=[mock_service])
        mock_client.start_notify = AsyncMock()

        with (
            patch(
                "custom_components.diesel_heater.coordinator.establish_connection",
                new_callable=AsyncMock,
                return_value=mock_client,
            ),
            patch("custom_components.diesel_heater.coordinator.asyncio.sleep", AsyncMock()),
        ):
            await coordinator._ensure_connected()

        assert coordinator._protocol_mode == 6
        coordinator._send_wake_up_ping.assert_not_awaited()
        if v21:
            coordinator._queue_v21_handshake.assert_called_once_with(coordinator._protocol)
            coordinator._wait_for_v21_handshake.assert_awaited_once()
        else:
            coordinator._queue_v21_handshake.assert_not_called()
            coordinator._wait_for_v21_handshake.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_services_discovered(self):
        """Test handling when no services are discovered."""
        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()

        mock_client = MagicMock()
        mock_client.is_connected = True
        mock_client.services = None  # No services

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            with pytest.raises(Exception) as exc_info:
                await coordinator._ensure_connected()
            assert "No services available" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_characteristic_not_found(self):
        """Test error when heater characteristic not found."""
        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._is_abba_device = False
        coordinator._abba_write_char = None
        coordinator._characteristic = None
        coordinator._active_char_uuid = None

        mock_client = MagicMock()
        mock_client.is_connected = True

        # Service with unrelated characteristic
        mock_service = MagicMock()
        mock_service.uuid = "00001234-0000-1000-8000-00805f9b34fb"
        mock_service.characteristics = []

        mock_client.services = [mock_service]

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            with pytest.raises(Exception) as exc_info:
                await coordinator._ensure_connected()
            assert "Could not find heater characteristic" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_characteristic_no_notify(self):
        """Test warning when characteristic doesn't support notify."""
        from custom_components.diesel_heater.const import (
            SERVICE_UUID,
            CHARACTERISTIC_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._client = None
        coordinator._ble_device = MagicMock()
        coordinator._ble_device.address = "AA:BB:CC:DD:EE:FF"
        coordinator._cleanup_connection = AsyncMock()
        coordinator._send_wake_up_ping = AsyncMock()
        coordinator._is_abba_device = False
        coordinator._abba_write_char = None
        coordinator._characteristic = None
        coordinator._active_char_uuid = None

        mock_client = MagicMock()
        mock_client.is_connected = True

        mock_char = MagicMock()
        mock_char.uuid = CHARACTERISTIC_UUID
        mock_char.properties = ["write"]  # No notify!

        mock_service = MagicMock()
        mock_service.uuid = SERVICE_UUID
        mock_service.characteristics = [mock_char]

        mock_client.services = [mock_service]

        with patch(
            "custom_components.diesel_heater.coordinator.establish_connection",
            new_callable=AsyncMock,
            return_value=mock_client,
        ):
            await coordinator._ensure_connected()

        # Should log warning about no notify support
        coordinator._logger.warning.assert_called()


# ---------------------------------------------------------------------------
# Tests for _notification_callback and _parse_response (lines 1048-1165)
# ---------------------------------------------------------------------------

class TestNotificationCallback:
    """Tests for notification callback and response parsing."""

    def test_notification_callback_logs_and_parses(self):
        """Test _notification_callback logs data and calls _parse_response."""
        coordinator = create_mock_coordinator()
        coordinator._parse_response = MagicMock()

        data = bytearray([0xAA, 0x55, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00])
        coordinator._notification_callback(0, data)

        coordinator._logger.info.assert_called()
        coordinator._parse_response.assert_called_once_with(data)

    def test_notification_callback_catches_parse_errors(self):
        """Test _notification_callback catches and logs parse errors."""
        coordinator = create_mock_coordinator()
        coordinator._parse_response = MagicMock(side_effect=ValueError("Parse error"))

        data = bytearray([0xAA, 0x55, 0x00, 0x01])
        coordinator._notification_callback(0, data)

        coordinator._logger.error.assert_called()

    def test_parse_response_too_short(self):
        """Test _parse_response handles short data."""
        coordinator = create_mock_coordinator()
        coordinator._notification_data = None

        data = bytearray([0x00, 0x01, 0x02])  # Too short
        coordinator._parse_response(data)

        coordinator._logger.debug.assert_called()

    def test_parse_response_aa77_ack_short(self):
        """Test _parse_response handles short AA77 ACK."""
        coordinator = create_mock_coordinator()
        coordinator._notification_data = None

        data = bytearray([0xAA, 0x77, 0x01, 0x02, 0x03])  # Short but valid AA77
        coordinator._parse_response(data)

        assert coordinator._notification_data == data

    def test_parse_response_aa77_ack_full(self):
        """Test _parse_response handles full AA77 ACK."""
        coordinator = create_mock_coordinator()
        coordinator._v21_handshake_sent = True
        coordinator._notification_data = None

        data = bytearray([0xAA, 0x77] + [0x00] * 8)  # Full AA77
        coordinator._parse_response(data)

        assert coordinator._notification_data == data

    def test_parse_response_unknown_protocol(self):
        """Test _parse_response logs warning for unknown protocol."""
        coordinator = create_mock_coordinator()

        # Unknown header
        data = bytearray([0x12, 0x34] + [0x00] * 16)
        coordinator._parse_response(data)

        coordinator._logger.warning.assert_called()

    def test_parse_response_parse_error_handling(self):
        """Test _parse_response handles protocol parse errors gracefully."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        coordinator._is_abba_device = False
        coordinator._notification_data = None

        # Create a mock protocol that raises on parse
        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.name = "TestProtocol"
        mock_protocol.parse = MagicMock(side_effect=ValueError("Bad data"))

        # Mock _detect_protocol to return our failing protocol
        coordinator._detect_protocol = MagicMock(
            return_value=(mock_protocol, bytearray(18))
        )

        # Valid AA55 header but bad data
        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        # Invalid bytes must leave the previous snapshot untouched
        assert coordinator.data["connected"] is False
        assert coordinator._notification_data is None
        coordinator._logger.error.assert_called()

    def test_parse_response_parsed_none(self):
        """Test _parse_response handles None parse result."""
        coordinator = create_mock_coordinator()

        # Mock protocol that returns None
        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.parse.return_value = None

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(18)))

        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        assert coordinator.data["connected"] is False
        assert coordinator._notification_data is None


class TestCBFFV21Handshake:
    """Tests for the encrypted CBFF/Sunster V2.1 handshake path."""

    @pytest.mark.asyncio
    async def test_decrypted_feaa_status_waits_for_handshake(self):
        """A cold V2.1 status must not establish availability before auth."""
        coordinator = create_mock_coordinator()
        coordinator._send_v21_handshake = AsyncMock()
        protocol = coordinator._protocols[6]
        serial = "AABBCCDDEEFF"
        protocol.set_device_sn(serial)
        payload = bytearray(38)
        payload[3], payload[4], payload[15] = 1, 4, 120
        raw_status = protocol._build_feaa(0x80, 0, payload)
        encrypted_status = protocol._encrypt_cbff(raw_status, serial)

        coordinator._parse_response(encrypted_status)
        await asyncio.sleep(0)

        assert protocol.v21_mode
        coordinator._send_v21_handshake.assert_awaited_once()
        assert not coordinator.data["connected"]
        assert coordinator._notification_data is None

        ack = protocol._encrypt_cbff(protocol._build_feaa(0x86, 0, b"\x01"), serial)
        coordinator._parse_response(ack)
        assert coordinator._v21_handshake_authenticated
        assert not coordinator.data["connected"]
        coordinator._parse_response(encrypted_status)
        assert coordinator.data["connected"]
        assert coordinator._notification_data == encrypted_status

    @pytest.mark.asyncio
    async def test_failed_handshake_can_be_retried(self):
        """A failed handshake does not prevent the next encrypted status retry."""
        coordinator = create_mock_coordinator()
        coordinator._write_gatt = AsyncMock(side_effect=RuntimeError("write failed"))
        coordinator._v21_handshake_sent = True

        await coordinator._send_v21_handshake(bytearray([0x01]))

        assert coordinator._v21_handshake_sent is False
        with pytest.raises(BleakError, match="handshake could not be sent"):
            await coordinator._wait_for_v21_handshake()


class TestDetectProtocol:
    """Tests for protocol detection logic."""

    def test_detect_cbff_protocol(self):
        """Test CBFF protocol detection."""
        coordinator = create_mock_coordinator()

        data = bytearray([0xCB, 0xFF] + [0x00] * 30)
        protocol, parse_data = coordinator._detect_protocol(data, 0xCBFF)

        assert protocol == coordinator._protocols[6]
        assert parse_data == data

    def test_detect_abba_protocol(self):
        """Test ABBA protocol detection."""
        coordinator = create_mock_coordinator()

        data = bytearray([0xAB, 0xBA] + [0x00] * 19)
        protocol, parse_data = coordinator._detect_protocol(data, 0xABBA)

        assert protocol == coordinator._protocols[5]

    def test_detect_abba_by_device_flag(self):
        """Test ABBA detection when device flag is set."""
        coordinator = create_mock_coordinator()
        coordinator._is_abba_device = True

        data = bytearray([0x00, 0x00] + [0x00] * 19)
        protocol, parse_data = coordinator._detect_protocol(data, 0x0000)

        assert protocol == coordinator._protocols[5]

    def test_detect_aa55_unencrypted(self):
        """Test AA55 unencrypted protocol detection."""
        coordinator = create_mock_coordinator()

        data = bytearray(18)
        data[0], data[1] = 0xAA, 0x55
        protocol, parse_data = coordinator._detect_protocol(data, 0xAA55)

        assert protocol == coordinator._protocols[1]

    def test_detect_aa66_unencrypted(self):
        """Test AA66 unencrypted protocol detection."""
        coordinator = create_mock_coordinator()

        data = bytearray(20)
        data[0], data[1] = 0xAA, 0x66
        protocol, parse_data = coordinator._detect_protocol(data, 0xAA66)

        assert protocol == coordinator._protocols[3]

    def test_detect_aa55_encrypted(self):
        """Test AA55 encrypted (48 bytes) protocol detection."""
        from diesel_heater_ble import _encrypt_data

        coordinator = create_mock_coordinator()

        # Create unencrypted AA55 data
        plain = bytearray(48)
        plain[0], plain[1] = 0xAA, 0x55

        # Encrypt it
        encrypted = _encrypt_data(plain)

        protocol, parse_data = coordinator._detect_protocol(encrypted, 0)

        assert protocol == coordinator._protocols[2]

    def test_detect_aa66_encrypted(self):
        """Test AA66 encrypted (48 bytes) protocol detection."""
        from diesel_heater_ble import _encrypt_data

        coordinator = create_mock_coordinator()

        # Create unencrypted AA66 data
        plain = bytearray(48)
        plain[0], plain[1] = 0xAA, 0x66

        # Encrypt it
        encrypted = _encrypt_data(plain)

        protocol, parse_data = coordinator._detect_protocol(encrypted, 0)

        assert protocol == coordinator._protocols[4]

    def test_detect_unknown_protocol(self):
        """Test unknown protocol returns None."""
        coordinator = create_mock_coordinator()

        data = bytearray([0x12, 0x34] + [0x00] * 16)
        protocol, parse_data = coordinator._detect_protocol(data, 0x1234)

        assert protocol is None
        assert parse_data is None

    def test_detect_short_data(self):
        """Test short data returns None."""
        coordinator = create_mock_coordinator()

        data = bytearray([0xAA, 0x55, 0x00])  # Too short
        protocol, parse_data = coordinator._detect_protocol(data, 0xAA55)

        assert protocol is None


# ---------------------------------------------------------------------------
# Tests for CBFF decryption and temp_unit detection (lines 1147-1165)
# ---------------------------------------------------------------------------

class TestCBFFDecryption:
    """Tests for CBFF decryption status logging."""

    def test_cbff_decrypted_flag_logged(self):
        """Test CBFF decrypted flag triggers info log."""
        coordinator = create_mock_coordinator()
        coordinator._v21_handshake_sent = True
        coordinator.address = "AA:BB:CC:DD:EE:FF"

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 6
        mock_protocol.parse.return_value = {"_cbff_decrypted": True, "running_state": 1}

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(32)))

        data = bytearray([0xCB, 0xFF] + [0x00] * 30)
        coordinator._parse_response(data)

        # Should log decryption success
        coordinator._logger.info.assert_called()

    def test_cbff_suspect_data_logged(self):
        """Test CBFF suspect data triggers warning log."""
        coordinator = create_mock_coordinator()

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 6
        mock_protocol.parse.return_value = {
            "_cbff_data_suspect": True,
            "cbff_protocol_version": "1.2",
            "running_state": 0,
        }

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(32)))

        data = bytearray([0xCB, 0xFF] + [0x00] * 30)
        coordinator._parse_response(data)

        coordinator._logger.warning.assert_called()

    def test_temp_unit_detection_fahrenheit(self):
        """Test temp_unit detection sets Fahrenheit flag."""
        coordinator = create_mock_coordinator()
        coordinator._heater_uses_fahrenheit = False

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.parse.return_value = {"temp_unit": 1, "running_state": 1}

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(18)))

        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        assert coordinator._heater_uses_fahrenheit is True

    def test_temp_unit_detection_celsius(self):
        """Test temp_unit detection sets Celsius flag."""
        coordinator = create_mock_coordinator()
        coordinator._heater_uses_fahrenheit = True

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.parse.return_value = {"temp_unit": 0, "running_state": 1}

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(18)))

        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        assert coordinator._heater_uses_fahrenheit is False

    def test_aa66_fahrenheit_setting_keeps_telemetry_celsius(self):
        """AirHeaterBLE uses AA66's flag for display/commands, not telemetry."""
        coordinator = create_mock_coordinator()
        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 4
        mock_protocol.parse.return_value = {"temp_unit": 1, "running_state": 1}
        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(48)))

        coordinator._parse_response(bytearray([0xAA, 0x66] + [0x00] * 46))

        assert coordinator._heater_uses_fahrenheit is False
        assert coordinator._aa66_uses_fahrenheit_display is True

    def test_force_temp_unit_celsius_overrides_firmware_fahrenheit(self):
        """force_temp_unit=celsius ignores a firmware temp_unit=1 (issue #64)."""
        coordinator = create_mock_coordinator()
        coordinator._force_temp_unit = "celsius"
        coordinator._heater_uses_fahrenheit = True  # start from a non-default value

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.parse.return_value = {"temp_unit": 1, "running_state": 1}

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(18)))

        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        assert coordinator._heater_uses_fahrenheit is False

    def test_force_temp_unit_fahrenheit_overrides_firmware_celsius(self):
        """force_temp_unit=fahrenheit ignores a firmware temp_unit=0."""
        coordinator = create_mock_coordinator()
        coordinator._force_temp_unit = "fahrenheit"
        coordinator._heater_uses_fahrenheit = False

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.parse.return_value = {"temp_unit": 0, "running_state": 1}

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(18)))

        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        assert coordinator._heater_uses_fahrenheit is True

    def test_force_temp_unit_auto_follows_firmware(self):
        """force_temp_unit=auto preserves the existing firmware-driven behavior."""
        coordinator = create_mock_coordinator()
        coordinator._force_temp_unit = "auto"
        coordinator._heater_uses_fahrenheit = False

        mock_protocol = MagicMock()
        mock_protocol.protocol_mode = 1
        mock_protocol.parse.return_value = {"temp_unit": 1, "running_state": 1}

        coordinator._detect_protocol = MagicMock(return_value=(mock_protocol, bytearray(18)))

        data = bytearray([0xAA, 0x55] + [0x00] * 16)
        coordinator._parse_response(data)

        assert coordinator._heater_uses_fahrenheit is True


# ---------------------------------------------------------------------------
# Tests for post-status request (lines 1338-1342)
# ---------------------------------------------------------------------------

class TestPostStatusRequest:
    """Tests for post-command status request."""

    @pytest.mark.asyncio
    async def test_abba_post_status_sent(self):
        """Test ABBA sends follow-up status request after command."""
        coordinator = create_mock_coordinator()
        coordinator._write_gatt = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._characteristic = MagicMock()
        coordinator._notification_data = None

        # ABBA protocol needs post status
        mock_protocol = MagicMock()
        mock_protocol.needs_post_status = True
        mock_protocol.name = "ABBA"
        mock_protocol.build_command.return_value = bytearray([0xAB, 0xBA, 0x00, 0x00])
        coordinator._protocol = mock_protocol

        # Make the notification_data appear after first write
        async def set_notification_after_write(packet):
            coordinator._notification_data = bytearray([0x01])

        coordinator._write_gatt.side_effect = set_notification_after_write

        result = await coordinator._send_command(4, 5, timeout=0.2)  # Not command 1

        # Should have called build_command twice (original + status)
        assert mock_protocol.build_command.call_count == 2
        # Second call should be status request (command 1)
        assert mock_protocol.build_command.call_args_list[1][0][0] == 1

    @pytest.mark.asyncio
    async def test_no_post_status_for_status_command(self):
        """Test no post-status sent when command is already a status request."""
        coordinator = create_mock_coordinator()
        coordinator._write_gatt = AsyncMock()
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._characteristic = MagicMock()
        coordinator._notification_data = None

        mock_protocol = MagicMock()
        mock_protocol.needs_post_status = True
        mock_protocol.build_command.return_value = bytearray([0xAB, 0xBA, 0x00, 0x00])
        coordinator._protocol = mock_protocol

        # Make the notification_data appear after first write
        async def set_notification_after_write(packet):
            coordinator._notification_data = bytearray([0x01])

        coordinator._write_gatt.side_effect = set_notification_after_write

        result = await coordinator._send_command(1, 0, timeout=0.2)  # Command 1 = status request

        # Should only call build_command once (no post-status for status command)
        assert mock_protocol.build_command.call_count == 1


# ---------------------------------------------------------------------------
# Tests for auto-offset disable (lines 1654-1656)
# ---------------------------------------------------------------------------

class TestAutoOffsetDisable:
    """Tests for disabling auto-offset."""

    @pytest.mark.asyncio
    async def test_disable_auto_offset_resets_to_zero(self):
        """Test disabling auto-offset resets heater offset to 0."""
        coordinator = create_mock_coordinator()
        coordinator._current_heater_offset = 5
        coordinator.async_save_data = AsyncMock()
        coordinator.async_set_heater_offset = AsyncMock()
        coordinator._auto_offset_unsub = None
        coordinator._async_calculate_auto_offset = AsyncMock()
        coordinator.data["auto_offset_enabled"] = True

        await coordinator.async_set_auto_offset_enabled(False)

        coordinator.async_set_heater_offset.assert_called_once_with(0)
        assert coordinator.data["auto_offset_enabled"] is False

    @pytest.mark.asyncio
    async def test_disable_auto_offset_skips_if_already_zero(self):
        """Test disabling auto-offset doesn't call set_offset if already 0."""
        coordinator = create_mock_coordinator()
        coordinator._current_heater_offset = 0
        coordinator.async_save_data = AsyncMock()
        coordinator.async_set_heater_offset = AsyncMock()
        coordinator._auto_offset_unsub = None
        coordinator._async_calculate_auto_offset = AsyncMock()
        coordinator.data["auto_offset_enabled"] = True

        await coordinator.async_set_auto_offset_enabled(False)

        coordinator.async_set_heater_offset.assert_not_called()

    @pytest.mark.asyncio
    async def test_enable_auto_offset_triggers_calculation(self):
        """Test enabling auto-offset triggers initial calculation."""
        coordinator = create_mock_coordinator()
        coordinator._current_heater_offset = 0
        coordinator.async_save_data = AsyncMock()
        coordinator._async_calculate_auto_offset = AsyncMock()
        coordinator._auto_offset_unsub = None
        coordinator.data["auto_offset_enabled"] = False

        await coordinator.async_set_auto_offset_enabled(True)

        coordinator._async_calculate_auto_offset.assert_called_once()
        assert coordinator.data["auto_offset_enabled"] is True


# ---------------------------------------------------------------------------
# Tests for async_send_raw_command (lines 1658-1684)
# ---------------------------------------------------------------------------

class TestSendRawCommand:
    """Tests for raw command sending."""

    @pytest.mark.asyncio
    async def test_send_raw_command_success(self):
        """Test send_raw_command returns True on success."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        result = await coordinator.async_send_raw_command(99, 42)

        assert result is True
        coordinator._send_command.assert_called_once_with(99, 42)
        coordinator.async_request_refresh.assert_called_once()

    @pytest.mark.asyncio
    async def test_send_raw_command_failure(self):
        """Test send_raw_command returns False on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()

        result = await coordinator.async_send_raw_command(99, 42)

        assert result is False
        coordinator._logger.warning.assert_called()
        coordinator.async_request_refresh.assert_not_called()


# ---------------------------------------------------------------------------
# Tests for async_shutdown (lines 1686-1695)
# ---------------------------------------------------------------------------

class TestAsyncShutdown:
    """Tests for coordinator shutdown."""

    @pytest.mark.asyncio
    async def test_shutdown_cleans_up_auto_offset_listener(self):
        """Test shutdown cleans up external sensor listener."""
        coordinator = create_mock_coordinator()
        mock_unsub = MagicMock()
        coordinator._auto_offset_unsub = mock_unsub
        coordinator._cleanup_connection = AsyncMock()

        await coordinator.async_shutdown()

        mock_unsub.assert_called_once()
        assert coordinator._auto_offset_unsub is None

    @pytest.mark.asyncio
    async def test_shutdown_without_listener(self):
        """Test shutdown works when no listener registered."""
        coordinator = create_mock_coordinator()
        coordinator._auto_offset_unsub = None
        coordinator._cleanup_connection = AsyncMock()

        await coordinator.async_shutdown()

        coordinator._cleanup_connection.assert_called_once()

    @pytest.mark.asyncio
    async def test_shutdown_cleans_up_connection(self):
        """Test shutdown cleans up BLE connection."""
        coordinator = create_mock_coordinator()
        coordinator._auto_offset_unsub = None
        coordinator._cleanup_connection = AsyncMock()

        await coordinator.async_shutdown()

        coordinator._cleanup_connection.assert_called_once()

    @pytest.mark.asyncio
    async def test_consecutive_maybe_start_reserves_one_task_shutdown_cancels_it(self):
        """Two status updates reserve one in-run start, and unload cancels that task."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, cycles=1)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._burnoff.accumulator.cycles = 1
        coordinator._auto_offset_unsub = None
        coordinator._cleanup_connection = AsyncMock()
        tasks = _install_task_runner(coordinator)

        coordinator._burnoff.maybe_start_in_run()
        coordinator._burnoff.maybe_start_in_run()

        assert len(tasks) == 1
        reserved = coordinator._burnoff.start_task
        assert reserved is tasks[0]
        assert not reserved.done()

        await coordinator.async_shutdown()

        assert reserved.cancelled()
        assert coordinator._burnoff.start_task is None

    @pytest.mark.asyncio
    async def test_shutdown_cancels_in_progress_start_without_warning(self):
        """Unload cancels a start already inside start() before it can warn."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, cycles=1)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._burnoff.accumulator.cycles = 1
        coordinator._auto_offset_unsub = None
        coordinator._cleanup_connection = AsyncMock()

        entered = asyncio.Event()
        release = asyncio.Event()

        async def _blocked_start(*, shutdown_after: bool = True) -> None:
            entered.set()
            await release.wait()

        coordinator._burnoff.start = _blocked_start
        tasks = _install_task_runner(coordinator)

        coordinator._burnoff.maybe_start_in_run()
        await entered.wait()

        await coordinator.async_shutdown()

        assert len(tasks) == 1
        assert tasks[0].cancelled()
        assert coordinator._burnoff.start_task is None
        assert coordinator._burnoff.start_scheduled is False
        warning_messages = [str(call.args[0]) for call in coordinator._logger.warning.call_args_list if call.args]
        assert not any("Cannot start burn-off" in message for message in warning_messages)


# ---------------------------------------------------------------------------
# Tests for set_xxx method failure paths (lines 1475, 1507, 1522, etc.)
# ---------------------------------------------------------------------------

class TestSetMethodFailures:
    """Tests for set_xxx method failure paths."""

    @pytest.mark.asyncio
    async def test_set_heater_offset_failure(self):
        """Test async_set_heater_offset logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator._current_heater_offset = 0
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_set_heater_offset(5)

        coordinator._logger.warning.assert_called()
        # Should not update state on failure
        assert coordinator._current_heater_offset == 0
        coordinator.async_request_refresh.assert_not_called()

    @pytest.mark.asyncio
    async def test_set_language_failure(self):
        """Test async_set_language logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["language"] = 0

        await coordinator.async_set_language(1)

        coordinator._logger.warning.assert_called()
        # Should not update state on failure
        assert coordinator.data["language"] == 0

    @pytest.mark.asyncio
    async def test_set_temp_unit_failure(self):
        """Test async_set_temp_unit logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["temp_unit"] = 0

        await coordinator.async_set_temp_unit(True)  # Try to set Fahrenheit

        coordinator._logger.warning.assert_called()
        assert coordinator.data["temp_unit"] == 0

    @pytest.mark.asyncio
    async def test_set_altitude_unit_failure(self):
        """Test async_set_altitude_unit logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["altitude_unit"] = 0

        await coordinator.async_set_altitude_unit(True)  # Try to set Feet

        coordinator._logger.warning.assert_called()
        assert coordinator.data["altitude_unit"] == 0

    @pytest.mark.asyncio
    async def test_set_high_altitude_failure(self):
        """Test async_set_high_altitude logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator._is_abba_device = True
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["high_altitude"] = 0

        await coordinator.async_set_high_altitude(True)

        coordinator._logger.warning.assert_called()
        assert coordinator.data["high_altitude"] == 0

    @pytest.mark.asyncio
    async def test_set_high_altitude_non_abba_device(self):
        """Test async_set_high_altitude warns on non-ABBA device."""
        coordinator = create_mock_coordinator()
        coordinator._is_abba_device = False
        coordinator._send_command = AsyncMock()

        await coordinator.async_set_high_altitude(True)

        # Should warn and not send command
        coordinator._logger.warning.assert_called()
        coordinator._send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_set_tank_volume_failure(self):
        """Test async_set_tank_volume logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["tank_volume"] = 0

        await coordinator.async_set_tank_volume(5)

        coordinator._logger.warning.assert_called()
        assert coordinator.data["tank_volume"] == 0

    @pytest.mark.asyncio
    async def test_set_pump_type_failure(self):
        """Test async_set_pump_type logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["pump_type"] = 0

        await coordinator.async_set_pump_type(2)

        coordinator._logger.warning.assert_called()
        assert coordinator.data["pump_type"] == 0

    @pytest.mark.asyncio
    async def test_set_backlight_failure(self):
        """Test async_set_backlight logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator.async_request_refresh = AsyncMock()
        coordinator.data["backlight"] = 50

        await coordinator.async_set_backlight(100)

        coordinator._logger.warning.assert_called()
        assert coordinator.data["backlight"] == 50

    @pytest.mark.asyncio
    async def test_sync_time_failure(self):
        """Test async_sync_time logs warning on failure."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        coordinator._send_command = AsyncMock(return_value=False)

        await coordinator.async_sync_time()

        coordinator._logger.warning.assert_called()


# ---------------------------------------------------------------------------
# Max-power burn-off (soot burn-off) before shutdown
# ---------------------------------------------------------------------------

def _enable_burnoff(coordinator, duration: int = 10) -> None:
    """Enable burn-off on a mock coordinator config entry."""
    coordinator.config_entry.data = {
        **coordinator.config_entry.data,
        CONF_BURNOFF_ENABLED: True,
        CONF_BURNOFF_DURATION: duration,
    }


def _enable_in_run(coordinator, *, cycles: int = 0, hours: int = 0, duration: int = 10) -> None:
    """Enable automatic burn-off with in-run thresholds."""
    coordinator.config_entry.data = {
        **coordinator.config_entry.data,
        CONF_BURNOFF_ENABLED: True,
        CONF_BURNOFF_DURATION: duration,
        CONF_BURNOFF_AFTER_CYCLES: cycles,
        CONF_BURNOFF_AFTER_HOURS: hours,
    }


def _set_heating(coordinator, step: int = RUNNING_STEP_RUNNING) -> None:
    """Mark the heater as on and actively heating."""
    coordinator.data["running_state"] = RUNNING_STATE_ON
    coordinator.data["running_step"] = step


def _install_task_runner(coordinator) -> list:
    """Run hass.async_create_task coroutines on the test event loop."""
    tasks: list = []

    def _create_task(coro, *args, **kwargs):
        task = asyncio.create_task(coro)
        tasks.append(task)
        return task

    coordinator.hass.async_create_task = _create_task
    return tasks


class TestBurnoffOnShutdown:
    """Tests for max-power burn-off before shutdown."""

    @pytest.mark.asyncio
    async def test_turn_off_starts_burnoff_in_temperature_mode(self):
        """Off in Temperature mode switches to Level 10 and does not power off yet."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator, duration=10)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator.data["set_level"] = 4
        coordinator.data["set_temp"] = 21
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.shutdown_after is True
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.saved_temp == 21
        # Mode switch to Level, then max level — not the power-off command
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_LEVEL) in commands
        assert (4, MAX_LEVEL) in commands
        assert (3, 0) not in commands
        coordinator._burnoff.schedule_wait.assert_called_once()

    @pytest.mark.asyncio
    async def test_complete_restores_mode_before_power_off(self):
        """Completing burn-off restores Temperature mode then sends power-off."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_level = 4
        coordinator._burnoff.cycle.saved_temp = 21

        await coordinator._burnoff.complete()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert commands[0] == (2, RUNNING_MODE_TEMPERATURE)
        assert commands[1] == (4, 21)
        assert commands[-1] == (3, 0)
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_turn_on_cancels_burnoff_and_restores_mode(self):
        """Turning on during burn-off cancels delayed off and restores mode."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 22
        coordinator._burnoff.task = asyncio.create_task(asyncio.sleep(60))

        await coordinator.async_turn_on()

        assert coordinator.burnoff_active is False
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (4, 22) in commands
        assert (3, 1) in commands
        assert (3, 0) not in commands

    @pytest.mark.asyncio
    async def test_skip_when_already_off(self):
        """Burn-off is skipped when the heater is already off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator.data["running_state"] = 0
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_skip_when_cooldown(self):
        """Burn-off is skipped when the ECU is already in cooldown."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_skip_when_ventilation(self):
        """Burn-off is skipped in ventilation mode."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_mode"] = RUNNING_MODE_VENTILATION
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_immediate_skips_burnoff(self):
        """immediate=True powers off without starting burn-off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_off(immediate=True)

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_disabled_skips_burnoff(self):
        """Burn-off is skipped when the feature is disabled."""
        coordinator = create_mock_coordinator()
        coordinator.config_entry.data = {
            **coordinator.config_entry.data,
            CONF_BURNOFF_ENABLED: False,
        }
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_default_disabled_skips_burnoff(self):
        """Burn-off is off by default when the config key is unset."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator._send_command = AsyncMock(return_value=True)

        assert coordinator.burnoff_enabled is False
        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_duplicate_off_skips_remaining_and_powers_off(self):
        """A second off while burn-off is waiting restores and powers off now."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21

        await coordinator.async_turn_off()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (4, 21) in commands
        assert commands[-1] == (3, 0)
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_run_burnoff_does_not_shutdown(self):
        """Run burn-off button uses max power without scheduling shutdown."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator.data["set_level"] = 3
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_run_burnoff()

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.shutdown_after is False
        coordinator._send_command.assert_called_with(4, MAX_LEVEL)

        await coordinator._burnoff.complete()
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (3, 0) not in commands
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_run_burnoff_skips_ventilation(self):
        """Run Burn-off does not switch ventilation into max-power heating."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_VENTILATION
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_run_burnoff()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_not_called()
        coordinator._burnoff.schedule_wait.assert_not_called()

    @pytest.mark.asyncio
    async def test_run_burnoff_skips_ventilation_step(self):
        """Run Burn-off does not switch a ventilation step into heating."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator.data["running_step"] = RUNNING_STEP_VENTILATION
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_run_burnoff()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_not_called()
        coordinator._burnoff.schedule_wait.assert_not_called()

    @pytest.mark.parametrize("step", [RUNNING_STEP_STANDBY, RUNNING_STEP_COOLDOWN])
    @pytest.mark.asyncio
    async def test_run_burnoff_skips_non_combustion_step(self, step):
        """Run Burn-off does not re-ignite or interrupt shutdown."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_step"] = step
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_run_burnoff()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_not_called()
        coordinator._burnoff.schedule_wait.assert_not_called()

    @pytest.mark.asyncio
    async def test_power_off_now_restores_then_offs(self):
        """Power Off Now restores saved mode then sends immediate off."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_LEVEL
        coordinator._burnoff.cycle.saved_level = 5
        coordinator._burnoff.task = asyncio.create_task(asyncio.sleep(60))

        await coordinator.async_power_off_now()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_LEVEL) in commands
        assert (4, 5) in commands
        assert commands[-1] == (3, 0)
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_persists_and_resumes_after_restart(self):
        """In-progress burn-off is persisted and resumed with remaining time."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator.data["set_temp"] = 20
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_start_burnoff(shutdown_after=True)

        saved = coordinator._store.async_save.call_args[0][0]
        payload = saved[STORAGE_KEY_BURNOFF]
        assert payload["active"] is True
        assert payload["phase"] == "running"
        assert payload["shutdown_after"] is True
        assert payload["saved_mode"] == RUNNING_MODE_TEMPERATURE
        assert payload["ends_at"] is not None

        resumed = create_mock_coordinator()
        resumed._burnoff.schedule_wait = MagicMock()
        await resumed._burnoff.load_state(payload)

        assert resumed.burnoff_active is True
        assert resumed._burnoff.cycle.phase.value == "awaiting_status"
        assert resumed._burnoff.cycle.shutdown_after is True
        assert resumed._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert resumed.burnoff_remaining_seconds is not None
        resumed._burnoff.schedule_wait.assert_called_once()

    @pytest.mark.asyncio
    async def test_wait_completes_when_timer_already_elapsed(self):
        """Wait task completes immediately when remaining time is zero."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_LEVEL
        coordinator._burnoff.cycle.saved_level = 2
        coordinator._burnoff.cycle.ends_at = datetime.now(UTC) - timedelta(seconds=1)

        await coordinator._burnoff.wait()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_any_call(3, 0)

    @pytest.mark.asyncio
    async def test_ignores_set_level_during_burnoff(self):
        """User level changes are ignored while burn-off is active."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.applying = False
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_level(3)

        coordinator._send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_ignores_set_mode_during_burnoff(self):
        """User mode changes are ignored while burn-off is active."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.applying = False
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_mode(RUNNING_MODE_TEMPERATURE)

        coordinator._send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_ignores_set_temperature_during_burnoff(self):
        """User temperature changes are ignored while burn-off is active."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.applying = False
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_set_temperature(22)

        coordinator._send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_abba_off_during_burnoff_restores_then_toggles_off(self):
        """ABBA off during an active heating burn-off restores then sends off."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        _set_heating(coordinator)
        coordinator.data["set_level"] = 6
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._notification_data = bytearray((0xAB, 0xBA, 0x11, 0xCC, 1))
        coordinator._send_command_unlocked = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_LEVEL
        coordinator._burnoff.cycle.saved_level = 4

        await coordinator.async_turn_off()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_LEVEL) in commands
        # ABBA restores level with down steps, from its sixth step back to 4.
        assert commands.count((5, -1)) == 2
        assert coordinator._send_command_unlocked.await_args_list == [call(1, 0), call(3, 0)]
        assert coordinator.burnoff_active is False

    def _active_burnoff(self, coordinator) -> None:
        """Mark burn-off as in progress with a saved Temperature setpoint."""
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._send_command_unlocked = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21
        coordinator._burnoff.task = asyncio.create_task(asyncio.sleep(60))

    @pytest.mark.asyncio
    async def test_external_cooldown_aborts_without_restore(self):
        """ECU cooldown aborts the wait but defers restore until settings can stick."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN

        await coordinator._burnoff.abort_on_external_shutdown()

        coordinator._send_command.assert_not_called()
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RESTORING
        assert coordinator.burnoff_active is True

    @pytest.mark.asyncio
    async def test_external_off_aborts_burnoff_and_restores(self):
        """ECU off during burn-off restores mode and does not power off."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        coordinator.data["running_state"] = RUNNING_STATE_OFF

        await coordinator._burnoff.abort_on_external_shutdown()

        assert coordinator.burnoff_active is False
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (4, 21) in commands
        assert (3, 0) not in commands

    @pytest.mark.asyncio
    async def test_abort_skipped_while_still_running(self):
        """Burn-off continues when the heater is still ON and heating."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        task = coordinator._burnoff.task

        try:
            await coordinator._burnoff.abort_on_external_shutdown()

            assert coordinator.burnoff_active is True
            coordinator._send_command.assert_not_called()
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    @pytest.mark.asyncio
    async def test_abort_skipped_when_on_and_standby(self):
        """Auto Start/Stop idle (ON + standby) does not abort burn-off."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        task = coordinator._burnoff.task

        try:
            await coordinator._burnoff.abort_on_external_shutdown()

            assert coordinator.burnoff_active is True
            coordinator._send_command.assert_not_called()
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    @pytest.mark.asyncio
    async def test_duplicate_abort_does_not_restore_twice(self):
        """A second abort after cancel does not send another restore."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN

        await coordinator._burnoff.abort_on_external_shutdown()
        coordinator._send_command.reset_mock()

        await coordinator._burnoff.abort_on_external_shutdown()

        coordinator._send_command.assert_not_called()
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RESTORING

    def test_schedule_abort_on_cooldown(self):
        """Successful cooldown parse schedules one abort task and sets cancel."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        created: list = []

        def _create_task(coro):
            created.append(coro)
            coro.close()
            return MagicMock()

        coordinator.hass.async_create_task = _create_task

        coordinator._burnoff.schedule_abort_if_ecu_stopped()

        assert len(created) == 1
        assert coordinator._burnoff.cancel_event.is_set()

    def test_schedule_abort_skipped_when_cancel_event_set(self):
        """Already-cancelled burn-off does not spawn another abort task."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cancel_event.set()
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN

        coordinator._burnoff.schedule_abort_if_ecu_stopped()

        coordinator.hass.async_create_task.assert_not_called()

    @pytest.mark.asyncio
    async def test_standby_on_skips_burnoff(self):
        """Auto Start/Stop idle (ON + standby) must not start max-power burn-off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator._send_command = AsyncMock(return_value=True)

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_ignition_starts_burnoff(self):
        """Off during ignition still starts burn-off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator, RUNNING_STEP_IGNITION)
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is True
        assert (3, 0) not in [
            call[0] for call in coordinator._send_command.call_args_list
        ]

    @pytest.mark.asyncio
    async def test_self_test_starts_burnoff(self):
        """Off during self-test still starts burn-off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator, RUNNING_STEP_SELF_TEST)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is True

    @pytest.mark.asyncio
    async def test_complete_skips_power_off_when_already_in_cooldown(self):
        """Timer complete must not send off if the ECU already started cooldown."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21

        await coordinator._burnoff.complete()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (3, 0) not in commands
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RESTORING
        assert coordinator.burnoff_active is True

    @pytest.mark.asyncio
    async def test_complete_keeps_snapshot_when_restore_fails(self):
        """Failed BLE restore must not throw away the snapshot."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=False)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21

        await coordinator._burnoff.complete()

        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RESTORING
        assert coordinator.burnoff_active is True
        assert (3, 0) not in [
            call[0] for call in coordinator._send_command.call_args_list
        ]
        assert coordinator._burnoff.cycle.shutdown_after is True
        coordinator._burnoff.restore_saved_mode = AsyncMock(return_value=True)
        coordinator._power_off = AsyncMock()
        await coordinator._burnoff.try_snapshot_write()
        coordinator._power_off.assert_awaited_once()
        assert not coordinator.burnoff_active


    @pytest.mark.asyncio
    async def test_restore_after_cooldown_ends(self):
        """After a cooldown abort, restore runs once the ECU can accept settings."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        await coordinator._burnoff.abort_on_external_shutdown()
        coordinator._send_command.reset_mock()

        coordinator.data["running_state"] = RUNNING_STATE_OFF
        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        await coordinator._burnoff.try_snapshot_write()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (4, 21) in commands
        assert (3, 0) not in commands
        assert coordinator.burnoff_active is False
        assert coordinator._burnoff.cycle.phase != BurnoffPhase.RESTORING

    @pytest.mark.asyncio
    async def test_turn_on_applies_pending_restore_after_cooldown_abort(self):
        """Heat after an external abort restores the snapshot before power-on."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 1
        self._active_burnoff(coordinator)
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        await coordinator._burnoff.abort_on_external_shutdown()
        coordinator._send_command.reset_mock()

        coordinator.data["running_state"] = RUNNING_STATE_OFF
        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        await coordinator.async_turn_on()

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (4, 21) in commands
        assert (3, 1) in commands
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_load_expired_does_not_complete_before_status(self):
        """Expired timer after HA restart must wait for ECU status before off."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.schedule_wait = MagicMock()
        coordinator._burnoff.complete = AsyncMock()
        payload = {
            "active": True,
            "shutdown_after": True,
            "ends_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
            "saved_mode": RUNNING_MODE_TEMPERATURE,
            "saved_level": 4,
            "saved_temp": 20,
        }

        await coordinator._burnoff.load_state(payload)

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.AWAITING_STATUS
        coordinator._burnoff.schedule_wait.assert_not_called()
        coordinator._burnoff.complete.assert_not_called()

    @pytest.mark.asyncio
    async def test_resume_reapplies_max_power_when_still_heating(self):
        """After restart, first heating status re-sends Level 10."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.AWAITING_STATUS
        coordinator._burnoff.cycle.ends_at = datetime.now(UTC) + timedelta(minutes=5)
        coordinator._burnoff.schedule_wait = MagicMock()

        tasks: list = []

        def _create_task(coro):
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

        coordinator.hass.async_create_task = _create_task
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RUNNING
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        assert len(tasks) == 1
        await tasks[0]

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_LEVEL) in commands
        assert (4, MAX_LEVEL) in commands
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RUNNING

    @pytest.mark.asyncio
    async def test_resume_expired_completes_after_heating_status(self):
        """Expired resume completes restore+off once the ECU is still heating."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.AWAITING_STATUS
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_LEVEL
        coordinator._burnoff.cycle.saved_level = 3
        coordinator._burnoff.cycle.ends_at = datetime.now(UTC) - timedelta(seconds=1)

        tasks: list = []

        def _create_task(coro):
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

        coordinator.hass.async_create_task = _create_task
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RUNNING
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        assert len(tasks) == 1
        await tasks[0]

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_LEVEL) in commands
        assert (4, 3) in commands
        assert (3, 0) in commands
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_disable_switch_cancels_burnoff_and_restores_without_off(self):
        """Turning the feature off mid-cycle restores mode and keeps heating."""
        coordinator = create_mock_coordinator()
        _set_heating(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 19
        coordinator._burnoff.task = asyncio.create_task(asyncio.sleep(60))

        await coordinator.async_set_burnoff_enabled(False)

        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (4, 19) in commands
        assert (3, 0) not in commands
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_turn_off_during_pending_restore_does_not_power_off(self):
        """Off while ECU is already stopping must not send another off."""
        coordinator = create_mock_coordinator()
        self._active_burnoff(coordinator)
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        await coordinator._burnoff.abort_on_external_shutdown()
        coordinator._send_command.reset_mock()

        await coordinator.async_turn_off()

        assert (3, 0) not in [
            call[0] for call in coordinator._send_command.call_args_list
        ]

    @pytest.mark.asyncio
    async def test_wait_uses_hass_background_task(self):
        """Burn-off wait must be tracked as an HA background task."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.ends_at = datetime.now(UTC) + timedelta(minutes=1)

        try:
            coordinator._burnoff.schedule_wait()
            coordinator.hass.async_create_background_task.assert_called_once()
        finally:
            task = coordinator._burnoff.task
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task

    def test_ecu_cannot_restore_during_cooldown(self):
        """Mode/setpoint writes during cooldown are treated as non-sticky."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN

        assert coordinator._burnoff.ecu_can_restore() is False

        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        assert coordinator._burnoff.ecu_can_restore() is True


class TestUnifiedBurnoff:
    """In-run burn-off, dirty HA Off, and deferred LCD Off."""

    def _seed_status(self, coordinator, *, state, step, mode=RUNNING_MODE_TEMPERATURE):
        coordinator.data["running_state"] = state
        coordinator.data["running_step"] = step
        coordinator.data["running_mode"] = mode
        coordinator._burnoff.observe_status()

    @pytest.mark.asyncio
    async def test_hours_accumulate_in_level_and_temperature(self):
        """RUNNING time in Level and Temperature modes counts toward burn-off hours."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._update_runtime_tracking(15)
        assert coordinator._burnoff.accumulator.heating_seconds == 15

        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator._update_runtime_tracking(15)
        assert coordinator._burnoff.accumulator.heating_seconds == 30
        assert coordinator.burnoff_hours_since == 0.01

    @pytest.mark.asyncio
    async def test_controller_idle_increments_cycle_once(self):
        """Heating to standby while ON counts one cycle; cooldown then standby does not double."""
        coordinator = create_mock_coordinator()
        tasks = _install_task_runner(coordinator)
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_COOLDOWN
        )
        assert coordinator._burnoff.accumulator.cycles == 1
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_STANDBY
        )
        assert coordinator._burnoff.accumulator.cycles == 1
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_ha_off_does_not_count_as_controller_cycle(self):
        """HA-initiated power-off must not increment the controller cycle counter."""
        coordinator = create_mock_coordinator()
        tasks = _install_task_runner(coordinator)
        coordinator._burnoff.ha_power_off = True
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_COOLDOWN
        )
        assert coordinator._burnoff.accumulator.cycles == 0
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_cycle_threshold_starts_in_run_on_next_running(self):
        """After N controller cycles, burn-off starts on the next RUNNING step."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, cycles=1)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        coordinator.data["set_temp"] = 21
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)

        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_STANDBY
        )
        assert coordinator.burnoff_active is False
        assert coordinator._burnoff.accumulator.pending is True

        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_IGNITION
        )
        assert coordinator.burnoff_active is False

        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.shutdown_after is False
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_LEVEL) in commands
        assert (4, MAX_LEVEL) in commands
        assert (3, 0) not in commands

        await coordinator._burnoff.complete()
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) in commands
        assert (3, 0) not in commands
        assert coordinator._burnoff.accumulator.cycles == 0
        assert coordinator._burnoff.accumulator.pending is False

    @pytest.mark.asyncio
    async def test_hours_threshold_starts_in_run_mid_run(self):
        """Hours threshold starts in-run burn-off while still RUNNING."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, hours=1)
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator.data["set_level"] = 3
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)

        coordinator._burnoff.accumulator.heating_seconds = 3600
        coordinator._update_runtime_tracking(15)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.shutdown_after is False

    @pytest.mark.asyncio
    async def test_ha_off_while_clean_powers_off_immediately(self):
        """HA Off after a successful burn-off does not start another cycle."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = False
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_LEVEL
        coordinator._burnoff.cycle.saved_level = 3

        await coordinator._burnoff.complete()
        coordinator._send_command.reset_mock()
        _set_heating(coordinator)

        await coordinator.async_turn_off()

        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_called_once_with(3, 0)

    @pytest.mark.asyncio
    async def test_lcd_off_sets_pending_and_next_running_in_runs(self):
        """Controller power Off while dirty defers burn-off until the next RUNNING."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)

        self._seed_status(
            coordinator,
            state=RUNNING_STATE_ON,
            step=RUNNING_STEP_RUNNING,
            mode=RUNNING_MODE_LEVEL,
        )
        self._seed_status(
            coordinator,
            state=RUNNING_STATE_OFF,
            step=RUNNING_STEP_STANDBY,
            mode=RUNNING_MODE_LEVEL,
        )

        assert coordinator._burnoff.accumulator.pending is True
        assert coordinator.burnoff_active is False
        coordinator._send_command.assert_not_called()

        self._seed_status(
            coordinator,
            state=RUNNING_STATE_ON,
            step=RUNNING_STEP_RUNNING,
            mode=RUNNING_MODE_LEVEL,
        )
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.shutdown_after is False

    @pytest.mark.asyncio
    async def test_lcd_off_during_burnoff_reuses_stashed_setpoint(self):
        """LCD off then on resumes burn-off with the pre-burn-off mode, not level 10."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, hours=1, duration=15)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)
        ends_at = datetime.now(UTC) + timedelta(minutes=12)

        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator.data["set_level"] = MAX_LEVEL
        coordinator.data["set_temp"] = 10
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = False
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_level = 4
        coordinator._burnoff.cycle.saved_temp = 21
        coordinator._burnoff.cycle.saved_protocol_state = {"heatgenie_run_mode": 0}
        coordinator._burnoff.cycle.ends_at = ends_at

        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        coordinator._burnoff.observe_status()
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        await asyncio.gather(*tasks)
        tasks.clear()

        coordinator._send_command.assert_not_called()
        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.pending is False
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.PAUSED
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.saved_level == 4
        assert coordinator._burnoff.cycle.saved_temp == 21
        assert coordinator._burnoff.cycle.ends_at == ends_at

        coordinator.data["running_state"] = RUNNING_STATE_OFF
        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        coordinator._burnoff.observe_status()
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        if tasks:
            await asyncio.gather(*tasks)
            tasks.clear()

        coordinator._send_command.assert_not_called()
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.PAUSED
        assert coordinator._burnoff.cycle.saved_temp == 21
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE

        persisted = coordinator._burnoff.storage_payload()
        restored = create_mock_coordinator()
        restored._burnoff.schedule_wait = MagicMock()
        await restored._burnoff.load_state(persisted)
        assert restored._burnoff.cycle.phase == BurnoffPhase.PAUSED
        assert restored._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert restored._burnoff.cycle.saved_level == 4
        assert restored._burnoff.cycle.saved_temp == 21
        assert restored._burnoff.cycle.saved_protocol_state == {"heatgenie_run_mode": 0}
        assert restored._burnoff.cycle.ends_at is not None
        assert abs((restored._burnoff.cycle.ends_at - ends_at).total_seconds()) < 1
        restored._burnoff.schedule_wait.assert_not_called()

        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator.data["set_level"] = MAX_LEVEL
        coordinator.data["set_temp"] = 10
        coordinator._burnoff.observe_status()
        coordinator._burnoff.schedule_abort_if_ecu_stopped()
        await asyncio.gather(*tasks)

        assert coordinator.burnoff_active is True
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RUNNING
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.saved_level == 4
        assert coordinator._burnoff.cycle.saved_temp == 21
        assert coordinator._burnoff.cycle.saved_protocol_state == {"heatgenie_run_mode": 0}
        assert coordinator._burnoff.cycle.ends_at == ends_at
        commands = [call[0] for call in coordinator._send_command.call_args_list]
        assert (2, RUNNING_MODE_TEMPERATURE) not in commands
        assert (4, 21) not in commands

    @pytest.mark.asyncio
    async def test_parse_error_off_does_not_set_pending(self):
        """Forcing running_state=0 without observe (parse-error path) is not LCD Off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        coordinator.data["running_state"] = 0
        coordinator.data["running_step"] = 0

        assert coordinator._burnoff.accumulator.pending is False

    @pytest.mark.asyncio
    async def test_power_off_now_does_not_set_pending(self):
        """Power Off Now skips burn-off and must not defer one to the next start."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        _set_heating(coordinator)
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)

        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        await coordinator.async_power_off_now()
        self._seed_status(
            coordinator, state=RUNNING_STATE_OFF, step=RUNNING_STEP_STANDBY
        )

        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator.burnoff_active is False
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_abort_keeps_accumulator_complete_resets(self):
        """External abort keeps soot load; a successful complete clears it."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator._burnoff.accumulator.heating_seconds = 120.0
        coordinator._burnoff.accumulator.cycles = 2
        coordinator.data["running_state"] = RUNNING_STATE_OFF
        coordinator.data["running_step"] = RUNNING_STEP_STANDBY
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21

        await coordinator._burnoff.abort_on_external_shutdown()

        assert coordinator._burnoff.accumulator.heating_seconds == 120.0
        assert coordinator._burnoff.accumulator.cycles == 2
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.PAUSED
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.saved_temp == 21

        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = False
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21
        await coordinator._burnoff.complete()

        assert coordinator._burnoff.accumulator.heating_seconds == 0.0
        assert coordinator._burnoff.accumulator.cycles == 0
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.accumulator.just_completed is True

    @pytest.mark.asyncio
    async def test_accumulator_persists_across_save_and_load(self):
        """Soot-load counters and pending survive Home Assistant restart."""
        coordinator = create_mock_coordinator()
        coordinator._burnoff.accumulator.heating_seconds = 7200.0
        coordinator._burnoff.accumulator.cycles = 3
        coordinator._burnoff.accumulator.pending = True
        coordinator._burnoff.accumulator.just_completed = False
        coordinator._burnoff.accumulator.in_run_aborts = 1
        coordinator._burnoff.accumulator.skip_in_run = True

        await coordinator.async_save_data()
        payload = coordinator._store.async_save.call_args[0][0][
            STORAGE_KEY_BURNOFF_ACCUMULATOR
        ]
        assert payload["seconds"] == 7200.0
        assert payload["cycles"] == 3
        assert payload["pending"] is True
        assert payload["in_run_aborts"] == 1
        assert payload["skip_in_run"] is True

        resumed = create_mock_coordinator()
        resumed._burnoff.load_accumulator(payload)
        assert resumed._burnoff.accumulator.heating_seconds == 7200.0
        assert resumed._burnoff.accumulator.cycles == 3
        assert resumed._burnoff.accumulator.pending is True
        assert resumed._burnoff.accumulator.in_run_aborts == 1
        assert resumed._burnoff.accumulator.skip_in_run is True

        legacy = create_mock_coordinator()
        legacy._burnoff.load_accumulator(
            {"seconds": 1.0, "cycles": 0, "pending": False}
        )
        assert legacy._burnoff.accumulator.in_run_aborts == 0
        assert legacy._burnoff.accumulator.skip_in_run is False

    @pytest.mark.asyncio
    async def test_thresholds_zero_do_not_in_run_without_pending(self):
        """Switch on and thresholds 0 must not start in-run without pending/LCD Off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._update_runtime_tracking(7200)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_complete_during_cooldown_resets_accumulator(self):
        """Timer complete clears soot even when restore waits for cooldown."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator._burnoff.accumulator.heating_seconds = 400.0
        coordinator._burnoff.accumulator.cycles = 2
        coordinator._burnoff.accumulator.pending = True
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_COOLDOWN
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = False
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21

        await coordinator._burnoff.complete()

        assert coordinator._burnoff.accumulator.heating_seconds == 0.0
        assert coordinator._burnoff.accumulator.cycles == 0
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.accumulator.just_completed is True
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.RESTORING
        assert coordinator.burnoff_active is True

        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        await coordinator._burnoff.try_snapshot_write()

        assert coordinator._burnoff.accumulator.heating_seconds == 0.0
        assert coordinator._burnoff.accumulator.cycles == 0
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator.burnoff_active is False

    @pytest.mark.asyncio
    async def test_idle_standby_off_does_not_set_pending(self):
        """LCD Off from Auto Start/Stop idle must not defer in-run burn-off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator._burnoff.accumulator.heating_seconds = 120.0
        coordinator._send_command = AsyncMock(return_value=True)
        tasks = _install_task_runner(coordinator)

        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_STANDBY
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_OFF, step=RUNNING_STEP_STANDBY
        )

        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator.burnoff_active is False
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_cooldown_off_sets_pending(self):
        """LCD Off from cooldown while dirty still defers in-run burn-off."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator)
        coordinator._send_command = AsyncMock(return_value=True)
        tasks = _install_task_runner(coordinator)

        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_RUNNING
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_ON, step=RUNNING_STEP_COOLDOWN
        )
        self._seed_status(
            coordinator, state=RUNNING_STATE_OFF, step=RUNNING_STEP_STANDBY
        )

        assert coordinator._burnoff.accumulator.pending is True
        assert coordinator.burnoff_active is False
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def test_ble_gap_does_not_dump_hours_into_burnoff(self):
        """A long BLE gap must not credit a full soot-hour on the next poll."""
        coordinator = create_mock_coordinator()
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL

        coordinator._update_runtime_tracking(3600)

        # Same two-interval cap as hour_tick_cap (one missed poll).
        assert coordinator._burnoff.accumulator.heating_seconds == UPDATE_INTERVAL * 2
        assert coordinator._daily_runtime_seconds == 3600

        coordinator._protocol_mode = 7  # Hcalory (5s poll -> 10s cap)
        coordinator._burnoff.accumulator.heating_seconds = 0.0
        coordinator._update_runtime_tracking(3600)
        assert coordinator._burnoff.accumulator.heating_seconds == UPDATE_INTERVAL_HCALORY * 2

    def _active_in_run(self, coordinator, *, remaining_seconds: int) -> None:
        """Mark an in-run burn-off as active with a known timer remaining."""
        coordinator.data["running_state"] = RUNNING_STATE_ON
        coordinator.data["running_step"] = RUNNING_STEP_RUNNING
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._burnoff.cycle.phase = BurnoffPhase.RUNNING
        coordinator._burnoff.cycle.shutdown_after = False
        coordinator._burnoff.cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        coordinator._burnoff.cycle.saved_temp = 21
        coordinator._burnoff.cycle.ends_at = datetime.now(UTC) + timedelta(
            seconds=remaining_seconds
        )
        coordinator._burnoff.task = None

    @pytest.mark.asyncio
    async def test_near_complete_in_run_abort_counts_as_success(self):
        """ECU abort near the end of in-run burn-off clears the soot load."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, hours=1, duration=10)
        coordinator._burnoff.accumulator.heating_seconds = 3600.0
        coordinator._burnoff.accumulator.cycles = 2
        # 60s left of 10 min (600s) is 10%, under the 20% near-complete ratio.
        self._active_in_run(coordinator, remaining_seconds=60)
        coordinator.data["running_state"] = RUNNING_STATE_OFF

        await coordinator._burnoff.abort_on_external_shutdown()

        assert coordinator._burnoff.accumulator.heating_seconds == 0.0
        assert coordinator._burnoff.accumulator.cycles == 0
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.accumulator.just_completed is True
        assert coordinator._burnoff.accumulator.skip_in_run is False

    @pytest.mark.asyncio
    async def test_near_complete_shutdown_abort_counts_as_success(self):
        """ECU abort near the end of HA Off burn-off also clears the soot load."""
        coordinator = create_mock_coordinator()
        _enable_burnoff(coordinator, duration=10)
        coordinator._burnoff.accumulator.heating_seconds = 3600.0
        coordinator._burnoff.accumulator.cycles = 2
        # 60s left of 10 min (600s) is 10%, under the 20% near-complete ratio.
        self._active_in_run(coordinator, remaining_seconds=60)
        coordinator._burnoff.cycle.shutdown_after = True
        coordinator.data["running_state"] = RUNNING_STATE_OFF

        await coordinator._burnoff.abort_on_external_shutdown()

        assert coordinator._burnoff.accumulator.heating_seconds == 0.0
        assert coordinator._burnoff.accumulator.cycles == 0
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.accumulator.just_completed is True
        assert coordinator._burnoff.accumulator.skip_in_run is False

    @pytest.mark.asyncio
    async def test_in_run_abort_retries_once_then_skips_threshold(self):
        """A second early in-run abort blocks hours/cycles until LCD pending."""
        coordinator = create_mock_coordinator()
        _enable_in_run(coordinator, hours=1, duration=10)
        coordinator._burnoff.accumulator.heating_seconds = 3600.0
        # 500s left of 10 min is ~83%, so this is an early abort, not success.
        self._active_in_run(coordinator, remaining_seconds=500)
        coordinator.data["running_state"] = RUNNING_STATE_OFF

        await coordinator._burnoff.abort_on_external_shutdown()

        assert coordinator._burnoff.accumulator.heating_seconds == 3600.0
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.accumulator.skip_in_run is False
        assert coordinator._burnoff.accumulator.in_run_aborts == 1
        assert coordinator._burnoff.cycle.phase == BurnoffPhase.PAUSED
        assert coordinator._burnoff.cycle.saved_mode == RUNNING_MODE_TEMPERATURE
        assert coordinator._burnoff.cycle.saved_temp == 21

        # Same early-abort remaining time as the first attempt above.
        self._active_in_run(coordinator, remaining_seconds=500)
        coordinator._burnoff.accumulator.pending = False
        coordinator.data["running_state"] = RUNNING_STATE_OFF
        await coordinator._burnoff.abort_on_external_shutdown()

        assert coordinator._burnoff.accumulator.skip_in_run is True
        assert coordinator._burnoff.accumulator.pending is False
        assert coordinator._burnoff.accumulator.heating_seconds == 3600.0

        coordinator._send_command.reset_mock()
        coordinator._burnoff.schedule_wait = MagicMock()
        tasks = _install_task_runner(coordinator)
        self._seed_status(
            coordinator,
            state=RUNNING_STATE_ON,
            step=RUNNING_STEP_RUNNING,
            mode=RUNNING_MODE_LEVEL,
        )
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        assert coordinator.burnoff_active is False
        assert coordinator._burnoff.accumulator.pending is False

        self._seed_status(
            coordinator,
            state=RUNNING_STATE_OFF,
            step=RUNNING_STEP_STANDBY,
            mode=RUNNING_MODE_LEVEL,
        )
        assert coordinator._burnoff.accumulator.pending is True
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


class TestBurnoffProtocolNativePaths:
    @pytest.mark.asyncio
    async def test_abba_max_power_uses_sixth_step(self):
        """ABBA burn-off uses its highest app-backed level, not generic level 10."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator.data["running_mode"] = RUNNING_MODE_LEVEL
        coordinator.async_set_level = AsyncMock(return_value=True)

        assert await coordinator.async_apply_burnoff_max_power(
            coordinator._burnoff.cycle
        ) is True
        coordinator.async_set_level.assert_awaited_once_with(ABBA_MAX_LEVEL)

    @pytest.mark.asyncio
    async def test_heatgenie_max_power_uses_manual_raw_mode(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_set_level = AsyncMock(return_value=True)

        assert await coordinator.async_apply_burnoff_max_power(
            coordinator._burnoff.cycle
        ) is True
        coordinator._send_command.assert_awaited_once_with(2, 1)
        coordinator.async_set_level.assert_awaited_once_with(MAX_LEVEL)

    @pytest.mark.asyncio
    async def test_heatgenie_restore_uses_saved_raw_mode_and_level(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_set_level = AsyncMock(return_value=True)
        cycle = coordinator._burnoff.cycle
        cycle.saved_mode = RUNNING_MODE_LEVEL
        cycle.saved_level = 4
        cycle.saved_protocol_state = {"heatgenie_run_mode": 1}

        assert await coordinator.async_restore_burnoff_snapshot(cycle) is True
        coordinator._send_command.assert_awaited_once_with(2, 1)
        coordinator.async_set_level.assert_awaited_once_with(4)

    @pytest.mark.asyncio
    async def test_heatgenie_restore_auto_mode_restores_its_target(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_set_temperature = AsyncMock(return_value=True)
        cycle = coordinator._burnoff.cycle
        cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        cycle.saved_temp = 21
        cycle.saved_protocol_state = {"heatgenie_run_mode": 0}

        assert await coordinator.async_restore_burnoff_snapshot(cycle) is True
        coordinator._send_command.assert_awaited_once_with(2, 0)
        coordinator.async_set_temperature.assert_awaited_once_with(21.0)

    @pytest.mark.asyncio
    async def test_heatgenie_restore_start_stop_does_not_write_auto_target(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator.async_set_temperature = AsyncMock(return_value=True)
        cycle = coordinator._burnoff.cycle
        cycle.saved_mode = RUNNING_MODE_TEMPERATURE
        cycle.saved_temp = 21
        cycle.saved_protocol_state = {"heatgenie_run_mode": 2}

        assert await coordinator.async_restore_burnoff_snapshot(cycle) is True
        coordinator._send_command.assert_awaited_once_with(2, 2)
        coordinator.async_set_temperature.assert_not_awaited()


# ---------------------------------------------------------------------------
# ThermoConnect Cronus transaction safety
# ---------------------------------------------------------------------------


class TestCronusTransactionSafety:
    """Exercise the record transport paths used by Webasto Cronus controllers."""

    def test_ignores_ack_for_a_different_record(self):
        coordinator = create_mock_coordinator()
        coordinator._cronus_pending_write_id = 0x30

        coordinator._handle_cronus_notification(bytearray((0, 0, 0, 0, 0x52, 0, 2, 0x31, 0)))

        assert not coordinator._cronus_write_event.is_set()

        coordinator._handle_cronus_notification(bytearray((0, 0, 0, 0, 0x52, 0, 2, 0x30, 0)))

        assert coordinator._cronus_write_event.is_set()
        assert coordinator._cronus_write_succeeded

    def test_records_rejected_acknowledgement(self):
        coordinator = create_mock_coordinator()
        coordinator._cronus_pending_write_id = 0x30

        coordinator._handle_cronus_notification(bytearray((0, 0, 0, 0, 0x52, 0, 2, 0x30, 1)))

        assert coordinator._cronus_write_event.is_set()
        assert not coordinator._cronus_write_succeeded

    @pytest.mark.asyncio
    async def test_cronus_snapshot_auto_syncs_app_clock_once_per_connection(self):
        """The app writes record 97 after its initial Cronus record exchange."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        values = {
            "h1_available": b"\x02",
            "air_state": b"\x00",
            "air_state_real": b"\x05",
            "air_mode": b"\x00",
        }

        async def read_record(name):
            value = values.get(name)
            if value is None:
                return False
            coordinator._cronus_records[name] = value
            return True

        coordinator._async_read_cronus_record = AsyncMock(side_effect=read_record)
        coordinator._async_write_cronus_record = AsyncMock(return_value=True)
        with patch(
            "custom_components.diesel_heater.coordinator.dt_util.utcnow",
            return_value=datetime(2026, 10, 24, 15, 4, 5),
        ):
            await coordinator._async_update_cronus_data()
            await coordinator._async_update_cronus_data()

        coordinator._async_write_cronus_record.assert_awaited_once_with(
            "time", bytes((15, 4, 5, 24, 10, 26))
        )
        assert coordinator._time_synced_this_connection

    @pytest.mark.asyncio
    async def test_rejects_partial_poll_instead_of_reusing_cached_state(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator._cronus_records = {
            "h1_available": b"\x02",
            "air_state": b"\x01",
            "air_state_real": b"\x03",
            "air_mode": b"\x02",
        }
        coordinator.data["cronus_state"] = 1

        current = {"h1_available": b"\x02", "air_state": b"\x01"}

        async def read_record(name):
            value = current.get(name)
            if value is None:
                return False
            coordinator._cronus_records[name] = value
            return True

        coordinator._async_read_cronus_record = AsyncMock(side_effect=read_record)

        with pytest.raises(UpdateFailed, match="required record air_state_real"):
            await coordinator._async_update_cronus_data()

        assert coordinator._cronus_records == current
        assert coordinator.data["cronus_state"] == 1

    @pytest.mark.asyncio
    async def test_clears_missing_optional_record_from_current_snapshot(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator.data["cronus_external_temperature"] = 15
        current = {
            "h1_available": b"\x02",
            "air_state": b"\x01",
            "air_state_real": b"\x03",
            "air_mode": b"\x02",
        }

        async def read_record(name):
            value = current.get(name)
            if value is None:
                return False
            coordinator._cronus_records[name] = value
            return True

        coordinator._async_read_cronus_record = AsyncMock(side_effect=read_record)

        result = await coordinator._async_update_cronus_data()

        assert result["cronus_state"] == 1
        assert "cronus_external_temperature" not in result

    @pytest.mark.asyncio
    async def test_selected_water_profile_tracks_a_fresh_snapshot(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator.config_entry.data[CONF_CRONUS_HEATER_MODEL] = "thermo_top_evo_5_diesel"
        coordinator._last_update_time = time.monotonic() - 3600
        coordinator._last_save_time = time.time()
        coordinator.async_save_data = AsyncMock()
        current = {
            "h1_available": b"\x01",
            "water_state": b"\x01",
            "water_state_real": b"\x03",
            "water_mode": b"\x00",
        }

        async def read_record(name):
            value = current.get(name)
            if value is None:
                return False
            coordinator._cronus_records[name] = value
            return True

        coordinator._async_read_cronus_record = AsyncMock(side_effect=read_record)

        result = await coordinator._async_update_cronus_data()

        assert result["cronus_controller_type"] == "water"
        assert result["hourly_fuel_consumption"] == 0.47
        assert result["daily_runtime_hours"] == pytest.approx(15 / 3600, abs=0.01)

    @pytest.mark.asyncio
    async def test_cronus_air_level_is_ventilation_only_and_clamped(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator.data.update(cronus_controller_type="air", cronus_mode="heating")
        coordinator._async_write_cronus_record = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_set_level(10)

        coordinator._async_write_cronus_record.assert_not_awaited()
        coordinator.data["cronus_mode"] = "ventilation"
        await coordinator.async_set_level(10)
        coordinator._async_write_cronus_record.assert_awaited_once_with("air_level", b"\x04")
        coordinator.async_request_refresh.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_power_uses_the_serialized_record_write(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator._async_write_cronus_record = AsyncMock(return_value=True)
        coordinator.async_request_refresh = AsyncMock()

        await coordinator.async_turn_on()

        coordinator._async_write_cronus_record.assert_awaited_once_with("power", b"\x01\x01")
        coordinator.async_request_refresh.assert_awaited_once()

class TestTimeSync:
    """Exercise only app-backed time synchronization paths."""

    @pytest.mark.parametrize("protocol_mode", (0, 6))
    @pytest.mark.asyncio
    async def test_async_sync_time_rejects_unsupported_protocols(self, protocol_mode):
        """No generic time command is sent to unsupported controller families."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = protocol_mode
        coordinator._send_command = AsyncMock(return_value=True)

        assert await coordinator.async_sync_time() is False
        coordinator._send_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_async_sync_time_rejects_hcalory_mvp1(self):
        """MVP1 has no app-backed clock-write command."""
        from diesel_heater_ble import ProtocolHcalory

        coordinator = create_mock_coordinator()
        protocol = ProtocolHcalory()
        protocol.set_mvp_version(False)
        coordinator._protocol_mode = 7
        coordinator._protocol = protocol
        coordinator._send_command = AsyncMock(return_value=True)

        assert await coordinator.async_sync_time() is False
        coordinator._send_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_async_sync_time_uses_hcalory_mvp2_query(self):
        """MVP2 sends its app-defined timestamped query and clears it afterward."""
        from diesel_heater_ble import ProtocolHcalory

        coordinator = create_mock_coordinator()
        protocol = ProtocolHcalory()
        protocol.set_query_timestamp = MagicMock()
        coordinator._protocol_mode = 7
        coordinator._protocol = protocol
        coordinator._hcalory_mvp2_device = True
        coordinator._send_command = AsyncMock(return_value=True)

        assert await coordinator.async_sync_time() is True
        coordinator._send_command.assert_awaited_once_with(10, 0)
        assert protocol.set_query_timestamp.call_count == 2
        assert protocol.set_query_timestamp.call_args == call(None)

    @pytest.mark.asyncio
    async def test_async_sync_time_uses_dz06_warm_drive_timestamped_reads(self):
        """DZ06 replays the HA-owned timestamped Warm Drive startup sequence."""
        from custom_components.diesel_heater.const import (
            CONF_NEO_CONTROLLER_TYPE,
            DZ06_NEO_NOTIFY_UUID,
            DZ06_NEO_WRITE_UUID,
        )

        coordinator = create_mock_coordinator()
        coordinator._is_abba_device = True
        coordinator._characteristic = MagicMock(
            uuid=DZ06_NEO_NOTIFY_UUID,
            properties=["notify"],
        )
        coordinator._abba_write_char = MagicMock(
            uuid=DZ06_NEO_WRITE_UUID,
            properties=["write"],
        )
        coordinator.config_entry.data[CONF_NEO_CONTROLLER_TYPE] = "air"
        coordinator._send_dz06_neo_run_settings = AsyncMock(return_value=True)
        coordinator._send_dz06_neo_configuration = AsyncMock(return_value=True)
        coordinator._send_dz06_neo_board_info = AsyncMock()

        assert coordinator.supports_time_sync
        assert await coordinator.async_sync_time() is True
        coordinator._send_dz06_neo_run_settings.assert_awaited_once()
        coordinator._send_dz06_neo_configuration.assert_awaited_once()
        coordinator._send_dz06_neo_board_info.assert_awaited_once()
        assert coordinator._time_synced_this_connection

    @pytest.mark.asyncio
    async def test_async_sync_time_uses_abba_app_clock_frame(self):
        """AirHeaterCC uses BA AB 05 EA with JS Sunday=0 weekday numbering."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 5
        coordinator._send_command = AsyncMock(return_value=True)

        with patch(
            "custom_components.diesel_heater.coordinator.dt_util.now",
            return_value=datetime(2026, 10, 25, 13, 4, 5),
        ):
            assert await coordinator.async_sync_time() is True

        coordinator._send_command.assert_awaited_once_with(10, 0x0D040500)

    @pytest.mark.asyncio
    async def test_async_sync_time_uses_heatgenie_clock_frame(self):
        """HeatGenie receives its own weekday/hour/minute command exactly once."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._send_command = AsyncMock(return_value=True)

        assert await coordinator.async_sync_time() is True
        coordinator._send_command.assert_awaited_once()
        assert coordinator._send_command.await_args.args[0] == 10

    @pytest.mark.asyncio
    async def test_async_sync_time_uses_cronus_app_utc_record(self):
        """Cronus writes its six-byte UTC clock record 97, not command 10."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 9
        coordinator._async_write_cronus_record = AsyncMock(return_value=True)

        with patch(
            "custom_components.diesel_heater.coordinator.dt_util.utcnow",
            return_value=datetime(2026, 10, 24, 15, 4, 5),
        ):
            assert await coordinator.async_sync_time() is True

        coordinator._async_write_cronus_record.assert_awaited_once_with(
            "time", bytes((15, 4, 5, 24, 10, 26))
        )

    @pytest.mark.parametrize(
        "variant",
        (
            HcaloryVariant.MVP2,
            HcaloryVariant.MVP1_2,
            HcaloryVariant.MVP1_3,
            HcaloryVariant.MVP2_2,
            HcaloryVariant.MVP2_3,
            HcaloryVariant.MVP3,
            HcaloryVariant.MVP3_2,
            HcaloryVariant.MVP3_3,
        ),
    )
    def test_hcalory_timestamped_variants_support_time_sync(self, variant):
        """Every app-defined Hcalory variant except legacy MVP1 uses 0A0A."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 7
        coordinator._hcalory_mvp2_device = False
        coordinator._hcalory_variant = variant

        assert coordinator.supports_time_sync

    def test_hcalory_legacy_mvp1_does_not_support_time_sync(self):
        """The app's legacy MVP1 0E04 query does not carry a clock."""
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 7
        coordinator._hcalory_mvp2_device = False
        coordinator._hcalory_variant = HcaloryVariant.MVP1

        assert not coordinator.supports_time_sync

    @pytest.mark.asyncio
    @pytest.mark.parametrize("protocol_mode", (1, 2, 3, 4, 5, 7, 8))
    async def test_supported_protocols_auto_sync_after_initial_status(self, protocol_mode):
        """Every app-backed clock-write protocol syncs after its first status."""
        coordinator = create_mock_coordinator()
        client = MagicMock()
        client.is_connected = True
        coordinator._client = None
        coordinator._protocol_mode = protocol_mode
        if protocol_mode == 7:
            from diesel_heater_ble import ProtocolHcalory

            coordinator._protocol = ProtocolHcalory()
            coordinator._hcalory_mvp2_device = True
        else:
            coordinator._protocol = coordinator._protocols[protocol_mode]
            coordinator._hcalory_mvp2_device = False
        coordinator._check_daily_reset = AsyncMock()
        coordinator._check_daily_runtime_reset = AsyncMock()
        coordinator._ensure_connected = AsyncMock(
            side_effect=lambda: setattr(coordinator, "_client", client)
        )
        coordinator._send_command = AsyncMock(return_value=True)
        coordinator._save_valid_data = MagicMock()
        coordinator._update_fuel_tracking = MagicMock()
        coordinator._update_runtime_tracking = MagicMock()
        coordinator.async_sync_time = AsyncMock(return_value=True)

        await coordinator._async_update_data()

        coordinator.async_sync_time.assert_awaited_once()
        assert coordinator._time_synced_this_connection is True


class TestHeatGenieDelayedReports:
    """Regressions for delayed F2 delivery through a Bluetooth proxy."""

    def _frame(self, coordinator, *, state: int, button: int, nonce: int) -> bytearray:
        protocol = coordinator._protocols[8]
        frame = bytearray(50)
        frame[0], frame[1], frame[7] = 0xAA, 9, 0xF2
        frame[8] = state
        frame[42], frame[43] = button, nonce
        frame[-2:] = protocol.crc16(frame[:-2]).to_bytes(2, "big")
        return frame

    def test_stale_button_echo_does_not_overwrite_pending_command_state(self):
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        coordinator._heatgenie_pending_button = (2, 0xAE)
        coordinator.data["running_state"] = 0

        coordinator._parse_response(self._frame(coordinator, state=1, button=1, nonce=0x8D))

        assert coordinator.data["running_state"] == 0
        assert not coordinator._heatgenie_status_event.is_set()

        coordinator._parse_response(self._frame(coordinator, state=4, button=2, nonce=0xAE))

        assert coordinator.data["running_state"] == 0
        assert coordinator.data["running_step"] == RUNNING_STEP_COOLDOWN
        assert coordinator._heatgenie_status_event.is_set()

    def test_button_acknowledgement_confirms_matching_pending_button(self):
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        coordinator._heatgenie_pending_button = (2, 0xAE)
        protocol = coordinator._protocols[8]
        frame = bytearray((0xAA, 0, 0x41, 0, 0xAE, 0, 0, 0))
        frame[-2:] = protocol.crc16(frame[:-2]).to_bytes(2, "big")

        coordinator._parse_response(frame)

        assert coordinator._heatgenie_acknowledged_button == (2, 0xAE)
        assert coordinator._heatgenie_status_event.is_set()

    @pytest.mark.asyncio
    async def test_app_style_button_acknowledgement_completes_command(self):
        coordinator = create_mock_coordinator()
        coordinator._protocol_mode = 8
        coordinator._is_heatgenie_device = True
        coordinator._client = MagicMock(is_connected=True)
        coordinator._characteristic = MagicMock()
        coordinator._protocol = coordinator._protocols[8]

        async def write(packet):
            protocol = coordinator._protocols[8]
            ack = bytearray((0xAA, 0, 0x41, 0, packet[4], 0, 0, 0))
            ack[-2:] = protocol.crc16(ack[:-2]).to_bytes(2, "big")
            coordinator._parse_response(ack)

        coordinator._write_gatt = AsyncMock(side_effect=write)

        assert await coordinator._send_command(3, 0) is True
        coordinator._write_gatt.assert_awaited_once()

    def test_button_acknowledgement_ignores_unmatched_nonce(self):
        coordinator = create_mock_coordinator()
        coordinator._is_heatgenie_device = True
        coordinator._heatgenie_pending_button = (2, 0xAE)
        protocol = coordinator._protocols[8]
        frame = bytearray((0xAA, 0, 0x41, 0, 0x8D, 0, 0, 0))
        frame[-2:] = protocol.crc16(frame[:-2]).to_bytes(2, "big")

        coordinator._parse_response(frame)

        assert coordinator._heatgenie_acknowledged_button is None
        assert not coordinator._heatgenie_status_event.is_set()

    @pytest.mark.asyncio
    async def test_recent_report_satisfies_passive_refresh(self):
        coordinator = create_mock_coordinator()
        coordinator._heatgenie_last_status_at = time.monotonic()

        assert await coordinator._await_heatgenie_status()
