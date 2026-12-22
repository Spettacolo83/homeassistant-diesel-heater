"""Merged Neo fuel options and estimates must survive intentional release."""

import pytest

from custom_components.diesel_heater import coordinator as source

from .test_ble_operations import characteristic
from .test_connection_policy import releasing_heater
from .test_heater_options import flow


@pytest.mark.parametrize("calibration", [22.0, 23.4])
@pytest.mark.parametrize("warm_drive", [False, True])
@pytest.mark.parametrize("frequency,expected", [(0.0, 0.4356), (2.5, 0.198)])
async def test_neo_fuel_estimate_survives_intentional_release(warm_drive, frequency, expected, calibration):
    h, client = releasing_heater(0)
    h.config_entry.data["pump_delivery_ul"] = calibration
    expected *= calibration / 22.0
    h._ble_device.name = "Air Heater" if warm_drive else "Neo"
    h._is_abba_device = True
    h._characteristic = characteristic(source.DZ06_NEO_NOTIFY_UUID, "notify")
    h._abba_write_char = characteristic(source.DZ06_NEO_WRITE_UUID, "write")
    h.data.update(
        neo_raw_state=5,
        neo_run_type=2,
        running_step=source.RUNNING_STEP_RUNNING,
        pump_frequency=frequency,
        pump_type=1,
        motor_speed=4500,
        neo_pump_min_raw=15,
        neo_pump_max_raw=55,
        neo_fan_min_rpm=1550,
        neo_fan_max_rpm=4500,
    )
    assert h._calculate_fuel_consumption(3600) == pytest.approx(expected)
    await h._finish_ble_operation()
    assert not client.is_connected
    assert h.is_dz06_neo
    assert h._neo_poll_reply is None
    assert h._calculate_fuel_consumption(3600) == pytest.approx(expected)


async def test_saving_connection_and_fuel_options_preserves_both():
    f = flow(0, neo=True, data={"neo_password": 123456789})
    await f.async_step_init(
        {
            "connection_settings": {
                "connection_policy": "release_between_polls",
                "automatic_adapter_recovery": False,
            },
            "fuel_rates": {"neo_fan_rpm_fuel": False, "pump_delivery_ul": 23.4},
        }
    )
    saved = f.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved["connection_policy"] == "release_between_polls"
    assert saved["automatic_adapter_recovery"] is False
    assert saved["neo_fan_rpm_fuel"] is False
    assert saved["pump_delivery_ul"] == 23.4
    assert saved["neo_password"] == 123456789
    f.hass.config_entries.async_schedule_reload.assert_called_once()
