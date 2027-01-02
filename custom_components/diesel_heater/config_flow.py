"""Config flow for Vevor Diesel Heater integration."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from types import MappingProxyType
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector

from . import mxr_protocol as wire
from .blf import BLF_PROTOCOL, CONF_BLF, is_blf_name
from .const import (
    CONF_ADAPTER_RECOVERY,
    CONF_AUTO_OFFSET_MAX,
    CONF_BLUETOOTH_SOURCE,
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
    CONF_PRESET_AWAY_TEMP,
    CONF_PRESET_COMFORT_TEMP,
    CONF_PUMP_DELIVERY,
    CONNECTION_PERSISTENT,
    CONNECTION_RELEASE,
    CRONUS_HEATER_MODEL_OPTIONS,
    DEFAULT_AUTO_OFFSET_MAX,
    DEFAULT_BLUETOOTH_SOURCE,
    DEFAULT_CRONUS_HEATER_MODEL,
    DEFAULT_FORCE_TEMP_UNIT,
    DEFAULT_HCALORY_PIN,
    DEFAULT_NEO_FAN_RPM_FUEL,
    DEFAULT_NEO_PASSWORD,
    DEFAULT_PIN,
    DEFAULT_PRESET_AWAY_TEMP,
    DEFAULT_PRESET_COMFORT_TEMP,
    DOMAIN,
    FORCE_TEMP_UNIT_OPTIONS,
    HCALORY_MVP2_SERVICE_UUID,
    HEATGENIE_SERVICE_UUID,
    MAX_AUTO_OFFSET_MAX,
    MAX_NEO_PASSWORD,
    MAX_PIN,
    MIN_AUTO_OFFSET_MAX,
    MIN_NEO_PASSWORD,
    MIN_PIN,
    PROTOCOL_MODE_FDIK,
    heater_max_level,
)
from .fuel import fuel_rate_for_level, pump_delivery_for_type
from .hcalory import hcalory_variant_from_discovery, is_abba_named_controller

_LOGGER = logging.getLogger(__name__)
HEATGENIE_NAME_PATTERN = re.compile(r"^C1:[0-9A-F]{2}:[0-9A-F]{2}:[0-9A-F]{2}:FE:[0-9A-F]{2}$")


def _is_heatgenie_device(discovery_info: BluetoothServiceInfoBleak) -> bool:
    """Return True only for the HeatGenie identities recognized by its app."""
    service_uuids = {uuid.lower() for uuid in discovery_info.service_uuids}
    if HEATGENIE_SERVICE_UUID.lower() not in service_uuids:
        return False
    name = (discovery_info.name or "").upper()
    return "BOYGU" in name or bool(HEATGENIE_NAME_PATTERN.fullmatch(name))


def _default_pin_for_discovery(discovery_info: BluetoothServiceInfoBleak) -> int:
    """Return the APK-defined default PIN for a discovered controller."""
    service_uuids = {uuid.lower() for uuid in discovery_info.service_uuids}
    if HCALORY_MVP2_SERVICE_UUID.lower() in service_uuids or hcalory_variant_from_discovery(discovery_info) is not None:
        return DEFAULT_HCALORY_PIN
    return DEFAULT_PIN


def _is_warm_drive_device(discovery_info: BluetoothServiceInfoBleak) -> bool:
    """Return whether the device has Warm Drive's exact advertised name."""
    return discovery_info.name == "Air Heater"


def _warm_drive_controller_type(
    discovery_info: BluetoothServiceInfoBleak,
) -> str | None:
    """Return the controller type encoded by Warm Drive's scan record."""
    if not _is_warm_drive_device(discovery_info):
        return None
    for payload in discovery_info.manufacturer_data.values():
        if len(payload) == 14:
            return "air" if payload[2] == 1 else "water"
    return None


HEATER_NAME_PREFIXES = (
    "BAC-",
    "BYD-",
    "HC-",
    "HCALORY",
)


def _is_likely_heater(discovery_info: BluetoothServiceInfoBleak) -> bool:
    """Return True if a BLE advertisement has an app-recognized heater name."""
    if wire.is_tuya_advertisement(discovery_info):
        return wire.identity_from_advertisement(discovery_info) is not None
    raw_name = discovery_info.name or ""
    name = raw_name.upper()
    return (
        is_blf_name(raw_name)
        or _is_heatgenie_device(discovery_info)
        or is_abba_named_controller(raw_name)
        or _is_warm_drive_device(discovery_info)
        or hcalory_variant_from_discovery(discovery_info) is not None
        or any(name.startswith(prefix) for prefix in HEATER_NAME_PREFIXES)
        or "CRONUS" in raw_name
        or (name.startswith("HEATER") and name[6:].isdigit())
    )


class VevorHeaterConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Vevor Diesel Heater."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_devices: dict[str, BluetoothServiceInfoBleak] = {}
        self._selected_credentials: dict[str, Any] = {}

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """Handle the bluetooth discovery step."""
        if not _is_likely_heater(discovery_info):
            _LOGGER.debug(
                "Ignoring Diesel Heater Bluetooth discovery for %s (%s)",
                discovery_info.address,
                discovery_info.name,
            )
            return self.async_abort(reason="not_supported")

        _LOGGER.debug("Discovered Vevor Heater: %s", discovery_info.address)

        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()

        self._discovery_info = discovery_info

        return await self.async_step_confirm()

    async def _validate_credentials(self, data: dict[str, Any]) -> bool:
        """Validate native status on a temporary connection before saving setup."""
        from .coordinator import VevorHeaterCoordinator

        device = bluetooth.async_ble_device_from_address(self.hass, data[CONF_ADDRESS], connectable=True)
        if device is None:
            return False
        entry = config_entries.ConfigEntry(  # type: ignore[call-arg]
            version=1,
            minor_version=1,
            domain=DOMAIN,
            title="Heater setup",
            data=data,
            options={},
            source="user",
            unique_id=device.address,
            discovery_keys=MappingProxyType({}),
            subentries_data=[],
        )
        coordinator = VevorHeaterCoordinator(self.hass, device, entry)
        coordinator._configuration_probe = True
        try:
            async with asyncio.timeout(45):
                await coordinator._ensure_connected_with_timeout()
                return bool(await coordinator._send_command(1, 0))
        except Exception:
            return False
        finally:
            await coordinator.async_shutdown()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm discovery."""
        assert self._discovery_info is not None
        if wire.identity_from_advertisement(self._discovery_info) is not None:
            return await self.async_step_mxr()
        if is_blf_name(self._discovery_info.name):
            name = self._discovery_info.name
            if user_input is not None:
                return self.async_create_entry(
                    title=f"Belief / JP Heater ({name})",
                    data={CONF_ADDRESS: self._discovery_info.address, CONF_BLF: True},
                )
            self._set_confirm_only()
            return self.async_show_form(
                step_id="confirm",
                description_placeholders={"name": name},
            )
        if _is_warm_drive_device(self._discovery_info):
            credential = CONF_NEO_PASSWORD
        elif _is_heatgenie_device(self._discovery_info) or "CRONUS" in (self._discovery_info.name or "").upper():
            credential = None
        else:
            credential = CONF_PIN
        default_pin = self._selected_credentials.get(CONF_PIN, _default_pin_for_discovery(self._discovery_info))
        default_neo_password = self._selected_credentials.get(CONF_NEO_PASSWORD, DEFAULT_NEO_PASSWORD)

        errors = {}
        if user_input is not None:
            data = {CONF_ADDRESS: self._discovery_info.address}
            if credential == CONF_PIN:
                data[CONF_PIN] = user_input.get(CONF_PIN, default_pin)
            elif credential == CONF_NEO_PASSWORD:
                data[CONF_NEO_PASSWORD] = user_input.get(CONF_NEO_PASSWORD, default_neo_password)
            if controller_type := _warm_drive_controller_type(self._discovery_info):
                data[CONF_NEO_CONTROLLER_TYPE] = controller_type
            if variant := hcalory_variant_from_discovery(self._discovery_info):
                data[CONF_HCALORY_VARIANT] = variant.value
            if await self._validate_credentials(data):
                return self.async_create_entry(
                    title=f"Vevor Heater {self._discovery_info.address[-5:].replace(':', '')}",
                    data=data,
                )
            self._selected_credentials = {
                key: value for key, value in data.items() if key in (CONF_PIN, CONF_NEO_PASSWORD)
            }
            default_pin = data.get(CONF_PIN, default_pin)
            default_neo_password = data.get(CONF_NEO_PASSWORD, default_neo_password)
            errors["base"] = "cannot_connect"

        self._set_confirm_only()

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    key: validator
                    for key, validator in {
                        vol.Optional(
                            CONF_PIN,
                            default=default_pin,
                        ): vol.All(
                            vol.Coerce(int),
                            vol.Range(min=MIN_PIN, max=MAX_PIN),
                        ),
                        vol.Optional(
                            CONF_NEO_PASSWORD,
                            default=default_neo_password,
                        ): vol.All(
                            vol.Coerce(int),
                            vol.Range(min=MIN_NEO_PASSWORD, max=MAX_NEO_PASSWORD),
                        ),
                    }.items()
                    if str(key) == credential
                }
            ),
            errors=errors,
            description_placeholders={"name": f"Vevor Heater {self._discovery_info.address[-5:].replace(':', '')}"},
        )

    async def async_step_mxr(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set up a positively identified MaXpeedingRods controller over Bluetooth."""
        from .mxr import CONNECTION_ERRORS, async_enroll

        assert self._discovery_info is not None
        address = self._discovery_info.address
        errors = {}
        if user_input is not None:
            info = (
                bluetooth.async_last_service_info(self.hass, address)
                if getattr(self, "hass", None) is not None
                else None
            )
            identity = wire.identity_from_advertisement(info)
            if identity is None:
                errors["base"] = "mxr_not_in_range"
            else:
                supplied = {key: value.strip() for key, value in user_input.items() if value.strip()}
                if supplied and not {"device_id", "local_key"} <= supplied.keys():
                    errors["base"] = "mxr_credentials"
                else:
                    try:
                        await async_enroll(self.hass, address, identity, supplied)
                    except (ValueError, KeyError):
                        errors["base"] = "mxr_credentials"
                    except CONNECTION_ERRORS as err:
                        _LOGGER.debug("MaXpeedingRods Bluetooth setup failed: %s", err)
                        errors["base"] = "mxr_connect"
                    else:
                        return self.async_create_entry(
                            title=f"MaXpeedingRods Heater {address[-5:].replace(':', '')}",
                            data={CONF_ADDRESS: address, wire.MXR_CONFIG: True},
                        )

        if getattr(self, "context", {}).get("source") == config_entries.SOURCE_BLUETOOTH:
            self._set_confirm_only()
        password = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
        return self.async_show_form(
            step_id="mxr",
            data_schema=vol.Schema(
                {
                    vol.Optional("device_id"): str,
                    vol.Optional("local_key"): password,
                    vol.Optional("sec_key"): password,
                }
            ),
            errors=errors,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the user step to pick discovered device."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address == "manual":
                return await self.async_step_manual()
            await self.async_set_unique_id(address)
            self._abort_if_unique_id_configured()

            if discovery_info := self._discovered_devices.get(address):
                self._discovery_info = discovery_info
                self._selected_credentials = {
                    key: user_input[key] for key in (CONF_PIN, CONF_NEO_PASSWORD) if key in user_input
                }
                return await self.async_step_confirm()

            info = (
                bluetooth.async_last_service_info(self.hass, address)
                if getattr(self, "hass", None) is not None
                else None
            )
            if info is not None and _is_likely_heater(info):
                self._discovery_info = info
                return await self.async_step_confirm()
            return await self.async_step_manual()

        # Get current bluetooth devices
        current_addresses = self._async_current_ids()

        # Scan for Vevor heaters
        discovered = bluetooth.async_discovered_service_info(self.hass)

        discovered = list(discovered)
        discovered = list(discovered)
        _LOGGER.debug("Scanning for Vevor heaters, found %d BLE devices", len(discovered))

        # Add explicit check for known Vevor heater MAC address A4:C1:37:24:B8:64
        for discovery_info in discovered:
            address = discovery_info.address

            # Skip already configured devices
            if address in current_addresses or address in self._discovered_devices:
                continue

            device_name = discovery_info.name or ""
            is_heater_name = _is_likely_heater(discovery_info)

            _LOGGER.debug(
                "Device %s (%s): name_match=%s",
                address,
                device_name,
                is_heater_name,
            )

            if is_heater_name:
                self._discovered_devices[address] = discovery_info
                _LOGGER.info("Found potential Vevor heater: %s (%s)", address, device_name)

        if not self._discovered_devices:
            _LOGGER.warning(
                "No Vevor heaters found. Make sure the heater is powered on and within Bluetooth range. "
                "If using ESPHome Bluetooth Proxy, ensure it has available connection slots (max 3 connections)."
            )
            # Allow manual entry if no devices found
            return await self.async_step_manual()

        # Create selection list
        devices = {
            address: f"{info.name or 'Vevor Heater'} ({address})" for address, info in self._discovered_devices.items()
        }
        devices["manual"] = "Enter a Bluetooth address manually"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(devices),
                }
            ),
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle manual MAC address entry."""
        errors = {}

        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper().replace("-", ":")

            # Validate MAC address format
            if not re.match(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$", address):
                errors[CONF_ADDRESS] = "invalid_mac"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                if any(
                    (entry.data.get(CONF_ADDRESS) or "").replace("-", ":").upper() == address
                    for entry in self._async_current_entries()
                ):
                    return self.async_abort(reason="already_configured")

                if user_input.get(CONF_BLF) is True:
                    return self.async_create_entry(
                        title=f"Belief / JP Heater ({address[-5:].replace(':', '')})",
                        data={CONF_ADDRESS: address, CONF_BLF: True},
                    )

                info = (
                    bluetooth.async_last_service_info(self.hass, address)
                    if getattr(self, "hass", None) is not None
                    else None
                )
                if info is not None and wire.identity_from_advertisement(info) is not None:
                    self._discovery_info = info
                    return await self.async_step_mxr()

                data = {
                    CONF_ADDRESS: address,
                    CONF_PIN: user_input.get(CONF_PIN, DEFAULT_PIN),
                    CONF_NEO_PASSWORD: user_input.get(CONF_NEO_PASSWORD, DEFAULT_NEO_PASSWORD),
                }
                if await self._validate_credentials(data):
                    return self.async_create_entry(title=f"Vevor Heater {address[-5:].replace(':', '')}", data=data)
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    key: validator
                    for key, validator in {
                        vol.Required(CONF_ADDRESS, description="Bluetooth MAC Address (e.g., A4:C1:37:24:B8:64)"): str,
                        vol.Optional(CONF_BLF, default=False): bool,
                        vol.Optional(CONF_PIN, default=DEFAULT_PIN): vol.All(
                            vol.Coerce(int),
                            vol.Range(min=MIN_PIN, max=MAX_PIN),
                        ),
                        vol.Optional(
                            CONF_NEO_PASSWORD,
                            default=DEFAULT_NEO_PASSWORD,
                        ): vol.All(
                            vol.Coerce(int),
                            vol.Range(min=MIN_NEO_PASSWORD, max=MAX_NEO_PASSWORD),
                        ),
                    }.items()
                    if str(key) in (CONF_ADDRESS, CONF_BLF, CONF_PIN, CONF_NEO_PASSWORD)
                }
            ),
            errors=errors,
            description_placeholders={
                "info": "Enter the Bluetooth MAC address of your Vevor heater. "
                "You can find this in your Home Assistant Bluetooth logs or using a BLE scanner app."
            },
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get the options flow for this handler."""
        return VevorHeaterOptionsFlowHandler()


def _validate_fuel_rate(value: Any) -> float:
    """Reject negative/non-finite rates before storing user estimates."""
    try:
        rate = float(value)
    except (TypeError, ValueError, OverflowError) as err:
        raise vol.Invalid("Enter a non-negative litres-per-hour value") from err
    if isinstance(value, bool) or not math.isfinite(rate) or rate < 0:
        raise vol.Invalid("Enter a non-negative litres-per-hour value")
    return rate


def _validate_pump_delivery(value: Any) -> float:
    """Accept positive finite user calibration, including fractional microlitres."""
    result = _validate_fuel_rate(value)
    if result <= 0:
        raise vol.Invalid("Enter a positive pump delivery in microlitres per stroke")
    return result


class VevorHeaterOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for Vevor Heater."""

    def _applicable_options(self) -> set[str]:
        """Use detected transport capabilities, not a configured field's presence."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        mode = getattr(coordinator, "protocol_mode", None)
        if coordinator is None or getattr(coordinator, "protocol_mode", None) is None:
            mode = self.config_entry.data.get("validated_protocol_mode")
            coordinator = None
        if (
            mode in (PROTOCOL_MODE_FDIK, BLF_PROTOCOL)
            or self.config_entry.data.get(CONF_BLF) is True
            or self.config_entry.data.get(wire.MXR_CONFIG) is True
        ):
            return {CONF_CONNECTION_POLICY, CONF_ADAPTER_RECOVERY, CONF_BLUETOOTH_SOURCE}
        # Use a retained validated identity when setup is temporarily unavailable.
        # Stored credential defaults alone do not identify a heater family.
        known = type(mode) is int and mode in range(1, 10)
        neo = (
            getattr(coordinator, "is_dz06_neo", False) is True
            or (coordinator is None and self.config_entry.data.get("validated_neo_transport") is True)
            or (not known and self.config_entry.data.get(CONF_NEO_CONTROLLER_TYPE) in ("air", "water"))
        )
        keys = {CONF_CONNECTION_POLICY, CONF_ADAPTER_RECOVERY, CONF_BLUETOOTH_SOURCE}
        if neo:
            keys.add(CONF_NEO_PASSWORD)
        if not neo and mode in (1, 2, 3, 4, 6, 7):
            keys.add(CONF_PIN)
        if not neo and mode == 9:
            keys.add(CONF_CRONUS_HEATER_MODEL)
        elif neo or known:
            keys.update((CONF_PRESET_AWAY_TEMP, CONF_PRESET_COMFORT_TEMP))
        if not neo and mode in (1, 2, 3, 4, 6):
            keys.update((CONF_EXTERNAL_TEMP_SENSOR, CONF_AUTO_OFFSET_MAX))
        if not neo and mode in (4, 5, 6, 7):
            keys.add(CONF_FORCE_TEMP_UNIT)
        if known and not neo and mode != 9:
            keys.add(CONF_FUEL_RATES)
        # A first setup retry may not yet have a validated family. Still allow
        # the stored connection credentials to be repaired.
        if coordinator is None and not known and not neo:
            if CONF_PIN in self.config_entry.data:
                keys.add(CONF_PIN)
            if CONF_NEO_PASSWORD in self.config_entry.data:
                keys.add(CONF_NEO_PASSWORD)
        if neo:
            keys.update((CONF_NEO_FAN_RPM_FUEL, CONF_PUMP_DELIVERY))
        return keys

    def _fuel_schema(self) -> vol.Schema:
        """Build only the selected heater's supported level inputs."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        mode = getattr(coordinator, "protocol_mode", 0)
        maximum = heater_max_level(mode, getattr(coordinator, "data", {}))
        saved = self.config_entry.data.get(CONF_FUEL_RATES)
        return vol.Schema(
            {
                vol.Optional(f"level_{level}", default=fuel_rate_for_level(level, saved)): vol.All(
                    vol.Coerce(float), vol.Range(min=0)
                )
                for level in range(1, maximum + 1)
            }
        )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        applicable = self._applicable_options()
        if user_input is not None:
            user_input = dict(user_input)
            connection_values = user_input.pop("connection_settings", {})
            user_input.update(
                {
                    key: value
                    for key, value in connection_values.items()
                    if key
                    in {
                        CONF_CONNECTION_POLICY,
                        CONF_PIN,
                        CONF_NEO_PASSWORD,
                        CONF_ADAPTER_RECOVERY,
                        CONF_BLUETOOTH_SOURCE,
                    }
                }
            )
            if CONF_NEO_FAN_RPM_FUEL in applicable:
                fuel_values = user_input.pop(CONF_FUEL_RATES, {})
                if isinstance(fuel_values, dict) and CONF_NEO_FAN_RPM_FUEL in fuel_values:
                    user_input[CONF_NEO_FAN_RPM_FUEL] = bool(fuel_values[CONF_NEO_FAN_RPM_FUEL])
                else:
                    user_input[CONF_NEO_FAN_RPM_FUEL] = self.config_entry.data.get(
                        CONF_NEO_FAN_RPM_FUEL, DEFAULT_NEO_FAN_RPM_FUEL
                    )
                if isinstance(fuel_values, dict) and CONF_PUMP_DELIVERY in fuel_values:
                    user_input[CONF_PUMP_DELIVERY] = fuel_values[CONF_PUMP_DELIVERY]
            user_input = {key: value for key, value in user_input.items() if key in applicable}
            if CONF_PUMP_DELIVERY in user_input:
                try:
                    user_input[CONF_PUMP_DELIVERY] = _validate_pump_delivery(user_input[CONF_PUMP_DELIVERY])
                except vol.Invalid:
                    return self.async_show_form(
                        step_id="init",
                        data_schema=self._options_schema(),
                        errors={CONF_FUEL_RATES: "invalid_pump_delivery"},
                    )
            if CONF_FUEL_RATES in user_input:
                try:
                    raw_rates = user_input[CONF_FUEL_RATES]
                    if isinstance(raw_rates, dict):
                        for value in raw_rates.values():
                            _validate_fuel_rate(value)
                    user_input[CONF_FUEL_RATES] = {
                        key: _validate_fuel_rate(value)
                        for key, value in self._fuel_schema()(user_input[CONF_FUEL_RATES]).items()
                    }
                except vol.Invalid:
                    return self.async_show_form(
                        step_id="init",
                        data_schema=self._options_schema(),
                        errors={CONF_FUEL_RATES: "invalid_fuel_rate"},
                    )
            # Handle clearing of external sensor
            # EntitySelector returns None when cleared, store as empty string
            if CONF_EXTERNAL_TEMP_SENSOR in applicable and (
                CONF_EXTERNAL_TEMP_SENSOR not in user_input or user_input.get(CONF_EXTERNAL_TEMP_SENSOR) is None
            ):
                user_input[CONF_EXTERNAL_TEMP_SENSOR] = ""
                # Also clear auto_offset_max when sensor is cleared
                user_input.pop(CONF_AUTO_OFFSET_MAX, None)

            # Update config entry with new settings
            # Merge with existing data, but remove keys that were cleared
            new_data = {**self.config_entry.data}
            for key, value in user_input.items():
                if value == "" or value is None:
                    new_data.pop(key, None)
                else:
                    new_data[key] = value

            reload_fields = {
                CONF_PIN,
                CONF_NEO_PASSWORD,
                CONF_FORCE_TEMP_UNIT,
                CONF_EXTERNAL_TEMP_SENSOR,
                CONF_CRONUS_HEATER_MODEL,
                CONF_BLUETOOTH_SOURCE,
            }
            reload_needed = any(self.config_entry.data.get(key) != new_data.get(key) for key in reload_fields)
            reload_needed |= self.config_entry.data.get(CONF_CONNECTION_POLICY, CONNECTION_PERSISTENT) != new_data.get(
                CONF_CONNECTION_POLICY, CONNECTION_PERSISTENT
            )
            self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)
            if reload_needed:
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            return self.async_create_entry(title="", data={})

        return self.async_show_form(step_id="init", data_schema=self._options_schema())

    def _bluetooth_source_options(self) -> list[dict[str, str]]:
        """List Auto and the adapters or proxies that currently see this heater."""
        from .bluetooth_source import bluetooth_source_choices

        address = self.config_entry.data.get(CONF_ADDRESS)
        current = self.config_entry.data.get(CONF_BLUETOOTH_SOURCE, DEFAULT_BLUETOOTH_SOURCE)
        return bluetooth_source_choices(getattr(self, "hass", None), address, current)

    def _options_schema(self) -> vol.Schema:
        """Keep advanced fuel estimates collapsed within the existing form."""
        applicable = self._applicable_options()
        # Get current external sensor value (may be empty string or None)
        current_external_sensor = self.config_entry.data.get(CONF_EXTERNAL_TEMP_SENSOR)
        # EntitySelector expects None for empty, not empty string
        if not current_external_sensor:
            current_external_sensor = None

        # Build schema - only show auto_offset_max if external sensor is configured
        schema_dict = {
            vol.Optional(
                CONF_CONNECTION_POLICY,
                default=self.config_entry.data.get(CONF_CONNECTION_POLICY, CONNECTION_PERSISTENT),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[CONNECTION_PERSISTENT, CONNECTION_RELEASE],  # type: ignore[typeddict-item]
                    translation_key=CONF_CONNECTION_POLICY,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_ADAPTER_RECOVERY,
                default=self.config_entry.data.get(CONF_ADAPTER_RECOVERY, True),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_BLUETOOTH_SOURCE,
                default=self.config_entry.data.get(CONF_BLUETOOTH_SOURCE, DEFAULT_BLUETOOTH_SOURCE),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=self._bluetooth_source_options(),  # type: ignore[typeddict-item]
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_PIN, default=self.config_entry.data.get(CONF_PIN, DEFAULT_PIN)): vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_PIN, max=MAX_PIN),
            ),
            vol.Optional(
                CONF_NEO_PASSWORD,
                default=self.config_entry.data.get(CONF_NEO_PASSWORD, DEFAULT_NEO_PASSWORD),
            ): vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_NEO_PASSWORD, max=MAX_NEO_PASSWORD),
            ),
            vol.Optional(
                CONF_PRESET_AWAY_TEMP,
                default=self.config_entry.data.get(CONF_PRESET_AWAY_TEMP, DEFAULT_PRESET_AWAY_TEMP),
            ): vol.All(
                vol.Coerce(int),
                vol.Range(min=8, max=36),
            ),
            vol.Optional(
                CONF_PRESET_COMFORT_TEMP,
                default=self.config_entry.data.get(CONF_PRESET_COMFORT_TEMP, DEFAULT_PRESET_COMFORT_TEMP),
            ): vol.All(
                vol.Coerce(int),
                vol.Range(min=8, max=36),
            ),
            vol.Optional(
                CONF_EXTERNAL_TEMP_SENSOR, description={"suggested_value": current_external_sensor}
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain="sensor",
                    device_class="temperature",
                )
            ),
            vol.Optional(
                CONF_FORCE_TEMP_UNIT,
                default=self.config_entry.data.get(CONF_FORCE_TEMP_UNIT, DEFAULT_FORCE_TEMP_UNIT),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(FORCE_TEMP_UNIT_OPTIONS),
                    translation_key=CONF_FORCE_TEMP_UNIT,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_CRONUS_HEATER_MODEL,
                default=self.config_entry.data.get(CONF_CRONUS_HEATER_MODEL, DEFAULT_CRONUS_HEATER_MODEL),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(CRONUS_HEATER_MODEL_OPTIONS),
                    translation_key=CONF_CRONUS_HEATER_MODEL,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        }

        # Only show auto_offset_max if external sensor is configured
        if current_external_sensor:
            schema_dict[
                vol.Optional(
                    CONF_AUTO_OFFSET_MAX,
                    default=self.config_entry.data.get(CONF_AUTO_OFFSET_MAX, DEFAULT_AUTO_OFFSET_MAX),
                )
            ] = vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_AUTO_OFFSET_MAX, max=MAX_AUTO_OFFSET_MAX),
            )

        schema_dict = {key: validator for key, validator in schema_dict.items() if key.schema in applicable}

        connection_keys = {
            CONF_CONNECTION_POLICY,
            CONF_PIN,
            CONF_NEO_PASSWORD,
            CONF_ADAPTER_RECOVERY,
            CONF_BLUETOOTH_SOURCE,
        }
        connection_schema = {key: validator for key, validator in schema_dict.items() if key.schema in connection_keys}
        schema_dict = {key: validator for key, validator in schema_dict.items() if key.schema not in connection_keys}
        if connection_schema:
            schema_dict[vol.Optional("connection_settings")] = section(
                vol.Schema(connection_schema), {"collapsed": True}
            )

        if CONF_NEO_FAN_RPM_FUEL in applicable:
            coordinator = getattr(self.config_entry, "runtime_data", None)
            pump_type = getattr(coordinator, "data", {}).get("pump_type")
            delivery = pump_delivery_for_type(pump_type, self.config_entry.data.get(CONF_PUMP_DELIVERY))
            schema_dict[vol.Optional(CONF_FUEL_RATES)] = section(
                vol.Schema(
                    {
                        **(
                            {
                                vol.Optional(
                                    CONF_PUMP_DELIVERY,
                                    default=delivery,
                                ): vol.All(vol.Coerce(float), vol.Range(min=0)),
                            }
                            if delivery is not None
                            else {
                                vol.Optional(CONF_PUMP_DELIVERY): vol.All(vol.Coerce(float), vol.Range(min=0)),
                            }
                        ),
                        vol.Optional(
                            CONF_NEO_FAN_RPM_FUEL,
                            default=self.config_entry.data.get(CONF_NEO_FAN_RPM_FUEL, DEFAULT_NEO_FAN_RPM_FUEL),
                        ): bool,
                    }
                ),
                {"collapsed": True},
            )
        elif CONF_FUEL_RATES in applicable:
            schema_dict[vol.Optional(CONF_FUEL_RATES)] = section(self._fuel_schema(), {"collapsed": True})
        return vol.Schema(schema_dict)
