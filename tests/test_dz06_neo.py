"""Focused tests for the experimentally supported Sunster Neo transport."""

import asyncio
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest

from custom_components.diesel_heater import coordinator as coordinator_module
from custom_components.diesel_heater.burnoff import BurnoffController
from custom_components.diesel_heater.const import (
    CONF_BURNOFF_ENABLED,
    CONF_NEO_CONTROLLER_TYPE,
    RUNNING_MODE_TEMPERATURE,
    RUNNING_MODE_VENTILATION,
    RUNNING_STATE_ON,
    RUNNING_STEP_COOLDOWN,
    RUNNING_STEP_RUNNING,
    RUNNING_STEP_SELF_TEST,
    RUNNING_STEP_STANDBY,
    RUNNING_STEP_VENTILATION,
)
from custom_components.diesel_heater.coordinator import VevorHeaterCoordinator
from custom_components.diesel_heater.sensor import VevorProtocolSensor, VevorPumpFrequencySensor

from . import conftest  # noqa: F401

FFF1 = "0000fff1-0000-1000-8000-00805f9b34fb"
FFF2 = "0000fff2-0000-1000-8000-00805f9b34fb"


def neo_config_response(
    minimum: int = 8, maximum: int = 36, device_type: int = 1,
) -> bytearray:
    """Build the full 0x5C/0x16 configuration frame parsed by the Neo app."""
    frame = bytearray(24)
    frame[:2] = bytearray((0x5C, 0x16))
    frame[2] = device_type
    frame[4], frame[5] = minimum, maximum
    frame[17:21] = (100000000).to_bytes(4, "big")
    return frame


def neo_run_settings_response(
    raw_state: int = 0, run_type: int = 2, target: int = 30, altitude: int = 1500
) -> bytearray:
    """Build the 0xA5 startup response parsed by the Neo app."""
    return bytearray((0xA5, 0x06, 0x00, raw_state, run_type, target)) + altitude.to_bytes(2, "big")


def coordinator_for_layout(
    neo: bool, name: str = "Air Heater"
) -> VevorHeaterCoordinator:
    coordinator = VevorHeaterCoordinator.__new__(VevorHeaterCoordinator)
    coordinator._stopping = False
    coordinator._command_lock = asyncio.Lock()
    coordinator._warm_drive_config_lock = asyncio.Lock()
    coordinator._neo_poll_native = None
    coordinator._background_tasks = set()
    from custom_components.diesel_heater.ble_operation import BleOperationLock
    coordinator._ble_operation_lock = BleOperationLock()
    coordinator._ble_refresh_pending = False
    coordinator._release_between_polls = False
    coordinator._protocol_mode = 0
    coordinator._ble_device = SimpleNamespace(name=name)
    coordinator._heater_uses_fahrenheit = False
    coordinator._is_abba_device = True
    coordinator._characteristic = SimpleNamespace(uuid=FFF2 if neo else FFF1, properties=["notify"])
    coordinator._abba_write_char = SimpleNamespace(
        uuid=FFF1 if neo else FFF2,
        properties=["write-without-response"] if neo else ["write"],
    )
    coordinator.data = {"connected": False, "running_state": 1}
    coordinator.config_entry = SimpleNamespace(data={})
    coordinator._burnoff = BurnoffController(coordinator)
    coordinator._notification_data = None
    coordinator._neo_run_settings_received = False
    coordinator._warm_drive_board_config = None
    coordinator._neo_password = 100000000
    coordinator._logger = MagicMock()
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


def test_split_fff0_layout_is_detected_narrowly() -> None:
    assert coordinator_for_layout(True).is_dz06_neo is True
    assert coordinator_for_layout(False).is_dz06_neo is False


def test_direction_associates_writes_with_fff1_and_notifications_with_fff2() -> None:
    coordinator = coordinator_for_layout(True)
    assert coordinator._abba_write_char.uuid == FFF1
    assert coordinator._characteristic.uuid == FFF2


def test_warm_drive_uses_controller_type_saved_at_discovery() -> None:
    coordinator = coordinator_for_layout(True, name=None)
    coordinator.config_entry = SimpleNamespace(
        data={CONF_NEO_CONTROLLER_TYPE: "air"}
    )

    assert coordinator.is_warm_drive_controller is True


def test_warm_drive_uses_cached_advertisement_when_live_name_is_missing() -> None:
    coordinator = coordinator_for_layout(True, name=None)
    coordinator.address = "C8:17:F5:28:E7:9D"
    coordinator.hass = MagicMock()
    cached = SimpleNamespace(name="Air Heater")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            coordinator_module.bluetooth,
            "async_last_service_info",
            lambda *_args, **_kwargs: cached,
        )
        assert coordinator.is_warm_drive_controller is True


@pytest.mark.parametrize(
    ("device_type", "expected"),
    [(1, "air"), (2, "water")],
)
def test_warm_drive_uses_manufacturer_record_when_name_is_missing(
    device_type: int, expected: str
) -> None:
    """Anonymous records cannot identify a Warm Drive controller."""
    coordinator = coordinator_for_layout(True, name=None)
    coordinator.address = "C8:17:F5:28:E7:9D"
    coordinator.hass = MagicMock()
    cached = SimpleNamespace(
        name=None,
        manufacturer_data={0xFFFF: bytes((0, 0, device_type)) + bytes(11)},
    )

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            coordinator_module.bluetooth,
            "async_last_service_info",
            lambda *_args, **_kwargs: cached,
        )
        assert coordinator._warm_drive_type_from_advertisement() is None


def test_5c16_identifies_an_unnamed_warm_drive_controller() -> None:
    """Use the observed controller frame when a proxy omits both identity records."""
    coordinator = coordinator_for_layout(True, name=None)
    coordinator.address = "C8:17:F5:28:E7:9D"
    coordinator.hass = MagicMock()
    coordinator.hass.config_entries = MagicMock()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            coordinator_module.bluetooth,
            "async_last_service_info",
            lambda *_args, **_kwargs: None,
        )
        coordinator._notification_callback(FFF2, neo_config_response(device_type=1))

        assert coordinator.is_warm_drive_controller is True
        assert coordinator.data["neo_controller_type"] == "air"
    coordinator.hass.config_entries.async_update_entry.assert_called_once()


def test_5c16_does_not_reclassify_a_named_non_warm_drive_controller() -> None:
    """A controller that gives another explicit name keeps its existing path."""
    coordinator = coordinator_for_layout(True, name="Sunster Neo")
    coordinator._notification_callback(FFF2, neo_config_response(device_type=1))

    assert coordinator.is_warm_drive_controller is False
    assert coordinator.data.get("neo_controller_type") is None
    assert coordinator._warm_drive_board_config is None


def test_warm_drive_ignores_a_mac_address_name() -> None:
    coordinator = coordinator_for_layout(True, name="C8:17:F5:28:E7:9D")
    coordinator.address = "C8:17:F5:28:E7:9D"

    assert coordinator.is_warm_drive_controller is False


@pytest.mark.parametrize("raw_state, expected", [(1, 1), (2, 1), (4, 1), (5, 1), (0, 0), (7, 0), (8, 0)])
def test_5a25_maps_only_observed_states(raw_state: int, expected: int) -> None:
    coordinator = coordinator_for_layout(True)
    frame = bytearray(39)
    frame[:2] = b"Z%"
    frame[3], frame[6], frame[15], frame[35] = raw_state, 125, 30, 21
    frame[32:34] = (1500).to_bytes(2, "big")
    frame[34] = 2
    coordinator._notification_callback(FFF2, frame)
    assert coordinator.data["connected"] is True
    assert coordinator.data["supply_voltage"] == 12.5
    assert coordinator.data["set_temp"] == 30.0
    assert coordinator.data["cab_temperature"] == 21.0
    assert coordinator.data["altitude"] == 1500
    assert coordinator.data["neo_run_type"] == 2
    assert coordinator.data["neo_raw_state"] == raw_state
    assert coordinator.data["running_state"] == expected


@pytest.mark.parametrize(
    ("raw_state", "expected_step"),
    [
        (1, RUNNING_STEP_SELF_TEST),
        (2, RUNNING_STEP_RUNNING),
        (3, RUNNING_STEP_RUNNING),
        (4, RUNNING_STEP_RUNNING),
        (5, RUNNING_STEP_RUNNING),
        (0, RUNNING_STEP_STANDBY),
        (6, RUNNING_STEP_COOLDOWN),
        (7, RUNNING_STEP_COOLDOWN),
        (8, RUNNING_STEP_COOLDOWN),
    ],
)
def test_5a25_only_maps_evidenced_cooldown_steps(raw_state: int, expected_step: int | None) -> None:
    coordinator = coordinator_for_layout(True)
    frame = bytearray(39)
    frame[:2], frame[3] = b"Z%", raw_state
    coordinator._notification_callback(FFF2, frame)
    assert coordinator.data["running_step"] == expected_step


@pytest.mark.asyncio
async def test_legacy_dz06_uses_configuration_before_status_polling() -> None:
    """The generic split-FFF0 path retains the app-required 5C16 exchange."""
    coordinator = coordinator_for_layout(True, name="Sunster Neo")
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(
            FFF2, neo_config_response()
        )
    )

    assert await coordinator._send_dz06_neo_configuration() is True
    assert coordinator.data["neo_min_target"] == 8
    assert coordinator.data["neo_max_target"] == 36
    assert "neo_controller_type" not in coordinator.data


def test_legacy_dz06_keeps_its_own_5a25_layout() -> None:
    """Warm Drive offsets must not be applied to another split-FFF0 controller."""
    coordinator = coordinator_for_layout(True, name="Sunster Neo")
    frame = bytearray(39)
    frame[:2] = b"Z%"
    frame[3], frame[6], frame[15], frame[35] = 160, 125, 30, 21
    frame[32:34] = (1500).to_bytes(2, "big")
    frame[34] = 2

    coordinator._notification_callback(FFF2, frame)

    assert coordinator.data["supply_voltage"] == 12.5
    assert coordinator.data["running_state"] == RUNNING_STATE_ON
    assert coordinator.data["running_step"] == RUNNING_STEP_STANDBY
    assert coordinator.data.get("motor_speed") is None


def test_5a25_parses_warm_drive_status_layout() -> None:
    """Use the exact field layout decoded by Warm Drive."""
    coordinator = coordinator_for_layout(True)
    frame = bytearray(39)
    frame[:2] = b"Z%"
    frame[3] = 2
    frame[4] = 7  # Warm Drive normalizes this wire value to fault code 6.
    frame[5:7] = (300).to_bytes(2, "big")
    frame[7:9] = (2600).to_bytes(2, "big")
    frame[18:20] = (100).to_bytes(2, "big", signed=True)
    frame[20:22] = (65).to_bytes(2, "big", signed=True)
    frame[22:24] = (-5).to_bytes(2, "big", signed=True)
    frame[15] = 24
    frame[16] = 21
    frame[32:34] = (1500).to_bytes(2, "big")
    frame[34] = 2
    frame[35] = 255

    coordinator._notification_callback(FFF2, frame)

    assert coordinator.data["supply_voltage"] == 30.0
    assert coordinator.data["error_code"] == 6
    assert coordinator.data["fire_temperature"] == 100
    assert coordinator.data["motor_speed"] == 2600
    assert coordinator.data["hot_water_temperature"] == 65
    assert coordinator.data["water_temperature"] == -5
    # Byte 16 is the pump frequency in 0.1 Hz, not a level.
    assert coordinator.data["pump_frequency"] == 2.1
    assert "set_level" not in coordinator.data
    assert coordinator.data["set_temp"] == 24.0
    assert coordinator.data["cab_temperature"] == -1.0
    assert coordinator.data["altitude"] == 1500


def test_5a25_uses_warm_drive_fahrenheit_display_conversion() -> None:
    coordinator = coordinator_for_layout(True)
    board_info = bytearray(21)
    board_info[0], board_info[1], board_info[17] = 0x5D, len(board_info) - 2, 2
    coordinator._notification_callback(FFF2, board_info)
    frame = bytearray(39)
    frame[:2] = b"Z%"
    frame[15] = 20
    frame[18:20] = (100).to_bytes(2, "big", signed=True)
    frame[20:22] = (30).to_bytes(2, "big", signed=True)
    frame[22:24] = (10).to_bytes(2, "big", signed=True)
    frame[35] = 21

    coordinator._notification_callback(FFF2, frame)

    assert coordinator.data["set_temp"] == 68
    assert coordinator.data["fire_temperature"] == 212
    assert coordinator.data["hot_water_temperature"] == 86
    assert coordinator.data["water_temperature"] == 50
    assert coordinator.data["cab_temperature"] == 69


def test_warm_drive_telemetry_clears_after_disconnect() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "fire_temperature": 100,
            "hot_water_temperature": 65,
            "water_temperature": 40,
        }
    )

    coordinator._clear_sensor_values()

    assert coordinator.data["fire_temperature"] is None
    assert coordinator.data["hot_water_temperature"] is None
    assert coordinator.data["water_temperature"] is None



@pytest.mark.parametrize(
    ("raw_state", "expected_state", "expected_step"),
    [
        (160, 0, RUNNING_STEP_STANDBY),
        (170, 1, RUNNING_STEP_RUNNING),
        (171, 1, RUNNING_STEP_VENTILATION),
    ],
)
def test_5a25_maps_warm_drive_extended_states(
    raw_state: int, expected_state: int, expected_step: int,
) -> None:
    coordinator = coordinator_for_layout(True)
    frame = bytearray(39)
    frame[:2], frame[3] = b"Z%", raw_state

    coordinator._notification_callback(FFF2, frame)

    assert coordinator.data["running_state"] == expected_state
    assert coordinator.data["running_step"] == expected_step
    if raw_state == 171:
        assert coordinator.data["running_mode"] == RUNNING_MODE_VENTILATION


def test_5a25_unknown_state_preserves_previous_running_state() -> None:
    coordinator = coordinator_for_layout(True)
    frame = bytearray(39)
    frame[:2], frame[3] = b"Z%", 99
    coordinator._notification_callback(FFF2, frame)
    assert coordinator.data["running_state"] == 1


def test_neo_command_packets_match_app_vectors() -> None:
    assert VevorHeaterCoordinator._neo_packet(0x00, 1, 8, 1) == bytearray.fromhex("a50901000108000101fde2")
    assert VevorHeaterCoordinator._neo_packet(0x51, 1, 30, 1) == bytearray.fromhex("a5090151011e00010134eb")
    assert VevorHeaterCoordinator._neo_packet(0x5A, 2, 30, 1500) == bytearray.fromhex("a509015a021e05dc011ee7")
    assert VevorHeaterCoordinator._neo_packet(0x5C, 2, 30, 1500) == bytearray.fromhex("a509015c021e05dc0178e7")


@pytest.mark.asyncio
async def test_status_poll_uses_app_startup_settings() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._client = SimpleNamespace(is_connected=True)
    response = bytearray(39)
    response[:2] = b"Z%"
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )
    assert await coordinator._send_command(1, 0) is True
    assert coordinator._write_gatt.await_args.args[0] == bytearray.fromhex("a50901000108000101fde2")


@pytest.mark.asyncio
async def test_status_poll_preserves_warm_drive_standby_fields() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._client = SimpleNamespace(is_connected=True)
    coordinator.data.update({"neo_run_type": 160, "set_temp": 8, "altitude": 1})
    response = bytearray(39)
    response[:2] = b"Z%"
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    assert await coordinator._send_command(1, 0) is True
    packet = coordinator._write_gatt.await_args.args[0]
    assert packet[3:8] == bytearray((0x00, 160, 8, 0, 1))


@pytest.mark.asyncio
async def test_mode_change_uses_native_warm_drive_control() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "set_temp": 17,
            "neo_run_type": 1,
            "altitude": 1,
            "neo_raw_state": 1,
            "neo_min_target": 8,
            "neo_max_target": 35,
        }
    )
    response = bytearray(39)
    response[:2], response[15], response[34] = b"Z%", 17, 2
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    assert await coordinator.async_set_mode(RUNNING_MODE_TEMPERATURE) is True
    packet = coordinator._write_gatt.await_args.args[0]
    assert packet[3:6] == bytearray((0x51, 2, 17))


@pytest.mark.asyncio
async def test_level_change_does_not_send_a_legacy_gear_command() -> None:
    coordinator = coordinator_for_layout(True, name="DZ06 Neo")
    coordinator._write_gatt = AsyncMock()

    assert await coordinator.async_set_level(2) is False
    coordinator._write_gatt.assert_not_awaited()


@pytest.mark.asyncio
async def test_unsupported_neo_command_fails_closed() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._client = SimpleNamespace(is_connected=True)
    coordinator._write_gatt = AsyncMock()
    assert await coordinator._send_command(18, 1) is False
    coordinator._write_gatt.assert_not_awaited()


@pytest.mark.asyncio
async def test_startup_run_settings_matches_app_sequence() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(
            FFF2, neo_run_settings_response()
        )
    )
    assert await coordinator._send_dz06_neo_run_settings() is True
    packet = coordinator._write_gatt.await_args.args[0]
    assert packet[:4] == bytearray.fromhex("290dff00")
    assert packet[8:13] == bytearray.fromhex("0000000001")
    assert coordinator.data["neo_run_type"] == 2
    assert coordinator.data["set_temp"] == 30.0
    assert coordinator.data["altitude"] == 1500


@pytest.mark.asyncio
async def test_startup_run_settings_does_not_include_a_password() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._neo_password = 12345678
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(
            FFF2, neo_run_settings_response()
        )
    )
    assert await coordinator._send_dz06_neo_run_settings() is True
    assert coordinator._write_gatt.await_args.args[0][8:12] == bytearray.fromhex("00000000")


@pytest.mark.asyncio
async def test_startup_run_settings_requires_an_a5_response(monkeypatch: pytest.MonkeyPatch) -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(
            FFF2, bytearray.fromhex("5c16")
        )
    )
    from itertools import count

    clock = count(0, 11)
    fake_time = SimpleNamespace(monotonic=lambda: next(clock))
    monkeypatch.setattr(coordinator_module, "time", fake_time)
    assert await coordinator._send_dz06_neo_run_settings() is False


@pytest.mark.asyncio
async def test_power_requires_confirmed_5a25() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update({"set_temp": 30, "neo_run_type": 1, "altitude": 1, "neo_raw_state": 1})
    response = bytearray(39)
    response[:2] = b"Z%"
    response[3] = 1
    coordinator._write_gatt = AsyncMock(side_effect=lambda packet: coordinator._notification_callback(FFF2, response))
    assert await coordinator._send_dz06_neo_power(True) is True
    assert coordinator._write_gatt.await_args.args[0] == bytearray.fromhex("a509015a011e0001014fea")


@pytest.mark.asyncio
async def test_power_rejects_5a25_that_reports_the_wrong_state() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update({"set_temp": 30, "neo_run_type": 1, "altitude": 1, "neo_raw_state": 1})
    response = bytearray(39)
    response[:2] = b"Z%"
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )
    assert await coordinator._send_dz06_neo_power(True) is False


@pytest.mark.asyncio
async def test_neo_power_preserves_reported_mode_and_altitude() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update({"set_temp": 30, "neo_run_type": 2, "altitude": 1500, "neo_raw_state": 1})
    response = bytearray(39)
    response[:2], response[3] = b"Z%", 1
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )
    assert await coordinator._send_dz06_neo_power(True) is True
    assert coordinator._write_gatt.await_args.args[0] == bytearray.fromhex("a509015a021e05dc011ee7")


@pytest.mark.asyncio
async def test_power_missing_target_fails_without_writing() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._write_gatt = AsyncMock()
    assert await coordinator._send_dz06_neo_power(False) is False
    coordinator._write_gatt.assert_not_awaited()


@pytest.mark.asyncio
async def test_temperature_requires_matching_5a25_target() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update({"set_temp": 30, "neo_run_type": 1, "altitude": 1, "neo_raw_state": 1})
    response = bytearray(39)
    response[:2] = b"Z%"
    response[15] = 29
    coordinator._write_gatt = AsyncMock(side_effect=lambda packet: coordinator._notification_callback(FFF2, response))
    from itertools import count

    clock = count(0, 4)
    monkeypatch = pytest.MonkeyPatch()
    fake_time = SimpleNamespace(monotonic=lambda: next(clock))
    monkeypatch.setattr(coordinator_module, "time", fake_time)
    try:
        await coordinator.async_set_temperature(30)
    finally:
        monkeypatch.undo()
    assert coordinator.async_request_refresh.await_count == 0


def test_arbitrary_neo_notification_does_not_connect() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, bytearray.fromhex("5c16"))
    assert coordinator.data["connected"] is False


@pytest.mark.asyncio
async def test_power_before_first_status_fails_closed_with_warning() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update({"set_temp": 30, "neo_run_type": 1, "altitude": 1})
    coordinator._write_gatt = AsyncMock()

    assert await coordinator._send_dz06_neo_power(True) is False
    coordinator._write_gatt.assert_not_awaited()
    coordinator._logger.warning.assert_called_once_with(
        "DZ06 Neo control blocked until first 5A25 status frame"
    )


@pytest.mark.asyncio
async def test_power_write_failure_is_logged() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {"set_temp": 30, "neo_run_type": 1, "altitude": 1, "neo_raw_state": 1}
    )
    coordinator._write_gatt = AsyncMock(side_effect=RuntimeError("write failed"))

    assert await coordinator._send_dz06_neo_power(True) is False
    coordinator._logger.warning.assert_called_once_with(
        "DZ06 Neo power write failed: %s", ANY
    )


@pytest.mark.asyncio
async def test_temperature_write_failure_is_logged() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {"set_temp": 30, "neo_run_type": 1, "altitude": 1, "neo_raw_state": 1}
    )
    coordinator._write_gatt = AsyncMock(side_effect=RuntimeError("write failed"))

    await coordinator.async_set_temperature(30)

    coordinator._logger.warning.assert_called_once_with(
        "DZ06 Neo control write failed: %s", ANY
    )
    coordinator.async_request_refresh.assert_not_awaited()


def test_bluetooth_config_response_sets_neo_target_range() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, neo_config_response())
    assert coordinator.data["neo_min_target"] == 8
    assert coordinator.data["neo_max_target"] == 36


def test_bluetooth_config_response_sets_warm_drive_configuration() -> None:
    """Parse the same 5C16 fields that Warm Drive writes back in a 2612 frame."""
    coordinator = coordinator_for_layout(True)
    frame = neo_config_response(device_type=2)
    frame[13:17] = bytes((2, 1, 4, 3))

    coordinator._notification_callback(FFF2, frame)

    assert coordinator.data["neo_controller_type"] == "water"
    assert coordinator.data["warm_drive_max_heat"] is True
    assert coordinator.data["auto_start_stop"] is True
    assert coordinator.data["tank_volume"] == 4
    assert coordinator.data["pump_type"] == 3
    assert coordinator._warm_drive_board_config == frame


def test_board_info_response_sets_warm_drive_temperature_unit() -> None:
    coordinator = coordinator_for_layout(True)
    frame = bytearray(21)
    frame[0], frame[1] = 0x5D, len(frame) - 2
    frame[17] = 2
    coordinator._notification_callback(FFF2, frame)
    assert coordinator._heater_uses_fahrenheit is True


@pytest.mark.asyncio
async def test_board_info_request_uses_warm_drive_command() -> None:
    coordinator = coordinator_for_layout(True)
    response = bytearray(21)
    response[0], response[1] = 0x5D, len(response) - 2
    response[17] = 1
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    await coordinator._send_dz06_neo_board_info()

    packet = coordinator._write_gatt.await_args.args[0]
    assert packet[:4] == bytearray((0x29, 0x0D, 0x5D, 0))
    assert coordinator._heater_uses_fahrenheit is False


@pytest.mark.asyncio
async def test_max_power_control_uses_the_app_packet_and_configured_limit() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "neo_min_target": 8,
            "neo_max_target": 36,
            "neo_raw_state": 1,
            "set_temp": 22,
            "altitude": 1500,
        }
    )
    response = bytearray(39)
    response[:2], response[3], response[15], response[34] = b"Z%", 1, 36, 1
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    assert await coordinator._async_set_dz06_neo_control(1, 36, 1500) is True
    assert coordinator._write_gatt.await_args.args[0] == bytearray.fromhex(
        "a5090151012405dc01bdae"
    )


@pytest.mark.asyncio
async def test_burnoff_shutdown_uses_neo_app_power_off_packet() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "neo_min_target": 8,
            "neo_max_target": 36,
            "neo_raw_state": 1,
            "neo_run_type": 1,
            "set_temp": 30,
            "altitude": 1,
        }
    )
    response = bytearray(39)
    response[:2], response[3] = b"Z%", 0
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    await coordinator._power_off()
    assert coordinator._write_gatt.await_args.args[0] == bytearray.fromhex(
        "a509015c011e00010129ea"
    )


@pytest.mark.asyncio
async def test_ha_neo_power_off_does_not_create_pending_burnoff() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.config_entry = SimpleNamespace(data={CONF_BURNOFF_ENABLED: True})
    coordinator.data.update(
        {
            "running_state": RUNNING_STATE_ON,
            "running_step": RUNNING_STEP_RUNNING,
            "running_mode": RUNNING_MODE_TEMPERATURE,
        }
    )
    coordinator._burnoff.observe_status()
    coordinator._send_dz06_neo_power = AsyncMock(return_value=True)

    await coordinator._power_off()

    response = bytearray(39)
    response[:2], response[3], response[34] = b"Z%", 0, 2
    coordinator._notification_callback(FFF2, response)

    assert coordinator.burnoff_pending is False
    assert coordinator._burnoff.ha_power_off is False


@pytest.mark.asyncio
async def test_neo_temperature_write_accepts_stored_none_limits() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "neo_min_target": None,
            "neo_max_target": None,
            "neo_raw_state": 2,
            "neo_run_type": 2,
            "set_temp": 22,
            "altitude": 1500,
        }
    )
    response = bytearray(39)
    response[:2], response[15], response[34] = b"Z%", 30, 2
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    assert await coordinator.async_set_temperature(30) is True
    assert coordinator._write_gatt.await_args.args[0] == bytearray.fromhex(
        "a5090151021e05dc0165e6"
    )


def test_neo_control_settings_converts_fahrenheit_display_target() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._heater_uses_fahrenheit = True
    coordinator.data.update(
        {
            "neo_min_target": 8,
            "neo_max_target": 36,
            "neo_raw_state": 2,
            "neo_run_type": 2,
            "set_temp": 68,
            "altitude": 1500,
        }
    )

    assert coordinator._neo_control_settings() == (2, 20, 1500)


@pytest.mark.asyncio
async def test_neo_power_off_failure_clears_ha_shutdown_intent() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._send_dz06_neo_power = AsyncMock(return_value=False)

    await coordinator._power_off()

    assert coordinator._burnoff.ha_power_off is False
    coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_neo_burnoff_requires_a_complete_restorable_snapshot() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._burnoff.cycle.saved_protocol_state = {"neo_altitude": 1500}
    coordinator._write_gatt = AsyncMock()

    assert await coordinator.async_apply_burnoff_max_power(coordinator._burnoff.cycle) is False
    coordinator._write_gatt.assert_not_awaited()


def test_neo_burnoff_snapshot_captures_the_configured_upper_limit() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "neo_raw_state": 2,
            "neo_run_type": 2,
            "set_temp": 22,
            "altitude": 1500,
            "neo_min_target": 8,
            "neo_max_target": 35,
        }
    )

    assert coordinator.burnoff_protocol_snapshot()["neo_max_target"] == 35

@pytest.mark.parametrize(
    ("byte_index", "value"),
    [(13, 2), (14, 1), (15, 5), (16, 3)],
)
def test_warm_drive_config_write_changes_only_requested_field(
    byte_index: int, value: int
) -> None:
    """Warm Drive's 0x26 packet must preserve the cached 5C16 configuration."""
    coordinator = coordinator_for_layout(True)
    config = bytearray(range(24))
    config[:3] = bytes((0x5C, 0x16, 1))
    coordinator._warm_drive_board_config = config

    packet = coordinator._warm_drive_config_packet({byte_index: value})

    assert packet is not None
    assert packet[:2] == bytes((0x26, 0x12))
    for index in range(2, 17):
        assert packet[index] == (value if index == byte_index else config[index])
    assert packet[17] == 1
    assert packet[-2:] == coordinator._modbus_crc16(packet[:-2])


def test_warm_drive_config_write_preserves_observed_calibration_bytes() -> None:
    """A scoped write retains every calibration value from the real 0x26 frame."""
    # Captured by SilverServerT from a Warm Drive air controller. The values
    # not exposed by HA are intentionally preserved rather than interpreted or
    # rewritten: oil type, 1.5-5.5 Hz pump range, 1550-4499 RPM fan range, and
    # glow setting 5.
    observed_write = bytes.fromhex(
        "2612010108230f37060e1193050100000101ea86"
    )
    coordinator = coordinator_for_layout(True)
    coordinator._warm_drive_board_config = bytearray(
        b"\x5c\x16" + observed_write[2:17] + b"\x00" * 7
    )

    packet = coordinator._warm_drive_config_packet({14: 1})

    assert packet is not None
    assert packet[2:14] == observed_write[2:14]
    assert packet[14] == 1
    assert packet[15:17] == observed_write[15:17]
    assert packet[17] == 1
    assert packet[-2:] == coordinator._modbus_crc16(packet[:-2])


@pytest.mark.asyncio
async def test_warm_drive_config_write_updates_cached_field_after_success() -> None:
    """Only a successful native config write changes the locally exposed value."""
    coordinator = coordinator_for_layout(True)
    config = bytearray(range(24))
    config[:3] = bytes((0x5C, 0x16, 1))
    coordinator._warm_drive_board_config = config
    coordinator._write_gatt = AsyncMock()

    result = await coordinator._async_write_warm_drive_config(
        {14: 1},
        {"auto_start_stop": True},
        "Auto Start/Stop",
    )

    assert result is True
    assert coordinator._warm_drive_board_config[14] == 1
    assert coordinator.data["auto_start_stop"] is True
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_warm_drive_config_write_requires_a_5c16_confirmation() -> None:
    """A production write does not claim success until the app's readback arrives."""
    coordinator = coordinator_for_layout(True)
    config = bytearray(range(24))
    config[:3] = bytes((0x5C, 0x16, 1))
    coordinator._warm_drive_board_config = config
    coordinator._client = object()
    coordinator._write_gatt = AsyncMock()
    coordinator._send_dz06_neo_configuration = AsyncMock(return_value=False)

    result = await coordinator._async_write_warm_drive_config(
        {14: 1},
        {"auto_start_stop": True},
        "Auto Start/Stop",
    )

    assert result is False
    assert coordinator._warm_drive_board_config is None
    assert config[14] == 14
    assert "auto_start_stop" not in coordinator.data
    coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("applied", [True, False])
async def test_warm_drive_config_write_refreshes_after_5c16_confirmation(applied: bool) -> None:
    """A confirmed native write refreshes the coordinator state."""
    coordinator = coordinator_for_layout(True)
    config = bytearray(range(24))
    config[:3] = bytes((0x5C, 0x16, 1))
    coordinator._warm_drive_board_config = config
    coordinator._client = object()
    coordinator._write_gatt = AsyncMock()
    async def readback():
        coordinator._warm_drive_board_config = bytearray(config)
        if applied:
            coordinator._warm_drive_board_config[14] = 1
        return True

    coordinator._send_dz06_neo_configuration = AsyncMock(side_effect=readback)

    result = await coordinator._async_write_warm_drive_config(
        {14: 1},
        {"auto_start_stop": True},
        "Auto Start/Stop",
    )

    assert result is applied
    coordinator._send_dz06_neo_configuration.assert_awaited_once()
    if applied:
        coordinator.async_request_refresh.assert_awaited_once()
    else:
        coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_warm_drive_config_write_does_not_update_cache_on_failure() -> None:
    """Failed writes must not claim a controller-side configuration change."""
    coordinator = coordinator_for_layout(True)
    config = bytearray(range(24))
    config[:3] = bytes((0x5C, 0x16, 1))
    coordinator._warm_drive_board_config = config
    coordinator._write_gatt = AsyncMock(side_effect=RuntimeError("write failed"))

    result = await coordinator._async_write_warm_drive_config(
        {14: 1},
        {"auto_start_stop": True},
        "Auto Start/Stop",
    )

    assert result is False
    assert coordinator._warm_drive_board_config is None
    assert config[14] == 14
    assert "auto_start_stop" not in coordinator.data
    coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("level", "target"), [(1, 8), (3, 14), (5, 20), (10, 35)])
async def test_warm_drive_air_level_uses_apk_target_ladder(
    level: int, target: int
) -> None:
    """Warm Drive presents levels as the app's 8-35°C manual target ladder."""
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {
            "neo_controller_type": "air",
            "neo_run_type": 1,
            "neo_raw_state": 2,
            "neo_min_target": 8,
            "neo_max_target": 35,
            "set_temp": 20,
            "altitude": 91,
        }
    )
    response = bytearray(39)
    response[:2], response[15], response[34] = b"Z%", target, 1
    coordinator._write_gatt = AsyncMock(
        side_effect=lambda packet: coordinator._notification_callback(FFF2, response)
    )

    assert await coordinator.async_set_level(level) is True
    packet = coordinator._write_gatt.await_args.args[0]
    assert packet[3:9] == bytearray((0x51, 1, target, 0, 91, 1))


@pytest.mark.asyncio
async def test_warm_drive_water_level_change_sends_nothing() -> None:
    """Warm Drive's water interface has no APK-proven 1-10 level control."""
    coordinator = coordinator_for_layout(True)
    coordinator.data["neo_controller_type"] = "water"
    coordinator._write_gatt = AsyncMock()

    assert await coordinator.async_set_level(5) is False
    coordinator._write_gatt.assert_not_awaited()


def _warm_drive_status(run_type: int, target: int, pump_tenths_hz: int, raw_state: int = 2) -> bytearray:
    frame = bytearray(39)
    frame[:2] = b"Z%"
    frame[3] = raw_state
    frame[15] = target
    frame[16] = pump_tenths_hz
    frame[34] = run_type
    return frame


@pytest.mark.parametrize(
    ("pump_tenths_hz", "expected_hz"),
    [(0, 0.0), (15, 1.5), (17, 1.7), (55, 5.5)],
)
def test_5a25_reports_warm_drive_pump_frequency(pump_tenths_hz: int, expected_hz: float) -> None:
    """Values observed on a Mudiro 8 kW: 1.7 Hz at minimum, 5.5 Hz at maximum."""
    coordinator = coordinator_for_layout(True)

    coordinator._notification_callback(FFF2, _warm_drive_status(2, 20, pump_tenths_hz))

    assert coordinator.data["pump_frequency"] == expected_hz


_LEVEL_THRESHOLDS = [(8 + 3 * (level - 1), level) for level in range(1, 11)]


@pytest.mark.parametrize(
    ("target", "level"),
    [
        # At each threshold the app's descending ladder selects that level ...
        *_LEVEL_THRESHOLDS,
        # ... and just below a threshold it still shows the level beneath it.
        *[(threshold - 1, level - 1) for threshold, level in _LEVEL_THRESHOLDS if level > 1],
        # Between rungs (reported in PR review against the Warm Drive 1.0.3 APK).
        (10, 1),
        (13, 2),
        (31, 8),
        (34, 9),
        # Above the top rung the app still shows 10.
        (36, 10),
        (40, 10),
    ],
)
def test_5a25_level_mode_derives_level_from_target_ladder(target: int, level: int) -> None:
    """Warm Drive's manual level matches the app's target thresholds (>=8 -> 1 ... >=35 -> 10)."""
    coordinator = coordinator_for_layout(True)

    coordinator._notification_callback(FFF2, _warm_drive_status(1, target, 55))

    assert coordinator.data["set_level"] == level
    assert coordinator.data["pump_frequency"] == 5.5


@pytest.mark.parametrize("target", [0, 5, 7])
def test_5a25_level_mode_below_ladder_keeps_previous_level(target: int) -> None:
    """Below 8 °C the Warm Drive app leaves the previously displayed level unchanged."""
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, _warm_drive_status(1, 17, 21))
    assert coordinator.data["set_level"] == 4

    coordinator._notification_callback(FFF2, _warm_drive_status(1, target, 21))

    assert coordinator.data["set_level"] == 4


def test_5a25_level_mode_below_ladder_without_previous_level_sets_nothing() -> None:
    coordinator = coordinator_for_layout(True)

    coordinator._notification_callback(FFF2, _warm_drive_status(1, 7, 21))

    assert "set_level" not in coordinator.data


def test_5a25_temperature_mode_does_not_report_pump_frequency_as_level() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, _warm_drive_status(1, 14, 21))
    assert coordinator.data["set_level"] == 3

    coordinator._notification_callback(FFF2, _warm_drive_status(2, 17, 55))

    assert coordinator.data["set_level"] == 3


@pytest.mark.parametrize(
    ("pump_type", "frequency", "litres_per_hour"),
    [(1, 1.7, 0.13464), (1, 5.5, 0.4356), (0, 5.5, 0.3168), (3, 2.0, 0.2304)],
)
def test_warm_drive_fuel_uses_pump_frequency_and_flow(
    pump_type: int, frequency: float, litres_per_hour: float
) -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {"pump_type": pump_type, "pump_frequency": frequency, "running_step": RUNNING_STEP_RUNNING}
    )

    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(litres_per_hour)
    assert coordinator._calculate_fuel_consumption(1800) == pytest.approx(litres_per_hour / 2)


def test_warm_drive_fuel_counts_nothing_when_not_running() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {"pump_type": 1, "pump_frequency": 5.5, "running_step": RUNNING_STEP_COOLDOWN}
    )

    assert coordinator._calculate_fuel_consumption(3600) == 0.0


def test_warm_drive_fuel_falls_back_without_pump_flow() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator.data.update(
        {"pump_frequency": 5.5, "running_step": RUNNING_STEP_RUNNING, "set_level": None}
    )

    assert coordinator._neo_pump_fuel_rate() is None
    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(0.16)


def test_warm_drive_hourly_rate_uses_pump_frequency() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._total_fuel_consumed = 0.0
    coordinator._daily_fuel_consumed = 0.0
    coordinator._fuel_consumed_since_reset = 0.0
    coordinator._update_fuel_remaining = MagicMock()
    coordinator.data.update(
        {"pump_type": 1, "pump_frequency": 5.5, "running_step": RUNNING_STEP_RUNNING}
    )

    coordinator._update_fuel_tracking(3600)

    assert coordinator.data["hourly_fuel_consumption"] == 0.44
    assert coordinator._fuel_consumed_since_reset == pytest.approx(0.4356)


@pytest.mark.parametrize("name", ["Air Heater", "Sunster Neo"])
@pytest.mark.parametrize(
    ("frequency_byte", "sensor_frequency", "estimated_litres"),
    [(0, None, 0.16), (25, 2.5, 0.198)],
)
def test_neo_config_and_temperature_status_drive_pump_sensors_and_fuel_totals(
    name, frequency_byte, sensor_frequency, estimated_litres
) -> None:
    coordinator = coordinator_for_layout(True, name=name)
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator._total_fuel_consumed = 0.0
    coordinator._daily_fuel_consumed = 0.0
    coordinator._fuel_consumed_since_reset = 0.0
    config = neo_config_response()
    config[16] = 1  # 22 mL per 1000 strokes
    coordinator._notification_callback(FFF2, config)
    coordinator._notification_callback(FFF2, _warm_drive_status(2, 20, frequency_byte))
    coordinator._update_fuel_tracking(3600)

    pump = VevorPumpFrequencySensor(coordinator)
    assert VevorProtocolSensor(coordinator).native_value == "DZ06 Neo"
    assert coordinator.data["running_mode"] == RUNNING_MODE_TEMPERATURE
    assert pump.native_value == sensor_frequency
    assert coordinator.data["hourly_fuel_consumption"] == round(estimated_litres, 2)
    assert coordinator._total_fuel_consumed == pytest.approx(estimated_litres)
    assert coordinator._daily_fuel_consumed == pytest.approx(estimated_litres)
    assert coordinator._fuel_consumed_since_reset == pytest.approx(estimated_litres)

    coordinator._notification_callback(FFF2, _warm_drive_status(2, 20, 0, raw_state=7))
    coordinator._update_fuel_tracking(3600)
    assert pump.native_value == 0
    assert coordinator.data["hourly_fuel_consumption"] == 0
    assert coordinator._total_fuel_consumed == pytest.approx(estimated_litres)


def test_neo_protocol_name_survives_disconnect_after_status() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, _warm_drive_status(2, 20, 25))
    coordinator._characteristic = None

    assert coordinator.protocol_name == "DZ06 Neo"

    coordinator._protocol_mode = 5
    assert coordinator.protocol_name == "ABBA (HeaterCC)"


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration_ok", [False, True])
@pytest.mark.parametrize("name", ["Air Heater", "Sunster Neo"])
async def test_neo_poll_reads_metadata_in_apk_order_and_preserves_status(configuration_ok, name):
    coordinator = coordinator_for_layout(True, name=name)
    status = bytearray((0x5A, 0x25)) + bytearray(37)
    coordinator._notification_data = status
    calls = []

    async def config(**_kwargs):
        calls.append("config")
        coordinator._notification_data = neo_config_response()
        return configuration_ok

    async def board():
        calls.append("board")
        coordinator._notification_data = bytearray((0x5D, 19)) + bytearray(19)

    coordinator._send_dz06_neo_configuration = AsyncMock(side_effect=config)
    coordinator._send_dz06_neo_board_info = AsyncMock(side_effect=board)
    await coordinator._read_neo_poll_metadata()
    assert calls == ["config", "board"]
    assert coordinator._notification_data is status


@pytest.mark.asyncio
async def test_neo_poll_metadata_cancellation_preserves_status():
    coordinator = coordinator_for_layout(True)
    status = bytearray((0x5A, 0x25)) + bytearray(37)
    coordinator._notification_data = status
    coordinator._send_dz06_neo_configuration = AsyncMock(side_effect=asyncio.CancelledError)
    coordinator._send_dz06_neo_board_info = AsyncMock()
    with pytest.raises(asyncio.CancelledError):
        await coordinator._read_neo_poll_metadata()
    assert coordinator._notification_data is status
    coordinator._send_dz06_neo_board_info.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("warm_drive", [False, True])
@pytest.mark.parametrize("failed_read", [None, "config", "settings"])
async def test_native_startup_read_order_and_failure(warm_drive, failed_read):
    coordinator = coordinator_for_layout(True)
    from unittest.mock import PropertyMock, patch

    calls = []

    async def config(**_kwargs):
        calls.append("config")
        return failed_read != "config"

    async def settings():
        calls.append("settings")
        return failed_read != "settings"

    async def board():
        calls.append("board")

    coordinator._send_dz06_neo_configuration = AsyncMock(side_effect=config)
    coordinator._send_dz06_neo_run_settings = AsyncMock(side_effect=settings)
    coordinator._send_dz06_neo_board_info = AsyncMock(side_effect=board)
    with patch.object(
        type(coordinator), "is_warm_drive_controller", new_callable=PropertyMock, return_value=warm_drive
    ):
        assert await coordinator._initialize_neo_reads() is (failed_read is None)
    expected = ["config", "settings"]
    if failed_read is not None:
        expected = expected[:expected.index(failed_read) + 1]
    assert calls == expected


@pytest.mark.parametrize("name", ["Air Heater", "Sunster Neo"])
@pytest.mark.parametrize("cut", range(1, 39))
def test_native_status_fragmentation_preserves_pump_byte(name, cut):
    coordinator = coordinator_for_layout(True, name=name)
    frame = _warm_drive_status(2, 20, 25)
    coordinator._notification_callback(FFF2, frame[:cut])
    assert coordinator.data.get("pump_frequency") is None
    coordinator._notification_callback(FFF2, frame[cut:])
    assert coordinator.data["pump_frequency"] == 2.5
    assert coordinator._notification_data == frame


def test_native_coalesced_replies_keep_status_and_configuration_separate():
    coordinator = coordinator_for_layout(True)
    config = neo_config_response()
    config[16] = 1
    frame = _warm_drive_status(2, 20, 25)
    coordinator._notification_callback(FFF2, config + frame)
    assert coordinator.data["pump_type"] == 1
    assert coordinator.data["pump_frequency"] == 2.5
    assert not coordinator._neo_receive_buffer


def test_native_fragment_timeout_discards_previous_session_data(monkeypatch):
    coordinator = coordinator_for_layout(True)
    frame = _warm_drive_status(2, 20, 25)
    clock = SimpleNamespace(monotonic=lambda: 10.0)
    monkeypatch.setattr(coordinator_module, "time", clock)
    coordinator._notification_callback(FFF2, frame[:20])
    clock.monotonic = lambda: 16.0
    coordinator._notification_callback(FFF2, frame)
    assert coordinator.data["pump_frequency"] == 2.5
    assert not coordinator._neo_receive_buffer


@pytest.mark.asyncio
@pytest.mark.parametrize("properties,acknowledged", [
    (["write"], True),
    (["write", "write-without-response"], True),
    (["write-without-response"], False),
])
@pytest.mark.parametrize("name", ["Air Heater", "Sunster Neo"])
async def test_native_writes_use_apk_acknowledgements_when_supported(properties, acknowledged, name):
    coordinator = coordinator_for_layout(True, name=name)
    coordinator._is_hcalory_device = False
    coordinator._abba_write_char.properties = properties
    coordinator._client = SimpleNamespace(write_gatt_char=AsyncMock())
    packet = coordinator._neo_packet(0, 2, 20, 1500)
    await coordinator._write_gatt(packet)
    coordinator._client.write_gatt_char.assert_awaited_once_with(
        coordinator._abba_write_char, packet, response=acknowledged
    )


def test_neo_extended_metadata_does_not_swallow_following_status():
    h = coordinator_for_layout(True, name="Air Heater")
    board = bytearray(23)
    board[:2] = (0x5D, 21)
    board[17] = 2
    h._notification_callback(FFF2, board[:20])
    h._notification_callback(FFF2, board[20:] + _warm_drive_status(2, 20, 25))
    assert h._heater_uses_fahrenheit
    assert h.data["pump_frequency"] == 2.5


@pytest.mark.parametrize("name", ["Air Heater", "Sunster Neo"])
def test_neo_fragmented_temperature_fuel_recovers_after_zero(name):
    h = coordinator_for_layout(True, name=name)
    config = neo_config_response()
    config[16] = 1
    h._notification_callback(FFF2, config)
    for rpm, fire, pump, rate in [(1863, 8, 0, None), (3165, 34, 0, None), (4000, 180, 25, 0.198)]:
        frame = _warm_drive_status(2, 20, pump)
        frame[7:9] = rpm.to_bytes(2, "big")
        frame[18:20] = fire.to_bytes(2, "big")
        h._notification_callback(FFF2, frame[:20])
        h._notification_callback(FFF2, frame[20:])
        assert h.data["pump_frequency"] == pump / 10
        assert h._neo_pump_fuel_rate() == pytest.approx(rate)


@pytest.mark.asyncio
async def test_neo_status_followed_by_metadata_confirms_only_current_poll():
    h = coordinator_for_layout(True, name="Air Heater")
    h._client = SimpleNamespace(is_connected=True)
    h._neo_status_poll_settings = lambda: (2, 20, 0)
    status = _warm_drive_status(2, 20, 25)
    replies = iter([status + neo_config_response(), neo_config_response()])

    async def write(_packet):
        h._notification_callback(FFF2, next(replies))

    h._write_gatt = write
    assert await h._send_command_unlocked(1, 0, timeout=0.3)
    assert h._notification_data == status
    assert not await h._send_command_unlocked(1, 0, timeout=0.2)


@pytest.mark.parametrize("cut", [1, 12, 20, 38])
def test_neo_dropped_fragment_does_not_corrupt_next_complete_status(cut):
    h = coordinator_for_layout(True, name="Air Heater")
    h._notification_callback(FFF2, _warm_drive_status(2, 20, 0)[:cut])
    fresh = _warm_drive_status(2, 20, 33)
    h._notification_callback(FFF2, fresh)
    assert h.data["pump_frequency"] == 3.3
    assert h._notification_data == fresh


@pytest.mark.asyncio
async def test_neo_missing_config_reply_still_reads_board():
    h = coordinator_for_layout(True, name="Air Heater")
    status = _warm_drive_status(2, 20, 25)
    h._notification_data = status
    h._send_dz06_neo_configuration = asyncio.Event().wait
    h._send_dz06_neo_board_info = AsyncMock()
    async with asyncio.timeout(4):
        await h._read_neo_poll_metadata()
    h._send_dz06_neo_board_info.assert_awaited_once()
    assert h._notification_data is status


@pytest.mark.asyncio
async def test_known_water_startup_keeps_existing_read_order():
    h = coordinator_for_layout(True)
    h.data["neo_controller_type"] = "water"
    calls = []
    for read in ("run_settings", "configuration", "board_info"):
        setattr(
            h, "_send_dz06_neo_" + read,
            AsyncMock(side_effect=lambda key=read, **_kwargs: calls.append(key) or True),
        )
    assert await h._initialize_neo_reads()
    assert calls == ["run_settings", "configuration", "board_info"]


@pytest.mark.parametrize("previous_level", [3, 10])
def test_neo_temperature_fallback_does_not_reuse_previous_manual_level(previous_level):
    h = coordinator_for_layout(True, name="Air Heater")
    h._total_fuel_consumed = 0.0
    h._daily_fuel_consumed = 0.0
    h._fuel_consumed_since_reset = 0.0
    h._update_fuel_remaining = MagicMock()
    h._notification_callback(FFF2, neo_config_response())
    h._notification_callback(FFF2, _warm_drive_status(1, 8 + (previous_level - 1) * 3, 0))
    assert h.data["set_level"] == previous_level
    h._notification_callback(FFF2, _warm_drive_status(2, 30, 0))
    # The cached manual level remains available for controls, but it is not
    # a measurement of the burn rate in Temperature mode.
    assert h.data["set_level"] == previous_level
    assert h._calculate_fuel_consumption(3600) == pytest.approx(0.16)
    h._update_fuel_tracking(3600)
    assert h.data["hourly_fuel_consumption"] == 0.16
    assert h._total_fuel_consumed == pytest.approx(0.16)
    # A later real pump report must immediately take precedence.
    config = neo_config_response()
    config[16] = 1
    h._notification_callback(FFF2, config)
    h._notification_callback(FFF2, _warm_drive_status(2, 30, 25))
    assert h._calculate_fuel_consumption(3600) == pytest.approx(0.198)
    # Returning to Level mode uses the newly reported level again.
    h._notification_callback(FFF2, _warm_drive_status(1, 14, 0))
    assert h._calculate_fuel_consumption(3600) == pytest.approx(h._level_fuel_rate(3))



def _debug_messages(h):
    return [call.args[0] % call.args[1:] for call in h._logger.debug.call_args_list]


def test_neo_debug_status_fuel_and_fragment_logs_exclude_password():
    h = coordinator_for_layout(True)
    h._total_fuel_consumed = h._daily_fuel_consumed = h._fuel_consumed_since_reset = 0.0
    h._update_fuel_remaining = MagicMock()
    config = neo_config_response()
    config[16] = 1
    config[17:21] = bytes.fromhex("12345678")
    h._notification_callback(FFF2, config[:20])
    h._notification_callback(FFF2, config[20:])
    frame = _warm_drive_status(2, 30, 0)
    h._notification_callback(FFF2, frame[:20])
    h._notification_callback(FFF2, frame[20:])
    h._update_fuel_tracking(60)
    messages = "\n".join(_debug_messages(h))
    assert frame.hex() in messages
    assert "Neo RX chunk bytes=20" in messages
    assert "minimum_level_table_fallback" in messages
    assert "flow_ml_per_1000=22" in messages
    assert "12345678" not in messages
    assert config.hex() not in messages
    h._logger.debug.reset_mock()
    h._notification_callback(FFF2, _warm_drive_status(2, 30, 25))
    h._update_fuel_tracking(60)
    assert "basis=pump_frequency" in "\n".join(_debug_messages(h))


@pytest.mark.asyncio
async def test_neo_tx_debug_redacts_password_without_altering_write():
    h = coordinator_for_layout(True)
    h._is_hcalory_device = False
    h._hcalory_write_char = None
    h._client = SimpleNamespace(write_gatt_char=AsyncMock())
    packet = bytearray.fromhex("290d5c006add114d123456780141c8")
    await h._write_gatt(packet)
    assert h._client.write_gatt_char.await_args.args[1] == packet
    messages = "\n".join(_debug_messages(h))
    assert "Neo TX" in messages
    assert "12345678" not in messages
    assert "290d5c006add114d000000000141c8" in messages


@pytest.mark.parametrize("raw_frequency", range(256))
def test_neo_complete_receive_pipeline_preserves_every_pump_byte(raw_frequency):
    """Both Neo APK versions read byte16; assembly must not mask its value."""
    h = coordinator_for_layout(True, name="Air Heater")
    config = neo_config_response()
    config[16] = 1
    h._notification_callback(FFF2, config)
    frame = _warm_drive_status(2, 30, raw_frequency)
    frame[7:9] = (4492).to_bytes(2, "big")
    frame[18:20] = (180).to_bytes(2, "big")
    h._notification_callback(FFF2, frame[:20])
    h._notification_callback(FFF2, frame[20:])
    # A following metadata packet must not overwrite runtime telemetry.
    h._notification_callback(FFF2, config)
    assert h.data["motor_speed"] == 4492
    assert h.data["fire_temperature"] == 180
    assert h.data["pump_frequency"] == raw_frequency / 10



def test_neo_positive_pump_evidence_survives_zero_and_persists_without_losing_options():
    h = coordinator_for_layout(True)
    h._notification_callback(FFF2, _warm_drive_status(2, 30, 0))
    assert h.data.get("neo_pump_frequency_observed") is not True
    h._notification_callback(FFF2, _warm_drive_status(2, 30, 25))
    assert h.data["neo_pump_frequency_observed"] is True
    h._notification_callback(FFF2, _warm_drive_status(2, 30, 0, raw_state=0))
    assert h.data["neo_pump_frequency_observed"] is True
    h.config_entry.data = {"neo_controller_type": "air", "fuel_rates": {"1": 0.12}}
    def update_entry(entry, *, data):
        entry.data = data
    update = MagicMock(side_effect=update_entry)
    h.hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update))
    h._remember_neo_pump_frequency()
    h._remember_neo_pump_frequency()
    update.assert_called_once()
    assert h.config_entry.data == {
        "neo_controller_type": "air", "fuel_rates": {"1": 0.12},
        "neo_pump_frequency_observed": True,
    }


def test_neo_configuration_probe_does_not_persist_pump_evidence():
    h = coordinator_for_layout(True)
    h._configuration_probe = True
    h.hass = MagicMock()
    h._remember_neo_pump_frequency()
    h.hass.config_entries.async_update_entry.assert_not_called()


def _htb1_config() -> bytearray:
    """5C16 bounds reported by FarmerJack69's HTB1: 1.5-5.5 Hz, 1550-4500 rpm, 22 mL."""
    frame = neo_config_response()
    frame[6] = 15
    frame[7] = 55
    frame[8:10] = (1550).to_bytes(2, "big")
    frame[10:12] = (4500).to_bytes(2, "big")
    frame[16] = 1
    return frame


def _status_with_rpm(run_type: int, target: int, pump_tenths_hz: int, rpm: int, raw_state: int = 5) -> bytearray:
    frame = _warm_drive_status(run_type, target, pump_tenths_hz, raw_state=raw_state)
    frame[7:9] = rpm.to_bytes(2, "big")
    return frame


def test_5c16_stores_pump_and_fan_bounds() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, _htb1_config())

    assert coordinator.data["neo_pump_min_raw"] == 15
    assert coordinator.data["neo_pump_max_raw"] == 55
    assert coordinator.data["neo_fan_min_rpm"] == 1550
    assert coordinator.data["neo_fan_max_rpm"] == 4500
    assert coordinator.data["pump_type"] == 1


def test_neo_fan_rpm_estimate_used_when_pump_hz_stays_zero() -> None:
    """HTB1-style frames keep pump Hz at 0, so fuel uses the labelled fan-rpm estimate."""
    coordinator = coordinator_for_layout(True, name="Sunster Neo")
    coordinator._total_fuel_consumed = 0.0
    coordinator._daily_fuel_consumed = 0.0
    coordinator._fuel_consumed_since_reset = 0.0
    coordinator._update_fuel_remaining = MagicMock()
    coordinator._notification_callback(FFF2, _htb1_config())
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 0, 4500))

    assert coordinator.data["pump_frequency"] == 0.0
    assert coordinator._neo_pump_fuel_rate() is None
    assert coordinator._neo_fan_rpm_fuel_rate() == pytest.approx(0.4356)
    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(0.4356)

    coordinator._update_fuel_tracking(3600)
    assert coordinator.data["hourly_fuel_consumption"] == 0.44
    assert coordinator.data["fuel_estimate_source"] == "fan_rpm_estimate"
    assert coordinator._total_fuel_consumed == pytest.approx(0.4356)


def test_neo_live_pump_hz_still_beats_fan_rpm_estimate() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, _htb1_config())
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 25, 4500))

    assert coordinator._neo_pump_fuel_rate() == pytest.approx(0.198)
    assert coordinator._neo_fan_rpm_fuel_rate() is None
    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(0.198)


def test_neo_fan_rpm_estimate_requires_controller_bounds_and_live_rpm() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, neo_config_response())
    coordinator.data["pump_type"] = 1
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 0, 4500))
    assert coordinator._neo_fan_rpm_fuel_rate() is None
    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(0.16)

    coordinator._notification_callback(FFF2, _htb1_config())
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 0, 0))
    assert coordinator._neo_fan_rpm_fuel_rate() is None
    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(0.16)


@pytest.mark.parametrize(
    ("rpm", "litres_per_hour"),
    [(1550, 0.1188), (3025, 0.2772), (4500, 0.4356), (1200, 0.1188), (4800, 0.4356)],
)
def test_neo_fan_rpm_estimate_maps_and_clamps_controller_ranges(
    rpm: int, litres_per_hour: float
) -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._notification_callback(FFF2, _htb1_config())
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 0, rpm))

    assert coordinator._neo_fan_rpm_fuel_rate() == pytest.approx(litres_per_hour)


def test_neo_fan_rpm_estimate_debug_basis_is_labelled() -> None:
    coordinator = coordinator_for_layout(True)
    coordinator._total_fuel_consumed = 0.0
    coordinator._daily_fuel_consumed = 0.0
    coordinator._fuel_consumed_since_reset = 0.0
    coordinator._update_fuel_remaining = MagicMock()
    coordinator._notification_callback(FFF2, _htb1_config())
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 0, 4500))
    coordinator._update_fuel_tracking(60)

    assert "basis=fan_rpm_estimate" in "\n".join(_debug_messages(coordinator))


def test_neo_fan_rpm_estimate_can_be_turned_off() -> None:
    coordinator = coordinator_for_layout(True, name="Sunster Neo")
    coordinator.config_entry.data["neo_fan_rpm_fuel"] = False
    coordinator._notification_callback(FFF2, _htb1_config())
    coordinator._notification_callback(FFF2, _status_with_rpm(2, 20, 0, 4500))

    assert coordinator._neo_fan_rpm_fuel_rate() is None
    assert coordinator._calculate_fuel_consumption(3600) == pytest.approx(0.16)
