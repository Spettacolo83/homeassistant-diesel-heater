"""Coordinator for Vevor Diesel Heater."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
    async_add_external_statistics,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime, UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from diesel_heater_ble import (
    HeaterProtocol,
    ProtocolAA55,
    ProtocolAA55Encrypted,
    ProtocolAA66,
    ProtocolAA66Encrypted,
    ProtocolABBA,
    ProtocolCBFF,
    ProtocolCronus,
    ProtocolFDIK,
    ProtocolHcalory,
    ProtocolHeatGenie,
    _decrypt_data,
    _u8_to_number,
)

from . import blf
from .adapter_recovery import connection_source, recover_recorded_source
from .backlight import backlight_options
from .ble_cleanup import CleanupBleakClient, disconnect_client
from .ble_operation import BleOperationLock, ble_transaction, transaction_context
from .burnoff import BurnoffController, BurnoffPhase
from .const import (
    AA_MAX_HEAT_MODE,
    ABBA_MAX_LEVEL,
    ABBA_NOTIFY_UUID,
    ABBA_SERVICE_UUID,
    ABBA_STATUS_MAP,
    ABBA_STEP_SETTLE_SECONDS,
    ABBA_STEP_STATUS_POLLS,
    ABBA_TEMPERATURE_RANGE_C,
    ABBA_WRITE_UUID,
    AUTO_OFFSET_THRESHOLD,
    AUTO_OFFSET_THROTTLE_SECONDS,
    CBFF_MAX_HEAT_MAINBOARD_TYPES,
    CHARACTERISTIC_UUID,
    CHARACTERISTIC_UUID_ALT,
    CONF_ADAPTER_RECOVERY,
    CONF_AUTO_OFFSET_MAX,
    CONF_BURNOFF_AFTER_CYCLES,
    CONF_BURNOFF_AFTER_HOURS,
    CONF_BURNOFF_DURATION,
    CONF_BURNOFF_ENABLED,
    CONF_CONNECTION_POLICY,
    CONF_CRONUS_HEATER_MODEL,
    CONF_EXTERNAL_TEMP_SENSOR,
    CONF_FORCE_TEMP_UNIT,
    CONF_FUEL_RATES,
    CONF_HCALORY_VARIANT,
    CONF_NEO_CONTROLLER_TYPE,
    CONF_NEO_FAN_RPM_FUEL,
    CONF_NEO_PASSWORD,
    CONF_PIN,
    CONF_PUMP_DELIVERY,
    CONF_TEMPERATURE_OFFSET,
    CONNECTION_RELEASE,
    CRONUS_FUEL_PROFILES,
    CRONUS_NOTIFY_UUID,
    CRONUS_WRITE_UUID,
    DEFAULT_AUTO_OFFSET_MAX,
    DEFAULT_BURNOFF_AFTER_CYCLES,
    DEFAULT_BURNOFF_AFTER_HOURS,
    DEFAULT_BURNOFF_DURATION,
    DEFAULT_BURNOFF_ENABLED,
    DEFAULT_FORCE_TEMP_UNIT,
    DEFAULT_NEO_FAN_RPM_FUEL,
    DEFAULT_NEO_PASSWORD,
    DEFAULT_PIN,
    DEFAULT_TEMPERATURE_OFFSET,
    DOMAIN,
    DZ06_NEO_NOTIFY_UUID,
    DZ06_NEO_WRITE_UUID,
    FORCE_TEMP_UNIT_CELSIUS,
    FORCE_TEMP_UNIT_FAHRENHEIT,
    FUEL_CONSUMPTION_TABLE,
    HCALORY_MVP1_MAX_LEVEL,
    HCALORY_MVP1_NOTIFY_UUID,
    HCALORY_MVP1_SERVICE_UUID,
    HCALORY_MVP1_WRITE_UUID,
    HCALORY_MVP2_NOTIFY_UUID,
    HCALORY_MVP2_SERVICE_UUID,
    HCALORY_MVP2_WRITE_UUID,
    HEATGENIE_SERVICE_UUID,
    MAX_BURNOFF_AFTER_CYCLES,
    MAX_BURNOFF_AFTER_HOURS,
    MAX_BURNOFF_DURATION,
    MAX_HEATER_OFFSET,
    MAX_HISTORY_DAYS,
    MAX_LEVEL,
    MIN_BURNOFF_AFTER_CYCLES,
    MIN_BURNOFF_AFTER_HOURS,
    MIN_BURNOFF_DURATION,
    MIN_HEATER_OFFSET,
    PROTOCOL_HEADER_AA77,
    PROTOCOL_HEADER_ABBA,
    PROTOCOL_HEADER_CBFF,
    PROTOCOL_MODE_FDIK,
    RUNNING_MODE_LEVEL,
    RUNNING_MODE_MAX_HEAT,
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
    SENSOR_TEMP_MAX,
    SENSOR_TEMP_MIN,
    SERVICE_UUID,
    SERVICE_UUID_ALT,
    STORAGE_KEY_AUTO_OFFSET_ENABLED,
    STORAGE_KEY_BURNOFF,
    STORAGE_KEY_BURNOFF_ACCUMULATOR,
    STORAGE_KEY_DAILY_DATE,
    STORAGE_KEY_DAILY_FUEL,
    STORAGE_KEY_DAILY_HISTORY,
    STORAGE_KEY_DAILY_RUNTIME,
    STORAGE_KEY_DAILY_RUNTIME_DATE,
    STORAGE_KEY_DAILY_RUNTIME_HISTORY,
    STORAGE_KEY_FUEL_SINCE_RESET,
    STORAGE_KEY_LAST_REFUELED,
    STORAGE_KEY_TANK_CAPACITY,
    STORAGE_KEY_TOTAL_FUEL,
    STORAGE_KEY_TOTAL_RUNTIME,
    TEMP_UNIT_CELSIUS,
    TEMP_UNIT_FAHRENHEIT,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_HCALORY,
    heater_max_level,
)
from .fuel import SessionFuel, fuel_rate_for_level
from .hcalory import (
    HcaloryVariant,
    hcalory_variant_from_discovery,
    is_abba_named_controller,
    uses_extended_error_codes,
    uses_mvp2_commands,
)
from .temperature import convert_native_temperature

_LOGGER = logging.getLogger(__name__)


class _HeaterLoggerAdapter(logging.LoggerAdapter):
    """Logger adapter that prefixes messages with heater ID."""

    def process(self, msg, kwargs):
        return f"[{self.extra['heater_id']}] {msg}", kwargs


class VevorHeaterCoordinator(DataUpdateCoordinator):
    """Vevor Heater coordinator."""

    _configuration_probe: bool

    @property
    def _entry(self) -> ConfigEntry:
        """Non-optional config entry for typing (set in __init__)."""
        if self.config_entry is None:
            raise RuntimeError("Coordinator is not bound to a config entry")
        return self.config_entry

    def __init__(
        self,
        hass: HomeAssistant,
        ble_device: Any,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL),
            config_entry=config_entry,
        )

        # Options changes reload the entry. Keep the old coordinator's policy
        # intact until it has finished unloading its own connection.
        self._release_between_polls = config_entry.data.get(CONF_CONNECTION_POLICY) == CONNECTION_RELEASE
        self._ble_release_pending = False
        self._ble_idle_released = False
        self._ble_operation_lock = BleOperationLock()
        self._ble_refresh_pending = False
        self.address = ble_device.address
        self._ble_device = ble_device
        self.config_entry = config_entry
        self._configuration_probe = False
        # Per-instance logger with heater ID prefix for multi-heater support
        self._logger = _HeaterLoggerAdapter(_LOGGER, {"heater_id": ble_device.address[-5:]})
        self._blf_candidate = config_entry.data.get(blf.CONF_BLF) is True or blf.is_blf_name(
            self._advertised_heater_name()
        )
        self._blf_session: blf.Session | None = None
        self._blf_identity: blf.Identity | None = None
        self._blf_lock = asyncio.Lock()
        self._client: BleakClient | None = None
        self._recovery_connection_source: str | None = None
        self._characteristic: BleakGATTCharacteristic | None = None
        self._active_char_uuid: str | None = None  # Track which UUID variant is active
        self._notification_data: bytearray | None = None
        self._neo_config_received = False
        self._neo_validate_code = False
        self._neo_config_error = False
        self._neo_legacy_transport = False
        self._neo_run_settings_received = False
        self._warm_drive_board_config: bytearray | None = None
        # Get passkey from config, default to 1234 (factory default for most heaters)
        self._stopping = False
        self._background_tasks: set[asyncio.Task] = set()
        self._passkey = config_entry.data.get(CONF_PIN, DEFAULT_PIN)
        self._neo_password = config_entry.data.get(CONF_NEO_PASSWORD, DEFAULT_NEO_PASSWORD)
        self._protocol_mode = 0  # Will be detected from response (1-6)
        self._protocol: HeaterProtocol | None = None  # Active protocol handler
        force_temp_unit = config_entry.data.get(CONF_FORCE_TEMP_UNIT, DEFAULT_FORCE_TEMP_UNIT)
        aa55_encrypted = ProtocolAA55Encrypted()
        aa66_encrypted = ProtocolAA66Encrypted()
        if force_temp_unit == FORCE_TEMP_UNIT_CELSIUS:
            aa55_encrypted.set_temperature_unit_override(TEMP_UNIT_CELSIUS)
            aa66_encrypted.set_temperature_unit_override(TEMP_UNIT_CELSIUS)
        elif force_temp_unit == FORCE_TEMP_UNIT_FAHRENHEIT:
            aa55_encrypted.set_temperature_unit_override(TEMP_UNIT_FAHRENHEIT)
            aa66_encrypted.set_temperature_unit_override(TEMP_UNIT_FAHRENHEIT)

        cbff = ProtocolCBFF()
        # CBFF encryption uses BLE MAC (without colons, uppercased) as key2
        device_sn = ble_device.address.replace(":", "").replace("-", "").upper()
        cbff.set_device_sn(device_sn)

        self._protocols: dict[int, HeaterProtocol] = {
            1: ProtocolAA55(),
            2: aa55_encrypted,
            3: ProtocolAA66(),
            4: aa66_encrypted,
            5: ProtocolABBA(),
            6: cbff,
            8: ProtocolHeatGenie(),
            7: ProtocolHcalory(),
            9: ProtocolCronus(),
            PROTOCOL_MODE_FDIK: ProtocolFDIK(),
        }
        self._is_abba_device = False  # True if using ABBA/HeaterCC protocol
        self._abba_write_char: BleakGATTCharacteristic | None = None  # ABBA devices use separate write characteristic
        self._fdik_probe_active = False
        self._fdik_poll_reply: int | None = None
        self._fdik_session_verified = False
        self._abba_split_ffe0 = False
        self._is_heatgenie_device = False
        self._heatgenie_write_char: BleakGATTCharacteristic | None = None
        self._is_cronus_device = False
        self._cronus_write_char: BleakGATTCharacteristic | None = None
        self._cronus_records: dict[str, bytes] = {}
        self._cronus_pending_id: int | None = None
        self._cronus_pending_write_id: int | None = None
        self._cronus_write_succeeded = False
        self._neo_receive_buffer: bytearray = bytearray()
        self._neo_receive_at: float = 0.0
        self._cronus_pending_data = bytearray()
        self._cronus_expected_length = 0
        self._cronus_response_event = asyncio.Event()
        self._cronus_write_event = asyncio.Event()
        self._cronus_transaction_lock = asyncio.Lock()
        self._v21_handshake_sent = False  # Track if Sunster V2.1 handshake was sent
        self._v21_handshake_event = asyncio.Event()
        self._v21_handshake_authenticated: bool | None = None
        self._v21_handshake_task: asyncio.Task[None] | None = None
        self._hcalory_command_lock = asyncio.Lock()
        self._hcalory_fuel_event = asyncio.Event()
        self._hcalory_fuel_waiting = False
        self._hcalory_fuel_reply = None
        self._session_fuel = SessionFuel()
        self._feaa_command_lock = asyncio.Lock()
        self._cbff_metadata_requested = False
        self._heatgenie_status_event = asyncio.Event()
        self._heatgenie_command_lock = asyncio.Lock()
        self._heatgenie_last_status_at = 0.0
        self._heatgenie_pending_button: tuple[int, int] | None = None
        self._heatgenie_acknowledged_button: tuple[int, int] | None = None
        self._time_synced_this_connection = False
        self._aa66_clock_confirmation: tuple[int, bool] | None = None
        self._time_synced_this_session = False
        self._is_hcalory_device = False  # True if using Hcalory MVP1/MVP2 protocol
        self._hcalory_mvp2_device = False  # Dedicated BD39 or split BDF7/BDF8 transport
        # Hcalory devices use a separate write characteristic.
        self._hcalory_write_char: BleakGATTCharacteristic | None = None
        self._legacy_fff0_candidate = False
        self._hcalory_variant: HcaloryVariant | None = None
        try:
            self._hcalory_variant = HcaloryVariant(config_entry.data.get(CONF_HCALORY_VARIANT))
        except (TypeError, ValueError):
            discovery_info = bluetooth.async_last_service_info(hass, ble_device.address, connectable=True)
            if discovery_info:
                self._hcalory_variant = hcalory_variant_from_discovery(discovery_info)
        # Hcalory returns set_value=None when heater is OFF (@Xev's discovery, issue #34)
        # Remember last known values to restore when heater turns off
        self._hcalory_auth_response: bytearray | None = None
        self._hcalory_last_set_temp: int | None = None
        # Re-evaluate legacy cached MVP1 identities that collided with ABBA.
        if is_abba_named_controller(self._advertised_heater_name()):
            self._hcalory_variant = None
        self._hcalory_last_set_level: int | None = None
        self._connection_attempts = 0
        self._last_connection_attempt = 0.0
        self._consecutive_failures = 0  # Track consecutive update failures
        self._max_stale_cycles = 3  # Keep last values for this many failed cycles
        # Kernel BT auto-recovery: when the BlueZ driver stalls GATT (seen on
        # Raspberry Pi BCM43438 with some Vevor/BYD heaters), only a kernel-level
        # HCI reset gets the next poll through. Trigger it automatically after
        # `_internal_recovery_threshold` consecutive silent failures, with a
        # cooldown to prevent thrashing. User can still call the
        # diesel_heater.recover_bluetooth service manually.
        self._last_internal_recovery_at: float = 0.0
        self._internal_recovery_threshold = 2
        self._internal_recovery_cooldown_s = 60.0
        self._last_valid_data: dict[str, Any] = {}  # Cache of last valid sensor readings
        self._heater_uses_fahrenheit: bool = False  # Detected from heater response
        # AA66 encrypted controllers always report measured telemetry in Celsius.
        # Their temperature-unit flag selects only the controller/app display and
        # setpoint encoding (as verified in AirHeaterBLE).
        self._aa66_uses_fahrenheit_display: bool = False
        self._force_temp_unit: str = force_temp_unit

        # Current state
        self.data: dict[str, Any] = {
            "running_state": None,
            "error_code": None,
            "running_step": None,
            "altitude": None,
            "running_mode": None,
            "set_level": None,
            "set_temp": None,
            "supply_voltage": None,
            "case_temperature": None,
            "cab_temperature": None,
            "cab_temperature_raw": None,  # Raw temperature before any offset
            "heater_offset": None,  # Controller-reported or confirmed offset
            "connected": False,
            "auto_start_stop": None,  # Automatic Start/Stop flag
            "warm_drive_max_heat": None,  # Warm Drive 5C16 work mode: 2=Max Heat
            "auto_offset_enabled": False,  # Auto offset adjustment enabled
            # Configuration settings (bytes 26-30)
            "language": None,  # byte 26: Voice notification language
            "temp_unit": None,  # byte 27: 0=Celsius, 1=Fahrenheit
            "tank_volume": None,  # byte 28: Tank volume in liters
            "pump_type": None,  # byte 29: Oil pump type
            "altitude_unit": None,  # byte 30: 0=Meters, 1=Feet
            "rf433_enabled": None,  # byte 29 value 20/21 indicates RF433 status
            # Fuel consumption tracking
            "hourly_fuel_consumption": None,
            "daily_fuel_consumed": 0.0,
            "total_fuel_consumed": 0.0,
            # Runtime tracking
            "daily_runtime_hours": 0.0,
            "total_runtime_hours": 0.0,
            # Fuel level tracking
            "tank_capacity": None,  # User-defined tank capacity in liters (1-100)
            "fuel_remaining": None,
            "fuel_consumed_since_reset": 0.0,
            "last_refueled": None,  # ISO timestamp of last refuel reset
            "neo_raw_state": None,  # Set only after a confirmed DZ06 Bluetooth status frame
            "neo_controller_type": config_entry.data.get(CONF_NEO_CONTROLLER_TYPE),
            "motor_speed": None,
            "pump_frequency": None,
            "fire_temperature": None,
            "neo_run_type": None,
            "neo_min_target": None,
            "neo_max_target": None,
            "neo_pump_min_raw": None,
            "neo_pump_max_raw": None,
            "neo_fan_min_rpm": None,
            "neo_fan_max_rpm": None,
        }

        # Fuel consumption tracking (minimal)
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}_{ble_device.address}")
        self._last_update_time: float | None = None
        self._command_lock = asyncio.Lock()
        self._last_airheaterble_write: float | None = None
        self._warm_drive_config_lock = asyncio.Lock()
        self._neo_poll_native: tuple[int, int, int] | None = None
        self._total_fuel_consumed: float = 0.0
        self._daily_fuel_consumed: float = 0.0
        self._daily_fuel_history: dict[str, float] = {}  # date -> liters consumed
        self._fuel_consumed_since_reset: float = 0.0  # Fuel since last refuel reset
        self._last_save_time: float = time.time()
        self._last_reset_date: str = dt_util.now().date().isoformat()

        # Runtime tracking
        self._total_runtime_seconds: float = 0.0
        self._daily_runtime_seconds: float = 0.0
        self._daily_runtime_history: dict[str, float] = {}  # date -> hours running
        self._last_runtime_reset_date: str = dt_util.now().date().isoformat()

        # Auto temperature offset from external sensor
        self._auto_offset_unsub: Callable[[], None] | None = None
        self._last_auto_offset_time: float = 0.0
        self._current_heater_offset: int = 0  # Current offset sent to heater via cmd 12

        # Max-power soot burn-off. Live cycle, soot accumulator, and entity
        # fields live on the controller; this coordinator stays a facade for
        # entities and BLE.
        self._burnoff = BurnoffController(self)

    @property
    def protocol_mode(self) -> int:
        """Return the detected BLE protocol mode (0=unknown, 1-7=detected)."""
        return self._protocol_mode

    @property
    def supports_time_sync(self) -> bool:
        """Return whether this controller has an app-backed clock-write command."""
        if self.is_dz06_neo:
            return True
        if self._protocol_mode in (1, 2, 3, 4, 5, 6, 8, 9):
            return True
        if self._protocol_mode != 7:
            return False
        if self._hcalory_variant is not None:
            return uses_mvp2_commands(self._hcalory_variant)
        return self._hcalory_mvp2_device

    @property
    def supports_aa66_ventilation(self) -> bool:
        """Return whether this extended AA controller advertises fan-only mode.

        Sunster exposes extended AA ventilation only for controller versions 3, 4,
        and 5. Its app also continues to show the mode when an older status
        frame already reports running mode 3. Do not infer support from the
        AA66 protocol alone: many AA66 controllers expose only level and
        temperature modes.
        """
        if self._protocol_mode not in (2, 4):
            return False
        return self.data.get("motherboard_version") in (3, 4, 5) or (
            self.data.get("running_mode") == RUNNING_MODE_VENTILATION
        )

    @property
    def supports_aa_max_heat(self) -> bool:
        """AirHeaterBLE advertises Max Heat on encrypted AA board version 5."""
        return self._protocol_mode in (2, 4) and self.data.get("motherboard_version") == 5

    @property
    def supports_cbff_ventilation(self) -> bool:
        """Mirror Sunster's mainboard-type ventilation capability."""
        return self._protocol_mode == 6 and self.data.get("cbff_mainboard_type") in (1, 11, 21)

    @property
    def supports_cbff_max_heat(self) -> bool:
        """Mirror the Sunster app's mainboard-type Max Heat capability."""
        return self._protocol_mode == 6 and self.data.get("cbff_mainboard_type") in CBFF_MAX_HEAT_MAINBOARD_TYPES

    @property
    def cronus_fuel_profile(self) -> dict[str, object] | None:
        """Return the selected profile when it matches the connected Cronus type."""
        if self._protocol_mode != 9:
            return None
        profile = CRONUS_FUEL_PROFILES.get(self._entry.data.get(CONF_CRONUS_HEATER_MODEL))
        if profile is None:
            return None
        if profile["controller_type"] != self.data.get("cronus_controller_type"):
            return None
        return profile

    @property
    def has_cronus_fuel_estimate(self) -> bool:
        """Return whether a matching Cronus fuel-estimate profile is configured."""
        return self.cronus_fuel_profile is not None

    @property
    def protocol_name(self) -> str:
        """Return human-readable protocol name with variant details."""
        from .const import PROTOCOL_MODE_NAMES

        if self.is_dz06_neo or (self._protocol_mode == 0 and self.data.get("neo_raw_state") is not None):
            return "DZ06 Neo"

        base_name = PROTOCOL_MODE_NAMES.get(self._protocol_mode, "Unknown")

        # For Hcalory, add MVP1/MVP2 variant
        if self._protocol_mode == 7 and self._protocol is not None and hasattr(self._protocol, "_is_mvp2"):
            variant = "MVP2" if self._protocol._is_mvp2 else "MVP1"
            return f"Hcalory {variant}"

        # For CBFF, indicate V2.1 encrypted mode if active
        if self._protocol_mode == 6 and self._protocol is not None and getattr(self._protocol, "v21_mode", False):
            return "CBFF V2.1 (Encrypted)"

        return base_name

    @property
    def is_cronus_device(self) -> bool:
        """Return whether the advertised name matches ThermoConnect Cronus."""
        return "CRONUS" in (self._ble_device.name or "")

    def _advertised_heater_name(self) -> str:
        """Return the real advertised local name when Home Assistant has it."""
        address = getattr(self, "address", "").replace(":", "").upper()
        names = [getattr(self._ble_device, "name", None)]
        hass = getattr(self, "hass", None)
        if hass and address:
            for connectable in (True, False):
                try:
                    info = bluetooth.async_last_service_info(hass, self.address, connectable=connectable)
                except Exception:  # pragma: no cover - defensive HA lookup
                    continue
                if info is not None:
                    names.append(getattr(info, "name", None))

        for name in names:
            name = (name or "").replace("\x00", "").strip()
            if name and name.replace(":", "").replace("-", "").upper() != address:
                return name
        return ""

    def _warm_drive_type_from_advertisement(self) -> str | None:
        """Return the APK-defined controller type from Warm Drive's scan record."""
        if self._advertised_heater_name() != "Air Heater":
            return None
        hass = getattr(self, "hass", None)
        if not hass:
            return None
        for connectable in (True, False):
            try:
                info = bluetooth.async_last_service_info(hass, self.address, connectable=connectable)
            except Exception:  # pragma: no cover - defensive HA lookup
                continue
            if info is None:
                continue
            for payload in (getattr(info, "manufacturer_data", None) or {}).values():
                if len(payload) == 14:
                    return "air" if payload[2] == 1 else "water"
        return None

    def _remember_warm_drive_identity(self) -> None:
        """Persist an identified Warm Drive type for later nameless reconnects."""
        if getattr(self, "_configuration_probe", False):
            return
        controller_type = self.data.get("neo_controller_type")
        if controller_type not in ("air", "water"):
            return
        if self._entry.data.get(CONF_NEO_CONTROLLER_TYPE) == controller_type:
            return
        hass = getattr(self, "hass", None)
        config_entries = getattr(hass, "config_entries", None)
        if config_entries is None:
            return
        config_entries.async_update_entry(
            self.config_entry,
            data={**self._entry.data, CONF_NEO_CONTROLLER_TYPE: controller_type},
        )

    def _remember_neo_pump_frequency(self) -> None:
        """Retain observed telemetry support; zero alone cannot disprove it."""
        self.data["neo_pump_frequency_observed"] = True
        entry = getattr(self, "config_entry", None)
        if entry is None or entry.data.get("neo_pump_frequency_observed") is True:
            return
        if getattr(self, "_configuration_probe", False):
            return
        config_entries = getattr(getattr(self, "hass", None), "config_entries", None)
        if config_entries is not None:
            config_entries.async_update_entry(
                entry,
                data={**entry.data, "neo_pump_frequency_observed": True},
            )

    @property
    def is_warm_drive_controller(self) -> bool:
        """Return whether the controller identifies itself as Warm Drive."""
        if self._entry.data.get(CONF_NEO_CONTROLLER_TYPE) in ("air", "water"):
            return True
        if self.data.get("neo_controller_type") in ("air", "water"):
            return True
        if self._advertised_heater_name() == "Air Heater":
            return True
        # Warm Drive's APK uses byte 4 of its 16-byte manufacturer record
        # when the local name is not available.
        return self._warm_drive_type_from_advertisement() in ("air", "water")

    @property
    def is_dz06_neo(self) -> bool:
        """Identify Neo from the active transport or the last intentional session."""
        if getattr(self, "_ble_idle_released", False):
            return self._protocol_mode == 0 and self.data.get("neo_raw_state") is not None
        return bool(
            self._is_abba_device
            and self._characteristic
            and self._abba_write_char
            and (
                (self._characteristic.uuid.lower(), self._abba_write_char.uuid.lower())
                == (
                    (DZ06_NEO_WRITE_UUID.lower(), DZ06_NEO_NOTIFY_UUID.lower())
                    if getattr(self, "_neo_legacy_transport", False)
                    else (DZ06_NEO_NOTIFY_UUID.lower(), DZ06_NEO_WRITE_UUID.lower())
                )
            )
            and "notify" in self._characteristic.properties
            and (
                "write" in self._abba_write_char.properties
                or "write-without-response" in self._abba_write_char.properties
            )
        )

    @property
    def is_heatgenie_device(self) -> bool:
        """Return whether the BLE name matches a HeatGenie app identity."""
        name = (self._ble_device.name or "").upper()
        if "BOYGU" in name:
            return True
        parts = name.split(":")
        return (
            len(parts) == 6
            and parts[0] == "C1"
            and parts[4] == "FE"
            and all(len(part) == 2 and all(char in "0123456789ABCDEF" for char in part) for part in parts)
        )

    async def async_load_data(self) -> None:
        """Load persistent fuel consumption and runtime data."""
        try:
            data = await self._store.async_load()
            if data:
                self._session_fuel = SessionFuel.restore(data.get("hcalory_session_fuel"))
                self._hcalory_refuel_rebase = data.get("hcalory_refuel_rebase") is True
                # Load fuel consumption data
                self._total_fuel_consumed = data.get(STORAGE_KEY_TOTAL_FUEL, 0.0)
                self._daily_fuel_consumed = data.get(STORAGE_KEY_DAILY_FUEL, 0.0)
                self._daily_fuel_history = data.get(STORAGE_KEY_DAILY_HISTORY, {})

                # Load runtime tracking data
                self._total_runtime_seconds = data.get(STORAGE_KEY_TOTAL_RUNTIME, 0.0)
                self._daily_runtime_seconds = data.get(STORAGE_KEY_DAILY_RUNTIME, 0.0)
                self._daily_runtime_history = data.get(STORAGE_KEY_DAILY_RUNTIME_HISTORY, {})

                # Clean old history entries (keep only last MAX_HISTORY_DAYS)
                self._clean_old_history()
                self._clean_old_runtime_history()

                # Check if we need to reset daily fuel counter
                saved_date = data.get(STORAGE_KEY_DAILY_DATE)
                if saved_date:
                    today = dt_util.now().date().isoformat()
                    if saved_date != today:
                        self._logger.info("New day detected at startup, resetting daily fuel counter")
                        # Save yesterday's consumption to history before resetting
                        if self._daily_fuel_consumed > 0:
                            self._daily_fuel_history[saved_date] = round(self._daily_fuel_consumed, 2)
                            self._logger.info("Saved %s: %.2fL to history", saved_date, self._daily_fuel_consumed)
                        self._daily_fuel_consumed = 0.0
                        self._last_reset_date = today
                    else:
                        self._last_reset_date = saved_date
                else:
                    # No saved date, use today
                    self._last_reset_date = dt_util.now().date().isoformat()

                # Check if we need to reset daily runtime counter
                saved_runtime_date = data.get(STORAGE_KEY_DAILY_RUNTIME_DATE)
                if saved_runtime_date:
                    today = dt_util.now().date().isoformat()
                    if saved_runtime_date != today:
                        self._logger.info("New day detected at startup, resetting daily runtime counter")
                        # Save yesterday's runtime to history before resetting
                        if self._daily_runtime_seconds > 0:
                            hours = round(self._daily_runtime_seconds / 3600.0, 2)
                            self._daily_runtime_history[saved_runtime_date] = hours
                            self._logger.info("Saved %s: %.2fh to runtime history", saved_runtime_date, hours)
                        self._daily_runtime_seconds = 0.0
                        self._last_runtime_reset_date = today
                    else:
                        self._last_runtime_reset_date = saved_runtime_date
                else:
                    # No saved date, use today
                    self._last_runtime_reset_date = dt_util.now().date().isoformat()

                # Update data dictionary with loaded values
                self.data["total_fuel_consumed"] = round(self._total_fuel_consumed, 2)
                self.data["daily_fuel_consumed"] = round(self._daily_fuel_consumed, 2)
                self.data["daily_fuel_history"] = self._daily_fuel_history
                self.data["daily_runtime_hours"] = round(self._daily_runtime_seconds / 3600.0, 2)
                self.data["total_runtime_hours"] = round(self._total_runtime_seconds / 3600.0, 2)
                self.data["daily_runtime_history"] = self._daily_runtime_history

                self._logger.debug(
                    "Loaded fuel data: total=%.2fL, daily=%.2fL, history entries=%d",
                    self._total_fuel_consumed,
                    self._daily_fuel_consumed,
                    len(self._daily_fuel_history),
                )
                self._logger.debug(
                    "Loaded runtime data: total=%.2fh, daily=%.2fh, history entries=%d",
                    self._total_runtime_seconds / 3600.0,
                    self._daily_runtime_seconds / 3600.0,
                    len(self._daily_runtime_history),
                )

                # Load fuel level tracking
                self._fuel_consumed_since_reset = data.get(STORAGE_KEY_FUEL_SINCE_RESET, 0.0)
                self.data["fuel_consumed_since_reset"] = round(self._fuel_consumed_since_reset, 2)
                tank_capacity = data.get(STORAGE_KEY_TANK_CAPACITY)
                if tank_capacity is not None:
                    self.data["tank_capacity"] = tank_capacity
                last_refueled = data.get(STORAGE_KEY_LAST_REFUELED)
                if last_refueled is not None:
                    self.data["last_refueled"] = last_refueled
                self._update_fuel_remaining()
                self._logger.debug(
                    "Loaded fuel level data: consumed_since_reset=%.2fL, tank_capacity=%s, last_refueled=%s",
                    self._fuel_consumed_since_reset,
                    self.data.get("tank_capacity"),
                    self.data.get("last_refueled"),
                )

                # Load auto offset enabled state
                auto_offset_enabled = data.get(STORAGE_KEY_AUTO_OFFSET_ENABLED, False)
                self.data["auto_offset_enabled"] = auto_offset_enabled
                self._logger.debug("Loaded auto_offset_enabled: %s", auto_offset_enabled)

                # Resume in-progress max-power burn-off after HA restart
                await self._burnoff.load_state(data.get(STORAGE_KEY_BURNOFF))
                self._burnoff.load_accumulator(data.get(STORAGE_KEY_BURNOFF_ACCUMULATOR))

                # Import existing history into statistics for native graphing
                await self._import_all_history_statistics()
                await self._import_all_runtime_history_statistics()
        except Exception as err:
            self._logger.warning("Could not load data: %s", err)

        # Set up external temperature sensor listener for auto offset
        await self._setup_external_temp_listener()

    async def _setup_external_temp_listener(self) -> None:
        """Set up listener for external temperature sensor state changes."""
        # Clean up any existing listener
        if self._auto_offset_unsub:
            self._auto_offset_unsub()
            self._auto_offset_unsub = None

        # Get external sensor entity_id from config
        external_sensor = self._entry.data.get(CONF_EXTERNAL_TEMP_SENSOR, "")
        if not external_sensor:
            self._logger.debug("No external temperature sensor configured")
            return

        self._logger.info(
            "Setting up auto offset from external sensor: %s (max offset: %d°C)",
            external_sensor,
            self._entry.data.get(CONF_AUTO_OFFSET_MAX, DEFAULT_AUTO_OFFSET_MAX),
        )

        # Subscribe to state changes
        self._auto_offset_unsub = async_track_state_change_event(
            self.hass, [external_sensor], self._async_external_temp_changed
        )

        # Calculate initial offset
        await self._async_calculate_auto_offset()

    def _handle_cronus_notification(self, data: bytearray) -> None:
        """Collect one ThermoConnect record reply or write acknowledgement."""
        self._notification_data = data
        protocol = self._protocols[9]
        assert isinstance(protocol, ProtocolCronus)
        ack = protocol.parse_write_ack(data)
        if ack is not None:
            ack_record_id, succeeded = ack
            if ack_record_id == self._cronus_pending_write_id:
                self._cronus_write_succeeded = succeeded
                self._cronus_write_event.set()
            return

        frame = protocol.parse_frame(data)
        if frame is None:
            return
        record_id, fragment, total_length, complete = frame
        if record_id != self._cronus_pending_id:
            return
        if total_length >= 0:
            self._cronus_pending_data = bytearray(fragment)
            self._cronus_expected_length = total_length
        else:
            self._cronus_pending_data.extend(fragment)
        if complete or (
            self._cronus_expected_length and len(self._cronus_pending_data) >= self._cronus_expected_length
        ):
            self._cronus_response_event.set()

    async def _async_read_cronus_record(self, name: str) -> bool:
        """Read one documented ThermoConnect record into the local cache."""
        protocol = self._protocols[9]
        assert isinstance(protocol, ProtocolCronus)
        record_id = protocol.RECORD_IDS[name]
        self._cronus_pending_id = record_id
        self._cronus_pending_data = bytearray()
        self._cronus_expected_length = 0
        self._cronus_response_event.clear()
        try:
            await self._write_gatt(protocol.build_read_record(record_id))
            await asyncio.wait_for(self._cronus_response_event.wait(), timeout=3)
        except TimeoutError:
            self._logger.debug("Cronus record %s (0x%02X) did not reply", name, record_id)
            return False
        finally:
            self._cronus_pending_id = None
        if not self._cronus_pending_data or len(self._cronus_pending_data) != self._cronus_expected_length:
            return False
        self._cronus_records[name] = bytes(self._cronus_pending_data)
        return True

    async def _confirm_cronus_standby(self) -> bool:
        """Confirm that both Cronus state records explicitly report Off."""
        if self.data.get("cronus_state") != 6 or self.data.get("cronus_state_real") != 6:
            return False
        prefix = self.data.get("cronus_controller_type")
        if prefix not in ("air", "water"):
            return False
        # ThermoConnect 3.4.0 d9/f.java's power action treats state 6 as Off.
        # Its UI can still show active or pending based on state_real.
        async with self._cronus_transaction_lock:
            for suffix in ("state", "state_real"):
                name = f"{prefix}_{suffix}"
                if not await self._async_read_cronus_record(name) or self._cronus_records.get(name) != b"\x06":
                    return False
        return True

    @ble_transaction
    async def _async_write_cronus_record(self, name: str, payload: bytes) -> bool:
        """Write one documented ThermoConnect record and wait for its matching ack."""
        protocol = self._protocols[9]
        assert isinstance(protocol, ProtocolCronus)
        record_id = protocol.RECORD_IDS[name]
        async with self._cronus_transaction_lock:
            self._cronus_pending_write_id = record_id
            self._cronus_write_succeeded = False
            self._cronus_write_event.clear()
            try:
                for frame in protocol.build_write_frames(record_id, payload):
                    await self._write_gatt(frame)
                await asyncio.wait_for(self._cronus_write_event.wait(), timeout=3)
            except TimeoutError:
                self._logger.debug("Cronus write %s did not acknowledge", name)
                return False
            finally:
                self._cronus_pending_write_id = None
            if not self._cronus_write_succeeded:
                self._logger.warning("Cronus write %s was rejected by the controller", name)
                return False
        return True

    async def _async_update_cronus_data(self) -> dict[str, Any]:
        """Poll one fresh, internally consistent ThermoConnect record snapshot."""
        cronus_data_keys = {
            "connected",
            "cronus_controller_type",
            "cronus_mode",
            "cronus_state",
            "cronus_state_real",
            "cronus_interlock",
            "cronus_duration",
            "cronus_max_duration",
            "cronus_nonstop",
            "cronus_external_temperature",
            "cronus_coolant_temperature",
            "cronus_air_pressure",
            "running_state",
            "running_step",
            "running_mode",
            "set_level",
            "set_temp",
            "supply_voltage",
            "cab_temperature",
        }
        async with self._cronus_transaction_lock:
            self._cronus_records = {}
            if not await self._async_read_cronus_record("h1_available"):
                raise UpdateFailed("Cronus controller type did not reply")

            controller_type = self._cronus_records["h1_available"]
            if controller_type not in (b"\x01", b"\x02"):
                raise UpdateFailed("Cronus did not report a supported controller type")
            is_water = controller_type == b"\x01"
            prefix = "water" if is_water else "air"
            required_records = (
                f"{prefix}_state",
                f"{prefix}_state_real",
                f"{prefix}_mode",
            )
            for name in required_records:
                if not await self._async_read_cronus_record(name):
                    raise UpdateFailed(f"Cronus required record {name} did not reply")

            optional_records = [
                f"{prefix}_interlock",
                f"{prefix}_duration",
                f"{prefix}_nonstop",
                f"{prefix}_max_duration",
                "temp_int",
                "temp_ext",
                "temp_coolant",
                "voltage",
            ]
            if not is_water:
                optional_records.extend(
                    (
                        "air_level",
                        "air_setpoint",
                        "air_setpoint_boost",
                        "air_setpoint_eco",
                        "air_pressure",
                    )
                )
            for name in optional_records:
                await self._async_read_cronus_record(name)

            protocol = self._protocols[9]
            assert isinstance(protocol, ProtocolCronus)
            parsed = protocol.parse_records(self._cronus_records)
            if parsed is None:
                raise UpdateFailed("Cronus record cache was incomplete")
            self.data = {**{key: value for key, value in self.data.items() if key not in cronus_data_keys}, **parsed}
            if self.has_cronus_fuel_estimate:
                current_time = time.time()
                elapsed_seconds = self._tracking_elapsed()
                self._update_fuel_tracking(elapsed_seconds)
                self._update_runtime_tracking(elapsed_seconds)
                if current_time - self._last_save_time >= 300:
                    await self.async_save_data()
                    self._last_save_time = current_time
            self._last_valid_data = self.data.copy()
            self._consecutive_failures = 0

        # ThermoConnect writes record 97 (UTC HH MM SS DD MM YY) when its
        # initial record exchange completes. Do the same once per BLE
        # connection, after the snapshot transaction has released its lock.
        if not self._time_synced_this_connection:
            try:
                if await self.async_sync_time():
                    self._time_synced_this_connection = True
                    self._logger.info("Auto time sync completed")
            except Exception as sync_err:
                self._logger.debug("Auto time sync failed (non-critical): %s", sync_err)
        return self.data

    def _dz06_neo_display_temperature(self, raw_temperature: int) -> float:
        """Return a Warm Drive temperature in the app-selected display unit."""
        if self._heater_uses_fahrenheit:
            return float(int((raw_temperature * 9 / 5) + 32))
        return float(raw_temperature)

    @callback
    def _async_external_temp_changed(self, event) -> None:
        """Handle external temperature sensor state changes."""
        # Schedule the async calculation
        self.create_background_task(self._async_calculate_auto_offset())

    async def _async_calculate_auto_offset(self) -> None:
        """Calculate and apply auto temperature offset based on external sensor.

        This compares the heater's internal temperature sensor with an external
        reference sensor and calculates an offset to compensate for any difference.
        The offset is sent to the heater via BLE command 20, so the heater itself
        uses the corrected temperature for auto-start/stop logic.

        The offset is limited by CONF_AUTO_OFFSET_MAX and throttled to avoid
        frequent BLE commands.
        """
        if self._protocol_mode not in (1, 2, 3, 4, 6) or self._stopping:
            return
        # Check if auto offset is enabled
        if not self.data.get("auto_offset_enabled", False):
            self._logger.debug("Auto offset disabled")
            return

        external_sensor = self._entry.data.get(CONF_EXTERNAL_TEMP_SENSOR, "")
        if not external_sensor:
            self._logger.debug("No external temperature sensor configured")
            return

        # Throttle offset updates to avoid too many BLE commands
        current_time = time.time()
        if current_time - self._last_auto_offset_time < AUTO_OFFSET_THROTTLE_SECONDS:
            self._logger.debug(
                "Auto offset throttled (last update %.0fs ago)", current_time - self._last_auto_offset_time
            )
            return

        # Get external sensor state
        state = self.hass.states.get(external_sensor)
        if state is None or state.state in ("unknown", "unavailable"):
            self._logger.debug("External sensor %s unavailable", external_sensor)
            return

        try:
            external_temp = float(state.state)
        except (ValueError, TypeError):
            self._logger.warning("Invalid external sensor value: %s", state.state)
            return

        # Check if external sensor uses Fahrenheit and convert to Celsius
        # The heater offset calculation must be done in Celsius
        unit = state.attributes.get("unit_of_measurement", "")
        if unit in ("°F", "℉", "F"):
            # Convert Fahrenheit to Celsius: C = (F - 32) * 5/9
            external_temp_celsius = (external_temp - 32) * 5 / 9
            self._logger.debug("External sensor in Fahrenheit: %.1f°F → %.1f°C", external_temp, external_temp_celsius)
            external_temp = external_temp_celsius

        # Get heater's raw cab temperature (before any offset)
        raw_heater_temp = self.data.get("cab_temperature_raw")
        if raw_heater_temp is None:
            self._logger.debug("Heater raw temperature not available yet")
            return

        if self._heater_uses_fahrenheit:
            raw_heater_temp = (raw_heater_temp - 32) * 5 / 9

        # Round external temp to nearest integer (heater only accepts integer offset)
        if not math.isfinite(external_temp) or not math.isfinite(raw_heater_temp):
            return
        external_temp_rounded = round(external_temp)

        # Calculate the difference: positive offset means heater reads lower than external
        # If external=22°C and heater=25°C, we need offset=-3 to make heater think it's 22°C
        difference = external_temp_rounded - raw_heater_temp

        # Only adjust if difference is significant (>= 1°C)
        if abs(difference - self._current_heater_offset) < AUTO_OFFSET_THRESHOLD:
            self._logger.debug(
                "Auto offset: difference (%.1f°C) below threshold (%.1f°C), no adjustment",
                difference,
                AUTO_OFFSET_THRESHOLD,
            )
            return

        # Calculate new offset (clamped to -max to +max range)
        # Both positive and negative offsets now work via BLE
        max_offset = self._entry.data.get(CONF_AUTO_OFFSET_MAX, DEFAULT_AUTO_OFFSET_MAX)
        max_offset = min(max_offset, MAX_HEATER_OFFSET)  # Cap at 10
        new_offset = int(max(-max_offset, min(max_offset, difference)))

        # Only send command if offset changed
        if new_offset != self._current_heater_offset:
            old_offset = self._current_heater_offset
            self._last_auto_offset_time = current_time

            self._logger.info(
                "Auto offset: external=%.1f°C (rounded=%d), heater_raw=%.1f°C, "
                "difference=%.1f°C, sending offset: %d → +%d°C",
                external_temp,
                external_temp_rounded,
                raw_heater_temp,
                difference,
                old_offset,
                new_offset,
            )

            # Send the offset command to the heater
            await self.async_set_heater_offset(new_offset)

    async def async_save_data(self) -> bool:
        """Save persistent fuel consumption, runtime data, and settings."""
        try:
            data = {
                "hcalory_session_fuel": self._fuel_session().payload(),
                "hcalory_refuel_rebase": getattr(self, "_hcalory_refuel_rebase", False),
                # Fuel data
                STORAGE_KEY_TOTAL_FUEL: self._total_fuel_consumed,
                STORAGE_KEY_DAILY_FUEL: self._daily_fuel_consumed,
                STORAGE_KEY_DAILY_DATE: self._last_reset_date,
                STORAGE_KEY_DAILY_HISTORY: self._daily_fuel_history,
                # Runtime data
                STORAGE_KEY_TOTAL_RUNTIME: self._total_runtime_seconds,
                STORAGE_KEY_DAILY_RUNTIME: self._daily_runtime_seconds,
                STORAGE_KEY_DAILY_RUNTIME_DATE: self._last_runtime_reset_date,
                STORAGE_KEY_DAILY_RUNTIME_HISTORY: self._daily_runtime_history,
                # Fuel level tracking
                STORAGE_KEY_FUEL_SINCE_RESET: self._fuel_consumed_since_reset,
                STORAGE_KEY_TANK_CAPACITY: self.data.get("tank_capacity"),
                STORAGE_KEY_LAST_REFUELED: self.data.get("last_refueled"),
                # Settings
                STORAGE_KEY_AUTO_OFFSET_ENABLED: self.data.get("auto_offset_enabled", False),
                STORAGE_KEY_BURNOFF: self._burnoff.storage_payload(),
                STORAGE_KEY_BURNOFF_ACCUMULATOR: self._burnoff.accumulator_payload(),
            }
            await self._store.async_save(data)
            self._logger.debug(
                "Saved data: fuel history=%d entries, runtime history=%d entries, auto_offset=%s",
                len(self._daily_fuel_history),
                len(self._daily_runtime_history),
                self.data.get("auto_offset_enabled", False),
            )
            return True
        except Exception as err:
            self._logger.warning("Could not save data: %s", err)
        return False

    def _clean_old_history(self) -> None:
        """Remove history entries older than MAX_HISTORY_DAYS."""
        if not self._daily_fuel_history:
            return

        cutoff_date = (dt_util.now().date() - timedelta(days=MAX_HISTORY_DAYS)).isoformat()
        old_keys = [date for date in self._daily_fuel_history if date < cutoff_date]

        for date in old_keys:
            del self._daily_fuel_history[date]

        if old_keys:
            self._logger.debug("Removed %d old fuel history entries (before %s)", len(old_keys), cutoff_date)

    def _clean_old_runtime_history(self) -> None:
        """Remove runtime history entries older than MAX_HISTORY_DAYS."""
        if not self._daily_runtime_history:
            return

        cutoff_date = (dt_util.now().date() - timedelta(days=MAX_HISTORY_DAYS)).isoformat()
        old_keys = [date for date in self._daily_runtime_history if date < cutoff_date]

        for date in old_keys:
            del self._daily_runtime_history[date]

        if old_keys:
            self._logger.debug("Removed %d old runtime history entries (before %s)", len(old_keys), cutoff_date)

    async def _import_statistics(self, date_str: str, liters: float) -> None:
        """Import daily fuel consumption into Home Assistant statistics for graphing."""
        # Skip if recorder is not available
        if not get_instance(self.hass):
            self._logger.debug("Recorder not available, skipping statistics import")
            return

        # Define statistic metadata
        # statistic_id must be unique per device and lowercase with valid characters
        device_id = self.address.replace(":", "_").lower()
        statistic_id = f"{DOMAIN}:{device_id}_daily_fuel_consumed"
        metadata = StatisticMetaData(  # type: ignore[typeddict-unknown-key]
            has_mean=False,
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
            name=f"Daily Fuel Consumption ({self.address[-5:]})",
            source=DOMAIN,
            statistic_id=statistic_id,
            unit_of_measurement=UnitOfVolume.LITERS,
            unit_class="volume",
        )

        # Parse date and create timestamp at midnight UTC (start of hour required by HA)
        try:
            date_obj = datetime.fromisoformat(date_str)
            # Create midnight UTC timestamp - HA requires timestamps at top of hour in UTC
            # Use replace(tzinfo) instead of as_utc() to avoid timezone conversion
            timestamp = datetime.combine(date_obj.date(), datetime.min.time()).replace(tzinfo=dt_util.UTC)
        except (ValueError, TypeError) as err:
            self._logger.error("Failed to parse date %s: %s", date_str, err)
            return

        # Create statistic data point
        statistic = StatisticData(
            start=timestamp,
            state=liters,
            sum=liters,  # Sum for this day
        )

        # Import the statistic (wrapped in try-except to prevent crashes)
        # Use async_add_external_statistics for external statistics (uses : delimiter)
        self._logger.info("Importing fuel statistic: id=%s, date=%s, value=%.2fL", statistic_id, date_str, liters)
        try:
            async_add_external_statistics(self.hass, metadata, [statistic])
            self._logger.debug("Successfully imported fuel statistic for %s", date_str)
        except Exception as err:
            self._logger.warning(
                "Could not import fuel statistic for %s: %s (statistic_id=%s)", date_str, err, statistic_id
            )

    async def _import_all_history_statistics(self) -> None:
        """Import all existing history data into statistics (called at startup)."""
        if not self._daily_fuel_history:
            self._logger.debug("No history to import into statistics")
            return

        self._logger.info("Importing %d days of fuel history into statistics", len(self._daily_fuel_history))

        for date_str, liters in sorted(self._daily_fuel_history.items()):
            await self._import_statistics(date_str, liters)

        self._logger.info("Completed import of fuel history into statistics")

    async def _import_runtime_statistics(self, date_str: str, hours: float) -> None:
        """Import daily runtime into Home Assistant statistics for graphing."""
        # Skip if recorder is not available
        if not get_instance(self.hass):
            self._logger.debug("Recorder not available, skipping runtime statistics import")
            return

        # Define statistic metadata
        # statistic_id must be unique per device and lowercase with valid characters
        device_id = self.address.replace(":", "_").lower()
        statistic_id = f"{DOMAIN}:{device_id}_daily_runtime_hours"
        metadata = StatisticMetaData(  # type: ignore[typeddict-unknown-key]
            has_mean=False,
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
            name=f"Daily Runtime ({self.address[-5:]})",
            source=DOMAIN,
            statistic_id=statistic_id,
            unit_of_measurement=UnitOfTime.HOURS,
            unit_class="duration",
        )

        # Parse date and create timestamp at midnight UTC (start of hour required by HA)
        try:
            date_obj = datetime.fromisoformat(date_str)
            # Create midnight UTC timestamp - HA requires timestamps at top of hour in UTC
            # Use replace(tzinfo) instead of as_utc() to avoid timezone conversion
            timestamp = datetime.combine(date_obj.date(), datetime.min.time()).replace(tzinfo=dt_util.UTC)
        except (ValueError, TypeError) as err:
            self._logger.error("Failed to parse date %s: %s", date_str, err)
            return

        # Create statistic data point
        statistic = StatisticData(
            start=timestamp,
            state=hours,
            sum=hours,  # Sum for this day
        )

        # Import the statistic (wrapped in try-except to prevent crashes)
        # Use async_add_external_statistics for external statistics (uses : delimiter)
        self._logger.info("Importing runtime statistic: id=%s, date=%s, value=%.2fh", statistic_id, date_str, hours)
        try:
            async_add_external_statistics(self.hass, metadata, [statistic])
            self._logger.debug("Successfully imported runtime statistic for %s", date_str)
        except Exception as err:
            self._logger.warning(
                "Could not import runtime statistic for %s: %s (statistic_id=%s)", date_str, err, statistic_id
            )

    async def _import_all_runtime_history_statistics(self) -> None:
        """Import all existing runtime history data into statistics (called at startup)."""
        if not self._daily_runtime_history:
            self._logger.debug("No runtime history to import into statistics")
            return

        self._logger.info("Importing %d days of runtime history into statistics", len(self._daily_runtime_history))

        for date_str, hours in sorted(self._daily_runtime_history.items()):
            await self._import_runtime_statistics(date_str, hours)

        self._logger.info("Completed import of runtime history into statistics")

    def _estimate_hcalory_power_level(self) -> int:
        """Estimate Hcalory power level in Temperature mode (issue #47).

        Hcalory doesn't report power level when in Temperature mode, so we
        estimate it based on the temperature difference between target and actual.

        Logic:
        - Small diff (0-2): Level 1-2 (low heat needed)
        - Medium diff (3-5): Level 3-5 (moderate heat)
        - Large diff (6-10): Level 6-8 (high heat)
        - Very large diff (>10): Level 9-10 (max heat)

        Returns:
            Estimated power level (1-10)
        """
        target_temp = self.data.get("set_temp")
        cab_temp = self.data.get("cab_temperature")

        if target_temp is None or cab_temp is None:
            return 1  # Default to minimum if no data

        # Calculate temperature difference (handle both Celsius and Fahrenheit)
        if self._heater_uses_fahrenheit:
            # Convert to Celsius for consistent estimation
            target_c = (target_temp - 32) * 5 / 9
            cab_c = (cab_temp - 32) * 5 / 9
            temp_diff = target_c - cab_c
        else:
            temp_diff = target_temp - cab_temp

        # Estimate power level based on temperature difference
        if temp_diff <= 0:
            # Already at or above target - maintain low
            estimated_level = 1
        elif temp_diff <= 2:
            estimated_level = 2
        elif temp_diff <= 5:
            estimated_level = min(3 + int(temp_diff - 3), 5)  # 3-5
        elif temp_diff <= 10:
            estimated_level = min(6 + int((temp_diff - 6) / 2), 8)  # 6-8
        else:
            estimated_level = min(9 + int((temp_diff - 11) / 5), 10)  # 9-10

        self._logger.debug(
            "Estimated Hcalory power level: %d (temp_diff=%.1f°C, target=%s, cab=%s)",
            estimated_level,
            temp_diff,
            target_temp,
            cab_temp,
        )
        return estimated_level

    def _is_running_for_tracking(self) -> bool:
        """Return whether the current protocol reports an active heater."""
        if self._protocol_mode == 9:
            return self.data.get("running_state") == RUNNING_STATE_ON
        return self.data.get("running_step") == RUNNING_STEP_RUNNING

    def _pump_delivery_ul(self) -> float | None:
        """Read this heater's calibration without changing its pump configuration."""
        from .fuel import pump_delivery_for_type

        entry = getattr(self, "config_entry", None)
        return pump_delivery_for_type(
            self.data.get("pump_type"),
            getattr(entry, "data", {}).get(CONF_PUMP_DELIVERY),
        )

    def _neo_pump_fuel_rate(self) -> float | None:
        """Estimate L/h from DZ06 Neo live frequency and configured pump flow."""
        frequency = self.data.get("pump_frequency")
        flow_ml = self._pump_delivery_ul()
        if not isinstance(frequency, (int, float)) or frequency <= 0 or flow_ml is None or not self.is_dz06_neo:
            # A zero report while running provides no usable live rate.
            # Use the same estimate as when the pump configuration is absent.
            return None
        # Pump flow is mL per 1000 strokes in the Neo and Warm Drive apps.
        return frequency * flow_ml * 0.0036

    def _neo_fan_rpm(self) -> int | None:
        """Return the latest DZ06 Neo fan rpm from the runtime status frame."""
        reply = getattr(self, "_neo_poll_reply", None)
        if isinstance(reply, (bytes, bytearray)) and len(reply) >= 9 and reply[0] == 0x5A and reply[1] == 0x25:
            return int.from_bytes(reply[7:9], "big")
        rpm = self.data.get("motor_speed")
        return rpm if isinstance(rpm, int) else None

    def _neo_fan_rpm_fuel_rate(self) -> float | None:
        """Estimate L/h from live fan rpm when pump Hz is not usable.

        The Sunster Neo and Warm Drive apps display fan rpm and the configured
        pump and fan ranges. They do not convert rpm into fuel. This remains a
        labelled estimate for controllers that never report a positive pump
        field.
        """
        if not self.is_dz06_neo or self._neo_pump_fuel_rate() is not None:
            return None
        entry = getattr(self, "config_entry", None)
        if getattr(entry, "data", {}).get(CONF_NEO_FAN_RPM_FUEL, DEFAULT_NEO_FAN_RPM_FUEL) is False:
            return None
        flow_ml = self._pump_delivery_ul()
        rpm = self._neo_fan_rpm()
        pump_min_raw = self.data.get("neo_pump_min_raw")
        pump_max_raw = self.data.get("neo_pump_max_raw")
        fan_min = self.data.get("neo_fan_min_rpm")
        fan_max = self.data.get("neo_fan_max_rpm")
        if (
            flow_ml is None
            or not isinstance(rpm, int)
            or rpm <= 0
            or not isinstance(pump_min_raw, int)
            or not isinstance(pump_max_raw, int)
            or not isinstance(fan_min, int)
            or not isinstance(fan_max, int)
            or pump_min_raw >= pump_max_raw
            or fan_min <= 0
            or fan_min >= fan_max
        ):
            return None
        fraction = (rpm - fan_min) / (fan_max - fan_min)
        fraction = min(1.0, max(0.0, fraction))
        frequency = (pump_min_raw + fraction * (pump_max_raw - pump_min_raw)) / 10.0
        return frequency * flow_ml * 0.0036

    def _cronus_fuel_rate(self) -> float:
        """Return the selected Cronus model's estimated current rate in L/h."""
        profile = self.cronus_fuel_profile
        if profile is None or not self._is_running_for_tracking():
            return 0.0
        mode = self.data.get("cronus_mode")
        if mode == "ventilation":
            return 0.0
        return float(profile.get(mode, profile["heating"]))

    def _fuel_session(self) -> SessionFuel:
        if not isinstance(getattr(self, "_session_fuel", None), SessionFuel):
            self._session_fuel = SessionFuel()
        return self._session_fuel

    def _supports_hcalory_fuel(self) -> bool:
        return self._protocol_mode == 7 and getattr(self, "_hcalory_variant", None) == HcaloryVariant.MVP3_3

    def _hcalory_lock(self) -> asyncio.Lock:
        if not isinstance(getattr(self, "_hcalory_command_lock", None), asyncio.Lock):
            self._hcalory_command_lock = asyncio.Lock()
        return self._hcalory_command_lock

    async def _read_hcalory_fuel(self) -> dict[str, int] | None:
        """Optional read shares the command lock; failure never takes status offline."""
        if not self._supports_hcalory_fuel() or self._stopping:
            return None
        async with self._hcalory_lock():
            if not self._client or not self._client.is_connected or self._stopping:
                return None
            self._hcalory_fuel_event = asyncio.Event()
            self._hcalory_fuel_reply = None
            self._hcalory_fuel_waiting = True
            try:
                # Bound the whole optional transaction, including a hung GATT write.
                async with asyncio.timeout(1.5):
                    await self._write_gatt(ProtocolHcalory.build_fuel_query())
                    await self._hcalory_fuel_event.wait()
                return self._hcalory_fuel_reply
            except Exception as err:
                self._logger.debug("Optional Hcalory fuel report unavailable: %s", err)
                return None
            finally:
                self._hcalory_fuel_waiting = False

    def _consume_hcalory_fuel(self, report: dict[str, int] | None) -> float | None:
        """Use a confirmed session counter instead of double-counting generic fuel."""
        if not self._supports_hcalory_fuel():
            return None
        tracker = self._fuel_session()
        before = tracker.payload()
        tracker.observe_status(self.data.get("hcalory_status") == 0)
        self.data["hcalory_fuel_report_available"] = report is not None
        if report is None:
            if tracker.active:
                self.data["fuel_estimate_source"] = "controller_session"
                self.data["hcalory_session_runtime_minutes"] = tracker.minutes
                self.data["hcalory_session_fuel_litres"] = tracker.centilitres / 100
            self._session_fuel_dirty = getattr(self, "_session_fuel_dirty", False) or before != tracker.payload()
            return 0.0 if tracker.active else None
        minutes, fuel = report["session_runtime_minutes"], report["session_fuel_centilitres"]
        delta = tracker.accept(minutes, fuel)
        self._session_fuel_dirty = getattr(self, "_session_fuel_dirty", False) or before != tracker.payload()
        if (
            getattr(self, "_hcalory_refuel_rebase", False)
            and tracker.minutes == minutes
            and tracker.centilitres == fuel
        ):
            self._session_skip_refuel_delta = True
            self._hcalory_refuel_rebase = False
        self.data["hcalory_session_runtime_minutes"] = tracker.minutes
        self.data["hcalory_session_fuel_litres"] = tracker.centilitres / 100
        self.data["fuel_estimate_source"] = "controller_session"
        return delta / 100 if delta is not None else None

    def _level_fuel_rate(self, level: int) -> float:
        """Apply only this heater's local level-table overrides."""
        entry = getattr(self, "config_entry", None)
        return fuel_rate_for_level(level, getattr(entry, "data", {}).get(CONF_FUEL_RATES))

    def _fuel_tracking_level(self) -> int | None:
        """Do not mistake a remembered Neo manual level for live temperature output."""
        if self.is_dz06_neo and self.data.get("neo_run_type") == 2:
            # Both apps report the temperature target in this mode, not a live
            # power level. Without pump telemetry retain the existing minimum
            # fallback rather than reuse an unrelated earlier manual setting.
            return None
        return self.data.get("set_level")

    def _calculate_fuel_consumption(self, elapsed_seconds: float) -> float:
        """Calculate fuel consumed based on power level and elapsed time.

        Returns fuel consumed in liters.
        """
        if self._supports_hcalory_fuel():
            delta = getattr(self, "_session_fuel_delta", None)
            if delta is not None:
                self._session_fuel_delta = 0.0
                return delta
            if self._fuel_session().active:
                return 0.0
        # Only consume fuel when actually running.
        if not self._is_running_for_tracking() or (
            self._protocol_mode == 6 and self.data.get("running_mode") == RUNNING_MODE_VENTILATION
        ):
            return 0.0

        if self._protocol_mode == 9:
            return self._cronus_fuel_rate() * elapsed_seconds / 3600.0

        neo_pump_rate = self._neo_pump_fuel_rate()
        if neo_pump_rate is not None:
            return neo_pump_rate * elapsed_seconds / 3600.0

        neo_fan_rate = self._neo_fan_rpm_fuel_rate()
        if neo_fan_rate is not None:
            return neo_fan_rate * elapsed_seconds / 3600.0

        power_level = self._fuel_tracking_level()

        # Issue #47: Hcalory doesn't report power level in Temperature mode
        # Estimate it based on temperature difference
        if (power_level is None or power_level == 1) and self._protocol_mode == 7:  # Hcalory
            running_mode = self.data.get("running_mode")
            if running_mode == 2:  # Temperature mode
                power_level = self._estimate_hcalory_power_level()
                self._logger.debug(
                    "Hcalory Temperature mode: estimated power level %d for fuel calculation", power_level
                )

        if power_level is None:
            power_level = 1  # Fallback to minimum

        consumption_rate = self._level_fuel_rate(power_level)  # L/h

        # Calculate fuel consumed in this interval
        hours_elapsed = elapsed_seconds / 3600.0
        fuel_consumed = consumption_rate * hours_elapsed

        return fuel_consumed

    def _update_fuel_tracking(self, elapsed_seconds: float) -> None:
        """Update fuel consumption tracking."""
        fuel_consumed = self._calculate_fuel_consumption(elapsed_seconds)

        if fuel_consumed > 0:
            self._total_fuel_consumed += fuel_consumed
            self._daily_fuel_consumed += fuel_consumed
            if not getattr(self, "_session_skip_refuel_delta", False):
                self._fuel_consumed_since_reset += fuel_consumed
        self._session_skip_refuel_delta = False

        # Calculate instantaneous consumption rate.
        neo_pump_rate = self._neo_pump_fuel_rate()
        neo_fan_rate = self._neo_fan_rpm_fuel_rate()
        if self._protocol_mode == 9:
            hourly_consumption = self._cronus_fuel_rate()
        elif neo_pump_rate is not None:
            hourly_consumption = neo_pump_rate if self._is_running_for_tracking() else 0.0
        elif neo_fan_rate is not None:
            hourly_consumption = neo_fan_rate if self._is_running_for_tracking() else 0.0
        else:
            power_level = self._fuel_tracking_level()

            # Issue #47: Estimate power level for Hcalory in Temperature mode
            if (power_level is None or power_level == 1) and self._protocol_mode == 7:  # Hcalory
                running_mode = self.data.get("running_mode")
                if running_mode == 2:  # Temperature mode
                    power_level = self._estimate_hcalory_power_level()

            if power_level is None:
                power_level = 1  # Fallback

            hourly_consumption = (
                FUEL_CONSUMPTION_TABLE.get(power_level, 0.16)
                if self._is_running_for_tracking()
                and not (self._protocol_mode == 6 and self.data.get("running_mode") == RUNNING_MODE_VENTILATION)
                else 0.0
            )

            if hourly_consumption > 0:
                hourly_consumption = self._level_fuel_rate(power_level)

        if self.is_dz06_neo:
            level = self._fuel_tracking_level()
            basis = (
                "not_running"
                if not self._is_running_for_tracking()
                else "pump_frequency"
                if neo_pump_rate is not None
                else "fan_rpm_estimate"
                if neo_fan_rate is not None
                else "reported_level_table"
                if level is not None
                else "minimum_level_table_fallback"
            )
            if self._is_running_for_tracking():
                if neo_pump_rate is not None:
                    self.data["fuel_estimate_source"] = "pump_frequency"
                elif neo_fan_rate is not None:
                    self.data["fuel_estimate_source"] = "fan_rpm_estimate"
                else:
                    self.data["fuel_estimate_source"] = "level_table"
            self._logger.debug(
                "Neo fuel basis=%s raw_state=%s run_type=%s pump_hz=%s pump_type=%s "
                "flow_ml_per_1000=%s cached_level=%s usable_level=%s rate_lph=%.6f "
                "elapsed_s=%.3f interval_litres=%.8f",
                basis,
                self.data.get("neo_raw_state"),
                self.data.get("neo_run_type"),
                self.data.get("pump_frequency"),
                self.data.get("pump_type"),
                self._pump_delivery_ul(),
                self.data.get("set_level"),
                level,
                hourly_consumption,
                elapsed_seconds,
                fuel_consumed,
            )
        # Update data dictionary
        self.data["hourly_fuel_consumption"] = round(hourly_consumption, 2)
        self.data["daily_fuel_consumed"] = round(self._daily_fuel_consumed, 2)
        self.data["total_fuel_consumed"] = round(self._total_fuel_consumed, 2)
        self.data["fuel_consumed_since_reset"] = round(self._fuel_consumed_since_reset, 2)
        self._update_fuel_remaining()

    def _update_fuel_remaining(self) -> None:
        """Update estimated fuel remaining based on tank capacity and consumption since reset."""
        tank_capacity = self.data.get("tank_capacity")
        if tank_capacity is None or tank_capacity <= 0:
            # Tank capacity not set — can't estimate
            self.data["fuel_remaining"] = None
            return

        remaining = tank_capacity - self._fuel_consumed_since_reset
        self.data["fuel_remaining"] = round(max(0.0, remaining), 2)

    async def _account_before_refuel(self) -> None:
        if not self._supports_hcalory_fuel() or not self._fuel_session().active:
            return
        report = await self._read_hcalory_fuel()
        if report is not None:
            await self._check_daily_reset()
            self._session_fuel_delta = self._consume_hcalory_fuel(report)
            self._update_fuel_tracking(0)
        else:
            # Exact split is unknown; do not assign pre-refuel fuel to the new tank.
            self._hcalory_refuel_rebase = True

    async def async_reset_fuel_level(self) -> None:
        """Reset fuel level tracking (called when user refuels)."""
        await self._account_before_refuel()
        self._fuel_consumed_since_reset = 0.0
        self.data["fuel_consumed_since_reset"] = 0.0
        self.data["last_refueled"] = dt_util.now().isoformat()
        self._update_fuel_remaining()
        await self.async_save_data()
        self._logger.info("⛽ Fuel level reset (tank refueled at %s)", self.data["last_refueled"])
        self.async_set_updated_data(self.data)

    async def async_set_tank_capacity(self, capacity: int) -> None:
        """Set the user-defined tank capacity in liters (1-100)."""
        capacity = max(1, min(100, capacity))
        self.data["tank_capacity"] = capacity
        self._update_fuel_remaining()
        await self.async_save_data()
        self._logger.info("⛽ Tank capacity set to %dL", capacity)
        self.async_set_updated_data(self.data)

    async def async_set_current_fuel_level(self, current_level: float) -> None:
        """Set the current fuel level manually (for partial refills).

        Updates the internal fuel consumed counter to reflect the new level.
        Useful when adding fuel without completely filling the tank.

        Feature requested by @Wheemer in issue #38.

        Args:
            current_level: Current fuel level in liters (0 to tank_capacity)
        """
        capacity = self.data.get("tank_capacity", 0)
        if capacity == 0:
            self._logger.warning("Cannot set fuel level: tank capacity not configured")
            return

        # Clamp value between 0 and capacity
        current_level = max(0, min(capacity, current_level))

        await self._account_before_refuel()

        # Calculate new consumed: capacity - current_level
        new_consumed = round(capacity - current_level, 2)

        # Update the counter used to calculate remaining fuel. Lifetime
        # consumption must remain an accumulating estimate.
        self._fuel_consumed_since_reset = new_consumed
        self.data["fuel_consumed_since_reset"] = round(new_consumed, 2)

        # Recalculate estimated remaining
        self._update_fuel_remaining()

        # Save to persistent storage
        await self.async_save_data()

        self._logger.info("⛽ Manual fuel level set to %.1fL (consumed: %.2fL)", current_level, new_consumed)
        self.async_set_updated_data(self.data)

    def _update_runtime_tracking(self, elapsed_seconds: float) -> None:
        """Update runtime tracking."""
        # Only count runtime when the heater is actually running.
        if self._is_running_for_tracking():
            self._total_runtime_seconds += elapsed_seconds
            self._daily_runtime_seconds += elapsed_seconds
            self._burnoff.accumulate_hours(elapsed_seconds)

        # Update data dictionary (convert to hours for display)
        self.data["daily_runtime_hours"] = round(self._daily_runtime_seconds / 3600.0, 2)
        self.data["total_runtime_hours"] = round(self._total_runtime_seconds / 3600.0, 2)
        self._burnoff.publish_accumulator()
        self._burnoff.maybe_start_in_run()

    async def _check_daily_reset(self) -> None:
        """Check if we need to reset daily fuel counter (runs every update, even if offline)."""
        current_date = dt_util.now().date().isoformat()
        if current_date != self._last_reset_date:
            # Save yesterday's consumption to history before resetting
            if self._daily_fuel_consumed > 0:
                liters_consumed = round(self._daily_fuel_consumed, 2)
                self._daily_fuel_history[self._last_reset_date] = liters_consumed
                self._logger.info(
                    "New day detected: saved %s consumption (%.2fL) to history", self._last_reset_date, liters_consumed
                )

                # Import into statistics for native graphing
                await self._import_statistics(self._last_reset_date, liters_consumed)

            self._logger.info(
                "Resetting daily fuel counter from %.2fL to 0.0L (was %s, now %s)",
                self._daily_fuel_consumed,
                self._last_reset_date,
                current_date,
            )

            self._daily_fuel_consumed = 0.0
            self._last_reset_date = current_date
            self.data["daily_fuel_consumed"] = 0.0

            # Clean old history and update data
            self._clean_old_history()
            self.data["daily_fuel_history"] = self._daily_fuel_history

            # Save immediately after reset to persist the new day and history
            await self.async_save_data()

    async def _check_daily_runtime_reset(self) -> None:
        """Check if we need to reset daily runtime counter (runs every update, even if offline)."""
        current_date = dt_util.now().date().isoformat()
        if current_date != self._last_runtime_reset_date:
            # Save yesterday's runtime to history before resetting
            if self._daily_runtime_seconds > 0:
                hours_running = round(self._daily_runtime_seconds / 3600.0, 2)
                self._daily_runtime_history[self._last_runtime_reset_date] = hours_running
                self._logger.info(
                    "New day detected: saved %s runtime (%.2fh) to history",
                    self._last_runtime_reset_date,
                    hours_running,
                )

                # Import into statistics for native graphing
                await self._import_runtime_statistics(self._last_runtime_reset_date, hours_running)

            self._logger.info(
                "Resetting daily runtime counter from %.2fh to 0.0h (was %s, now %s)",
                self._daily_runtime_seconds / 3600.0,
                self._last_runtime_reset_date,
                current_date,
            )

            self._daily_runtime_seconds = 0.0
            self._last_runtime_reset_date = current_date
            self.data["daily_runtime_hours"] = 0.0

            # Clean old history and update data
            self._clean_old_runtime_history()
            self.data["daily_runtime_history"] = self._daily_runtime_history

            # Save immediately after reset to persist the new day and history
            await self.async_save_data()

    # Fields that represent volatile heater state (cleared on disconnect)
    _VOLATILE_FIELDS = (
        "case_temperature",
        "cab_temperature",
        "cab_temperature_raw",
        "supply_voltage",
        "running_state",
        "running_step",
        "running_mode",
        "set_level",
        "set_temp",
        "altitude",
        "error_code",
        "hourly_fuel_consumption",
        "co_ppm",
        "remain_run_time",
        "motor_speed",
        "pump_frequency",
        "heatgenie_priming_remaining",
        "fire_temperature",
        "hot_water_temperature",
        "water_temperature",
        "intake_temperature",
        "outlet_temperature",
        "pump_active",
        "fan_active",
        "glow_plug_active",
        "cronus_external_temperature",
        "cronus_coolant_temperature",
    )

    def _clear_sensor_values(self) -> None:
        """Clear volatile sensor values to show as unavailable."""
        for key in self._VOLATILE_FIELDS:
            self.data[key] = None

    def _restore_stale_data(self) -> None:
        """Restore last valid sensor values during temporary connection issues."""
        if self._last_valid_data:
            for key in self._VOLATILE_FIELDS:
                if key in self._last_valid_data:
                    self.data[key] = self._last_valid_data[key]

    def _save_valid_data(self) -> None:
        """Save current sensor values as last valid data."""
        self._last_valid_data = {key: self.data.get(key) for key in self._VOLATILE_FIELDS}

    def _handle_connection_failure(self, err: Exception) -> None:
        """Handle connection failure with stale data tolerance."""
        self._last_update_time = None
        self._consecutive_failures += 1
        if self.release_between_polls:
            self._time_synced_this_connection = False

        if self._consecutive_failures <= self._max_stale_cycles:
            # Keep last valid values and stay "connected" during tolerance window
            self._restore_stale_data()
            self._logger.debug(
                "Update failed (attempt %d/%d), keeping last values: %s",
                self._consecutive_failures,
                self._max_stale_cycles,
                err,
            )
        else:
            # Too many failures, mark disconnected and clear values
            self.data["connected"] = False
            self._clear_sensor_values()
            if self._consecutive_failures == self._max_stale_cycles + 1:
                self._logger.warning("Vevor Heater offline after %d attempts: %s", self._consecutive_failures, err)

        # Auto-recover BT adapter at kernel level when the stall is persistent.
        # Fires once per cooldown window regardless of total failure count.
        if self._should_auto_recover():
            self._last_internal_recovery_at = time.time()
            self.create_background_task(self._async_recover_internally())

    def _should_auto_recover(self) -> bool:
        """Decide whether to trigger an in-process kernel BT recovery now.

        True iff the stall has persisted for at least `_internal_recovery_threshold`
        consecutive update failures AND we haven't already recovered within
        `_internal_recovery_cooldown_s`. The cooldown prevents a tight loop
        if the kernel reset itself doesn't bring the device back.
        """
        if not self._entry.data.get(CONF_ADAPTER_RECOVERY, False):
            return False
        if self._consecutive_failures < self._internal_recovery_threshold:
            return False
        return not time.time() - self._last_internal_recovery_at < self._internal_recovery_cooldown_s

    def _resolve_local_hci_for_heater(self, adapters: dict) -> tuple[int, str] | None:
        """Resolve only the adapter recorded from the actual BLE connection."""
        from .adapter_recovery import resolve_local_hci

        return resolve_local_hci(adapters, getattr(self, "_recovery_connection_source", None))

    @ble_transaction
    async def _async_recover_internally(self) -> bool:
        """Recover the recorded local adapter or ESPHome proxy when enabled.

        Scope stays limited to the source that actually served this heater
        (issue #104). A proxy restart requires a unique matching ESPHome
        device and a unique enabled restart button. Recent advertisements
        distinguish a present heater from a device that has simply lost power.
        """
        if self._stopping or not self._entry.data.get(CONF_ADAPTER_RECOVERY, False):
            return False
        return await recover_recorded_source(
            self.hass,
            self._logger,
            self.address,
            getattr(self, "_recovery_connection_source", None),
            self._consecutive_failures,
            self._cleanup_blf_or_connection,
        )

    def _tracking_elapsed(self) -> float:
        now = time.monotonic()
        previous = self._last_update_time
        self._last_update_time = now
        if previous is None:
            return 0.0
        interval = self.update_interval
        return min(max(0.0, now - previous), interval.total_seconds()) if interval else 0.0

    @property
    def release_between_polls(self) -> bool:
        """Return the per-entry policy independently of Bluetooth discovery."""
        return self._release_between_polls

    async def _prepare_ble_operation(self, method: str) -> None:
        """Restore a session and confirm protocol-native status before controls."""
        # Recovery may need to reset its local adapter before a failed client
        # can disconnect. Maintenance also owns transport cleanup.
        if method in ("_async_update_data", "_async_recover_internally", "maintenance") or self._stopping:
            return
        if getattr(self, "_ble_release_pending", False):
            await self._release_ble_connection()
        if not self.release_between_polls or method == "async_control_blf":
            return
        expected_protocol = self._protocol_mode
        expected_neo = self.is_dz06_neo or (expected_protocol == 0 and self.data.get("neo_raw_state") is not None)
        previous_client = self._client
        await self._ensure_connected_with_timeout()
        if expected_protocol == 9 and not self._is_cronus_device:
            self._time_synced_this_connection = False
            raise UpdateFailed("Heater control refused: Cronus transport was not rediscovered")
        if expected_protocol == 9:
            async with asyncio.timeout(60):
                await self._async_update_cronus_data()
            status = True
        elif (
            expected_protocol == 8
            and previous_client is not None
            and previous_client is self._client
            and self._is_heatgenie_device
        ):
            # Reporting was enabled on this link. Wait for the next F2 instead
            # of resending the enable/status command before a control.
            self._heatgenie_status_event.clear()
            status = await self._wait_for_heatgenie_status(10)
        else:
            async with asyncio.timeout(15):
                status = await self._send_command(1, 0)
        if not status or self._protocol_mode != expected_protocol or self.is_dz06_neo != expected_neo:
            self._time_synced_this_connection = False
            raise UpdateFailed("Heater control refused: fresh status was not received from the same protocol")

    async def _finish_ble_operation(self) -> None:
        """Release only after the outer operation has completed its writes."""
        if self.release_between_polls:
            normal = UPDATE_INTERVAL_HCALORY if self._protocol_mode == 7 else UPDATE_INTERVAL
            if not self._stopping and self.burnoff_active:
                self.update_interval = timedelta(seconds=normal)
                return
            cooling = self.data.get("running_step") == RUNNING_STEP_COOLDOWN
            self.update_interval = timedelta(seconds=normal if cooling else max(60, normal))
            # The control's follow-up poll can confirm cooldown on this link.
            # A failed disconnect is retried by the next operation, not again
            # in this operation's finalizer.
            if not getattr(self, "_ble_release_pending", False) and (not self._ble_refresh_pending or self._stopping):
                await self._release_ble_connection(intentional=True)

    async def _release_failed_burnoff_poll(self) -> None:
        """Release a failed session without cancelling or restoring burn-off."""
        # Nigel James's #225/#226 report exposed the failed-poll case while
        # the healthy burn-off session is otherwise intentionally kept open.
        if self.release_between_polls and self.burnoff_active and not getattr(self, "_ble_release_pending", False):
            try:
                await self._release_ble_connection()
            except Exception as err:
                # The release path retains its handle and pending barrier.
                # Preserve poll-failure accounting; the next operation must
                # settle cleanup before reconnecting or sending controls.
                self._logger.debug("Failed-poll disconnect remains pending: %s", err)

    async def _release_ble_connection(self, *, intentional: bool = False) -> None:
        """Bound and confirm release; retain a failed client for cleanup retry."""
        client = self._client
        if client is None:
            self._ble_release_pending = False
            return
        confirm_release = self.release_between_polls or getattr(self, "_ble_release_pending", False)
        intentional = intentional and client.is_connected
        self._ble_release_pending = True
        self._ble_idle_released = False

        async def disconnect():
            async with asyncio.timeout(10):
                try:
                    await self._cancel_pending_ble_handshake()
                    # AirHeaterBLE 2.2.000 requests notification disable before
                    # closing the link (BluetoothManager.js:1005-1020).
                    # Keep that best-effort teardown bounded for AA66 as well.
                    if client.is_connected and self._active_char_uuid:
                        try:
                            async with asyncio.timeout(3):
                                target = self._characteristic if self._hcalory_mvp2_device else self._active_char_uuid
                                await client.stop_notify(target)
                        except Exception as err:
                            self._logger.debug("Could not stop heater notifications: %s", err)
                finally:
                    try:
                        await disconnect_client(client)
                    except Exception:
                        if client.is_connected:
                            raise
                if confirm_release and client.is_connected:
                    raise UpdateFailed("Heater disconnect did not release the connection")
                self._reset_ble_session(preserve_clock=intentional)
                self._ble_idle_released = intentional
                self._ble_release_pending = False

        cleanup = asyncio.create_task(disconnect())
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        try:
            cleanup.result()
        except BaseException:
            self._time_synced_this_connection = False
            raise
        if cancelled:
            raise asyncio.CancelledError

    def ble_operation(self):
        """Group ordered writes on a single heater."""
        return transaction_context(self)

    async def async_request_refresh(self) -> None:
        """HA can refresh in another task; defer until operation release."""
        if self._ble_operation_lock.owned_by_current_task():
            self._ble_refresh_pending = True
            return
        if not self._stopping:
            await super().async_request_refresh()

    async def _connect_blf(self) -> None:
        """Bind the exact BLF GATT pair before any protocol traffic."""
        client = self._client
        assert client is not None
        service = client.services.get_service(blf.SERVICE)
        notify = service.get_characteristic(blf.NOTIFY) if service else None
        write = service.get_characteristic(blf.WRITE) if service else None
        if (
            notify is None
            or "notify" not in notify.properties
            or write is None
            or not ({"write", "write-without-response"} & set(write.properties))
        ):
            raise blf.BLFError("BLF FFF0 service is missing its notify/write pair")

        async def write_frame(packet: bytes) -> None:
            if self._client is not client or not client.is_connected or self._stopping:
                raise blf.BLFError("BLF connection is unavailable")
            await client.write_gatt_char(write, packet, response="write" in write.properties)

        session = blf.Session(write_frame)
        self._characteristic = notify
        self._active_char_uuid = notify.uuid
        await client.start_notify(notify.uuid, session.receive)
        identity = await session.identify()
        if self._blf_identity is not None and identity.product != self._blf_identity.product:
            raise blf.BLFError("BLF product identity changed on reconnect")
        self._blf_identity = identity
        self._blf_session = session
        self._protocol_mode = blf.BLF_PROTOCOL
        self._logger.debug("BLF identity verified: product %s (%s)", identity.product, identity.profile)

    async def _async_update_blf(self) -> dict[str, Any]:
        """Publish only a complete snapshot from the current BLF session."""
        async with self._blf_lock:
            try:
                await self._ensure_connected_with_timeout()
                async with asyncio.timeout(20):
                    session = self._blf_session
                    if session is None:
                        raise blf.BLFError("BLF session was lost")
                    status = await session.status()
            except (Exception, asyncio.CancelledError) as err:
                try:
                    await self._cleanup_connection()
                finally:
                    self.data["connected"] = False
                    if not isinstance(err, asyncio.CancelledError):
                        self._handle_connection_failure(err)
                if isinstance(err, asyncio.CancelledError):
                    raise
                detail = str(err) or type(err).__name__
                raise UpdateFailed(f"BLF status failed: {detail}") from err
            self._consecutive_failures = 0
            snapshot = {**self.data, "connected": True, "blf_status": status}
            if status.mode in status.modes:
                preferences = dict(snapshot.get("blf_preferences", {}))
                for key in blf.parameters_for(status, status.mode):
                    if (setting := getattr(status, key)) is not None:
                        preferences[status.mode, key] = setting
                snapshot.update(blf_selected_mode=status.mode, blf_preferences=preferences)
            return snapshot

    @ble_transaction
    async def async_control_blf(
        self,
        *,
        power: bool | None = None,
        mode: str | None = None,
        parameter: str | None = None,
        value: int | None = None,
    ) -> None:
        """Check live state before writing or staging settings for an explicit start."""
        async with self._blf_lock:
            if self._stopping or not self.data.get("connected"):
                raise blf.BLFError("BLF heater is unavailable")

            try:
                async with asyncio.timeout(20):
                    if self.release_between_polls:
                        await self._ensure_connected()
                    session = self._blf_session
                    if session is None:
                        raise blf.BLFError("BLF heater is unavailable")
                    current = await session.status()
            except (BleakError, OSError, TimeoutError):
                await self._disconnect_blf()
                raise
            selected = self.data.get("blf_selected_mode")
            if selected not in current.modes:
                selected = next(iter(current.modes), None)
            requested = mode or (current.mode if current.power else selected)
            if power is False:
                confirmed = await self._send_blf_control(session, current, blf.STANDBY)
                self.async_set_updated_data({**self.data, "blf_status": confirmed})
                return
            if current.power is None or current.mode == blf.PRIMING:
                raise blf.BLFError("Current BLF operating mode does not allow remote control")
            if power is True and current.power:
                return
            if power is True and current.identity.profile == blf.Profile.CR14:
                raise blf.BLFError("CR14 must be started at the control panel")
            if requested not in current.modes:
                raise blf.BLFError("Selected operating mode is unsupported")

            preferences = dict(self.data.get("blf_preferences", {}))
            if parameter is not None:
                if value is None or parameter not in blf.parameters_for(current, requested):
                    raise blf.BLFError("Parameter is unsupported in the selected mode")
                preferences[requested, parameter] = value

            parameters = {}
            for key, argument in blf.parameters_for(current, requested).items():
                if (parameter == key or requested != current.mode) and (
                    setting := preferences.get((requested, key))
                ) is not None:
                    parameters[argument] = setting

            if current.power is False and power is not True:
                # Validate staged values against the same profile as a live write.
                current.command(requested, **parameters)
                confirmed = current
            else:
                confirmed = await self._send_blf_control(session, current, requested, **parameters)
                for key in blf.parameters_for(confirmed, requested):
                    if (setting := getattr(confirmed, key)) is not None:
                        preferences[requested, key] = setting

            self.async_set_updated_data(
                {
                    **self.data,
                    "blf_status": confirmed,
                    "blf_selected_mode": requested,
                    "blf_preferences": preferences,
                }
            )

    async def _disconnect_blf(self) -> None:
        """Require a fresh connection and status after losing a reply."""
        await self._cleanup_connection()
        self.async_set_updated_data({**self.data, "connected": False})

    async def _send_blf_control(
        self,
        session: blf.Session,
        current: blf.Status,
        mode: str,
        **parameters: int,
    ) -> blf.Status:
        try:
            return await session.control(current, mode, **parameters)
        except (BleakError, OSError, TimeoutError):
            await self._disconnect_blf()
            raise

    async def _maybe_auto_sync_time(self, connected_this_update: bool) -> None:
        """Run the per-protocol automatic clock sync policy after a good status.

        Identify the protocol from the first status response before attempting
        any optional protocol-specific initialization. Sunster FEAA uses a
        distinct 03/01 settings packet, never the AA55-style command 10 time
        sync; AA66 encrypted confirms a previously queued clock write instead.
        """
        if self._protocol_mode == 4 and getattr(self, "_aa66_clock_confirmation", None) is not None:
            await self._confirm_aa66_clock()
            return
        if connected_this_update and self._protocol_mode == 6 and not self._time_synced_this_session:
            try:
                self._logger.debug("Auto-syncing time after initial status...")
                if await self._send_v21_time_sync(dt_util.now()):
                    self._time_synced_this_session = True
                    self._logger.info("Auto time sync completed")
            except Exception as sync_err:
                self._logger.warning("Auto time sync failed (non-critical): %s", sync_err)
            return
        if (
            (connected_this_update or self._protocol_mode == 5)
            and self._protocol_mode != 6
            and self.supports_time_sync
            and not self._time_synced_this_connection
        ):
            try:
                self._logger.debug("Auto-syncing time after initial status...")
                if await self.async_sync_time():
                    self._time_synced_this_connection = True
                    if getattr(self, "_aa66_clock_confirmation", None) is None:
                        self._logger.info("Auto time sync completed")
            except Exception as sync_err:
                self._logger.warning("Auto time sync failed (non-critical): %s", sync_err)

    @ble_transaction
    async def _async_update_data(self) -> dict[str, Any]:
        """Update data from the heater."""
        if self._stopping:
            raise UpdateFailed("Heater integration is unloading")
        if getattr(self, "_blf_candidate", False):
            return await self._async_update_blf()
        # Check for daily reset FIRST, even if heater is offline
        # This ensures the daily counters reset at midnight regardless of connection status
        await self._check_daily_reset()
        await self._check_daily_runtime_reset()
        connected_this_update = False

        if getattr(self, "_ble_release_pending", False) or not self._client or not self._client.is_connected:
            try:
                # Include pending disconnects in this failure accounting so
                # a wedged client can still reach adapter recovery.
                # Outer timeout: bleak's `connect()` has no default and
                # hangs forever when the kernel BT adapter is wedged. Without
                # this cap, _async_update_data awaits indefinitely, the
                # DataUpdateCoordinator never re-enters, _consecutive_failures
                # stays at 0, and the beta.14/15 auto-recovery hook never
                # fires. Observed live on 2026-10-13 against @Spettacolo83's
                # BCM43438 after the first poll wedges the GATT subscription.
                await self._ensure_connected_with_timeout()
                connected_this_update = True
            except TimeoutError as err:
                self._logger.debug(
                    "bleak connect() hung — treating as connection failure so the recovery threshold can advance"
                )
                self._handle_connection_failure(err)
                raise UpdateFailed("Connect timeout — kernel BT likely wedged") from err
            except Exception as err:
                self._handle_connection_failure(err)
                raise UpdateFailed(f"Failed to connect: {err}") from err

        status = False
        try:
            if getattr(self, "_is_cronus_device", False):
                try:
                    # Optional records can each take three seconds to time out.
                    # Cap the whole short session, including stalled GATT writes.
                    async with asyncio.timeout(90 if self.release_between_polls else None):
                        return await self._async_update_cronus_data()
                except Exception as err:
                    await self._cleanup_connection()
                    self._handle_connection_failure(err)
                    if self._consecutive_failures <= self._max_stale_cycles:
                        return self.data
                    raise UpdateFailed(f"Cronus snapshot failed: {err}") from err

            abba_initialized = False
            if (
                not connected_this_update
                and not self._time_synced_this_connection
                and (
                    self._legacy_fff0_candidate
                    or (self._is_abba_device and self._protocol_mode == 5 and not self.is_dz06_neo)
                )
            ):
                # AirHeaterPro retries clock initialization without telemetry.
                # An unanswered first EA must not leave subsequent retries
                # waiting for status before they can initialize the session.
                abba_initialized = await asyncio.wait_for(self._initialize_abba_session(), timeout=15.0)

            if abba_initialized:
                # Initialization already obtained a validated CC status.
                status = True
            elif self._protocol_mode == 8 and not connected_this_update:
                # HeatGenie configures periodic F2 reports at connection. The app
                # consumes those reports; it does not send another 0x65 write for
                # each refresh.
                status = await self._await_heatgenie_status()
            else:
                # Request status with retries (up to 3 attempts).
                # Hard outer timeout per attempt because the kernel BT stack can
                # hang indefinitely inside bleak's write_gatt_char when the
                # adapter is wedged — bleak itself has no default write timeout.
                # Without this wrapper, _async_update_data would await forever
                # and _consecutive_failures would never reach the auto-recovery
                # threshold (see issue #104 context and bt-recovery notes).
                max_retries = 3
                status = False
                for attempt in range(max_retries):
                    try:
                        async with asyncio.timeout(15.0):
                            status = await self._send_command(1, 0)
                    except TimeoutError:
                        self._logger.debug(
                            "Status request hard-timeout (attempt %d/%d) — bleak write likely hung on wedged adapter",
                            attempt + 1,
                            max_retries,
                        )
                        status = False
                    if status:
                        break
                    if attempt < max_retries - 1:
                        self._logger.debug(
                            "Status request failed (attempt %d/%d), retrying...", attempt + 1, max_retries
                        )
                        await asyncio.sleep(1.0)

            if not status and self._protocol_mode == 6:
                # The Sunster app abandons a V2.1 connection after its
                # no-data window and starts a fresh authenticated session.
                await self._cleanup_connection()
                try:
                    await self._ensure_connected_with_timeout()
                    connected_this_update = True
                    async with asyncio.timeout(15.0):
                        status = await self._send_command(1, 0)
                except Exception as err:
                    self._logger.debug("FEAA fresh-session recovery failed: %s", err)
            if status and self.is_dz06_neo and self.data.get("neo_controller_type") != "water":
                await self._read_neo_poll_metadata()
            if status:
                self.data["connected"] = True
                # Reset failure counter and save valid data on success
                self._consecutive_failures = 0
                self._save_valid_data()

                if (
                    self._protocol_mode == 6
                    and isinstance(self._protocol, ProtocolCBFF)
                    and self.data.get("cbff_mainboard_type") is not None
                    and not getattr(self, "_cbff_metadata_requested", False)
                ):
                    self._cbff_metadata_requested = True
                    try:
                        async with self._feaa_command_lock:
                            await self._read_cbff_metadata_unlocked()
                    except Exception as err:
                        self._logger.warning("CBFF metadata read failed: %s", err)

                await self._maybe_auto_sync_time(connected_this_update)

                # Update fuel consumption and runtime tracking
                current_time = time.time()
                elapsed_seconds = self._tracking_elapsed()

                report = None
                if self._supports_hcalory_fuel():
                    if connected_this_update:
                        self._fuel_session().observe_connection()
                    report = await self._read_hcalory_fuel()
                if self._supports_hcalory_fuel():
                    await self._check_daily_reset()
                self._session_fuel_delta = self._consume_hcalory_fuel(report)
                if self._protocol_mode != PROTOCOL_MODE_FDIK:
                    self._update_fuel_tracking(elapsed_seconds)
                    self._update_runtime_tracking(elapsed_seconds)

                if getattr(self, "_session_fuel_dirty", False) and await self.async_save_data():
                    self._session_fuel_dirty = False

                # Save data periodically (every 5 minutes)
                if current_time - self._last_save_time >= 300:
                    await self.async_save_data()
                    self._last_save_time = current_time

                return self.data
            else:
                await self._release_failed_burnoff_poll()
                self._handle_connection_failure(Exception("No status received"))
                # During stale tolerance window, return stale data instead of
                # raising UpdateFailed — keeps entities available
                if self._consecutive_failures <= self._max_stale_cycles:
                    return self.data
                raise UpdateFailed("No status received from heater")

        except UpdateFailed:
            raise
        except Exception as err:
            self._logger.debug("Error updating data: %s", err)
            if not status:
                await self._release_failed_burnoff_poll()
            self._handle_connection_failure(err)
            if self._consecutive_failures <= self._max_stale_cycles:
                return self.data
            raise UpdateFailed(f"Error updating data: {err}") from err

    async def _wait_reconnect_backoff(self) -> None:
        """Wait between attempts without consuming a connection-attempt deadline."""
        if self._client and self._client.is_connected:
            return
        # Exponential backoff: 5s, 10s, 20s, 40s
        current_time = time.time()
        if self._connection_attempts > 0:
            backoff_delays = [5, 10, 20, 40]
            delay_index = min(self._connection_attempts - 1, len(backoff_delays) - 1)
            required_delay = backoff_delays[delay_index]
            time_since_last = current_time - self._last_connection_attempt

            if time_since_last < required_delay:
                remaining = required_delay - time_since_last
                self._logger.debug(
                    "Waiting %.1fs before reconnection attempt %d", remaining, self._connection_attempts + 1
                )
                await asyncio.sleep(remaining)

    async def _ensure_connected_with_timeout(self) -> None:
        """Retain the upstream connect deadline in the owning task."""
        await self._wait_reconnect_backoff()
        async with asyncio.timeout(20.0):
            await self._ensure_connected()

    async def _ensure_connected(self) -> None:
        """Ensure BLE connection is established with exponential backoff."""
        if self._stopping:
            raise UpdateFailed("Heater integration is unloading")
        if getattr(self, "_ble_release_pending", False):
            await self._release_ble_connection()
        # Check if already connected
        if self._client and self._client.is_connected:
            self._connection_attempts = 0  # Reset on successful connection
            return

        # A new connection must read its own metadata, even after cancelled cleanup.
        self._cbff_metadata_requested = False

        # Idle release already cleared the per-connection protocol state.
        idle_reconnect = getattr(self, "_ble_idle_released", False)
        if not idle_reconnect:
            await self._cleanup_connection()
        self._ble_idle_released = False

        await self._wait_reconnect_backoff()

        self._connection_attempts += 1
        self._last_connection_attempt = time.time()

        from .bluetooth_source import ble_device_for_entry, preferred_bluetooth_source

        preferred = preferred_bluetooth_source(getattr(self.config_entry, "data", None))
        refreshed = ble_device_for_entry(self.hass, self.config_entry, self.address)
        if refreshed is not None:
            self._ble_device = refreshed
        elif preferred:
            raise BleakError(f"Heater {self.address} is not reachable through Bluetooth source {preferred}")

        self._logger.debug(
            "Connecting to Vevor Heater at %s (attempt %d)", self._ble_device.address, self._connection_attempts
        )

        try:
            # Establish connection with limited retries to avoid log spam
            # bleak_retry_connector will handle internal retries
            self._client = await establish_connection(
                CleanupBleakClient,
                self._ble_device,
                self._ble_device.address,
                max_attempts=3,  # Limit internal retries
            )
            self._recovery_connection_source = connection_source(self._client)

            # Verify services are available
            if not self._client.services:
                self._logger.warning("No services discovered, triggering service refresh")
                # Services might not be cached, disconnect and let next attempt retry
                await self._cleanup_connection()
                raise BleakError("No services available")

            if getattr(self, "_blf_candidate", False):
                await self._connect_blf()
                self._connection_attempts = 0
                return

            # Get characteristic - try Vevor UUIDs first, then ABBA, then Hcalory
            self._characteristic = None
            self._active_char_uuid = None
            self._is_abba_device = False
            self._neo_legacy_transport = False
            self._abba_write_char = None
            self._fdik_session_verified = False
            self._abba_split_ffe0 = False
            self._is_hcalory_device = False
            self._hcalory_mvp2_device = False
            self._hcalory_write_char = None
            self._is_heatgenie_device = False
            self._heatgenie_write_char = None
            self._is_cronus_device = False
            self._cronus_write_char = None
            self._cronus_records = {}
            self._cronus_pending_id = None
            self._cronus_pending_data = bytearray()
            self._v21_handshake_event.clear()
            self._v21_handshake_authenticated = None
            self._cronus_expected_length = 0

            hcalory_variant = getattr(self, "_hcalory_variant", None)

            # Prefer the dedicated BD39 service. Some controllers put the
            # same Hcalory endpoints under FFE0, which AA55/AA66 also uses.
            mvp2_services = [
                service
                for service in self._client.services
                if service.uuid.lower() in (HCALORY_MVP2_SERVICE_UUID, SERVICE_UUID)
            ]
            mvp2_services.sort(key=lambda service: service.uuid.lower() != HCALORY_MVP2_SERVICE_UUID)
            for service in mvp2_services:
                characteristics = {char.uuid.lower(): char for char in service.characteristics}
                notify = characteristics.get(HCALORY_MVP2_NOTIFY_UUID)
                write = characteristics.get(HCALORY_MVP2_WRITE_UUID)
                if not (
                    notify
                    and write
                    and ("notify" in notify.properties or "indicate" in notify.properties)
                    and ("write" in write.properties or "write-without-response" in write.properties)
                ):
                    if service.uuid.lower() == HCALORY_MVP2_SERVICE_UUID:
                        self._logger.warning("Ignoring BD39 service without both Hcalory characteristic roles")
                    continue
                self._is_hcalory_device = True
                self._hcalory_mvp2_device = True
                self._protocol_mode = 7
                hcalory_protocol = self._protocols[7]
                assert isinstance(hcalory_protocol, ProtocolHcalory)
                self._protocol = hcalory_protocol
                hcalory_protocol.set_mvp_version(hcalory_variant is None or uses_mvp2_commands(hcalory_variant))
                hcalory_protocol.set_transport(bd39=True)
                self.update_interval = timedelta(seconds=UPDATE_INTERVAL_HCALORY)
                self._characteristic = notify
                self._active_char_uuid = notify.uuid
                self._hcalory_write_char = write
                self._logger.info("Detected Hcalory BDF7/BDF8 transport on service %s", service.uuid)
                break

            # The Hcalory app also uses FFF0/FFF2/FFF1 for MVP1 and for
            # advertised MVP variants. Do not route a positively identified
            # Hcalory controller through the otherwise identical ABBA GATT pair.
            if not self._is_hcalory_device and hcalory_variant:
                for service in self._client.services:
                    if service.uuid.lower() != HCALORY_MVP1_SERVICE_UUID.lower():
                        continue
                    notify = next(
                        (
                            char
                            for char in service.characteristics
                            if char.uuid.lower() == HCALORY_MVP1_NOTIFY_UUID.lower()
                        ),
                        None,
                    )
                    write = next(
                        (
                            char
                            for char in service.characteristics
                            if char.uuid.lower() == HCALORY_MVP1_WRITE_UUID.lower()
                        ),
                        None,
                    )
                    if not (
                        notify
                        and write
                        and ("notify" in notify.properties or "indicate" in notify.properties)
                        and ("write" in write.properties or "write-without-response" in write.properties)
                    ):
                        continue
                    self._legacy_fff0_candidate = hcalory_variant == HcaloryVariant.MVP1
                    self._logger.info(
                        "Hcalory %s advertisement candidate on FFF0 transport",
                        hcalory_variant.value,
                    )
                    self._is_hcalory_device = True
                    self._protocol_mode = 7
                    hcalory_protocol = self._protocols[7]
                    assert isinstance(hcalory_protocol, ProtocolHcalory)
                    self._protocol = hcalory_protocol
                    hcalory_protocol.set_mvp_version(uses_mvp2_commands(hcalory_variant))
                    hcalory_protocol.set_transport(bd39=False)
                    self.update_interval = timedelta(seconds=UPDATE_INTERVAL_HCALORY)
                    for char in service.characteristics:
                        if char.uuid.lower() == HCALORY_MVP1_NOTIFY_UUID.lower():
                            self._characteristic = char
                            self._active_char_uuid = HCALORY_MVP1_NOTIFY_UUID
                        elif char.uuid.lower() == HCALORY_MVP1_WRITE_UUID.lower():
                            self._hcalory_write_char = char
                    if not self._characteristic or not self._hcalory_write_char:
                        self._logger.warning(
                            "Hcalory FFF0 controller is missing its FFF1 notify or FFF2 write characteristic"
                        )
                    break

            # Second, identify the APK-verified ABBA/HeaterCC layout. FFF0 is
            # shared with other controller families, so it is transport
            # evidence only until the characteristic directions are known.
            if not self._is_hcalory_device:
                for service in self._client.services:
                    if service.uuid.lower() == ABBA_SERVICE_UUID.lower():
                        char_list = [f"{c.uuid} (props: {c.properties})" for c in service.characteristics]
                        self._logger.info("📋 FFF0 service characteristics: %s", char_list)

                        # Find both characteristics before assigning direction.
                        fff1_char = None
                        fff2_char = None
                        ffe1_char = None
                        ffe0_char = None
                        for char in service.characteristics:
                            if char.uuid.lower() == DZ06_NEO_WRITE_UUID.lower():
                                fff1_char = char
                            elif char.uuid.lower() == DZ06_NEO_NOTIFY_UUID.lower():
                                fff2_char = char
                            elif char.uuid.lower() == CHARACTERISTIC_UUID:
                                ffe1_char = char
                            elif char.uuid.lower() == SERVICE_UUID:
                                ffe0_char = char

                        legacy_abba = (
                            fff1_char
                            and fff2_char
                            and ("notify" in fff1_char.properties or "indicate" in fff1_char.properties)
                            and ("write" in fff2_char.properties or "write-without-response" in fff2_char.properties)
                        )
                        split_neo = (
                            fff1_char
                            and fff2_char
                            and ("write" in fff1_char.properties or "write-without-response" in fff1_char.properties)
                            and ("notify" in fff2_char.properties or "indicate" in fff2_char.properties)
                        )

                        # AirHeaterPro also accepts FFE1 writes and subscribes
                        # to the notifying characteristic under the FFF0 service.
                        hybrid_abba = (
                            ffe1_char
                            and ffe0_char
                            and ("write" in ffe1_char.properties or "write-without-response" in ffe1_char.properties)
                            and "notify" in ffe0_char.properties
                        )

                        if split_neo:
                            self._is_abba_device = True
                            self._logger.info("Detected DZ06 split FFF0 layout: FFF1=write, FFF2=notify")
                            self._characteristic = fff2_char
                            self._active_char_uuid = fff2_char.uuid
                            self._abba_write_char = fff1_char
                        elif legacy_abba and self.is_warm_drive_controller:
                            # Both Neo APKs fall back to this direction. The
                            # shared UUIDs alone never identify a Neo controller.
                            self._neo_legacy_transport = True
                            self._is_abba_device = True
                            self._protocol_mode = 0
                            self._protocol = None
                            self._characteristic = fff1_char
                            self._active_char_uuid = fff1_char.uuid
                            self._abba_write_char = fff2_char
                            self._logger.info("Detected identified Neo controller on legacy FFF0 transport")
                        elif legacy_abba or hybrid_abba:
                            self._logger.info(
                                "Detected ABBA FFF0 transport (%s)",
                                "legacy" if legacy_abba else "FFE1 write / FFE0 notify",
                            )
                            self._is_abba_device = True
                            if self._protocol_mode != PROTOCOL_MODE_FDIK:
                                self._protocol_mode = 5
                                self._protocol = self._protocols[5]
                            self._characteristic = fff1_char if legacy_abba else ffe0_char
                            self._active_char_uuid = self._characteristic.uuid
                            self._abba_write_char = fff2_char if legacy_abba else ffe1_char
                        else:
                            self._logger.info("FFF0 layout does not match ABBA/HeaterCC; continuing protocol detection")
                        break

            # HeatGenie uses the Environmental Sensing service only with
            # app-recognized Boygu/C1...FE identities.
            if not self._is_abba_device and not self._is_hcalory_device and self.is_heatgenie_device:
                for service in self._client.services:
                    if service.uuid.lower() != HEATGENIE_SERVICE_UUID.lower():
                        continue
                    notify_chars = [
                        char
                        for char in service.characteristics
                        if "notify" in char.properties or "indicate" in char.properties
                    ]
                    write_chars = [
                        char
                        for char in service.characteristics
                        if "write" in char.properties or "write-without-response" in char.properties
                    ]
                    if len(notify_chars) != 1 or len(write_chars) != 1:
                        self._logger.warning(
                            "HeatGenie service requires one notify/indicate and one write characteristic"
                        )
                        break
                    self._is_heatgenie_device = True
                    self._heatgenie_write_char = write_chars[0]
                    self._characteristic = notify_chars[0]
                    self._active_char_uuid = notify_chars[0].uuid
                    self._protocol_mode = 8
                    self._protocol = self._protocols[8]
                    self._logger.info("Detected HeatGenie/Boygu heater")
                    break

            # ThermoConnect scans only CRONUS names, then locates this exact
            # proprietary notify/write UUID pair across the discovered GATT tree.
            if (
                not self._is_abba_device
                and not self._is_hcalory_device
                and not self._is_heatgenie_device
                and self.is_cronus_device
            ):
                all_chars = [char for service in self._client.services for char in service.characteristics]
                notify_char = next(
                    (char for char in all_chars if char.uuid.lower() == CRONUS_NOTIFY_UUID),
                    None,
                )
                write_char = next(
                    (char for char in all_chars if char.uuid.lower() == CRONUS_WRITE_UUID),
                    None,
                )
                if (
                    notify_char
                    and write_char
                    and ("notify" in notify_char.properties or "indicate" in notify_char.properties)
                    and ("write" in write_char.properties or "write-without-response" in write_char.properties)
                ):
                    self._is_cronus_device = True
                    self._cronus_write_char = write_char
                    self._characteristic = notify_char
                    self._active_char_uuid = notify_char.uuid
                    self._protocol_mode = 9
                    self._protocol = self._protocols[9]
                    self._logger.info("Detected Webasto ThermoConnect Cronus controller")

            # If not ABBA, Hcalory, HeatGenie, or Cronus, try Vevor UUIDs
            if (
                not self._is_abba_device
                and not self._is_hcalory_device
                and not self._is_heatgenie_device
                and not self._is_cronus_device
            ):
                # Define UUID pairs to try: (service_uuid, characteristic_uuid)
                uuid_pairs = [
                    (SERVICE_UUID, CHARACTERISTIC_UUID),
                    (SERVICE_UUID_ALT, CHARACTERISTIC_UUID_ALT),
                ]

                for service_uuid, char_uuid in uuid_pairs:
                    for service in self._client.services:
                        if service.uuid.lower() == service_uuid.lower():
                            # Log all characteristics in this service for debugging
                            char_list = [f"{c.uuid} (props: {c.properties})" for c in service.characteristics]
                            self._logger.info(
                                "📋 Vevor/Sunster service %s characteristics: %s", service_uuid[-4:], char_list
                            )

                            for char in service.characteristics:
                                if char.uuid.lower() == char_uuid.lower():
                                    self._characteristic = char
                                    self._active_char_uuid = char_uuid
                                    if service_uuid == SERVICE_UUID:
                                        self._select_split_ffe0_abba(char, service.characteristics)
                                    self._logger.info(
                                        "✅ Found Vevor heater characteristic: %s (service: %s)",
                                        char_uuid,
                                        service_uuid,
                                    )
                            if self._characteristic:
                                break
                    if self._characteristic:
                        break

            if not self._characteristic:
                # Log available services for debugging
                available_services = [s.uuid for s in self._client.services]
                self._logger.error("Could not find heater characteristic. Available services: %s", available_services)
                await self._cleanup_connection()
                raise BleakError("Could not find heater characteristic")

            if self.is_dz06_neo:
                self._neo_receive_buffer = bytearray()
                self._neo_receive_at = 0.0
                mtu = getattr(self._client, "mtu_size", None)
                if isinstance(mtu, int):
                    self._logger.debug("Neo negotiated ATT MTU %d; fragmented replies are reassembled", mtu)

            # Start notifications on the discovered characteristic
            if "notify" in self._characteristic.properties or "indicate" in self._characteristic.properties:
                # The same BDF8 UUID can appear under both BD39 and FFE0.
                notify_target = self._characteristic if self._hcalory_mvp2_device else self._active_char_uuid
                notify_callback = self._notification_callback
                if self.release_between_polls:
                    client = self._client

                    def current_session_callback(sender, data):
                        if self._client is client and not self._ble_release_pending:
                            self._notification_callback(sender, data)

                    notify_callback = current_session_callback
                await self._client.start_notify(notify_target, notify_callback)
                self._logger.debug("Started notifications on %s", self._active_char_uuid)
            else:
                self._logger.warning("Characteristic does not support notify")

            if self._is_hcalory_device and not self._hcalory_mvp2_device and self._legacy_fff0_candidate:
                await self._identify_legacy_fff0_response()

            # CRITICAL: For Hcalory MVP2, send password handshake BEFORE any other command
            # The heater requires authentication before accepting any commands
            if (
                self._protocol
                and hasattr(self._protocol, "needs_password_handshake")
                and self._protocol.needs_password_handshake
            ):
                self._logger.info("🔐 MVP2 detected - sending password handshake before wake-up ping")
                auth_success = await self._async_password_handshake(max_retries=3)
                if not auth_success:
                    raise BleakError("MVP2 password authentication failed")

            if self.is_dz06_neo:
                if not await self._initialize_neo_reads():
                    await self._cleanup_connection()
                    raise BleakError("DZ06 Neo startup reads failed")
                # Both successful startup reads carry the current local timestamp.
                self._time_synced_this_connection = True
            elif self._protocol_mode == PROTOCOL_MODE_FDIK:
                if not await self._probe_fdik_status():
                    raise BleakError("No valid FDIK status after reconnect")
            elif self._is_cronus_device:
                self._logger.debug("Cronus ready; polling record cache")
            elif self._abba_split_ffe0:
                if not await self._probe_split_ffe0_abba():
                    raise BleakError("No valid ABBA status on split FFE0 transport")
                await self._initialize_abba_session()
            elif self._is_abba_device and (
                self._active_char_uuid.lower(),
                self._abba_write_char.uuid.lower(),
            ) in (
                (ABBA_NOTIFY_UUID, ABBA_WRITE_UUID),
                (SERVICE_UUID, CHARACTERISTIC_UUID),
            ):
                # Both HeaterCC apps initialize the clock after subscription,
                # without waiting for the first status report.
                fdik_hint = self._looks_like_fdik()
                if fdik_hint:
                    await self._probe_fdik_status()
                if self._protocol_mode != PROTOCOL_MODE_FDIK:
                    abba_initialized = await self._initialize_abba_session()
                    if not abba_initialized and not fdik_hint:
                        await self._probe_fdik_status()
            else:
                await asyncio.sleep(0.3)
                # The next poll or control preflight sends a validated
                # status request. A known AA66 link needs only that request.
                known_aa66_reconnect = (
                    idle_reconnect
                    and self._protocol_mode == 4
                    and self._active_char_uuid.lower() == CHARACTERISTIC_UUID
                    and not self._is_hcalory_device
                )
                if self._protocol_mode != 6 and not known_aa66_reconnect:
                    await self._send_wake_up_ping()
                    # A shared legacy FFF0 advertisement is not final identity.
                    # Try the native Hcalory read first; only an unanswered
                    # candidate needs the alternate HeaterCC startup sequence.
                    if self._legacy_fff0_candidate and not await self._probe_fdik_status():
                        await self._initialize_abba_session()
                # The wake-up reply can identify V2.1 on a cold connection.
                # Legacy CBFF shares mode 6 but does not use this handshake.
                if isinstance(self._protocol, ProtocolCBFF) and self._protocol.v21_mode:
                    self._queue_v21_handshake(self._protocol)
                    await self._wait_for_v21_handshake()

            self._connection_attempts = 0  # Reset on successful connection
            self._logger.info("Successfully connected to Vevor Heater")

        except asyncio.CancelledError:
            # Cancellation can interrupt subscription or the initial probe,
            # before protocol-specific initialization owns cleanup.
            try:
                await asyncio.wait_for(self._cleanup_connection(), timeout=10.0)
            except Exception as err:
                self._logger.debug("Cancelled connection setup cleanup failed: %s", err)
            raise
        except Exception:
            # Clean up on any connection failure
            await self._cleanup_connection()
            raise

    def _select_split_ffe0_abba(self, writer: Any, characteristics: list[Any]) -> None:
        """Route a separate FFE0 notifier provisionally, preserving combined AA."""
        if "notify" in writer.properties or "indicate" in writer.properties:
            return
        if not {"write", "write-without-response"}.intersection(writer.properties):
            return
        notifiers = [char for char in characteristics if "notify" in char.properties]
        if len(notifiers) != 1:
            return
        self._characteristic = notifiers[0]
        self._active_char_uuid = notifiers[0].uuid
        self._abba_write_char = writer
        self._is_abba_device = True
        self._abba_split_ffe0 = True
        self._logger.debug("Split FFE0: FFE1 writer and %s notifier", self._active_char_uuid)

    async def _probe_split_ffe0_abba(self) -> bool:
        """Require validated ABBA status on this transport before clock writes."""
        self._notification_data = None  # type: ignore[assignment]
        # CC is a read-only status request. Connecting via FFE0 says nothing
        # about the protocol until the controller responds.
        await self._write_gatt(self._protocols[5].build_command(1, 0, self._passkey))
        for _ in range(100):
            if self._notification_data is not None and self._protocol_mode == 5:
                return True
            await asyncio.sleep(0.05)
        return False

    @callback
    def _notification_callback(self, sender: int, data: bytearray) -> None:
        """Assemble native Neo replies independently of the negotiated ATT MTU."""
        if self._stopping:
            return
        if not self.is_dz06_neo:
            self._handle_notification_frame(sender, data)
            return
        now = time.monotonic()
        buffered = getattr(self, "_neo_receive_buffer", bytearray())
        age = now - getattr(self, "_neo_receive_at", 0)
        self._logger.debug(
            "Neo RX chunk bytes=%d buffered_before=%d age_ms=%.0f",
            len(data),
            len(buffered),
            age * 1000,
        )
        if age > 5:
            if buffered:
                self._logger.debug("Neo RX discarded %d expired fragment bytes", len(buffered))
            buffered = bytearray()
        lengths = {0xA5: 8, 0x5A: 39, 0x5C: 24, 0x5D: 21}
        # A complete new notification supersedes a lost fragment.
        if (
            buffered
            and len(data) >= 2
            and data[0] in lengths
            and len(data) == lengths[data[0]] == data[1] + 2
            and len(buffered) + len(data) != (buffered[1] + 2 if len(buffered) > 1 else 0)
        ):
            self._logger.debug("Neo RX replaced %d incomplete bytes with a full frame", len(buffered))
            buffered.clear()
        buffered.extend(data)
        self._neo_receive_at = now
        discarded = 0
        while buffered:
            expected = lengths.get(buffered[0])
            if expected is None:
                discarded += 1
                del buffered[0]
                continue
            if len(buffered) < 2:
                break
            # A5 settings and 5D board replies may carry trailing fields.
            if buffered[0] in (0xA5, 0x5D) and buffered[1] + 2 >= expected:
                expected = buffered[1] + 2
            if buffered[1] != expected - 2:
                discarded += 1
                del buffered[0]
                continue
            if len(buffered) < expected:
                break
            frame = bytearray(buffered[:expected])
            del buffered[:expected]
            self._handle_notification_frame(sender, frame)
        if discarded or buffered:
            self._logger.debug(
                "Neo RX assembly discarded=%d buffered_after=%d",
                discarded,
                len(buffered),
            )
        self._neo_receive_buffer = buffered

    @callback
    def _handle_notification_frame(self, _sender: int, data: bytearray) -> None:
        """Handle notification from heater."""
        if self._stopping:
            return
        if self.is_dz06_neo:
            if len(data) < 4 or data[1] != len(data) - 2 or data[0] not in (0xA5, 0x5A, 0x5C, 0x5D):
                return
            # Raw fragments may contain parts of the configuration password.
            # Dump only complete runtime status, never configuration/board bytes.
            self._logger.debug(
                "Neo RX frame opcode=0x%02x bytes=%d status_hex=%s",
                data[0],
                len(data),
                data.hex() if data[0] == 0x5A else "<metadata omitted>",
            )
            self._notification_data = bytearray(data)
            # WindMachineActivity.readSetData() sends 29 0D FF during startup.
            # Its A5 response provides the initial run type, target, and altitude
            # before the app sends an A5 09 status/control packet.
            if len(data) >= 8 and data[0] == 0xA5 and data[1] == len(data) - 2:
                run_type = data[4] or 1
                self.data.update(
                    {
                        "neo_run_type": run_type,
                        "set_temp": (
                            self._dz06_neo_display_temperature(data[5])
                            if self.is_warm_drive_controller
                            else float(data[5])
                        ),
                        "altitude": int.from_bytes(data[6:8], "big"),
                    }
                )
                self._neo_poll_native = (run_type, data[5], int.from_bytes(data[6:8], "big"))
                self._neo_run_settings_received = True
            if len(data) == 24 and data[:2] == bytearray((0x5C, 0x16)):
                if getattr(self, "_neo_validate_code", False):
                    returned_code = int.from_bytes(data[17:21], "big")
                    if returned_code != DEFAULT_NEO_PASSWORD and (
                        not returned_code or returned_code != int(self._neo_password)
                    ):
                        self._neo_config_error = True
                        self._logger.warning("Neo controller did not confirm the configured connection code")
                        return
                minimum, maximum = data[4], data[5]
                if minimum <= maximum:
                    self.data["neo_min_target"] = minimum
                    self.data["neo_max_target"] = maximum
                # A proxy can omit both the local name and the manufacturer
                # record. The observed Mudiro controller identifies itself in
                # this app-defined 5C16 response; do not apply that fallback
                # to a controller that supplied a different explicit name.
                advertised_name = self._advertised_heater_name()
                if data[2] in (1, 2) and (self.is_warm_drive_controller or not advertised_name):
                    controller_type = "air" if data[2] == 1 else "water"
                    if self.data.get("neo_controller_type") != controller_type:
                        self._logger.debug(
                            "Warm Drive identity: controller_type=%s source=5C16",
                            controller_type,
                        )
                    self.data["neo_controller_type"] = controller_type
                    self._remember_warm_drive_identity()
                elif data[2] in (1, 2):
                    self._logger.debug(
                        "Warm Drive identity ignored: controller_name=%r type_byte=%d",
                        advertised_name,
                        data[2],
                    )
                # Both APKs read the pump flow index from byte 16 of 5C16.
                self.data["pump_type"] = data[16]
                # Both APKs display 5C16 bytes 6-7 as min/max pump Hz / 10
                # and bytes 8-11 as min/max fan rpm.
                self.data["neo_pump_min_raw"] = data[6]
                self.data["neo_pump_max_raw"] = data[7]
                self.data["neo_fan_min_rpm"] = int.from_bytes(data[8:10], "big")
                self.data["neo_fan_max_rpm"] = int.from_bytes(data[10:12], "big")
                self._logger.debug(
                    "Neo pump config minimum_raw=%d maximum_raw=%d fan_min_rpm=%d fan_max_rpm=%d pump_flow_index=%d",
                    data[6],
                    data[7],
                    int.from_bytes(data[8:10], "big"),
                    int.from_bytes(data[10:12], "big"),
                    data[16],
                )
                if self.is_warm_drive_controller:
                    self._warm_drive_board_config = bytearray(data)
                    self.data.update(
                        {
                            "auto_start_stop": data[14] == 1,
                            "warm_drive_max_heat": data[13] == 2,
                            "tank_volume": data[15],
                        }
                    )
                    self._logger.debug(
                        "Warm Drive 5C16: type=%s work_mode=%d auto_start_stop=%s "
                        "tank_capacity_index=%d pump_flow_index=%d",
                        self.data["neo_controller_type"],
                        data[13],
                        self.data["auto_start_stop"],
                        data[15],
                        data[16],
                    )
                self._neo_config_received = True
            if len(data) >= 21 and data[0] == 0x5D and data[17] in (1, 2):
                previous_fahrenheit = self._heater_uses_fahrenheit
                self._heater_uses_fahrenheit = data[17] == 2
                if self.is_warm_drive_controller and previous_fahrenheit != self._heater_uses_fahrenheit:
                    # Warm Drive's measured and target wire values are whole
                    # Celsius degrees; its display conversion truncates F.
                    for key in (
                        "set_temp",
                        "cab_temperature",
                        "fire_temperature",
                        "hot_water_temperature",
                        "water_temperature",
                    ):
                        value = self.data.get(key)
                        if isinstance(value, (int, float)):
                            celsius = round((value - 32) * 5 / 9) if previous_fahrenheit else value
                            self.data[key] = self._dz06_neo_display_temperature(celsius)
            if len(data) == 39 and data[:2] == bytearray((0x5A, 0x25)):
                # Both APKs read the raw pump field from byte 16. The tenths-Hz
                # scale was confirmed on Warm Drive hardware (PR #170).
                self._neo_poll_reply = bytearray(data)
                self.data["pump_frequency"] = data[16] / 10.0
                if data[16] > 0:
                    self._remember_neo_pump_frequency()
                self._logger.debug(
                    "Neo 5A25 state=%d mode=%d rpm=%d pump_raw=%d pump_type=%s rate_lph=%s",
                    data[3],
                    data[34],
                    int.from_bytes(data[7:9], "big"),
                    data[16],
                    self.data.get("pump_type"),
                    self._neo_pump_fuel_rate(),
                )
                if not self.is_warm_drive_controller:
                    self._handle_legacy_dz06_neo_status(data)
                    return
                run_type = data[34]
                fire_temperature = self._dz06_neo_display_temperature(int.from_bytes(data[18:20], "big", signed=True))
                hot_water_temperature = self._dz06_neo_display_temperature(
                    int.from_bytes(data[20:22], "big", signed=True)
                )
                water_temperature = self._dz06_neo_display_temperature(int.from_bytes(data[22:24], "big", signed=True))
                self.data.update(
                    {
                        "connected": True,
                        "supply_voltage": int.from_bytes(data[5:7], "big") / 10.0,
                        "error_code": (data[4] - 1) if data[4] > 1 else data[4],
                        "motor_speed": int.from_bytes(data[7:9], "big"),
                        "fire_temperature": fire_temperature,
                        "hot_water_temperature": hot_water_temperature,
                        "water_temperature": water_temperature,
                        "set_temp": self._dz06_neo_display_temperature(data[15]),
                        "cab_temperature": self._dz06_neo_display_temperature(
                            int.from_bytes(data[35:36], "big", signed=True)
                        ),
                        "altitude": int.from_bytes(data[32:34], "big"),
                        "neo_run_type": run_type,
                    }
                )
                self._neo_poll_native = (run_type, data[15], int.from_bytes(data[32:34], "big"))
                raw_state = data[3]
                self.data["neo_raw_state"] = raw_state
                if raw_state == 1:
                    # The Neo app labels state 1 as self-check, before heating.
                    self.data["running_state"] = RUNNING_STATE_ON
                    self.data["running_step"] = RUNNING_STEP_SELF_TEST
                elif raw_state in (2, 3, 4, 5):
                    self.data["running_state"] = RUNNING_STATE_ON
                    self.data["running_step"] = RUNNING_STEP_RUNNING
                elif raw_state in (6, 7, 8):
                    self.data["running_state"] = RUNNING_STATE_OFF
                    self.data["running_step"] = RUNNING_STEP_COOLDOWN
                elif raw_state in (0, 160):
                    self.data["running_state"] = RUNNING_STATE_OFF
                    self.data["running_step"] = RUNNING_STEP_STANDBY
                elif raw_state == 170:
                    self.data["running_state"] = RUNNING_STATE_ON
                    self.data["running_step"] = RUNNING_STEP_RUNNING
                elif raw_state == 171:
                    self.data["running_state"] = RUNNING_STATE_ON
                    self.data["running_step"] = RUNNING_STEP_VENTILATION
                    self.data["running_mode"] = RUNNING_MODE_VENTILATION
                if raw_state != 171 and run_type == 1:
                    self.data["running_mode"] = RUNNING_MODE_LEVEL
                    # Warm Drive app (WindMachineActivity.updateLevel): level is a
                    # descending threshold ladder on the target, >=35 -> 10 ...
                    # >=8 -> 1. Below 8 °C the app keeps the previous level.
                    if data[15] >= 8:
                        self.data["set_level"] = min(10, 1 + (data[15] - 8) // 3)
                elif raw_state != 171 and run_type == 2:
                    self.data["running_mode"] = RUNNING_MODE_TEMPERATURE
                self._burnoff.observe_status()
                self._burnoff.schedule_abort_if_ecu_stopped()
            return
        if getattr(self, "_is_cronus_device", False):
            self._handle_cronus_notification(bytearray(data))
            return

        # Log ALL received data for debugging
        self._logger.info("📩 Received BLE data (%d bytes): %s", len(data), self._packet_for_log(data))
        try:
            self._parse_response(data)
        except Exception as err:
            self._logger.error("Error parsing notification: %s", err)

    def _handle_legacy_dz06_neo_status(self, data: bytearray) -> None:
        """Parse only fields verified for the non-Warm-Drive DZ06 path."""
        run_type = data[34]
        self._neo_poll_native = (run_type, data[15], int.from_bytes(data[32:34], "big"))
        self.data.update(
            {
                "connected": True,
                "error_code": data[4] - 1 if data[4] > 1 else data[4],
                "supply_voltage": data[6] / 10.0,
                "set_temp": float(data[15]),
                "cab_temperature": float(data[35]),
                "altitude": int.from_bytes(data[32:34], "big"),
                "neo_run_type": run_type,
            }
        )
        raw_state = data[3]
        self.data["neo_raw_state"] = raw_state
        if raw_state == 1:
            self.data["running_state"] = RUNNING_STATE_ON
            self.data["running_step"] = RUNNING_STEP_SELF_TEST
        elif raw_state in (2, 3, 4, 5):
            self.data["running_state"] = RUNNING_STATE_ON
            self.data["running_step"] = RUNNING_STEP_RUNNING
        elif raw_state in (6, 7, 8):
            self.data["running_state"] = RUNNING_STATE_OFF
            self.data["running_step"] = RUNNING_STEP_COOLDOWN
        elif raw_state == 0:
            self.data["running_state"] = RUNNING_STATE_OFF
            self.data["running_step"] = RUNNING_STEP_STANDBY
        elif raw_state == 160:
            self.data["running_state"] = RUNNING_STATE_ON
            self.data["running_step"] = RUNNING_STEP_STANDBY
        elif raw_state == 171:
            self.data["running_state"] = RUNNING_STATE_ON
            self.data["running_step"] = RUNNING_STEP_VENTILATION
        if run_type == 1:
            self.data["running_mode"] = RUNNING_MODE_LEVEL
        elif run_type == 2:
            self.data["running_mode"] = RUNNING_MODE_TEMPERATURE
        self._burnoff.observe_status()
        self._burnoff.schedule_abort_if_ecu_stopped()

    def _detect_protocol(self, data: bytearray, header: int) -> tuple[HeaterProtocol | None, bytearray | None]:
        """Detect protocol from BLE data and return (protocol, data_to_parse).

        For encrypted protocols, data_to_parse is already decrypted.
        """
        if getattr(self, "_abba_split_ffe0", False):
            return self._protocols[5], data

        if getattr(self, "_is_heatgenie_device", False):
            return self._protocols[8], data

        # The legacy six-byte ECB advertisement and GATT pair are shared.
        # Until status confirms the family, accept a delayed ABBA header too.
        if getattr(self, "_legacy_fff0_candidate", False) and header == PROTOCOL_HEADER_ABBA:
            return self._protocols[5], data

        # Hcalory protocol (MVP1/MVP2) - detected by service UUID or header 0x0002
        if self._is_hcalory_device or header == 0x0002:
            return self._protocols[7], data

        # CBFF/FEAA protocol - if already in mode 6 (set by AA77 beacon),
        # route all data to CBFF protocol. The encrypted header varies by MAC
        # (e.g. 0xCBFF, 0xCA88) so we cannot match on raw bytes.
        # The CBFF protocol.parse() handles decryption internally.
        if self._protocol_mode == 6:
            return self._protocols[6], data

        if header == PROTOCOL_HEADER_CBFF:
            return self._protocols[6], data

        cbff_protocol = self._protocols[6]
        if isinstance(cbff_protocol, ProtocolCBFF) and cbff_protocol.is_feaa_frame(data):
            return cbff_protocol, data

        if header == PROTOCOL_HEADER_ABBA or self._is_abba_device:
            return self._protocols[5], data

        if len(data) < 17:
            return None, None

        if header == 0xAA55 and len(data) in (18, 20):
            return self._protocols[1], data

        if header == 0xAA66 and len(data) == 20:
            return self._protocols[3], data

        if len(data) == 48:
            decrypted = _decrypt_data(data)
            inner = (_u8_to_number(decrypted[0]) << 8) | _u8_to_number(decrypted[1])
            if inner == 0xAA55:
                return self._protocols[2], decrypted
            if inner == 0xAA66:
                return self._protocols[4], decrypted

        return None, None

    def _parse_response(self, data: bytearray) -> None:
        """Parse response from heater using protocol handler classes."""
        if self._protocol_mode == PROTOCOL_MODE_FDIK or (
            getattr(self, "_fdik_probe_active", False) and data[:2] == b"\xaa\x55"
        ):
            self._parse_fdik_status(data)
            return
        if getattr(self, "_abba_split_ffe0", False) and data[:2] != b"\xab\xba":
            return
        # The AirHeaterBLE app branches to air-conditioner payloads for an
        # AA77 beacon whose version byte is 0x0A, even on the shared FFE0 GATT.
        if len(data) >= 5 and data[:3] == b"\xaa\x77\x0a":
            return
        # The hybrid transport is selected by its GATT roles. Only ABBA status
        # can validate it; unrelated replies must not establish another family.
        if (
            self._is_abba_device
            and (self._active_char_uuid or "").lower() == SERVICE_UUID
            and (len(data) < 21 or data[:4] != b"\xab\xba\x11\xcc")
        ):
            return
        if len(data) < 8:
            # AA77 ACK is 10 bytes - check before discarding
            header_short = (_u8_to_number(data[0]) << 8) | _u8_to_number(data[1]) if len(data) >= 2 else 0
            if header_short == PROTOCOL_HEADER_AA77:
                self._logger.debug("AA77 ACK received (%d bytes)", len(data))
                self._notification_data = data
                return
            self._logger.debug("Response too short: %d bytes", len(data))
            return

        header = (_u8_to_number(data[0]) << 8) | _u8_to_number(data[1])

        # Check for AA77 (Sunster V2.1 locked state / command ACK)
        if header == PROTOCOL_HEADER_AA77:
            self._logger.debug("AA77 received (%d bytes)", len(data))
            # Enable V2.1 encrypted mode on CBFF protocol AND switch to it
            cbff_protocol = self._protocols.get(6)
            if cbff_protocol and hasattr(cbff_protocol, "set_v21_mode"):
                if not cbff_protocol.v21_mode:
                    self._logger.info(
                        "🔐 Sunster V2.1 mode detected (AA77 beacon). Switching to CBFF encrypted protocol (mode 6)."
                    )
                    cbff_protocol.set_v21_mode(True)
                # CRITICAL: Switch protocol mode to CBFF so commands are encrypted
                if self._protocol_mode != 6:
                    self._logger.info("📡 Protocol switch: %d -> 6 (CBFF/Sunster V2.1)", self._protocol_mode)
                    self._protocol_mode = 6
                    self._protocol = cbff_protocol
                self._queue_v21_handshake(cbff_protocol)
            self._notification_data = data
            return

        if self._supports_hcalory_fuel() and len(data) > 8 and data[8] == 0x14:
            report = ProtocolHcalory.parse_fuel_response(data)
            if report is not None and getattr(self, "_hcalory_fuel_waiting", False):
                self._hcalory_fuel_reply = report
                self._hcalory_fuel_event.set()
            return

        if isinstance(self._protocol, ProtocolHcalory):
            auth_result = self._protocol.parse_password_response(data)
            if auth_result is not None:
                self._hcalory_auth_response = bytearray(data)
                return

        old_mode = self._protocol_mode

        # Detect protocol and get data to parse (may be decrypted)
        protocol, parse_data = self._detect_protocol(data, header)
        if not protocol or parse_data is None:
            self._logger.warning("Unknown protocol, length: %d, header: 0x%04X", len(data), header)
            return

        if isinstance(protocol, ProtocolCBFF):
            handshake_result = protocol.v21_handshake_result(parse_data)
            if handshake_result is not None:
                if not self._v21_handshake_sent:
                    return
                self._v21_handshake_authenticated = handshake_result
                self._v21_handshake_event.set()
                if handshake_result:
                    self._logger.info("Sunster V2.1 handshake authenticated")
                else:
                    self._logger.warning("Sunster V2.1 handshake rejected by heater")
                return

            if isinstance(protocol, ProtocolCBFF) and protocol.v21_mode and not self._v21_handshake_authenticated:
                return

        if isinstance(protocol, ProtocolCBFF):
            metadata = protocol.parse_metadata_response(parse_data)
            if metadata is not None:
                self.data.update(metadata)
                self._notification_data = data
                return
            settings = protocol.parse_settings_response(parse_data)
            if settings is not None:
                self.data.update(settings)
                self._notification_data = data
                return

        if isinstance(protocol, ProtocolCBFF) and protocol.is_control_ack_only(parse_data):
            self._notification_data = data
            return

        # The APK acknowledges button writes separately as AA 00 41 result nonce.
        # It is not a register-area status report, so handle it before parsing F2.
        if isinstance(protocol, ProtocolHeatGenie):
            command_ack = protocol.parse_command_ack(parse_data)
            if command_ack is not None:
                succeeded, nonce = command_ack
                pending_button = self._heatgenie_pending_button
                if pending_button is not None and nonce == pending_button[1]:
                    if succeeded:
                        self._heatgenie_acknowledged_button = pending_button
                    else:
                        self._logger.warning(
                            "HeatGenie rejected button %d with nonce %02X",
                            pending_button[0],
                            nonce,
                        )
                    self._heatgenie_status_event.set()
                self._notification_data = data
                return

        # Parse
        try:
            parsed = protocol.parse(parse_data)
        except Exception as err:
            self._logger.error("%s parse error: %s", protocol.name, err)
            # A malformed reply must not invent a valid Off/no-fault snapshot.
            return

        if parsed is None:
            return

        if isinstance(protocol, ProtocolHcalory):
            parsed["hcalory_mvp1"] = not protocol._is_mvp2
            variant = getattr(self, "_hcalory_variant", None)
            co_ppm = parsed.pop("hcalory_co_ppm_raw", None)
            # Hcalory 3.3.1 h8/a.q exposes the DPID03 CO word only on these
            # variants and treats FFFF as missing hardware.
            if variant is not None and isinstance(co_ppm, int):
                supports_co = variant in (HcaloryVariant.MVP2_2, HcaloryVariant.MVP2_3) and co_ppm != 0xFFFF
                parsed["supports_co_sensor"] = supports_co
                parsed["co_ppm"] = co_ppm if supports_co else None
            discovery = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
            if discovery:
                self._hcalory_error_extended = uses_extended_error_codes(variant, discovery.manufacturer_data)
            parsed["hcalory_error_extended"] = (
                getattr(self, "_hcalory_error_extended", False)
                or getattr(self, "_hcalory_variant", None) == HcaloryVariant.MVP3_3
            )

        # CBFF decryption status logging
        if parsed.pop("_cbff_decrypted", False):
            self._logger.info(
                "CBFF data decrypted successfully (device_sn=%s)",
                self.address.replace(":", "").upper(),
            )
            if isinstance(protocol, ProtocolCBFF) and not protocol.v21_mode and protocol.is_feaa_frame(data):
                protocol.set_v21_mode(True)
                self._protocol_mode = protocol.protocol_mode
                self._protocol = protocol
                self._queue_v21_handshake(protocol)
                if not self._v21_handshake_authenticated:
                    return
        elif parsed.pop("_cbff_data_suspect", False):
            proto_ver = parsed.pop("cbff_protocol_version", "?")
            self._logger.warning(
                "CBFF data appears encrypted or corrupt (protocol_version=%s, "
                "raw=%s). Sensor values discarded — only connection state kept. "
                "Please report this on GitHub Issue #24 with your heater model.",
                proto_ver,
                self._packet_for_log(data),
            )

            return  # Corrupt/decryption-failed bytes are not a fresh status.

        if getattr(self, "_legacy_fff0_candidate", False) and protocol.protocol_mode in (5, 7):
            self._legacy_fff0_candidate = False
            if protocol.protocol_mode == 5:
                self._is_abba_device = True
                self._abba_write_char = self._hcalory_write_char
                self._hcalory_write_char = None
                self._is_hcalory_device = False
                self._hcalory_variant = None
                self.update_interval = timedelta(seconds=UPDATE_INTERVAL)
                self._logger.info("Confirmed ABBA/HeaterCC from FFF0 status response")

        if isinstance(protocol, ProtocolHeatGenie):
            pending_button = self._heatgenie_pending_button
            if (
                pending_button is not None
                and (
                    parsed.get("heatgenie_last_button"),
                    parsed.get("heatgenie_last_button_nonce"),
                )
                != pending_button
            ):
                self._logger.debug(
                    "Deferring HeatGenie report with stale button echo %s while awaiting %s",
                    (parsed.get("heatgenie_last_button"), parsed.get("heatgenie_last_button_nonce")),
                    pending_button,
                )
                return
            self._heatgenie_last_status_at = time.monotonic()

        # Only a validated status may replace the selected protocol.
        self._protocol_mode = protocol.protocol_mode
        self._protocol = protocol
        # Fault metadata belongs to this report, not a formerly selected family.
        if "error_code" in parsed:
            for field in (
                "error_family",
                "error_code_raw",
                "error_display_raw",
                "error_detail_raw",
                "hcalory_error_extended",
            ):
                self.data.pop(field, None)
        if isinstance(protocol, ProtocolCBFF) and "remain_run_time" not in parsed:
            self.data.pop("remain_run_time", None)
        if protocol.protocol_mode in (2, 4):
            for field in ("aa_level_limit", "motherboard_version"):
                if field not in parsed:
                    self.data.pop(field, None)
        self.data.update(parsed)

        # Beta.34: Keep temperatures in native unit (no F→C conversion for Hcalory)
        # (@Xev analysis, issue #43: Double conversions cause precision loss and 97°F bug)
        # When heater uses Fahrenheit, climate entity will work in °F natively
        if self._protocol_mode == 7 and parsed.get("temp_unit") == 0:
            # Heater uses Celsius - clamp set_temp to valid range (0-40°C)
            if "set_temp" in parsed and parsed["set_temp"] is not None:
                self.data["set_temp"] = max(0, min(40, parsed["set_temp"]))
        elif self._protocol_mode == 7 and parsed.get("temp_unit") == 1:
            # Heater uses Fahrenheit - clamp set_temp to valid range (32-104°F)
            if "set_temp" in parsed and parsed["set_temp"] is not None:
                self.data["set_temp"] = max(32, min(104, parsed["set_temp"]))
            self._logger.debug(
                "Hcalory Fahrenheit mode: temps in native °F (case=%s, cab=%s, set=%s)",
                parsed.get("case_temperature"),
                parsed.get("cab_temperature"),
                parsed.get("set_temp"),
            )

        # Hcalory set_value memory: restore last known values when heater is OFF
        # (@Xev's discovery, issue #34: Hcalory returns set_value=None when OFF)
        if self._protocol_mode == 7 and parsed.get("hcalory_set_value_none"):
            # Heater is OFF - restore last known values
            if self._hcalory_last_set_temp is not None:
                self.data["set_temp"] = self._hcalory_last_set_temp
            if self._hcalory_last_set_level is not None:
                self.data["set_level"] = self._hcalory_last_set_level
            self._logger.debug(
                "Hcalory OFF: restored set_temp=%s, set_level=%s",
                self._hcalory_last_set_temp,
                self._hcalory_last_set_level,
            )
        elif self._protocol_mode == 7 and not parsed.get("hcalory_set_value_none"):
            # Heater is ON - remember current values
            if "set_temp" in parsed and parsed["set_temp"] is not None:
                self._hcalory_last_set_temp = parsed["set_temp"]
            if "set_level" in parsed and parsed["set_level"] is not None:
                self._hcalory_last_set_level = parsed["set_level"]
            self._logger.debug(
                "Hcalory ON: remembered set_temp=%s, set_level=%s",
                self._hcalory_last_set_temp,
                self._hcalory_last_set_level,
            )

        # Update coordinator state from parsed data
        if "temp_unit" in parsed:
            previous_fahrenheit = self._heater_uses_fahrenheit
            if protocol.protocol_mode == 8:
                self._heater_uses_fahrenheit = False
            elif protocol.protocol_mode in (2, 4):
                # AirHeaterBLE converts extended AA's Celsius telemetry only for UI
                # presentation when this flag is Fahrenheit. Keep HA's native
                # temperatures Celsius and retain the flag solely for commands.
                self._aa66_uses_fahrenheit_display = parsed["temp_unit"] == 1
                self._heater_uses_fahrenheit = False
            elif self._force_temp_unit == FORCE_TEMP_UNIT_CELSIUS:
                self._heater_uses_fahrenheit = False
            elif self._force_temp_unit == FORCE_TEMP_UNIT_FAHRENHEIT:
                self._heater_uses_fahrenheit = True
            else:
                self._heater_uses_fahrenheit = parsed["temp_unit"] == 1
            if previous_fahrenheit != self._heater_uses_fahrenheit and "set_temp" not in parsed:
                cached_target = self.data.get("set_temp")
                if isinstance(cached_target, (int, float)):
                    self.data["set_temp"] = convert_native_temperature(
                        cached_target, previous_fahrenheit, self._heater_uses_fahrenheit
                    )
                if self._protocol_mode == 7 and isinstance(self._hcalory_last_set_temp, (int, float)):
                    self._hcalory_last_set_temp = convert_native_temperature(
                        self._hcalory_last_set_temp, previous_fahrenheit, self._heater_uses_fahrenheit
                    )

            # Sync Fahrenheit flag to Hcalory protocol handler for correct command building
            if self._protocol_mode in (5, 7) and self._protocol and hasattr(self._protocol, "_uses_fahrenheit"):
                self._protocol._uses_fahrenheit = self._heater_uses_fahrenheit

        # Apply temperature calibration (ABBA handles it internally)
        if protocol.needs_calibration:
            self._apply_ui_temperature_offset()

        self._logger.debug("Parsed %s: %s", protocol.name, parsed)
        self._notification_data = data
        if isinstance(protocol, ProtocolHeatGenie):
            # A validated F2 report satisfies a passive HeatGenie refresh.
            self._heatgenie_status_event.set()

        # Log protocol change
        if old_mode != self._protocol_mode:
            self._logger.info("Protocol mode changed: %d -> %d (%s)", old_mode, self._protocol_mode, protocol.name)

        # Soot/pending from this parse, then sync any live cycle with ECU cooldown.
        self._burnoff.observe_status()
        self._burnoff.schedule_abort_if_ecu_stopped()
        if isinstance(protocol, ProtocolHeatGenie):
            # Publish F2 telemetry without resetting the refresh timer:
            # periodic updates still own runtime/fuel accounting and saves.
            self.last_update_success = True
            self.async_update_listeners()
        elif protocol.protocol_mode == 5:
            # ABBA/HeaterCC: confirmed status during control already updated
            # self.data; notify entities without async_set_updated_data().
            self.last_update_success = True
            self.async_update_listeners()

    def _apply_ui_temperature_offset(self) -> None:
        """Apply HA-side UI temperature offset (display only, not sent to heater).

        Two purposes:
        1. Calculate cab_temperature_raw — the true sensor value before the
           heater's BLE offset. Needed by _async_calculate_auto_offset().
        2. Apply the manual HA-side display offset (CONF_TEMPERATURE_OFFSET)
           from the integration config. This only affects what HA displays,
           it does NOT send anything to the heater.

        Note: The heater's own BLE offset (cmd 20) is handled by the heater
        itself; we only read it from byte 34 of the response.

        Not called for ABBA protocol (sets cab_temperature_raw directly).
        """
        # Get reported temperature (already set by protocol parser)
        # This is AFTER the heater's internal offset has been applied
        reported_temp = self.data.get("cab_temperature")
        if reported_temp is None:
            return

        # Calculate the TRUE raw sensor temperature (before heater's internal offset)
        # Stored calibration offsets are Celsius differences.
        # Example: reported=18°C, heater_offset=-2°C → raw_sensor=18-(-2)=20°C
        heater_offset = self.data.get("heater_offset")
        delta_scale = 1.8 if self._heater_uses_fahrenheit else 1.0
        raw_sensor_temp = reported_temp - heater_offset * delta_scale if heater_offset is not None else None
        self.data["cab_temperature_raw"] = raw_sensor_temp

        # Get configured manual offset (default to 0.0 if not set)
        # This is an HA-side display offset, separate from the heater offset
        manual_offset = self._entry.data.get(CONF_TEMPERATURE_OFFSET, DEFAULT_TEMPERATURE_OFFSET)

        # Apply manual offset for display purposes
        if manual_offset != 0.0:
            calibrated_temp = reported_temp + manual_offset * delta_scale

            # Clamp to sensor range
            calibrated_temp = max(SENSOR_TEMP_MIN, min(SENSOR_TEMP_MAX, calibrated_temp))

            # Round to 1 decimal place
            calibrated_temp = round(calibrated_temp, 1)

            # Update data with calibrated value
            self.data["cab_temperature"] = calibrated_temp

            self._logger.debug(
                "Applied HA display offset: reported=%s°C, ha_offset=%s°C, display=%s°C, "
                "raw_sensor=%s°C (heater_offset=%s°C)",
                reported_temp,
                manual_offset,
                calibrated_temp,
                raw_sensor_temp,
                heater_offset,
            )

        # Note: heater_offset is now read from byte 34 of the response,
        # so we don't overwrite it here. It shows what the heater reports.

    async def _cleanup_blf_or_connection(self) -> None:
        """Drop the client while holding the BLF lock when this is a BLF heater."""
        if getattr(self, "_blf_candidate", False):
            async with self._blf_lock:
                await self._cleanup_connection()
            return
        await self._cleanup_connection()

    async def _cleanup_connection(self) -> None:
        """Use the same bounded, cancellation-safe teardown for both policies."""
        self._ble_idle_released = False
        if self._client is None:
            await self._cancel_pending_ble_handshake()
            self._reset_ble_session()
            return
        await self._release_ble_connection()

    async def _cancel_pending_ble_handshake(self) -> None:
        handshake_task = getattr(self, "_v21_handshake_task", None)
        if handshake_task is not None and not handshake_task.done():
            handshake_task.cancel()
            await asyncio.gather(handshake_task, return_exceptions=True)

    def _reset_ble_session(self, *, preserve_clock: bool = False) -> None:
        """Clear connection-scoped authentication and received frames."""
        self._neo_receive_buffer = bytearray()
        self._neo_receive_at = 0.0
        self._neo_poll_reply = None
        self._legacy_fff0_candidate = False
        self._fdik_session_verified = False
        self._notification_data = None  # type: ignore[assignment]
        # Never retain a partial session when bounded cleanup is cancelled.
        self._blf_session = None
        self._client = None
        self._characteristic = None
        self._active_char_uuid = None
        self._hcalory_auth_response = None
        self._heatgenie_last_status_at = 0.0
        self._heatgenie_status_event.clear()
        # Reset Hcalory MVP2 password state on disconnect
        if self._protocol and hasattr(self._protocol, "reset_password_state"):
            self._protocol.reset_password_state()
        # Reset V2.1 handshake state on reconnect.
        self._v21_handshake_sent = False
        self._v21_handshake_task = None
        self._v21_handshake_event.clear()
        self._v21_handshake_authenticated = None
        self._warm_drive_board_config = None
        if not preserve_clock:
            self._time_synced_this_connection = False
            self._aa66_clock_confirmation = None

    async def _async_password_handshake(self, max_retries: int = 3) -> bool:
        """Send password handshake with retry logic (@Xev optimizations, issue #34).

        Args:
            max_retries: Maximum number of retry attempts (default 3)

        Returns:
            True if authenticated successfully, False otherwise

        Per @Xev analysis:
        - Timeout: 0.3s (Android app completes in ~1.5s, so 0.3s per attempt is reasonable)
        - Retry: Up to max_retries attempts if timeout or auth_byte != 0x01
        - Result byte check: Byte 17 is 0x01 for successful authentication
        """
        if not (
            self._protocol
            and hasattr(self._protocol, "needs_password_handshake")
            and self._protocol.needs_password_handshake
        ):
            return True  # Not needed for this protocol

        password_packet = cast(Any, self._protocol).build_password_handshake(self._passkey)
        handshake_timeout = 0.3  # seconds (@Xev: app completes in ~1.5s, 0.3s per attempt)

        for attempt in range(1, max_retries + 1):
            try:
                self._logger.info("Sending Hcalory authentication (attempt %d/%d)", attempt, max_retries)

                # Clear notification buffer before sending password
                self._hcalory_auth_response = None
                await self._write_gatt(password_packet)

                # Wait for handshake response 0B0C (header 0x0003)
                # Format: 00-03-00-01-00-01-00-0B-0C-00-00-06-01-[password]-[auth]-[checksum]
                # Result byte (position 17): 0x01 = authenticated, 0x02 = failed
                iterations = int(handshake_timeout / 0.05)  # Check every 50ms
                handshake_received = False
                auth_byte = None

                for i in range(iterations):
                    await asyncio.sleep(0.05)
                    # Need at least 18 bytes (0-17) to read the result byte.
                    if self._hcalory_auth_response and len(self._hcalory_auth_response) >= 18:
                        # Check for response header 0x0003 and command 0x0B0C
                        # Format: 00 03 00 01 00 01 00 0b 0c 00 00 06 01 [password] [authenticated] [checksum]
                        header = (self._hcalory_auth_response[0] << 8) | self._hcalory_auth_response[1]
                        # Beta.32 fix: Command is at byte 7-8, not 6-7 (@Xev, issue #34)
                        cmd = (self._hcalory_auth_response[7] << 8) | self._hcalory_auth_response[8]

                        if header == 0x0003 and cmd == 0x0B0C:
                            # The Hcalory app parses four PIN digits at 13-16 and
                            # the authentication result at byte 17.
                            auth_byte = self._hcalory_auth_response[17]
                            auth_status = (
                                "authenticated ✅"
                                if auth_byte == 0x01
                                else "unauthenticated ❌"
                                if auth_byte == 0x00
                                else f"unknown (0x{auth_byte:02X})"
                            )

                            self._logger.info(
                                "✅ MVP2 password handshake ACK received after %.2fs - Status: %s",
                                i * 0.05,
                                auth_status,
                            )
                            handshake_received = True
                            break

                # Check if authenticated successfully
                if handshake_received and auth_byte == 0x01:
                    cast(Any, self._protocol).mark_password_sent()
                    self._logger.info("✅ MVP2 authenticated successfully!")
                    return True

                # Not authenticated - log and retry
                if not handshake_received:
                    self._logger.warning(
                        "⚠️ MVP2 password handshake timeout after %.2fs (attempt %d/%d)",
                        handshake_timeout,
                        attempt,
                        max_retries,
                    )
                elif auth_byte != 0x01:
                    self._logger.warning(
                        "⚠️ MVP2 authentication failed: auth_byte=0x%02X (attempt %d/%d)",
                        auth_byte if auth_byte is not None else 0xFF,
                        attempt,
                        max_retries,
                    )

                # Wait a bit before retry (except on last attempt)
                if attempt < max_retries:
                    await asyncio.sleep(0.1)

            except Exception as err:
                self._logger.warning(
                    "⚠️ MVP2 password handshake exception (attempt %d/%d): %s", attempt, max_retries, err
                )
                if attempt < max_retries:
                    await asyncio.sleep(0.1)

        # All retries exhausted
        self._logger.error("❌ MVP2 password handshake failed after %d attempts", max_retries)
        return False

    def _queue_v21_handshake(self, protocol: HeaterProtocol) -> None:
        """Queue the required Sunster V2.1 handshake once per connection."""
        if self._v21_handshake_sent or not hasattr(protocol, "build_handshake"):
            return

        try:
            handshake_pkt = protocol.build_handshake(self._passkey)
        except Exception as err:
            self._logger.warning("Failed to build V2.1 handshake: %s", err)
            return

        self._v21_handshake_sent = True
        self._v21_handshake_event.clear()
        self._v21_handshake_authenticated = None
        self._logger.debug("Sending Sunster V2.1 handshake")
        self._v21_handshake_task = self.create_background_task(self._send_v21_handshake(handshake_pkt))

    async def _send_v21_handshake(self, packet: bytearray) -> None:
        """Send Sunster V2.1 handshake packet asynchronously."""
        try:
            await self._write_gatt(packet)
            self._logger.debug("Sunster V2.1 handshake sent; awaiting authenticated reply")
        except Exception as err:
            self._v21_handshake_sent = False
            self._v21_handshake_event.set()
            self._logger.warning("⚠️ V2.1 handshake failed: %s", err)

    async def _wait_for_v21_handshake(self) -> None:
        """Wait for the APK-defined authenticated V2.1 handshake reply."""
        if not self._v21_handshake_sent:
            raise BleakError("Sunster V2.1 handshake could not be sent")
        try:
            await asyncio.wait_for(self._v21_handshake_event.wait(), timeout=5.0)
        except TimeoutError as err:
            raise BleakError("Sunster V2.1 handshake timed out") from err
        if not self._v21_handshake_sent:
            raise BleakError("Sunster V2.1 handshake could not be sent")
        if not self._v21_handshake_authenticated:
            raise BleakError("Sunster V2.1 handshake was rejected")

    def _packet_for_log(self, packet: bytes | bytearray) -> str:
        """Keep diagnostic payloads while excluding credentials from every log level."""
        if self._protocol_mode == 6:
            return "<FEAA encrypted/authentication payload redacted>"
        if len(packet) >= 9 and packet[7:9] in (bytes((0x0A, 0x0C)), bytes((0x0B, 0x0C))):
            return "<Hcalory authentication redacted>"
        safe = bytearray(packet)
        if len(safe) == 8 and safe[:2] == bytes((0xAA, 0x55)):
            safe[2:4] = b"\x00\x00"
            safe[-1] = sum(safe[2:7]) & 255
        if len(safe) == 15 and safe[0] == 0x29:
            safe[8:12] = bytes(4)
        if len(safe) == 24 and safe[:2] == bytes((0x5C, 0x16)):
            safe[17:21] = bytes(4)
        return safe.hex()

    async def _write_gatt(self, packet: bytes | bytearray) -> None:
        """Write a packet to the appropriate BLE characteristic.

        Use acknowledged writes for write-only ABBA and hybrid Hcalory
        transports, and for compatible AA66 FFE1 characteristics. Heater status still arrives
        separately through notifications.
        """
        if self._stopping:
            raise BleakError("Heater integration is unloading")
        if getattr(self, "_is_cronus_device", False) and getattr(self, "_cronus_write_char", None):
            write_char = self._cronus_write_char
            char_uuid = write_char.uuid
            protocol_name = "Webasto Cronus"
        elif getattr(self, "_is_heatgenie_device", False) and getattr(self, "_heatgenie_write_char", None):
            write_char = self._heatgenie_write_char
            char_uuid = write_char.uuid
            protocol_name = "HeatGenie"
        elif self._is_hcalory_device and self._hcalory_write_char:
            write_char = self._hcalory_write_char
            char_uuid = write_char.uuid
            protocol_name = "Hcalory"
        elif self._abba_write_char and (self._is_abba_device or self._protocol_mode == PROTOCOL_MODE_FDIK):
            write_char = self._abba_write_char
            char_uuid = write_char.uuid
            protocol_name = (
                "FDIK" if self._protocol_mode == PROTOCOL_MODE_FDIK or packet == ProtocolFDIK.STATUS_REQUEST else "ABBA"
            )
        else:
            write_char = self._characteristic
            char_uuid = write_char.uuid if write_char else "unknown"
            protocol_name = "Vevor/Sunster"

        # AirHeaterCC and AirHeaterPro use the discovered characteristic.
        # Honor acknowledged-only ABBA writers, including the legacy status
        # probe while FFF0 identity is still undecided.
        abba_write = (
            packet[:2] == b"\xba\xab"
            or self._protocol_mode == PROTOCOL_MODE_FDIK
            or packet == ProtocolFDIK.STATUS_REQUEST
        ) and (
            char_uuid.lower() == ABBA_WRITE_UUID.lower()
            or getattr(self, "_abba_split_ffe0", False)
            or (
                self._is_abba_device
                and char_uuid.lower() == CHARACTERISTIC_UUID
                and (self._active_char_uuid or "").lower() == SERVICE_UUID
            )
        )
        hybrid_hcalory_write = (
            self._is_hcalory_device
            and char_uuid.lower() == HCALORY_MVP2_WRITE_UUID
            and getattr(write_char, "service_uuid", "").lower() == SERVICE_UUID
        )
        response = (
            (abba_write or hybrid_hcalory_write)
            and "write" in write_char.properties
            and "write-without-response" not in write_char.properties
        )
        if self.is_dz06_neo:
            response = "write" in write_char.properties
        airheaterble_frame = (
            self._protocol_mode in (0, 4)
            and char_uuid.lower() == CHARACTERISTIC_UUID
            and len(packet) == 8
            and packet[:2] == b"\xaa\x55"
        )
        if airheaterble_frame:
            # Android write type 0 is acknowledged. The main page sends at most
            # one command per one-second tick, including status and clock writes.
            response = "write" in write_char.properties
            previous_write = self._last_airheaterble_write
            if self._protocol_mode == 4 and previous_write is not None:
                delay = previous_write + 1.0 - time.monotonic()
                if delay > 0:
                    client = self._client
                    await asyncio.sleep(delay)
                    if self._stopping or self._client is not client:
                        raise BleakError("Heater session ended before the scheduled write")
            self._last_airheaterble_write = time.monotonic()
        if self.is_dz06_neo:
            self._logger.debug(
                "Neo TX char=%s response=%s bytes=%d packet=%s",
                char_uuid,
                response,
                len(packet),
                self._packet_for_log(packet),
            )
        async with asyncio.timeout(20):
            await self._client.write_gatt_char(write_char, packet, response=response)
        self._logger.debug("Sent %d bytes to %s (char %s)", len(packet), protocol_name, char_uuid[-4:])

    def _looks_like_fdik(self) -> bool:
        """Use the captured advertisement as a probe hint only."""
        discovery = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        if not discovery or discovery.service_uuids:
            return False
        name = discovery.name or ""
        if not (len(name) == 10 and name.startswith("Heater") and name[6:].isdigit()):
            return False
        try:
            mac = bytes.fromhex(self.address.replace(":", ""))
        except ValueError:
            return False
        company = int.from_bytes(mac[:2], "little")
        return len(mac) == 6 and discovery.manufacturer_data.get(company) == mac[2:]

    def _has_fdik_transport(self) -> bool:
        """Check the shared legacy FFF0 characteristic directions."""
        write_char = self._abba_write_char or self._hcalory_write_char
        return bool(
            self._active_char_uuid
            and self._active_char_uuid.lower() == ABBA_NOTIFY_UUID
            and self._characteristic
            and "notify" in self._characteristic.properties
            and write_char
            and write_char.uuid.lower() == ABBA_WRITE_UUID
            and {"write", "write-without-response"}.intersection(write_char.properties)
        )

    async def _probe_fdik_status(
        self, timeout: float = 2.0, *, require_bd: bool = True, require_dd: bool = False
    ) -> bool:
        """Request status. Discovery and power decisions require fresh BD."""
        if not self._has_fdik_transport():
            return False
        require_bd = require_bd or not self._fdik_session_verified
        self._fdik_probe_active = True
        try:
            async with asyncio.timeout(timeout):
                for _ in range(2 if require_bd or require_dd else 1):
                    self._notification_data = None  # type: ignore[assignment]
                    self._fdik_poll_reply = None
                    await self._write_gatt(ProtocolFDIK.STATUS_REQUEST)
                    for _ in range(max(1, int(timeout / 0.05))):
                        if self._fdik_poll_reply is not None:
                            break
                        await asyncio.sleep(0.05)
                    if self._fdik_poll_reply is None:
                        return False
                    if require_dd:
                        if self._fdik_session_verified and self._fdik_poll_reply == 0xDD:
                            return True
                    elif not require_bd or self._fdik_poll_reply == 0xBD:
                        return True
        except (BleakError, TimeoutError) as err:
            self._logger.debug("FDIK status probe failed: %s", err)
        finally:
            self._fdik_probe_active = False
        return False

    def _parse_fdik_status(self, data: bytearray) -> None:
        """Apply validated FDIK telemetry and resolve the shared FFF0 route."""
        protocol = self._protocols[PROTOCOL_MODE_FDIK]
        parsed = protocol.parse(data)
        if parsed is None:
            return
        if data[2] != 0xBD:
            if data[2] == 0xDD and self._fdik_probe_active and self._fdik_poll_reply is None:
                # Before the first BD, a DD can prompt another query but cannot identify the heater.
                self._fdik_poll_reply = 0xDD
                if self._fdik_session_verified:
                    self.data.update(parsed)
            elif data[2] == 0xED and self._fdik_session_verified:
                self.data.update(parsed)
                self.async_update_listeners()
            return
        if self._protocol_mode != PROTOCOL_MODE_FDIK:
            self._logger.info("Confirmed FDIK A5.0 from FFF0 status response")
            self._protocol_mode = PROTOCOL_MODE_FDIK
            self._protocol = protocol
            if self._legacy_fff0_candidate:
                self._abba_write_char = self._hcalory_write_char
                self._hcalory_write_char = None
                self._is_hcalory_device = False
                self._hcalory_variant = None
                self._legacy_fff0_candidate = False
                self.update_interval = timedelta(seconds=UPDATE_INTERVAL)
        if not self._fdik_session_verified:
            self.data.update(running_mode=None, set_level=None, fdik_target_temperature=None)
        self._fdik_session_verified = True
        self._heater_uses_fahrenheit = False
        self.data.update(parsed)
        self.data["connected"] = True
        self._apply_ui_temperature_offset()
        self._notification_data = data
        if self._fdik_probe_active:
            self._fdik_poll_reply = 0xBD

    async def async_fdik_control(self, command: int, argument: int) -> bool:
        """Send one FDIK control and publish any status received in the transaction."""
        if self._protocol_mode != PROTOCOL_MODE_FDIK:
            return False
        success = await self._send_command(command, argument)
        self.async_update_listeners()
        return success

    async def _send_fdik_command(self, command: int, argument: int) -> bool:
        """Execute an FDIK transaction under the coordinator command lock."""
        if self._protocol_mode != PROTOCOL_MODE_FDIK or not self._has_fdik_transport():
            return False
        try:
            packet = self._protocols[PROTOCOL_MODE_FDIK].build_command(command, argument, 0)
            if command == 1:
                return await self._probe_fdik_status(require_bd=False)
            if not self._fdik_session_verified:
                return False
            expected = {}
            if command in (2, 5):
                if not await self._probe_fdik_status(require_bd=False, require_dd=True):
                    return False
                mode = self.data.get("running_mode")
                if command == 2:
                    expected = {"running_mode": argument}
                    if mode == argument:
                        return True
                else:
                    key = "set_level" if mode == RUNNING_MODE_LEVEL else "fdik_target_temperature"
                    value = self.data.get(key)
                    if not isinstance(value, int):
                        return False
                    target = value + argument
                    if mode == RUNNING_MODE_LEVEL:
                        target = max(1, min(6, target))
                    expected = {"running_mode": mode, key: target}
                    if target == value:
                        return True
            if command == 3:
                if not await self._probe_fdik_status():
                    return False
                active = self.data.get("running_state")
                if active is None:
                    return False
                if active == argument:
                    return True
                if argument == 1 and self.data.get("running_step") != RUNNING_STEP_STANDBY:
                    return False
            await self._write_gatt(packet)
        except (BleakError, TimeoutError, ValueError) as err:
            self._logger.warning("FDIK command %d failed: %s", command, err)
            return False

        if command != 3:
            # Give the immediate command echo time to arrive before soliciting status.
            await asyncio.sleep(0.25)
            for _ in range(3):
                if await self._probe_fdik_status(require_bd=False, require_dd=True) and all(
                    self.data.get(key) == value for key, value in expected.items()
                ):
                    return True
                await asyncio.sleep(0.25)
            return False

        # Poll only for status after a toggle. Repeating the toggle could
        # reverse an operation that succeeded but reported late.
        for _ in range(3):
            await asyncio.sleep(0.25)
            if (
                await self._probe_fdik_status()
                and self.data.get("running_state") == argument
                and (argument == 0 or self.data.get("running_step") == RUNNING_STEP_RUNNING)
            ):
                return True
        return False

    async def _identify_legacy_fff0_response(self) -> None:
        """Probe a legacy ECB candidate without discarding a delayed ABBA reply."""
        self._notification_data = None  # type: ignore[assignment]
        try:
            # AirHeaterCC's CC is a status read, never a mode or power toggle.
            await self._write_gatt(self._protocols[5].build_command(1, 0, self._passkey))
            for _ in range(100):
                if self._notification_data is not None and not self._legacy_fff0_candidate:
                    return
                await asyncio.sleep(0.05)
            # Keep the identity undecided until a validated status arrives.
            # A late ABBA reply must remain recognizable during MVP1 querying.
        except asyncio.CancelledError:
            self._legacy_fff0_candidate = False
            raise

    @staticmethod
    def _abba_time_value(now: datetime) -> int:
        """Encode AirHeaterCC's raw local time and JavaScript weekday."""
        return (now.hour << 24) | (now.minute << 16) | (now.second << 8) | ((now.weekday() + 1) % 7)

    async def _initialize_abba_session(self) -> bool:
        """Send the APK's clock/status sequence before requiring telemetry."""
        protocol = self._protocols[5]
        self._notification_data = None  # type: ignore[assignment]
        try:
            await self._write_gatt(protocol.build_command(10, self._abba_time_value(dt_util.now()), self._passkey))
            await asyncio.sleep(0.5)
            # A delayed native Hcalory reply may resolve the candidate while
            # the clock write is in flight. Do not continue the ABBA sequence.
            if self._is_hcalory_device and not self._legacy_fff0_candidate:
                return False
            await self._write_gatt(protocol.build_command(1, 0, self._passkey))
            for _ in range(100):
                if self._notification_data is not None:
                    if self._protocol_mode == 5:
                        self._time_synced_this_connection = True
                        return True
                    if not self._legacy_fff0_candidate:
                        return False
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            # Do not leave a half-initialized subscription/client behind when
            # the connect deadline expires or the entry unloads.
            try:
                await asyncio.wait_for(self._cleanup_connection(), timeout=10.0)
            except Exception as err:
                self._logger.debug("ABBA cancelled startup cleanup failed: %s", err)
            raise
        except Exception as err:
            self._logger.debug("ABBA startup initialization failed: %s", err)
        return False

    async def _send_wake_up_ping(self) -> None:
        """Send a wake-up ping to the device to ensure it's responsive."""
        # HeatGenie starts automatic F2 reporting with its dedicated connection
        # command. A generic command-1 probe would duplicate that setup write.
        if self._is_heatgenie_device:
            return
        try:
            if self._client and (
                self._characteristic or self._abba_write_char or self._hcalory_write_char or self._heatgenie_write_char
            ):
                packet = self._build_command_packet(1)
                await self._write_gatt(packet)
                await asyncio.sleep(0.5)
                self._logger.debug("Wake-up ping sent")
        except Exception as err:
            self._logger.debug("Wake-up ping failed (non-critical): %s", err)

    def _aa_reply_confirms_value(self, reply: bytes | bytearray, command: int, argument: int) -> bool:
        """Check AirHeaterBLE Kc/Yc status fields, independently of the echoed opcode."""
        extended = self._protocol_mode in (2, 4)
        minimum = 48 if extended else 18 if self._protocol_mode == 1 else 20
        if len(reply) < minimum:
            return False
        if command == 2:
            return reply[8] == argument
        if command == 3:
            # The app treats raw states 1/2/3 as active on extended boards.
            active = reply[3] in ((1, 2, 3) if extended else (1, 2))
            return active if argument == 1 else reply[3] == 0
        if command == 4:
            index = 10 if extended and reply[8] == RUNNING_MODE_LEVEL else 9
            return reply[index] == argument
        if extended:
            fields = {
                11: (reply[21] << 8) | reply[22],
                12: (reply[23] << 8) | reply[24],
                13: reply[25],
                14: reply[26] & 15,
                15: reply[27] & 15,
                16: reply[28],
                17: reply[29],
                18: reply[31],
                19: reply[30] & 15,
                20: reply[34],
                21: reply[36],
            }
            if command in fields:
                return fields[command] == (argument & 255 if command == 20 else argument)
        # Clock writes have a separate deferred readback check; legacy settings
        # without a field in Kc cannot be verified from a fabricated field.
        return True

    def _build_command_packet(self, command: int, argument: int = 0) -> bytearray:
        """Build command packet for the heater.

        Delegates to the active protocol's command builder.
        Falls back to Hcalory if _is_hcalory_device, ABBA if _is_abba_device, else AA55.
        """
        if self._protocol:
            protocol = self._protocol
        elif self._is_hcalory_device:
            protocol = self._protocols[7]
        elif self._is_abba_device:
            protocol = self._protocols[5]
        else:
            protocol = self._protocols[1]
        if isinstance(protocol, ProtocolHcalory) and command in (0, 1, 10):
            # Every 0A0A poll also carries a clock. Use HA's configured local
            # time here, not the development/container host's timezone.
            protocol.set_query_timestamp(dt_util.now())
            try:
                packet = protocol.build_command(command, argument, self._passkey)
            finally:
                protocol.set_query_timestamp(None)
        else:
            packet = protocol.build_command(command, argument, self._passkey)
        self._logger.debug(
            "Command packet (%d bytes, %s): %s", len(packet), protocol.name, self._packet_for_log(packet)
        )
        return packet

    @staticmethod
    def _modbus_crc16(payload: bytes | bytearray) -> bytes:
        """Return the app's CRC16/MODBUS checksum in big-endian order."""
        crc = 0xFFFF
        for value in payload:
            crc ^= value
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        return crc.to_bytes(2, "big")

    @staticmethod
    def _neo_packet(opcode: int, run_type: int, target: int, altitude: int) -> bytearray:
        """Build a Sunster Neo control packet with CRC16/MODBUS."""
        packet = bytearray((0xA5, 0x09, 0x01, opcode, run_type, target))
        packet.extend(altitude.to_bytes(2, "big"))
        packet.append(1)
        packet.extend(VevorHeaterCoordinator._modbus_crc16(packet))
        return packet

    def _warm_drive_config_packet(self, overrides: dict[int, int]) -> bytearray | None:
        """Build the APK-defined 0x26 write from the cached 5C16 configuration."""
        config = self._warm_drive_board_config
        if config is None or len(config) < 17:
            return None
        packet = bytearray((0x26, 0x12))
        packet.extend(config[2:17])
        for index, value in overrides.items():
            if not 2 <= index <= 16:
                return None
            packet[index] = value & 0xFF
        packet.append(1)
        packet.extend(self._modbus_crc16(packet))
        return packet

    async def _async_write_warm_drive_config(
        self, overrides: dict[int, int], updates: dict[str, Any], action: str
    ) -> bool:
        """Write one app-backed Warm Drive configuration change."""
        async with self._warm_drive_config_lock:
            if self._warm_drive_board_config is None and getattr(self, "_client", None) is not None:
                try:
                    if not await self._send_dz06_neo_configuration():
                        return False
                except Exception as err:
                    self._warm_drive_board_config = None
                    self._logger.warning("Warm Drive %s could not read current settings: %s", action, err)
                    return False
            packet = self._warm_drive_config_packet(overrides)
            if packet is None:
                self._logger.warning(
                    "Warm Drive %s is unavailable until a 5C16 configuration frame is received",
                    action,
                )
                return False
            self._logger.debug(
                "Warm Drive %s: writing 2612 overrides=%s packet=%s",
                action,
                overrides,
                self._packet_for_log(packet),
            )
            try:
                await self._write_gatt(packet)
            except Exception as err:
                self._warm_drive_board_config = None
                self._logger.warning("Warm Drive %s write failed: %s", action, err)
                return False

            # The app follows a configuration write with a new 5C16 read. Do the
            # same before publishing a changed configuration state.
            if getattr(self, "_client", None) is not None:
                try:
                    confirmed = await self._send_dz06_neo_configuration()
                except Exception as err:
                    self._warm_drive_board_config = None
                    self._logger.warning("Warm Drive %s confirmation read failed: %s", action, err)
                    return False
                if not confirmed:
                    self._warm_drive_board_config = None
                    self._logger.warning("Warm Drive %s write sent but 5C16 confirmation failed", action)
                    return False
                config = self._warm_drive_board_config
                if config is None or any(config[index] != value for index, value in overrides.items()):
                    self._logger.warning("Warm Drive %s readback did not match the requested settings", action)
                    return False
            else:  # pragma: no cover - production writes have an active BLE client
                for index, value in overrides.items():
                    self._warm_drive_board_config[index] = value & 0xFF
                self.data.update(updates)

        await self.async_request_refresh()
        return True

    def _neo_control_settings(self, use_startup_defaults: bool = False) -> tuple[int, int, int] | None:
        """Return controller settings required for a Neo packet."""
        if use_startup_defaults:
            run_type = self.data.get("neo_run_type", 1)
            target = self.data.get("set_temp", 8)
            altitude = self.data.get("altitude", 1)
        else:
            run_type = self.data.get("neo_run_type")
            target = self.data.get("set_temp")
            altitude = self.data.get("altitude")
            if self.data.get("neo_raw_state") is None:
                self._logger.warning("DZ06 Neo control blocked until first 5A25 status frame")
                return None
        try:
            run_type = int(run_type)
            target = int(round(float(target)))
            if self._heater_uses_fahrenheit:
                target = int(round((target - 32) * 5 / 9))
            altitude = int(altitude)
        except (TypeError, ValueError):
            return None
        minimum = self.data.get("neo_min_target")
        maximum = self.data.get("neo_max_target")
        try:
            minimum = int(minimum) if minimum is not None else 8
            maximum = int(maximum) if maximum is not None else 36
        except (TypeError, ValueError):
            return None
        if (
            run_type not in (1, 2)
            or minimum > maximum
            or not minimum <= target <= maximum
            or not 0 <= altitude <= 0xFFFF
        ):
            return None
        return run_type, target, altitude

    def _neo_status_poll_settings(self) -> tuple[int, int, int] | None:
        """Return the current app-native fields for a read-only A5/09 poll."""
        if self._neo_poll_native is not None:
            return self._neo_poll_native
        try:
            run_type = int(self.data.get("neo_run_type", 1))
            target = int(round(float(self.data.get("set_temp", 8))))
            if self._heater_uses_fahrenheit:
                target = int(round((target - 32) * 5 / 9))
            altitude = int(self.data.get("altitude", 1))
        except (TypeError, ValueError):
            return None
        if not (0 <= run_type <= 0xFF and 0 <= target <= 0xFF):
            return None
        if not 0 <= altitude <= 0xFFFF:
            return None
        return run_type, target, altitude

    async def _async_set_dz06_neo_control(self, run_type: int, target: int, altitude: int) -> bool:
        # Send Neo's app-backed control packet and await its matching status.
        minimum = self.data.get("neo_min_target")
        maximum = self.data.get("neo_max_target")
        try:
            minimum = int(minimum) if minimum is not None else 8
            maximum = int(maximum) if maximum is not None else 36
        except (TypeError, ValueError):
            return False
        if run_type not in (1, 2) or not minimum <= target <= maximum or not 0 <= altitude <= 0xFFFF:
            return False
        self._notification_data = None  # type: ignore[assignment]
        try:
            await self._write_gatt(self._neo_packet(0x51, run_type, target, altitude))
        except Exception as err:
            self._logger.warning("DZ06 Neo control write failed: %s", err)
            return False
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            response = self._notification_data
            if response is None:
                continue
            if (
                len(response) == 39
                and response[:2] == bytearray((0x5A, 0x25))
                and response[15] == target
                and response[34] == run_type
            ):
                await self.async_request_refresh()
                return True
            self._notification_data = None  # type: ignore[assignment]
        return False

    async def _initialize_neo_reads(self) -> bool:
        """Read configuration before runtime settings, as both native apps do."""
        self._logger.debug(
            "Neo startup controller_type=%s writer=%s notifier=%s",
            self.data.get("neo_controller_type"),
            getattr(self._abba_write_char, "uuid", None),
            getattr(self._characteristic, "uuid", None),
        )
        if self.data.get("neo_controller_type") == "water":
            if not await self._send_dz06_neo_run_settings():
                return False
            if not await self._send_dz06_neo_configuration(validate_code=True):
                return False
            await self._send_dz06_neo_board_info()
            return True
        # Both BlueSearchActivity implementations read 5C configuration
        # before entering WindMachineActivity and requesting FF settings.
        if not await self._send_dz06_neo_configuration(validate_code=True):
            return False
        if not await self._send_dz06_neo_run_settings():
            return False
        # WindMachineActivity requests status before its first board read.
        if self.data.get("neo_controller_type") == "water":
            await self._send_dz06_neo_board_info()
        return True

    async def _send_dz06_neo_run_settings(self) -> bool:
        """Read Neo startup settings using the app's 0xFF command."""
        now = dt_util.now()
        timestamp = int(now.timestamp()) + int((now.utcoffset() or timedelta()).total_seconds())
        packet = bytearray((0x29, 0x0D, 0xFF, 0))
        packet.extend(timestamp.to_bytes(4, "big"))
        packet.extend((0, 0, 0, 0))
        packet.append(1)
        crc = 0xFFFF
        for value in packet:
            crc ^= value
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        packet.extend(crc.to_bytes(2, "big"))
        self._notification_data = None  # type: ignore[assignment]
        self._neo_run_settings_received = False
        await self._write_gatt(packet)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            if self._neo_run_settings_received:
                return True
        return False

    async def _send_dz06_neo_configuration(self, *, validate_code: bool = False) -> bool:
        """Read Neo configuration using its configured connection password."""
        now = dt_util.now()
        timestamp = int(now.timestamp()) + int((now.utcoffset() or timedelta()).total_seconds())
        packet = bytearray((0x29, 0x0D, 0x5C, 0))
        packet.extend(timestamp.to_bytes(4, "big"))
        try:
            password = int(self._neo_password)
        except (TypeError, ValueError):
            return False
        if not 0 <= password <= 0x7FFFFFFF:
            return False
        packet.extend(password.to_bytes(4, "big"))
        packet.append(1)
        crc = 0xFFFF
        for value in packet:
            crc ^= value
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        packet.extend(crc.to_bytes(2, "big"))
        self._notification_data = None  # type: ignore[assignment]
        self._neo_config_received = False
        self._neo_validate_code = validate_code
        self._neo_config_error = False
        try:
            await self._write_gatt(packet)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self._neo_config_error:
                    return False
                if self._neo_config_received:
                    return True
                await asyncio.sleep(0.1)
            return False
        finally:
            self._neo_validate_code = False

    async def _read_neo_poll_metadata(self) -> None:
        """Follow Sunster Neo's status/configuration/board-info polling order."""
        status_reply = self._notification_data
        try:
            # Keep the app's one-second spacing even if an optional reply is lost.
            loop = asyncio.get_running_loop()
            start = loop.time()
            for offset, read in enumerate((self._send_dz06_neo_configuration, self._send_dz06_neo_board_info), 1):
                await asyncio.sleep(max(0.0, start + offset - loop.time()))
                try:
                    async with asyncio.timeout(1.0):
                        self._logger.debug(
                            "Neo metadata read start: %s",
                            "configuration" if offset == 1 else "board_info",
                        )
                        await read()
                        self._logger.debug(
                            "Neo metadata read finished: %s",
                            "configuration" if offset == 1 else "board_info",
                        )
                except (BleakError, OSError, TimeoutError) as err:
                    self._logger.debug("Neo poll metadata read failed: %s", err)
        finally:
            # Metadata ACKs must not replace the status used by controls.
            self._notification_data = status_reply

    async def _send_dz06_neo_board_info(self) -> None:
        """Read the unit metadata through Warm Drive's 0x5D command."""
        now = dt_util.now()
        timestamp = int(now.timestamp()) + int((now.utcoffset() or timedelta()).total_seconds())
        packet = bytearray((0x29, 0x0D, 0x5D, 0))
        packet.extend(timestamp.to_bytes(4, "big"))
        try:
            password = int(self._neo_password)
        except (TypeError, ValueError):
            return
        packet.extend(password.to_bytes(4, "big"))
        packet.append(1)
        crc = 0xFFFF
        for value in packet:
            crc ^= value
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        packet.extend(crc.to_bytes(2, "big"))
        self._notification_data = None  # type: ignore[assignment]
        try:
            await self._write_gatt(packet)
        except Exception as err:
            self._logger.debug("DZ06 Neo board-info read failed: %s", err)
            return
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            response = self._notification_data
            if response and len(response) >= 21 and response[0] == 0x5D:
                return

    async def _await_heatgenie_status(self) -> bool:
        """Return recent HeatGenie status or wait for its next F2 report."""
        if self._heatgenie_last_status_at and time.monotonic() - self._heatgenie_last_status_at < 60.0:
            return True
        self._heatgenie_status_event.clear()
        return await self._wait_for_heatgenie_status(10.0)

    async def _wait_for_heatgenie_status(self, timeout: float) -> bool:
        """Wait for a validated HeatGenie F2 status report without clearing it."""
        try:
            await asyncio.wait_for(self._heatgenie_status_event.wait(), timeout=timeout)
        except TimeoutError:
            self._logger.debug("HeatGenie automatic status report timed out")
            return False
        return True

    @ble_transaction
    async def _send_command(self, command: int, argument: int, timeout: float = 5.0, max_retries: int = 1) -> bool:
        """Serialize protocol-specific commands."""
        if getattr(self, "_blf_candidate", False):
            # The raw-command service must never use another heater's command IDs.
            return False
        if self._protocol_mode == 7:
            async with self._hcalory_lock():
                return await self._send_command_unlocked(command, argument, timeout, max_retries)
        if self._protocol_mode == 6:
            async with self._feaa_command_lock:
                if command in (14, 15, 16, 17, 18, 19, 20, 21) and isinstance(self._protocol, ProtocolCBFF):
                    try:
                        return await self._send_cbff_setting_unlocked(command, argument, timeout, max_retries)
                    except Exception as err:
                        self._logger.warning("CBFF settings transaction failed: %s", err)
                        return False
                return await self._send_command_unlocked(command, argument, timeout, max_retries)
        if self._protocol_mode == 8:
            async with self._heatgenie_command_lock:
                return await self._send_command_unlocked(command, argument, timeout, max_retries)
        async with self._command_lock:
            return await self._send_command_unlocked(command, argument, timeout, max_retries)

    def _heatgenie_command_confirmed(
        self,
        command: int,
        argument: int,
        expected_button: tuple[int, int] | None,
    ) -> bool:
        """Return whether the latest F2 report reflects a HeatGenie command."""
        if command == 101:
            # A button acknowledgement alone cannot prove fan-only operation.
            return self.data.get("heatgenie_raw_state") == ProtocolHeatGenie.VENTILATION_STATE
        if expected_button is not None:
            if self._heatgenie_acknowledged_button == expected_button:
                return True
            if (
                self.data.get("heatgenie_last_button"),
                self.data.get("heatgenie_last_button_nonce"),
            ) != expected_button:
                return False
        if command == 3:
            return self.data.get("running_state") == int(bool(argument))
        if command == 2:
            return self.data.get("heatgenie_run_mode") == argument
        if command == 4:
            target = (argument - 32) * 5 / 9 if self.data.get("temp_unit") == 1 else argument
            actual = self.data.get("set_temp")
            return isinstance(actual, (int, float)) and abs(actual - target) < 0.1
        if command == 5:
            return self.data.get("set_level") == argument
        if command == 15:
            return self.data.get("temp_unit") == argument
        return True

    async def _send_heatgenie_command(self, command: int, argument: int, timeout: float) -> bool:
        """Write one HeatGenie command and confirm it from an F2 report."""
        if self.data.get("heatgenie_raw_state") == ProtocolHeatGenie.PRIMING_STATE and (
            command == 2 or (command == 3 and argument)
        ):
            self._logger.warning("Stop HeatGenie priming before requesting heat or changing mode")
            return False
        client = self._client
        wire_argument = argument
        if command in (101, 5):
            if client is None or not await self._confirm_heatgenie_priming(client, lambda: True):
                return False
            if self._burnoff.active and not self._burnoff.cycle.applying:
                return False
            state = self.data.get("heatgenie_raw_state")
            if command == 101:
                if state not in (ProtocolHeatGenie.STANDBY_STATE, ProtocolHeatGenie.VENTILATION_STATE):
                    return False
                if self.data.get("heatgenie_error_raw", self.data.get("error_code")) not in (0, 128, 512):
                    return False
                if state == ProtocolHeatGenie.VENTILATION_STATE:
                    return True
            elif state == ProtocolHeatGenie.VENTILATION_STATE:
                if not 1 <= argument <= 5:
                    return False
                wire_argument = argument * 2
            elif state not in (1, 2, 3, ProtocolHeatGenie.STANDBY_STATE):
                return False
        packet = self._build_command_packet(command, wire_argument)
        self._notification_data = None  # type: ignore[assignment]
        self._heatgenie_status_event.clear()
        expected_button = (packet[3], packet[4]) if packet[2] == ProtocolHeatGenie._COMMAND_BUTTON else None
        self._heatgenie_pending_button = expected_button
        self._heatgenie_acknowledged_button = None
        self._logger.info(
            "Sending HeatGenie command: %s (cmd=%d, arg=%d)",
            self._packet_for_log(packet),
            command,
            argument,
        )
        previous_status = self._heatgenie_last_status_at
        try:
            await self._write_gatt(packet)
            if command == 10:
                # F2 has no clock readback. Return successful submission.
                return True
            deadline = time.monotonic() + 10.0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._logger.info(
                        "HeatGenie command was not confirmed by an F2 report (cmd=%d, arg=%d)",
                        command,
                        argument,
                    )
                    return False
                if not await self._wait_for_heatgenie_status(remaining):
                    return False
                if self._stopping or self._client is not client or not client.is_connected:
                    return False
                if command in (101, 5) and self._heatgenie_last_status_at <= previous_status:
                    self._heatgenie_status_event.clear()
                    continue
                if self._heatgenie_command_confirmed(command, argument, expected_button):
                    return True
                self._heatgenie_status_event.clear()
        except Exception as err:
            self._logger.error("HeatGenie command write failed: %s", err)
            await self._cleanup_connection()
            return False
        finally:
            self._heatgenie_pending_button = None

    @property
    def supports_fuel_priming(self) -> bool:
        """Only the HeatGenie APK establishes this BLE maintenance sequence."""
        return self._protocol_mode == 8 and isinstance(self._protocol, ProtocolHeatGenie)

    @property
    def fuel_priming_ready(self) -> bool:
        """Offer priming from reported standby with no burner components active."""
        return (
            self.supports_fuel_priming
            and self.data.get("connected", False)
            and self.data.get("heatgenie_raw_state") == ProtocolHeatGenie.STANDBY_STATE
            and self.data.get("error_code") == 0
            and self.data.get("heatgenie_run_mode") in (0, 1)
            and self.data.get("pump_active") is False
            and self.data.get("fan_active") is False
            and self.data.get("glow_plug_active") is False
            and not self._burnoff.active
        )

    @property
    def fuel_priming_mode(self) -> bool:
        """Return whether the connected heater reports manual pump mode."""
        return (
            self.supports_fuel_priming
            and self.data.get("connected", False)
            and self.data.get("heatgenie_raw_state") == ProtocolHeatGenie.PRIMING_STATE
        )

    async def _confirm_heatgenie_priming(
        self, client: BleakClient, matches: Callable[[], bool], packet: bytearray | None = None
    ) -> bool:
        """Require an F2 report from the same connection after this stage began."""
        if self._stopping or self._client is not client or not client.is_connected:
            return False
        previous = self._heatgenie_last_status_at
        self._heatgenie_status_event.clear()
        if packet is not None:
            await self._write_gatt(packet)
        deadline = time.monotonic() + 10
        while not self._stopping and self._client is client and client.is_connected:
            if self._heatgenie_last_status_at > previous and matches():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not await self._wait_for_heatgenie_status(remaining):
                return False
            self._heatgenie_status_event.clear()
        return False

    async def async_set_fuel_priming(self, *, start: bool) -> bool:
        """Follow the app's prepare, start and stop controls under the command lock."""
        async with self._heatgenie_command_lock:
            protocol = self._protocol
            client = self._client
            if not self.supports_fuel_priming or not isinstance(protocol, ProtocolHeatGenie) or client is None:
                return False

            def standby() -> bool:
                return (
                    self.data.get("heatgenie_raw_state") == protocol.STANDBY_STATE
                    and self.data.get("pump_active") is False
                )

            def prepared(*, active: bool) -> bool:
                remaining = self.data.get("heatgenie_priming_remaining")
                return (
                    self.fuel_priming_mode
                    and self.data.get("pump_active") is active
                    and self.data.get("error_code") == 0
                    and self.data.get("fan_active") is False
                    and self.data.get("glow_plug_active") is False
                    and not self._burnoff.active
                    and isinstance(remaining, int)
                    and 0 < remaining <= protocol.PRIMING_SECONDS
                    and (active or remaining == protocol.PRIMING_SECONDS)
                )

            try:
                # A cached standby report is insufficient permission to inject fuel.
                if not await self._confirm_heatgenie_priming(client, lambda: True):
                    return False
                if start:
                    if not self.fuel_priming_ready:
                        return False
                    if not await self._confirm_heatgenie_priming(
                        client, lambda: prepared(active=False), protocol.build_fuel_priming_setup()
                    ):
                        return False
                    return await self._confirm_heatgenie_priming(
                        client, lambda: prepared(active=True), protocol.build_fuel_priming_button(start=True)
                    )

                if not self.fuel_priming_mode:
                    return standby()
                if self.data.get("pump_active") is not False and not await self._confirm_heatgenie_priming(
                    client,
                    lambda: standby() or (self.fuel_priming_mode and self.data.get("pump_active") is False),
                    protocol.build_fuel_priming_button(start=False),
                ):
                    return False
                if standby():
                    return True
                # The app's manual-pump mode exit is the normal Off button.
                return await self._confirm_heatgenie_priming(
                    client, standby, protocol.build_command(3, 0, self._passkey)
                )
            except (BleakError, OSError, TimeoutError) as err:
                self._logger.warning("HeatGenie fuel priming operation failed: %s", err)
                return False

    async def _read_cbff_metadata_unlocked(self) -> bool:
        """Read language capabilities, as the app does on its attributes page."""
        protocol = self._protocol
        if not isinstance(protocol, ProtocolCBFF):
            return False
        if self.data.get("cbff_language_mask") is not None:
            return True
        self._notification_data = None  # type: ignore[assignment]
        await self._write_gatt(protocol.build_metadata_query())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if self.data.get("cbff_language_mask") is not None:
                return True
        return False

    async def _read_cbff_settings_unlocked(self) -> bool:
        """Require a fresh full attribute reply rather than a status or bare ACK."""
        protocol = self._protocol
        if not isinstance(protocol, ProtocolCBFF):
            return False
        revision = protocol.attribute_revision
        self._notification_data = None  # type: ignore[assignment]
        await self._write_gatt(protocol.build_settings_query())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if protocol.attribute_revision != revision:
                return True
        return False

    async def _send_cbff_setting_unlocked(self, command: int, argument: int, timeout: float, max_retries: int) -> bool:
        """Keep read/modify/write/readback within the FEAA transaction lock."""
        protocol = self._protocol
        if not isinstance(protocol, ProtocolCBFF):
            return False
        if protocol.v21_mode and not self._v21_handshake_authenticated:
            return False
        if protocol._v21_settings is None:
            return False
        if command == 14:
            if not await self._read_cbff_metadata_unlocked():
                return False
            mask = self.data["cbff_language_mask"]
            if argument != 0 and not (1 <= argument <= 8 and mask & (1 << (argument - 1))):
                return False
        if not await self._read_cbff_settings_unlocked():
            return False
        if not await self._send_command_unlocked(command, argument, timeout, max_retries):
            return False
        if not await self._read_cbff_settings_unlocked():
            return False
        index = {19: 0, 15: 1, 20: 4, 14: 5, 16: 6, 17: 7, 21: 8, 18: 12}[command]
        snapshot = protocol._v21_settings
        assert snapshot is not None
        expected = argument & 0xFF
        if command in (15, 19) and snapshot[index] in (128, 129):
            expected = 128 + int(bool(argument))
        return snapshot[index] == expected

    async def _send_v21_time_sync(self, now: datetime) -> bool:
        """Send the APK-defined FEAA 03/01 time-settings write."""
        if not isinstance(self._protocol, ProtocolCBFF):
            return False
        async with self._feaa_command_lock:
            if self._protocol.v21_mode and not self._v21_handshake_authenticated:
                return False
            packet = self._protocol.build_v21_time_sync(now)
            if packet is None:
                self._logger.warning("Sunster V2.1 time sync skipped: no status settings available")
                return False
            self._notification_data = None  # type: ignore[assignment]
            await self._write_gatt(packet)
            for _ in range(100):
                await asyncio.sleep(0.05)
                if self._notification_data:
                    if self._protocol.is_v21_settings_response(self._notification_data):
                        return True
                    self._notification_data = None  # type: ignore[assignment]
        return False

    async def _send_command_unlocked(
        self, command: int, argument: int, timeout: float = 5.0, max_retries: int = 1
    ) -> bool:
        """Send command to heater with retry logic (@Xev optimizations, issue #34).

        Args:
            command: Command code (1=status, 2=mode, 3=on/off, 4=level/temp, etc.)
            argument: Command argument
            timeout: Timeout in seconds for waiting response (per attempt)
            max_retries: Maximum number of retry attempts (default 1 = no retry)

        For Hcalory MVP2:
            - Timeout reduced to 0.5s (from 5s) per @Xev analysis
            - Retry 2-3 times if no response
            - Android app completes commands in ~1.5s total
        """
        if self._stopping or getattr(self, "_blf_candidate", False):
            return False
        # Optimize timeout and retries for Hcalory (@Xev: 5s too slow)
        if self._protocol_mode == 7:
            timeout = 0.5  # seconds (@Xev: app completes in ~1.5s, 0.5s per attempt)
            if command in (9, 18, 22):
                max_retries = 1  # A relative command cannot safely be replayed.
            elif max_retries == 1:  # If caller didn't specify, use default for Hcalory
                max_retries = 3  # Retry up to 3 times for stability
        if not self._client or not self._client.is_connected:
            self._logger.info(
                "Cannot send command: heater not connected. The integration will attempt to reconnect automatically."
            )
            return False

        if not self._characteristic:
            self._logger.error("Cannot send command: BLE characteristic not found. Try reloading the integration.")
            return False

        if self._protocol_mode == PROTOCOL_MODE_FDIK:
            return await self._send_fdik_command(command, argument)
        if self._protocol_mode == 8:
            return await self._send_heatgenie_command(command, argument, timeout)

        if self.is_dz06_neo:
            if command == 1:
                settings = self._neo_status_poll_settings()
                if settings is None:
                    return False
                packet = self._neo_packet(0x00, *settings)
                self._neo_poll_reply = None
                self._notification_data = None  # type: ignore[assignment]
                try:
                    await self._write_gatt(packet)
                except Exception as err:
                    self._logger.warning("DZ06 Neo status poll failed: %s", err)
                    return False
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    await asyncio.sleep(0.1)
                    if self._neo_poll_reply is not None:
                        self._notification_data = self._neo_poll_reply
                    if (
                        self._notification_data
                        and len(self._notification_data) == 39
                        and self._notification_data[:2] == bytearray((0x5A, 0x25))
                    ):
                        return True
                    if self._notification_data:
                        self._notification_data = None  # type: ignore[assignment]
                return False
            self._logger.warning("DZ06 Neo safety: blocking unimplemented legacy command cmd=%d", command)
            return False

        # For Hcalory MVP2: send password handshake if not yet done
        if (
            self._protocol
            and hasattr(self._protocol, "needs_password_handshake")
            and self._protocol.needs_password_handshake
        ):
            # Use optimized handshake with retry (@Xev: 0.3s timeout, 3 retries)
            auth_success = await self._async_password_handshake(max_retries=3)

            if not auth_success:
                self._logger.warning("MVP2 command refused: password authentication failed")
                return False

        status_mode = (
            self._protocol_mode
            if command == 1 and (self.release_between_polls or getattr(self, "_configuration_probe", False))
            else 0
        )

        # Retry loop for command sending (@Xev: retry on timeout)
        for attempt in range(1, max_retries + 1):
            if (
                isinstance(self._protocol, ProtocolCBFF)
                and self._protocol.v21_mode
                and not self._v21_handshake_authenticated
            ):
                self._queue_v21_handshake(self._protocol)
                try:
                    await self._wait_for_v21_handshake()
                except BleakError as err:
                    self._logger.warning("%s", err)
                    return False
            # Build protocol-aware command packet
            try:
                packet = self._build_command_packet(command, argument)
            except ValueError as err:
                self._logger.warning("Command unavailable: %s", err)
                return False

            if max_retries > 1:
                self._logger.info(
                    "📤 Sending command (attempt %d/%d): %s (cmd=%d, arg=%d, protocol=%d, timeout=%.1fs)",
                    attempt,
                    max_retries,
                    self._packet_for_log(packet),
                    command,
                    argument,
                    self._protocol_mode,
                    timeout,
                )
            else:
                self._logger.info(
                    "📤 Sending command: %s (cmd=%d, arg=%d, protocol=%d, len=%d)",
                    self._packet_for_log(packet),
                    command,
                    argument,
                    self._protocol_mode,
                    len(packet),
                )

            try:
                self._notification_data = None  # type: ignore[assignment]

                await self._write_gatt(packet)

                # For protocols that need it (e.g. ABBA), send a follow-up status request
                if self._protocol and self._protocol.needs_post_status and command != 1:
                    await asyncio.sleep(0.5)
                    status_packet = self._build_command_packet(1)
                    await self._write_gatt(status_packet)
                    self._logger.debug("%s: Sent follow-up status request", self._protocol.name)

                # Wait for notification with configurable timeout
                # Hcalory: 0.5s per @Xev, others: 5s default
                iterations = int(timeout / 0.05)  # Check every 50ms for faster response detection
                for i in range(iterations):
                    await asyncio.sleep(0.05)
                    if self._notification_data:
                        if status_mode in (1, 2, 3, 4):
                            reply = self._notification_data
                            encrypted = status_mode in (2, 4)
                            if encrypted and len(reply) == 48:
                                reply = _decrypt_data(reply)
                            header = b"\xaa\x55" if status_mode in (1, 2) else b"\xaa\x66"
                            lengths = (48,) if encrypted else (18, 20) if status_mode == 1 else (20,)
                            # Some controllers echo the status request opcode
                            # (1); others report it with opcode 0.
                            if len(reply) not in lengths or reply[:2] != header or reply[2] not in (0, 1):
                                self._notification_data = None  # type: ignore[assignment]
                                continue
                        if (
                            self._protocol_mode == 5
                            and command in (0, 1, 3)
                            and (
                                len(self._notification_data) < 21 or self._notification_data[:4] != b"\xab\xba\x11\xcc"
                            )
                        ):
                            self._notification_data = None  # type: ignore[assignment]
                            continue
                        if command not in (0, 1) and self._protocol_mode in (1, 2, 3, 4):
                            reply = self._notification_data
                            if self._protocol_mode in (2, 4) and len(reply) == 48:
                                reply = _decrypt_data(reply)
                            if (
                                len(reply) < 3
                                or reply[2] != command
                                or not self._aa_reply_confirms_value(reply, command, argument)
                            ):
                                self._notification_data = None  # type: ignore[assignment]
                                continue
                        if self._protocol_mode == 6 and isinstance(self._protocol, ProtocolCBFF):
                            reply = self._notification_data
                            if command == 2 and argument in (RUNNING_MODE_VENTILATION, RUNNING_MODE_MAX_HEAT):
                                matched = self._protocol.reports_run_mode(reply, argument)
                            else:
                                matched = self._protocol.matches_response(reply, command)
                            if not matched:
                                self._logger.debug(
                                    "Ignoring FEAA notification that does not confirm command %d", command
                                )
                                self._notification_data = None  # type: ignore[assignment]
                                continue
                        if self._protocol_mode == 7 and command in (9, 18, 22):
                            key = "high_altitude" if command == 9 else "auto_start_stop"
                            if self.data.get(key) != argument:
                                self._notification_data = None  # type: ignore[assignment]
                                continue
                        if self._protocol_mode == 5 and command == 3:
                            running = self.data.get("running_state")
                            cooling = self.data.get("running_step") == RUNNING_STEP_COOLDOWN
                            if (
                                self._notification_data[4] not in ABBA_STATUS_MAP
                                or (argument and (running != 1 or cooling))
                                or (not argument and running != 0 and not cooling)
                            ):
                                self._notification_data = None  # type: ignore[assignment]
                                continue
                        if (
                            self._protocol_mode == 5
                            and command == 2
                            and self.data.get("running_mode") != (argument if argument in (2, 3) else 1)
                        ):
                            self._logger.debug(
                                "ABBA mode %d not confirmed; controller still reports %s",
                                argument,
                                self.data.get("running_mode"),
                            )
                            self._notification_data = None  # type: ignore[assignment]
                            continue
                        self._logger.info(
                            "✅ Received response after %.2fs (protocol=%d%s)",
                            i * 0.05,
                            self._protocol_mode,
                            f", attempt {attempt}/{max_retries}" if max_retries > 1 else "",
                        )
                        return True

                # No response received - retry or fail
                if attempt < max_retries:
                    self._logger.warning(
                        "⚠️ No response after %.1fs, retrying (%d/%d)...", timeout, attempt, max_retries
                    )
                    await asyncio.sleep(0.1)  # Brief pause before retry
                else:
                    self._logger.info("No response received after %.1fs (%d attempts total)", timeout, max_retries)
                    return False

            except Exception as err:
                if attempt < max_retries:
                    self._logger.warning(
                        "⚠️ Error sending command (attempt %d/%d): %s - Retrying...", attempt, max_retries, err
                    )
                    await asyncio.sleep(0.1)  # Brief pause before retry
                else:
                    self._logger.error("❌ Error sending command after %d attempts: %s", max_retries, err)
                    # On write error, the connection might be dead
                    await self._cleanup_connection()
                    return False

        # Should not reach here, but just in case
        return False

    @property
    def burnoff_enabled(self) -> bool:
        """Return whether automatic burn-off (in-run and dirty Off) is enabled."""
        return bool(self._entry.data.get(CONF_BURNOFF_ENABLED, DEFAULT_BURNOFF_ENABLED))

    @property
    def burnoff_duration_minutes(self) -> int:
        """Return configured burn-off duration in minutes."""
        try:
            value = int(self._entry.data.get(CONF_BURNOFF_DURATION, DEFAULT_BURNOFF_DURATION))
        except (TypeError, ValueError):
            value = DEFAULT_BURNOFF_DURATION
        return max(MIN_BURNOFF_DURATION, min(MAX_BURNOFF_DURATION, value))

    @property
    def burnoff_after_cycles(self) -> int:
        """Return in-run burn-off cycle threshold (0 = disabled)."""
        try:
            value = int(self._entry.data.get(CONF_BURNOFF_AFTER_CYCLES, DEFAULT_BURNOFF_AFTER_CYCLES))
        except (TypeError, ValueError):
            value = DEFAULT_BURNOFF_AFTER_CYCLES
        return max(MIN_BURNOFF_AFTER_CYCLES, min(MAX_BURNOFF_AFTER_CYCLES, value))

    @property
    def burnoff_after_hours(self) -> int:
        """Return in-run burn-off hours threshold (0 = disabled)."""
        try:
            value = int(self._entry.data.get(CONF_BURNOFF_AFTER_HOURS, DEFAULT_BURNOFF_AFTER_HOURS))
        except (TypeError, ValueError):
            value = DEFAULT_BURNOFF_AFTER_HOURS
        return max(MIN_BURNOFF_AFTER_HOURS, min(MAX_BURNOFF_AFTER_HOURS, value))

    @property
    def burnoff_active(self) -> bool:
        """Return whether a burn-off cycle is currently running or restoring."""
        return self._burnoff.active

    @property
    def burnoff_pending(self) -> bool:
        """Return whether in-run burn-off will start on the next RUNNING step."""
        return self._burnoff.pending

    @property
    def burnoff_remaining_seconds(self) -> int | None:
        """Return remaining burn-off time in seconds, or None if inactive."""
        return self._burnoff.remaining_seconds

    @property
    def burnoff_cycles_since(self) -> int:
        """Return controller heat cycles since the last successful burn-off."""
        return self._burnoff.accumulator.cycles

    @property
    def burnoff_hours_since(self) -> float:
        """Return RUNNING hours since the last successful burn-off."""
        return self._burnoff.hours_since

    @ble_transaction
    async def async_set_burnoff_enabled(self, enabled: bool) -> None:
        """Enable or disable automatic burn-off (in-run and dirty Off)."""
        new_data = {**self._entry.data, CONF_BURNOFF_ENABLED: bool(enabled)}
        self.hass.config_entries.async_update_entry(self._entry, data=new_data)
        if not enabled:
            await self._burnoff.disable()
        self.async_set_updated_data(self.data)

    async def async_set_burnoff_duration(self, minutes: int) -> None:
        """Set burn-off duration in minutes.

        Changing duration during an active cycle does not reset the current timer.
        """
        try:
            value = int(minutes)
        except (TypeError, ValueError):
            value = DEFAULT_BURNOFF_DURATION
        value = max(MIN_BURNOFF_DURATION, min(MAX_BURNOFF_DURATION, value))
        new_data = {**self._entry.data, CONF_BURNOFF_DURATION: value}
        self.hass.config_entries.async_update_entry(self._entry, data=new_data)
        self.async_set_updated_data(self.data)

    async def async_set_burnoff_after_cycles(self, cycles: int) -> None:
        """Set the in-run burn-off cycle threshold (0 disables)."""
        try:
            value = int(cycles)
        except (TypeError, ValueError):
            value = DEFAULT_BURNOFF_AFTER_CYCLES
        value = max(MIN_BURNOFF_AFTER_CYCLES, min(MAX_BURNOFF_AFTER_CYCLES, value))
        new_data = {**self._entry.data, CONF_BURNOFF_AFTER_CYCLES: value}
        self.hass.config_entries.async_update_entry(self._entry, data=new_data)
        self.async_set_updated_data(self.data)
        self._burnoff.maybe_start_in_run()

    async def async_set_burnoff_after_hours(self, hours: int) -> None:
        """Set the in-run burn-off hours threshold (0 disables)."""
        try:
            value = int(hours)
        except (TypeError, ValueError):
            value = DEFAULT_BURNOFF_AFTER_HOURS
        value = max(MIN_BURNOFF_AFTER_HOURS, min(MAX_BURNOFF_AFTER_HOURS, value))
        new_data = {**self._entry.data, CONF_BURNOFF_AFTER_HOURS: value}
        self.hass.config_entries.async_update_entry(self._entry, data=new_data)
        self.async_set_updated_data(self.data)
        self._burnoff.maybe_start_in_run()

    def burnoff_protocol_snapshot(self) -> dict[str, int]:
        """Return protocol state needed to restore a burn-off snapshot."""
        snapshot: dict[str, int] = {}
        if self._protocol_mode == 8:
            raw_mode = self.data.get("heatgenie_run_mode")
            if raw_mode in (0, 1, 2):
                snapshot["heatgenie_run_mode"] = raw_mode
        if self.is_dz06_neo:
            settings = self._neo_control_settings()
            if settings is not None:
                run_type, target, altitude = settings
                maximum = self.data.get("neo_max_target")
                if maximum is None:
                    return snapshot
                try:
                    maximum = int(maximum)
                except (TypeError, ValueError):
                    return snapshot
                snapshot.update(
                    {
                        "neo_max_target": maximum,
                        "neo_run_type": run_type,
                        "neo_target": target,
                        "neo_altitude": altitude,
                    }
                )
        return snapshot

    @ble_transaction
    async def async_apply_burnoff_max_power(self, cycle: Any) -> bool:
        """Apply the app-backed maximum-power operation for this protocol."""
        if self._protocol_mode == 8:
            # HeatGenie's DB0_DN_SHORT_PARA uses raw mode 1 for manual heating.
            mode_ok = bool(await self._send_command(2, 1))
            return bool(await self.async_set_level(MAX_LEVEL)) and mode_ok

        if self.is_dz06_neo:
            snapshot = cycle.saved_protocol_state or {}
            try:
                int(snapshot["neo_run_type"])
                int(snapshot["neo_target"])
                altitude = int(snapshot["neo_altitude"])
                maximum = int(snapshot["neo_max_target"])
            except (KeyError, TypeError, ValueError):
                self._logger.warning("DZ06 Neo burn-off requires a restorable status snapshot")
                return False
            # The app uses opcode 0x51, run type 1, at its configured upper target.
            return await self._async_set_dz06_neo_control(1, maximum, altitude)

        mode_ok = True
        if self.data.get("running_mode") != RUNNING_MODE_LEVEL:
            mode_ok = bool(await self.async_set_mode(RUNNING_MODE_LEVEL))
        if self._protocol_mode == 5 and not mode_ok:
            return False
        max_level = heater_max_level(self._protocol_mode, self.data)
        return bool(await self.async_set_level(max_level)) and mode_ok

    @ble_transaction
    async def async_restore_burnoff_snapshot(self, cycle: Any) -> bool:
        """Restore the app-native mode and target captured before burn-off."""
        mode = cycle.saved_mode
        if mode is None:
            return True

        snapshot = cycle.saved_protocol_state or {}
        if self.is_dz06_neo:
            try:
                return await self._async_set_dz06_neo_control(
                    int(snapshot["neo_run_type"]),
                    int(snapshot["neo_target"]),
                    int(snapshot["neo_altitude"]),
                )
            except (KeyError, TypeError, ValueError):
                self._logger.warning("DZ06 Neo burn-off snapshot is incomplete")
                return False

        if self._protocol_mode == 8:
            raw_mode = snapshot.get("heatgenie_run_mode")
            if raw_mode not in (0, 1, 2):
                self._logger.warning("HeatGenie burn-off snapshot is missing raw mode")
                return False
            mode_ok = bool(await self._send_command(2, raw_mode))
            if raw_mode == 1 and cycle.saved_level is not None:
                return bool(await self.async_set_level(int(cycle.saved_level))) and mode_ok
            if raw_mode == 0 and cycle.saved_temp is not None:
                return bool(await self.async_set_temperature(float(cycle.saved_temp))) and mode_ok
            return mode_ok

        mode_ok = bool(await self.async_set_mode(int(mode)))
        if self._protocol_mode == 5 and not mode_ok:
            return False
        if mode == RUNNING_MODE_LEVEL and cycle.saved_level is not None:
            return bool(await self.async_set_level(int(cycle.saved_level))) and mode_ok
        if mode == RUNNING_MODE_TEMPERATURE and cycle.saved_temp is not None:
            return bool(await self.async_set_temperature(float(cycle.saved_temp))) and mode_ok
        return mode_ok

    async def _refresh_after_control_command(self) -> None:
        """Refresh after a control write unless the controller reports automatically."""
        if self._protocol_mode == 8:
            self._logger.debug("HeatGenie: waiting for the controller's automatic status report")
            return
        await self.async_request_refresh()

    def _abba_power_confirmed(self, enabled: bool) -> bool:
        """Return whether parsed ABBA telemetry matches the requested power target."""
        if self._protocol_mode != 5:
            return False
        running = self.data.get("running_state")
        cooling = self.data.get("running_step") == RUNNING_STEP_COOLDOWN
        if enabled:
            return running == 1 and not cooling
        return running == 0 or cooling

    async def _confirm_abba_power_read_only(self, enabled: bool) -> bool:
        """Poll ABBA status after a toggle without resending the relative power command (#236)."""
        for attempt in range(4):
            if attempt:
                await asyncio.sleep(1.0)
            if self._protocol_mode != 5:
                return False
            if not self._client or not self._client.is_connected:
                return False
            if not await self._send_command_unlocked(1, 0, timeout=2.0):
                continue
            if self._abba_power_confirmed(enabled):
                self._logger.info(
                    "ABBA power %s confirmed on delayed status (read %d/4)",
                    "on" if enabled else "off",
                    attempt + 1,
                )
                return True
        return False

    async def _set_abba_power(self, enabled: bool) -> bool:
        """Serialize the status read and toggle used to satisfy a power request."""
        async with self._command_lock:
            if not await self._send_command_unlocked(1, 0) or self._protocol_mode != 5:
                return False
            reply = self._notification_data
            if reply is None or len(reply) < 5 or reply[4] not in ABBA_STATUS_MAP:
                return False
            running = self.data.get("running_state")
            if self.data.get("running_step") == RUNNING_STEP_COOLDOWN:
                return not enabled
            if running not in (0, 1):
                return False
            if running == int(enabled):
                return True
            if not enabled:
                self._burnoff.ha_power_off = True
            if await self._send_command_unlocked(3, int(enabled)):
                return True
            if await self._confirm_abba_power_read_only(enabled):
                return True
            if not enabled:
                self._burnoff.ha_power_off = False
            return False

    async def _confirm_aa_standby(self) -> bool:
        """Use a new AirHeaterBLE status frame to confirm an already-off heater."""
        mode = self._protocol_mode
        if (
            mode not in (1, 2, 3, 4)
            or self.data.get("running_state") != 0
            or self.data.get("running_step") != RUNNING_STEP_STANDBY
            or not await self._send_command(1, 0)
            or self._protocol_mode != mode
        ):
            return False
        reply = self._notification_data
        if reply is None:
            return False
        # AirHeaterBLE 2.2.000 Jc dispatches plain and XOR AA55/AA66.
        # Kc/Yc read power from byte 3 and the running step from byte 5.
        encrypted = mode in (2, 4)
        lengths = {1: (18, 20), 2: (48,), 3: (20,), 4: (48,)}
        if len(reply) not in lengths[mode]:
            return False
        status = _decrypt_data(reply) if encrypted else reply
        header = b"\xaa\x55" if mode in (1, 2) else b"\xaa\x66"
        return status[:2] == header and status[2] in (0, 1) and status[3] == 0 and status[5] == RUNNING_STEP_STANDBY

    async def _confirm_native_standby(self) -> bool:
        """Check precisely defined native idle states before sending Off."""
        if self.data.get("running_state") != 0 or self.data.get("running_step") != RUNNING_STEP_STANDBY:
            return False
        mode = self._protocol_mode
        neo = self.is_dz06_neo
        if mode == 8:
            # HeatGenie 1.1.1 reports idle in F2 register 0; button ACKs
            # can signal the event too, but never advance the F2 timestamp.
            previous = self._heatgenie_last_status_at
            self._heatgenie_status_event.clear()
            return (
                await self._wait_for_heatgenie_status(3)
                and self._heatgenie_last_status_at > previous
                and self.data.get("heatgenie_raw_state") == 0
            )
        if not neo and mode not in (6, 7):
            return False
        if not await self._send_command(1, 0) or self._protocol_mode != mode:
            return False
        reply = self._notification_data
        if reply is None:
            return False
        if neo:
            # Neo/Warm Drive: distinguish raw idle from cooldown and
            # firmware-dependent states that share the UI's Standby label.
            return len(reply) == 39 and reply[:2] == bytes((0x5A, 0x25)) and reply[3] == 0
        if mode == 6:
            return isinstance(self._protocol, ProtocolCBFF) and self._protocol.reports_powered_off(reply)
        # Hcalory 3.3.1 q2/h.D: DPID03, status and step must both be zero.
        return len(reply) >= 38 and reply[8] == 0x03 and reply[20] == 0 and sum(reply[8:-1]) & 0xFF == reply[-1]

    @ble_transaction
    async def _power_off(self) -> bool:
        """Send the real power-off command and return its result."""
        if self.fuel_priming_mode:
            return await self.async_set_fuel_priming(start=False)
        if await self._confirm_native_standby():
            return True
        if self.is_dz06_neo:
            self._burnoff.ha_power_off = True
            success = await self._send_dz06_neo_power(False)
        elif self._protocol_mode == 5:
            success = await self._set_abba_power(False)
        else:
            if await self._confirm_aa_standby():
                return True
            self._burnoff.ha_power_off = True
            success = await self._send_command(3, 0)

        if success:
            await self._refresh_after_control_command()
        else:
            self._burnoff.ha_power_off = False
        return success

    @ble_transaction
    async def async_start_burnoff(self, *, shutdown_after: bool = True) -> None:
        """Run at max power, optionally shutting down when the timer expires.

        Snapshots the current running mode and setpoint so they can be restored
        before power-off (or when burn-off is cancelled).
        """
        if self._protocol_mode == 5 and not self.is_dz06_neo:
            if not await self._send_command(1, 0):
                return
            if self.data.get("running_state") == 0 or self.data.get("running_step") == RUNNING_STEP_COOLDOWN:
                return
        if self._protocol_mode != PROTOCOL_MODE_FDIK:
            await self._burnoff.start(shutdown_after=shutdown_after)

    async def async_run_burnoff(self) -> None:
        """Run a max-power burn-off without shutting down afterwards."""
        await self.async_start_burnoff(shutdown_after=False)

    async def async_power_off_now(self) -> None:
        """Skip burn-off and power off immediately."""
        await self.async_turn_off(immediate=True)

    @ble_transaction
    async def _send_dz06_neo_power(self, turn_on: bool) -> bool:
        """Send and confirm a captured Neo ON/OFF command."""
        if not self.is_dz06_neo:
            return False
        settings = self._neo_control_settings()
        if settings is None:
            return False
        run_type, target, altitude = settings
        self._notification_data = None  # type: ignore[assignment]
        try:
            await self._write_gatt(self._neo_packet(0x5A if turn_on else 0x5C, run_type, target, altitude))
        except Exception as err:
            self._logger.warning("DZ06 Neo power write failed: %s", err)
            return False
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            await asyncio.sleep(0.1)
            response = self._notification_data
            if response is None:
                continue
            if len(response) == 39 and response[:2] == bytearray((0x5A, 0x25)):
                raw_state = response[3]
                powered_states = (
                    (1, 2, 3, 4, 5, 170, 171) if self.is_warm_drive_controller else (1, 2, 3, 4, 5, 160, 171)
                )
                off_states = (0, 6, 7, 8, 160) if self.is_warm_drive_controller else (0, 6, 7, 8)
                if raw_state in powered_states:
                    return turn_on
                if raw_state in off_states:
                    return not turn_on
                return False
            self._notification_data = None  # type: ignore[assignment]
        return False

    @ble_transaction
    async def async_turn_on(self) -> bool:
        """Turn heater on."""
        if self._protocol_mode == PROTOCOL_MODE_FDIK:
            return await self.async_fdik_control(3, 1)
        if self._protocol_mode == 9:
            success = await self._async_write_cronus_record("power", bytes((1, 1)))
            if success:
                await self.async_request_refresh()
            return success
        if self.is_dz06_neo:
            await self._burnoff.cancel(restore=False)
            success = await self._send_dz06_neo_power(True)
            if success:
                await self.async_request_refresh()
            return success
        await self._burnoff.cancel(restore=True)
        if self._protocol_mode == 5:
            success = await self._set_abba_power(True)
        else:
            success = await self._send_command(3, 1)
        if success:
            await self._refresh_after_control_command()
        return success

    @ble_transaction
    async def async_turn_off(self, *, immediate: bool = False) -> bool:
        """Turn heater off.

        By default, when burn-off is enabled, this switches to max power for the
        configured duration, restores the previous heating mode, then sends the
        real power-off command. Pass immediate=True to skip burn-off.
        """
        if self._protocol_mode == PROTOCOL_MODE_FDIK:
            return await self.async_fdik_control(3, 0)
        if self._protocol_mode == 9:
            if await self._confirm_cronus_standby():
                return True
            success = await self._async_write_cronus_record("power", bytes((1, 0)))
            if success:
                await self.async_request_refresh()
            return success
        if immediate:
            # Power Off Now: skip burn-off now and do not pending on the Off edge.
            self._burnoff.skip_pending_on_off = True
            await self._burnoff.cancel(restore=True)
            if self._protocol_mode == 5 or not self._burnoff.ecu_shutdown_observed():
                return await self._power_off()
            return True

        if self._burnoff.active:
            if self._burnoff.cycle.phase == BurnoffPhase.RESTORING and self._burnoff.cycle.shutdown_after:
                if self.data.get("running_state") is not None:
                    await self._burnoff.try_snapshot_write()
                return True
            if self._burnoff.cycle.phase == BurnoffPhase.RESTORING or self._burnoff.ecu_shutdown_observed():
                # Restore only; sending Off while cooling can ABBA-toggle back on.
                await self._burnoff.cancel(restore=True)
                return True
            # Second Off during a live cycle: skip remaining time and power off.
            return await self.async_turn_off(immediate=True)

        if self._burnoff.should_run_before_shutdown():
            await self.async_start_burnoff(shutdown_after=True)
            return True

        return await self._power_off()

    def _abba_reported_int(self, key: str) -> int | None:
        """Return an integer setpoint the ABBA controller last reported."""
        value = self.data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return int(value)

    async def _async_read_abba_status(self) -> bool:
        """Request one ABBA status reply instead of assuming a value."""
        return await self._send_command(1, 0)

    @staticmethod
    def _abba_level_from_frame(frame: bytes | bytearray | None) -> int | None:
        """Return byte 6 of a received CC status frame that reports Level mode.

        Reads the frame itself, not ``self.data``: a fault reply (byte 5 =
        0xFF) keeps the previous mode and level in ``self.data``, so cached
        values could otherwise pass for fresh feedback. A level outside
        1..ABBA_MAX_LEVEL (for example 0 while the heater is off, or 255) is
        not used to calculate or confirm a step.
        """
        if frame is None or len(frame) < 21 or bytes(frame[:4]) != b"\xab\xba\x11\xcc":
            return None
        if frame[5] != 0x00:  # 0x00 Level, 0x01 Temperature, 0xFF fault
            return None
        level = frame[6]
        return level if 1 <= level <= ABBA_MAX_LEVEL else None

    def _abba_frame_for_log(self) -> str:
        """Hex of the last received frame, for warnings."""
        frame = self._notification_data
        return frame.hex() if isinstance(frame, (bytes, bytearray)) else "none"

    async def _async_read_abba_level(self) -> int | None:
        """Request status and return the level only from a valid Level-mode reply."""
        if not await self._async_read_abba_status():
            return None
        return self._abba_level_from_frame(self._notification_data)

    async def _async_confirm_abba_level(self, expected: int) -> bool:
        """Confirm one A2/A3 step from status bytes 5 and 6.

        The step's own reply often still shows the old level, so the status is
        read again a limited number of times. A step that stays unconfirmed
        ends the request: sending another step could overshoot if the
        controller applies the first one late.
        """
        if self._abba_level_from_frame(self._notification_data) == expected:
            return True
        for _ in range(ABBA_STEP_STATUS_POLLS):
            await asyncio.sleep(ABBA_STEP_SETTLE_SECONDS)
            if await self._async_read_abba_level() == expected:
                return True
        return False

    async def _async_ensure_abba_mode(self, mode: int) -> bool:
        """Select Level or Temperature mode with AC/AD and confirm it from status."""
        if self.data.get("running_mode") == mode:
            return True
        self._logger.info("ABBA: switching running mode %s -> %d", self.data.get("running_mode"), mode)
        # _send_command() accepts an ABBA mode write only once status byte 5
        # reports the requested mode.
        if not await self._send_command(2, mode):
            self._logger.warning(
                "ABBA: controller did not confirm running mode %d (reports %s)",
                mode,
                self.data.get("running_mode"),
            )
            return False
        # The controller picks the new setpoint itself (Temperature -> Level
        # chooses a level, Level -> Temperature restores the last target).
        # Give it time before the caller reads that setpoint.
        await asyncio.sleep(ABBA_STEP_SETTLE_SECONDS)
        return True

    async def _async_step_abba_level(self, target: int) -> bool:
        """Move the ABBA level with A2/A3, confirming every step before the next.

        The starting level comes from a fresh Level-mode status reply, never
        from cached data. The request stops at the first step that the
        controller does not confirm, for example at its own level limit.
        """
        try:
            current = await self._async_read_abba_level()
            if current is None:
                self._logger.warning(
                    "ABBA: no valid Level-mode status reply (%s); no step sent",
                    self._abba_frame_for_log(),
                )
                return False
            if current == target:
                self._logger.info("ABBA: level already %d, no step sent", target)
                return True

            self._logger.info("ABBA: stepping level %d -> %d", current, target)
            while current != target:
                direction = 1 if target > current else -1
                expected = current + direction
                if not await self._send_command(5, direction):
                    self._logger.warning("ABBA: level step %+d was not acknowledged", direction)
                    return False
                if not await self._async_confirm_abba_level(expected):
                    self._logger.warning(
                        "ABBA: level step to %d not confirmed (last reply %s); stopping",
                        expected,
                        self._abba_frame_for_log(),
                    )
                    return False
                current = expected
            return True
        finally:
            await self.async_request_refresh()

    async def _read_hcalory_mvp1_level(self, protocol: ProtocolHcalory) -> int | None:
        """Use a validated DPID03 level report from the current command."""
        if not await self._send_command(1, 0) or self._protocol is not protocol or protocol._is_mvp2:
            return None
        frame = self._notification_data
        if frame is None or (status := protocol.parse(frame)) is None:
            return None
        if (
            status.get("running_mode") != RUNNING_MODE_LEVEL
            or status.get("running_step") not in (RUNNING_STEP_IGNITION, RUNNING_STEP_RUNNING)
            or status.get("running_state") != 1
        ):
            return None
        level = frame[22]
        return level if 1 <= level <= HCALORY_MVP1_MAX_LEVEL else None

    async def _set_hcalory_mvp1_level(self, protocol: ProtocolHcalory, target: int) -> bool:
        """Step the MVP1 level with 0E04 and confirm each write before proceeding."""
        target = min(target, HCALORY_MVP1_MAX_LEVEL)
        current = await self._read_hcalory_mvp1_level(protocol)
        if current is None:
            self._logger.warning("Hcalory MVP1: No fresh active Level-mode status")
            return False
        step = 1 if target > current else -1
        # Hcalory 3.3.1 q2/h.w and q2/h.t send 0E04 with 03 and 04.
        packet = protocol._build_hcalory_cmd(0x0E04, bytes(8) + bytes((3 if step > 0 else 4,)))
        try:
            for _ in range(abs(target - current)):
                await self._write_gatt(packet)
                expected = current + step
                for _ in range(3):
                    await asyncio.sleep(0.6)
                    reported = await self._read_hcalory_mvp1_level(protocol)
                    if reported != current:
                        break
                if reported != expected:
                    self._logger.warning("Hcalory MVP1: Level %d not confirmed", expected)
                    return False
                current = expected
        except (BleakError, OSError, TimeoutError) as err:
            self._logger.warning("Hcalory MVP1: Level write failed: %s", err)
            return False
        await self._refresh_after_control_command()
        return True

    @ble_transaction
    async def async_set_level(self, level: int) -> bool:
        """Set heater level (1-10).

        CRITICAL FIX (issue #43, @Xev analysis):
        - Hcalory uses SEPARATE commands: cmd 5 for level, cmd 4 for temperature
        - AAXX protocols use SAME command (cmd 4) for both level and temperature
        """
        if self._protocol_mode == PROTOCOL_MODE_FDIK:
            return False
        if self._protocol_mode == 9:
            if self.data.get("cronus_controller_type") != "air":
                self._logger.warning("Cronus water controllers do not expose an air level")
                return False
            if self.data.get("cronus_mode") != "ventilation":
                self._logger.warning("Cronus air level is available only in ventilation mode")
                return False
            level = max(1, min(4, level))
            if await self._async_write_cronus_record("air_level", bytes((level,))):
                await self.async_request_refresh()
            return True

        if self._burnoff.active and not self._burnoff.cycle.applying:
            self._logger.info("Ignoring level change during burn-off")
            return False

        if self.is_warm_drive_controller:
            if self.data.get("neo_controller_type") != "air":
                self._logger.warning("Warm Drive level control is available only on air controllers")
                return False
            level = max(1, min(10, level))
            settings = self._neo_control_settings()
            if settings is None:
                return False
            _, _, altitude = settings
            # The Warm Drive app has no independent gear command. Its manual
            # 1-10 indicator is a 3°C target ladder: 8, 11, ..., 35°C.
            target = 5 + (level * 3)
            self._logger.info(
                "Warm Drive level request: level=%d target=%d°C altitude=%d",
                level,
                target,
                altitude,
            )
            return await self._async_set_dz06_neo_control(1, target, altitude)

        if self.is_dz06_neo:
            self._logger.warning("DZ06 Neo has no legacy gear command; use the native mode control")
            return False

        max_level = heater_max_level(self._protocol_mode, self.data)
        level = max(1, min(max_level, level))
        if self._protocol_mode == 5:  # ABBA/HeaterCC has only relative A2/A3 steps
            self._logger.info("SET LEVEL REQUEST: level=%d, protocol=5", level)
            if not await self._async_ensure_abba_mode(RUNNING_MODE_LEVEL):
                self._logger.warning("❌ SET LEVEL FAILED: Level mode not confirmed")
                return False
            success = await self._async_step_abba_level(level)
            if success:
                self._logger.info("✅ SET LEVEL SUCCESS: level=%d", level)
            else:
                self._logger.warning("❌ SET LEVEL FAILED: level=%d", level)
            return success

        protocol = self._protocol
        if self._protocol_mode == 7 and isinstance(protocol, ProtocolHcalory) and not protocol._is_mvp2:
            return await self._set_hcalory_mvp1_level(protocol, level)

        # CBFF and Hcalory use SEPARATE commands: cmd 5 for level, cmd 4 for temperature
        # AAXX protocols use SAME command (cmd 4) for both level and temperature
        if self._protocol_mode in (6, 7, 8):  # CBFF or Hcalory
            command = 5
            self._logger.info("SET LEVEL REQUEST: level=%d, protocol=%d (cmd=5)", level, self._protocol_mode)
        else:  # AAXX, ABBA
            command = 4
            self._logger.info("SET LEVEL REQUEST: level=%d, protocol=%d (cmd=4)", level, self._protocol_mode)

        success = await self._send_command(command, level)
        if success:
            await self._refresh_after_control_command()
            self._logger.info("✅ SET LEVEL SUCCESS: level=%d", level)
        else:
            self._logger.warning("❌ SET LEVEL FAILED: level=%d", level)
        return success

    @ble_transaction
    async def async_set_temperature(self, temperature: float) -> bool:
        """Set target temperature in heater's native unit (no conversions).

        Beta.41 fix: Per-protocol temperature limits:
        - Hcalory (mode 7): 0-40°C or 32-104°F
        - AAXX protocols (modes 1-4): 8-36°C
        - Other protocols: 8-36°C (safe default)
        """
        if self._burnoff.active and not self._burnoff.cycle.applying:
            self._logger.info("Ignoring temperature change during burn-off")
            return False

        current_temp = self.data.get("set_temp", "unknown")
        current_mode = self.data.get("running_mode", "unknown")
        if self._protocol_mode == 9:
            if self.data.get("cronus_controller_type") != "air":
                self._logger.warning("Cronus water controllers do not expose an air setpoint")
                return False
            temperature = max(5, min(35, temperature))
            cronus_mode = self.data.get("cronus_mode")
            record_name = None
            if isinstance(cronus_mode, str):
                record_name = {
                    "heating": "air_setpoint",
                    "boost": "air_setpoint_boost",
                    "eco": "air_setpoint_eco",
                }.get(cronus_mode)
            if record_name is None:
                self._logger.warning("Cronus ventilation mode has no temperature setpoint")
                return False
            if await self._async_write_cronus_record(record_name, bytes((round(temperature) + 50,))):
                await self.async_request_refresh()
            return True

        # Per-protocol clamping
        if self._protocol_mode == 8:
            temperature = max(10, min(40, temperature))
            command_temp = (
                int(round(temperature * 9 / 5 + 32)) if self.data.get("temp_unit") == 1 else int(round(temperature))
            )
            unit_str = "°C"
        elif self.is_dz06_neo:
            minimum = self.data.get("neo_min_target")
            maximum = self.data.get("neo_max_target")
            try:
                minimum = int(minimum) if minimum is not None else 8
                maximum = int(maximum) if maximum is not None else 36
            except (TypeError, ValueError):
                return False
            raw_temperature = (temperature - 32) * 5 / 9 if self._heater_uses_fahrenheit else temperature
            command_temp = int(round(max(minimum, min(maximum, raw_temperature))))
            temperature = self._dz06_neo_display_temperature(int(command_temp))
            unit_str = "F" if self._heater_uses_fahrenheit else "C"
        elif self._protocol_mode in (2, 4):
            # Extended AA status telemetry is Celsius. Its display preference affects
            # only setpoint encoding, matching AirHeaterBLE's converttemp().
            temperature = max(8, min(36, temperature))
            command_temp = (
                int(round((temperature * 9 / 5) + 32))
                if self._aa66_uses_fahrenheit_display
                else int(round(temperature))
            )
            unit_str = "°C"
        elif self._heater_uses_fahrenheit:
            if self._protocol_mode == 5:
                minimum, maximum = (round(value * 9 / 5 + 32) for value in ABBA_TEMPERATURE_RANGE_C)
            else:
                minimum, maximum = (32, 104) if self._protocol_mode == 7 else (46, 97)
            temperature = max(minimum, min(maximum, temperature))
            unit_str = "°F"
        elif self._protocol_mode == 5:
            minimum, maximum = ABBA_TEMPERATURE_RANGE_C
            temperature = max(minimum, min(maximum, temperature))
            unit_str = "°C"
        elif self._protocol_mode == 7:
            temperature = max(0, min(40, temperature))
            unit_str = "°C"
        else:
            temperature = max(8, min(36, temperature))
            unit_str = "°C"

        self._logger.debug(
            "SET TEMPERATURE: target=%.1f%s, current=%s, mode=%s, protocol=%d",
            temperature,
            unit_str,
            current_temp,
            current_mode,
            self._protocol_mode,
        )

        # Convert to int for command (protocols expect integer temperatures)
        if not self.is_dz06_neo and self._protocol_mode not in (2, 4, 8):
            command_temp = int(round(temperature))
        if self.is_dz06_neo:
            settings = self._neo_control_settings()
            if settings is None:
                return False
            run_type, _, altitude = settings
            return await self._async_set_dz06_neo_control(run_type, command_temp, altitude)
        if (
            self._protocol_mode == 5
            and self.data.get("running_mode") == RUNNING_MODE_TEMPERATURE
            and self._abba_reported_int("set_temp") == command_temp
        ):
            self._logger.info("ABBA: target already %d%s, no command sent", command_temp, unit_str)
            return True
        success = await self._send_command(4, command_temp)

        if success:
            await self._refresh_after_control_command()
            # Log result after refresh
            new_temp = self.data.get("set_temp", "unknown")
            self._logger.info(
                "🌡️ SET TEMPERATURE RESULT: requested=%.1f%s, heater_reports=%s%s, %s",
                temperature,
                unit_str,
                new_temp,
                unit_str,
                "✅ SUCCESS"
                if isinstance(new_temp, (int, float)) and abs(new_temp - temperature) < 1
                else "❌ MISMATCH",
            )
        else:
            self._logger.warning("🌡️ SET TEMPERATURE FAILED: command not sent successfully")
        return success

    @ble_transaction
    async def async_set_cronus_mode(self, mode_name: str) -> None:
        """Set a controller mode exposed by ThermoConnect."""
        controller_type = self.data.get("cronus_controller_type")
        if self._protocol_mode != 9 or controller_type != "air":
            self._logger.warning("Cronus mode changes require an air controller")
            return
        mode_value = {
            "heating": 0,
            "ventilation": 1,
            "boost": 2,
            "eco": 3,
        }.get(mode_name)
        if mode_value is None:
            raise ValueError(f"Unknown Cronus mode: {mode_name}")
        if await self._async_write_cronus_record(f"{controller_type}_mode", bytes((mode_value,))):
            await self.async_request_refresh()

    @ble_transaction
    async def async_set_mode(self, mode: int) -> bool:
        """Set the controller running mode, including supported special modes.

        Ventilation uses the supported controller-specific fan-only mode.
        """
        if self._protocol_mode == PROTOCOL_MODE_FDIK:
            return await self.async_fdik_control(2, mode)
        if self._burnoff.active and not self._burnoff.cycle.applying:
            self._logger.info("Ignoring mode change during burn-off")
            return False

        if self.is_dz06_neo:
            if mode not in (RUNNING_MODE_LEVEL, RUNNING_MODE_TEMPERATURE):
                self._logger.warning("DZ06 Neo supports only Level and Temperature modes")
                return False
            settings = self._neo_control_settings()
            if settings is None:
                return False
            _, target, altitude = settings
            run_type = 1 if mode == RUNNING_MODE_LEVEL else 2
            return await self._async_set_dz06_neo_control(run_type, target, altitude)

        if mode == RUNNING_MODE_VENTILATION and self._protocol_mode == 8:
            success = await self._send_command(101, 0)
            if success:
                await self._refresh_after_control_command()
            return success

        # Ventilation mode is protocol-specific. ABBA uses its dedicated
        # 0xA4 command; app-capable AA66 controllers use normal set-mode(3).
        if mode == 3:
            if self._protocol_mode == 5:
                running_step = self.data.get("running_step", 0)
                if running_step not in (0, 6):  # STANDBY or VENTILATION
                    self._logger.warning(
                        "Ventilation mode only available when heater is off (current step: %d)", running_step
                    )
                    return False
                self._logger.info("Activating ventilation mode (ABBA 0xA4)")
                success = await self._send_command(101, 0)
                if success:
                    await self.async_request_refresh()
                return success

            if not (self.supports_aa66_ventilation or self.supports_cbff_ventilation):
                self._logger.warning("Ventilation mode is not advertised by this controller")
                return False

            if self._protocol_mode == 6 and self.data.get("running_state") != 1:
                self._logger.info("CBFF ventilation mode selection requires the heater to be on")
                return False

            self._logger.info("Selecting ventilation mode (capability-gated set-mode 3)")
            success = await self._send_command(2, RUNNING_MODE_VENTILATION)
            if success:
                await self._refresh_after_control_command()
            return success

        if mode == AA_MAX_HEAT_MODE and self._protocol_mode in (2, 4):
            if not self.supports_aa_max_heat or self.data.get("running_state") not in (1, 2, 3):
                self._logger.info("Max Heat requires a powered-on encrypted AA board with the capability")
                return False
            success = await self._send_command(2, AA_MAX_HEAT_MODE)
            if success:
                await self._refresh_after_control_command()
            return success

        if mode == RUNNING_MODE_MAX_HEAT:
            if not self.supports_cbff_max_heat or self.data.get("running_state") != RUNNING_STATE_ON:
                self._logger.info("Max Heat requires a supported, powered-on CBFF controller")
                return False
        else:
            mode = max(0, min(2, mode))
        command_mode = mode
        if self._protocol_mode == 8:
            command_mode = {
                RUNNING_MODE_TEMPERATURE: 0,
                RUNNING_MODE_LEVEL: 1,
            }.get(mode)
            if command_mode is None:
                self._logger.warning("HeatGenie does not expose a controller mapping for mode %d", mode)
                return False
        self._logger.info("Setting running mode to %d", mode)
        success = await self._send_command(2, command_mode)
        if success:
            await self._refresh_after_control_command()
        return success

    @ble_transaction
    async def async_set_auto_start_stop(self, enabled: bool) -> bool:
        """Set Automatic Start/Stop mode (cmd 18).

        When enabled in Temperature mode, the heater will completely stop
        when the room temperature reaches 2°C above the target, and restart
        when it drops 2°C below the target.
        """
        if self.data.get("supports_auto_start_stop") is False:
            self._logger.warning("Auto Start/Stop is not supported by this controller")
            return False
        self._logger.info("Setting Auto Start/Stop to %s", "enabled" if enabled else "disabled")
        if self.is_warm_drive_controller:
            if self.data.get("running_mode") != RUNNING_MODE_TEMPERATURE:
                self._logger.warning("Warm Drive Auto Start/Stop is available only in Temperature mode")
                return False
            await self._async_write_warm_drive_config(
                {14: 1 if enabled else 0},
                {"auto_start_stop": enabled},
                "Auto Start/Stop",
            )
            return True
        if (
            self._protocol_mode == 6
            and isinstance(self._protocol, ProtocolCBFF)
            and not self._protocol.supports_auto_start_stop
        ):
            self._logger.warning("FEAA auto start/stop is not supported by this controller")
            return False

        if self._protocol_mode == 7:
            async with self._hcalory_lock():
                if not await self._send_command_unlocked(1, 0):
                    return False
                current = self.data.get("auto_start_stop")
                if current is None or bool(current) == enabled:
                    return True
                success = await self._send_command_unlocked(18, int(enabled))
            if success:
                await self.async_request_refresh()
            return bool(success)

        if self._protocol_mode == 5:
            if self.data.get("auto_start_stop") is None:
                await self.async_request_refresh()
            current = self.data.get("auto_start_stop")
            if current is None:
                self._logger.warning("Auto Start/Stop toggle blocked without a known state")
                return False
            if bool(current) == enabled:
                return True

        # Command 18, arg=1 for enabled, arg=0 for disabled
        success = await self._send_command(18, 1 if enabled else 0)
        if success:
            await self.async_request_refresh()
        return bool(success)

    @ble_transaction
    async def async_set_warm_drive_max_heat(self, enabled: bool) -> None:
        """Set the APK-defined Warm Drive Max Heat configuration flag."""
        if not self.is_warm_drive_controller:
            return
        await self._async_write_warm_drive_config(
            {13: 2 if enabled else 1},
            {"warm_drive_max_heat": enabled},
            "Max Heat",
        )

    @ble_transaction
    async def async_sync_time(self) -> bool:
        """Synchronize time only through a protocol's app-backed command."""
        if not self.supports_time_sync:
            self._logger.debug(
                "Time sync is not supported by protocol mode %d",
                self._protocol_mode,
            )
            return False

        now = dt_util.now()
        verify_aa66 = self._protocol_mode == 4 and self.release_between_polls
        if self.is_dz06_neo:
            # Reissue Warm Drive timestamped startup reads on an explicit sync.
            success = await self._send_dz06_neo_run_settings()
            if success:
                success = await self._send_dz06_neo_configuration()
            if success and self.is_warm_drive_controller:
                await self._send_dz06_neo_board_info()
            if success:
                self._time_synced_this_connection = True
                self._logger.info("DZ06 Neo time sync successful")
            else:
                self._logger.warning("DZ06 Neo time sync failed")
            return success

        if self._protocol_mode == 6:
            success = await self._send_v21_time_sync(now)
            if success:
                self._logger.info("Sunster V2.1 time sync successful")
            else:
                self._logger.warning("Sunster V2.1 time sync failed")
            return success

        if self._protocol_mode == 5:
            # AirHeaterCC uses JavaScript Date.getDay(): Sunday=0 through Saturday=6.
            javascript_weekday = (now.weekday() + 1) % 7
            time_value = self._abba_time_value(now)
            success = await self._send_command(10, time_value)
            self._logger.info(
                "Syncing ABBA time to %02d:%02d:%02d JS weekday=%d",
                now.hour,
                now.minute,
                now.second,
                javascript_weekday,
            )
        elif self._protocol_mode == 7:
            protocol = self._protocol
            if protocol is not None:
                cast(Any, protocol).set_query_timestamp(now)
            try:
                success = await self._send_command(10, 0)
            finally:
                if protocol is not None:
                    cast(Any, protocol).set_query_timestamp(None)
        elif self._protocol_mode == 9:
            utc_now = dt_util.utcnow()
            success = await self._async_write_cronus_record(
                "time",
                bytes(
                    (
                        utc_now.hour,
                        utc_now.minute,
                        utc_now.second,
                        utc_now.day,
                        utc_now.month,
                        utc_now.year % 100,
                    )
                ),
            )
        elif self._protocol_mode == 8:
            time_value = (now.weekday() << 11) | (now.hour << 6) | now.minute
            success = await self._send_command(10, time_value)
            self._logger.info("Syncing HeatGenie time to %02d:%02d DOW=%d", now.hour, now.minute, now.weekday())
        else:
            time_value = 60 * now.hour + now.minute
            self._logger.info("Syncing heater time to %02d:%02d (value=%d)", now.hour, now.minute, time_value)
            success = await self._send_command(10, time_value)

        if success and verify_aa66:
            self._aa66_clock_confirmation = (time_value, True)
            self._logger.info("AA66 clock write acknowledged; waiting for the next status reply")
        elif success:
            self._logger.info(
                "HeatGenie clock write sent; controller clock was not read back"
                if self._protocol_mode == 8
                else "Time sync successful"
            )
        else:
            self._logger.warning("❌ Time sync failed")

        return success

    async def _confirm_aa66_clock(self) -> None:
        """Check the AA66 clock setting on the next status and retry once."""
        pending = self._aa66_clock_confirmation
        reply = self._notification_data
        if pending is None or reply is None or len(reply) != 48:
            return
        status = _decrypt_data(reply)
        if status[:2] != b"\xaa\x66" or status[2] not in (0, 1):
            return
        expected, allow_retry = pending
        # AirHeaterBLE decodes sttime from bytes 19 and 20, big-endian.
        reported = int.from_bytes(status[19:21], "big")
        self._aa66_clock_confirmation = None
        if reported == expected:
            self._logger.info("AA66 clock setting confirmed by a status reply")
            return
        if allow_retry:
            self._logger.warning(
                "AA66 status reported clock setting %d instead of %d; retrying once",
                reported,
                expected,
            )
            try:
                if await self.async_sync_time() and self._aa66_clock_confirmation is not None:
                    self._aa66_clock_confirmation = (self._aa66_clock_confirmation[0], False)
            except Exception as err:
                self._logger.warning("AA66 clock retry failed: %s", err)
        else:
            self._logger.warning(
                "AA66 clock setting did not hold after retry (reported %d, expected %d)",
                reported,
                expected,
            )

    @ble_transaction
    async def async_set_heater_offset(self, offset: int) -> None:
        """Set temperature offset on the heater (cmd 20).

        This sends the offset value directly to the heater's control board.
        The heater will then use this offset for its own temperature readings
        and auto-start/stop logic.

        Both positive and negative offsets are supported via BLE.
        Encoding discovered by @Xev:
        - arg1 (packet[5]) = offset % 256 (value in two's complement)
        - arg2 (packet[6]) = (offset // 256) % 256 (0x00 for positive, 0xff for negative)

        Args:
            offset: Temperature offset in °C (-10 to +10, clamped)
        """
        # Clamp to valid range
        offset = max(MIN_HEATER_OFFSET, min(MAX_HEATER_OFFSET, offset))

        self._logger.info("🌡️ Setting heater temperature offset to %d°C (cmd 20)", offset)

        # Command 20 for temperature offset
        # Pass offset directly - _build_command_packet handles encoding
        success = await self._send_command(20, offset)

        if success:
            self._current_heater_offset = offset
            self.data["heater_offset"] = offset
            self._logger.info("✅ Heater offset set to %d°C", offset)
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ Failed to set heater offset")

    @ble_transaction
    async def async_set_language(self, language: int) -> None:
        """Set voice notification language (cmd 14).

        Args:
            language: Language code for the active family mapping
        """
        self._logger.info("🗣️ Setting language to %d (cmd 14)", language)
        success = await self._send_command(14, language)
        if success:
            if self._protocol_mode != 6:
                self.data["language"] = language
            self._logger.info("✅ Language set to %d", language)
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ Failed to set language")

    @ble_transaction
    async def async_set_temp_unit(self, use_fahrenheit: bool) -> None:
        """Set temperature unit (cmd 15).

        Args:
            use_fahrenheit: True for Fahrenheit, False for Celsius
        """
        value = 1 if use_fahrenheit else 0
        unit_name = "Fahrenheit" if use_fahrenheit else "Celsius"
        self._logger.info("🌡️ Setting temperature unit to %s (cmd 15, value=%d)", unit_name, value)
        success = await self._send_command(15, value)
        if success:
            # Native measurements keep the unit of their last validated frame.
            # AA66's display preference is separate from its Celsius telemetry.
            if self._protocol_mode in (2, 4):
                self._aa66_uses_fahrenheit_display = use_fahrenheit
                self._heater_uses_fahrenheit = False
            self._logger.info("✅ Temperature unit set to %s", unit_name)
            await self._refresh_after_control_command()
        else:
            self._logger.warning("❌ Failed to set temperature unit")

    @ble_transaction
    async def async_set_altitude_unit(self, use_feet: bool) -> None:
        """Set altitude unit (cmd 19).

        Args:
            use_feet: True for Feet, False for Meters
        """
        value = 1 if use_feet else 0
        unit_name = "Feet" if use_feet else "Meters"
        self._logger.info("📏 Setting altitude unit to %s (cmd 19, value=%d)", unit_name, value)
        success = await self._send_command(19, value)
        if success:
            self.data["altitude_unit"] = value
            self._logger.info("✅ Altitude unit set to %s", unit_name)
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ Failed to set altitude unit")

    @ble_transaction
    async def async_set_high_altitude(self, enabled: bool) -> None:
        """Toggle high altitude mode (ABBA-only, cmd 99).

        The ABBA protocol uses a toggle command for high altitude mode.
        """
        if not self._is_abba_device:
            self._logger.warning("High altitude mode is only available for ABBA/HeaterCC devices")
            return
        state_name = "ON" if enabled else "OFF"
        self._logger.info("🏔️ Setting high altitude mode to %s", state_name)
        if self.data.get("high_altitude") is None:
            await self.async_request_refresh()
        current = self.data.get("high_altitude")
        if current is None:
            self._logger.warning("High altitude toggle blocked without a known state")
            return
        if bool(current) == enabled:
            self._logger.info("ABBA: high altitude already %s, no command sent", state_name)
            return
        success = await self._send_command(99, 0)
        if success:
            self.data["high_altitude"] = 1 if enabled else 0
            self._logger.info("✅ High altitude mode set to %s", state_name)
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ Failed to set high altitude mode")

    @ble_transaction
    async def async_set_altitude_mode(self, mode: int) -> None:
        """Set high altitude mode for Hcalory MVP2 (0=Disabled, 1=Mode 1, 2=Mode 2).

        Hcalory has 3 altitude compensation modes instead of binary on/off.
        Per @Xev analysis (issue #34): Uses toggle command cycling through states.

        Cycling state machine: OFF(0) → MODE_1(1) → MODE_2(2) → OFF(0)

        Args:
            mode: Altitude mode (0=Disabled, 1=Mode 1, 2=Mode 2)
        """
        if self._protocol_mode != 7:
            self._logger.warning("High altitude mode selector is only available for Hcalory MVP2 devices")
            return

        target = max(0, min(2, mode))
        async with self._hcalory_lock():
            if not await self._send_command_unlocked(1, 0):
                return
            current = self.data.get("high_altitude")
            if current not in (0, 1, 2):
                return
            for _ in range((target - current) % 3):
                current = (current + 1) % 3
                # The builder sends the same toggle regardless of argument.
                # Pass the expected next state to the response matcher.
                if not await self._send_command_unlocked(9, current):
                    return
        await self.async_request_refresh()

    @ble_transaction
    async def async_set_tank_volume(self, volume_index: int) -> bool:
        """Set tank volume by index (cmd 16).

        The heater uses index-based values, not actual liters:
        0=None, 1=5L, 2=10L, 3=15L, 4=20L, 5=25L, 6=30L, 7=35L, 8=40L, 9=45L, 10=50L

        Args:
            volume_index: Tank volume index (0-10)
        """
        if self.is_warm_drive_controller:
            if not 0 <= volume_index <= 5:
                self._logger.warning("Unsupported Warm Drive tank volume index %d", volume_index)
                return False
            await self._async_write_warm_drive_config(
                {15: volume_index},
                {"tank_volume": volume_index},
                "tank volume",
            )
            return True
        volume_index = max(0, min(10, volume_index))
        self._logger.info("⛽ Setting tank volume to index %d (cmd 16)", volume_index)
        success = await self._send_command(16, volume_index)
        if success:
            self.data["tank_volume"] = volume_index
            self._logger.info("✅ Tank volume set to index %d", volume_index)
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ Failed to set tank volume")

        return bool(success)

    @ble_transaction
    async def async_set_pump_type(self, pump_type: int) -> None:
        """Set oil pump type (cmd 17).

        Pump types: 0=16µl, 1=22µl, 2=28µl, 3=32µl

        Args:
            pump_type: Pump type (0-3)
        """
        pump_type = max(0, min(3, pump_type))
        if self.is_warm_drive_controller:
            await self._async_write_warm_drive_config(
                {16: pump_type},
                {"pump_type": pump_type},
                "pump flow",
            )
            return
        self._logger.info("🔧 Setting pump type to %d (cmd 17)", pump_type)
        success = await self._send_command(17, pump_type)
        if success:
            self.data["pump_type"] = pump_type
            self._logger.info("✅ Pump type set to %d", pump_type)
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ Failed to set pump type")

    @ble_transaction
    async def async_set_backlight(self, level: int) -> None:
        """Write only brightness encodings offered by this controller's app."""
        if level not in backlight_options(self._protocol_mode, self.data.get("backlight")):
            self._logger.warning("Unsupported backlight value: %s", level)
            return
        self._logger.info("Setting backlight to %d (cmd 21)", level)
        success = await self._send_command(21, level)
        if success:
            self.data["backlight"] = level
            self._logger.info("Backlight set to %d", level)
            await self.async_request_refresh()
        else:
            self._logger.warning("Failed to set backlight")

    async def async_set_auto_offset_enabled(self, enabled: bool) -> None:
        """Enable or disable automatic temperature offset adjustment.

        When enabled, the integration will automatically calculate and send
        temperature offset commands to the heater based on an external
        temperature sensor.

        Args:
            enabled: True to enable, False to disable
        """
        self._logger.info("Setting auto offset to %s", "enabled" if enabled else "disabled")
        self.data["auto_offset_enabled"] = enabled

        # Persist the setting immediately
        await self.async_save_data()

        if enabled:
            # Trigger initial calculation
            await self._async_calculate_auto_offset()
        else:
            # Reset heater offset to 0 when disabling
            if self._current_heater_offset != 0:
                self._logger.info("Resetting heater offset to 0")
                await self.async_set_heater_offset(0)

    @ble_transaction
    async def async_set_timer_enabled(self, enabled: bool) -> None:
        """Enable or disable timer (command 13, issue #48).

        Only supported on AA55/AA66 encrypted protocols.

        Args:
            enabled: True to enable timer, False to disable
        """
        if self._protocol_mode not in (2, 4):
            self._logger.warning("Timer not supported on protocol mode %d", self._protocol_mode)
            return

        arg = 1 if enabled else 0
        self._logger.info("Setting timer enabled: %s", enabled)
        success = await self._send_command(13, arg)

        if success:
            await self.async_request_refresh()

    @ble_transaction
    async def async_set_timer_start(self, minutes_from_midnight: int) -> bool:
        """Set timer start time (command 11, issue #48).

        Only supported on AA55/AA66 encrypted protocols.

        Args:
            minutes_from_midnight: Start time in minutes from midnight (0-1439)
        """
        if self._protocol_mode not in (2, 4):
            self._logger.warning("Timer not supported on protocol mode %d", self._protocol_mode)
            return False

        # Clamp to valid range
        minutes = max(0, min(1439, minutes_from_midnight))
        self._logger.info("Setting timer start time: %d minutes from midnight", minutes)
        success = await self._send_command(11, minutes)

        if success:
            await self.async_request_refresh()
        return success

    @ble_transaction
    async def async_set_timer_duration(self, minutes: int) -> bool:
        """Set timer duration (command 12, issue #48).

        Only supported on AA55/AA66 encrypted protocols.

        Args:
            minutes: Duration in minutes (0-65535, 65535 = infinite)
        """
        if self._protocol_mode not in (2, 4):
            self._logger.warning("Timer not supported on protocol mode %d", self._protocol_mode)
            return False

        # Clamp to valid range
        minutes = max(0, min(65535, minutes))
        self._logger.info("Setting timer duration: %d minutes", minutes)
        success = await self._send_command(12, minutes)

        if success:
            await self.async_request_refresh()
        return success

    @ble_transaction
    async def async_send_raw_command(self, command: int, argument: int) -> bool:
        """Send a raw command to the heater for debugging purposes.

        This allows testing different command numbers to discover the correct
        command for various heater functions.

        Args:
            command: Command number (0-255)
            argument: Argument value (-128 to 127, encoded as two's complement)

        Returns:
            True if command was sent successfully
        """
        self._logger.info("🔧 DEBUG: Sending raw command: cmd=%d, arg=%d", command, argument)

        success = await self._send_command(command, argument)

        if success:
            self._logger.info("✅ DEBUG: Raw command sent successfully")
            await self.async_request_refresh()
        else:
            self._logger.warning("❌ DEBUG: Failed to send raw command")

        return success

    def create_background_task(self, coroutine):
        """Own background work so unload cannot leave a writer or reconnect alive."""
        if self._stopping:
            coroutine.close()
            return None
        task = self.hass.async_create_task(coroutine)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def async_shutdown(self) -> None:
        """Shutdown coordinator."""
        self._logger.debug("Shutting down Vevor Heater coordinator")
        self._stopping = True
        await super().async_shutdown()
        tasks = [task for task in self._background_tasks if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background_tasks.clear()

        # Stop the burn-off wait task; in-progress state is already persisted.
        # Also cancel a queued in-run start so it cannot warn after unload.
        await self._burnoff.stop_wait_task()
        await self._burnoff.stop_in_run_start_task()

        # Clean up external sensor listener
        if self._auto_offset_unsub:
            self._auto_offset_unsub()
            self._auto_offset_unsub = None

        async with transaction_context(self, "maintenance"):
            await self._cleanup_blf_or_connection()
