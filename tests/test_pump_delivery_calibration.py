"""Per-heater pump delivery affects only future pump-derived estimates."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.diesel_heater import config_flow
from custom_components.diesel_heater.fuel import pump_delivery_for_type
from tests.test_configurable_fuel import account, coordinator
from tests.test_coordinator import create_mock_coordinator
from tests.test_dz06_neo import FFF2, _htb1_config, _status_with_rpm, coordinator_for_layout
from tests.test_heater_options import flow


@pytest.mark.parametrize("pump_type,nominal", [(0, 16), (1, 22), (2, 28), (3, 32)])
@pytest.mark.parametrize("name", ["Air Heater", "Sunster Neo"])
@pytest.mark.parametrize("live_pump", [True, False])
def test_defaults_and_calibration_cover_both_neo_families(pump_type, nominal, name, live_pump):
    c = coordinator_for_layout(True, name=name)
    c._notification_callback(FFF2, _htb1_config())
    c.data["pump_type"] = pump_type
    c._notification_callback(FFF2, _status_with_rpm(2, 20, 55 if live_pump else 0, 4500))
    assert c._calculate_fuel_consumption(3600) == pytest.approx(5.5 * nominal * 0.0036)
    c.config_entry.data["pump_delivery_ul"] = 23.4
    assert c._calculate_fuel_consumption(3600) == pytest.approx(5.5 * 23.4 * 0.0036)
    if live_pump:
        assert c._neo_fan_rpm_fuel_rate() is None


@pytest.mark.parametrize("live_pump", [True, False])
def test_calibration_changes_only_future_totals(live_pump):
    c = coordinator_for_layout(True)
    c._notification_callback(FFF2, _htb1_config())
    c._notification_callback(FFF2, _status_with_rpm(2, 20, 55 if live_pump else 0, 4500))
    c._total_fuel_consumed = 10.0
    c._daily_fuel_consumed = 2.0
    c._fuel_consumed_since_reset = 1.0
    c._update_fuel_remaining = MagicMock()
    c._update_fuel_tracking(3600)
    before = (c._total_fuel_consumed, c._daily_fuel_consumed, c._fuel_consumed_since_reset)
    c.config_entry.data["pump_delivery_ul"] = 23.4
    assert (c._total_fuel_consumed, c._daily_fuel_consumed, c._fuel_consumed_since_reset) == before
    c._update_fuel_tracking(3600)
    after = (c._total_fuel_consumed, c._daily_fuel_consumed, c._fuel_consumed_since_reset)
    assert after == pytest.approx(tuple(x + 0.46332 for x in before))
    assert c.data["hourly_fuel_consumption"] == 0.46
    c.data["running_step"] = 0
    assert c._calculate_fuel_consumption(3600) == 0


@pytest.mark.parametrize("bad", [None, True, False, 0, -1, "bad", "nan", "inf", float("nan"), float("inf"), 10**400])
def test_invalid_saved_calibration_uses_nominal(bad):
    assert pump_delivery_for_type(2, bad) == 28
    assert pump_delivery_for_type(None, bad) is None


@pytest.mark.parametrize("mode", range(1, 10))
def test_other_families_ignore_even_stale_calibration(mode):
    c = create_mock_coordinator()
    c._protocol_mode = mode
    c.config_entry = SimpleNamespace(data={})
    c.data.update(pump_frequency=5.5, pump_type=1, set_level=3, running_mode=1)
    c._is_running_for_tracking = lambda: True
    original = c._calculate_fuel_consumption(3600)
    c.config_entry.data["pump_delivery_ul"] = 99.9
    assert c._calculate_fuel_consumption(3600) == original


def test_controller_reported_session_totals_are_not_scaled():
    c = coordinator()
    c.config_entry.data["pump_delivery_ul"] = 99.9
    account(c, 10, 20)
    account(c, 11, 30)
    assert c._total_fuel_consumed == pytest.approx(0.1)
    assert c.data["hcalory_session_fuel_litres"] == 0.3


class Section:
    def __init__(self, schema, options):
        self.schema, self.options = schema, options

    def __call__(self, value):
        return self.schema(value)


@pytest.mark.asyncio
@pytest.mark.parametrize("pump_type,nominal", [(0, 16), (1, 22), (2, 28), (3, 32)])
async def test_collapsed_field_uses_each_pump_default(monkeypatch, pump_type, nominal):
    monkeypatch.setattr(config_flow, "section", Section)
    f = flow(0, neo=True)
    f.config_entry.runtime_data.data = {"pump_type": pump_type}
    form = await f.async_step_init()
    rates = next(v for k, v in form["data_schema"].schema.items() if k.schema == "fuel_rates")
    assert rates.options == {"collapsed": True}
    assert rates.schema({})["pump_delivery_ul"] == nominal
    assert rates.schema({"pump_delivery_ul": 23.456})["pump_delivery_ul"] == 23.456
    assert "pump_delivery_ul" not in {k.schema for k in form["data_schema"].schema}


@pytest.mark.asyncio
async def test_save_restore_and_omission_preserve_calibration_without_reload():
    f = flow(0, neo=True, data={"neo_password": 123456789})
    await f.async_step_init({"fuel_rates": {"pump_delivery_ul": "23.4", "neo_fan_rpm_fuel": False}})
    saved = f.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved["pump_delivery_ul"] == 23.4
    assert saved["neo_password"] == 123456789
    assert saved["neo_fan_rpm_fuel"] is False
    f.hass.config_entries.async_schedule_reload.assert_not_called()
    f.config_entry.data = saved
    await f.async_step_init({})
    assert f.hass.config_entries.async_update_entry.call_args.kwargs["data"]["pump_delivery_ul"] == 23.4
    assert pump_delivery_for_type(0, saved["pump_delivery_ul"]) == 23.4


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, -1, True, None, "bad", "nan", "inf", float("inf")])
async def test_invalid_form_never_saves(bad):
    f = flow(0, neo=True)
    result = await f.async_step_init({"fuel_rates": {"pump_delivery_ul": bad}})
    assert result["errors"] == {"fuel_rates": "invalid_pump_delivery"}
    f.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11])
async def test_non_pump_families_never_expose_or_accept_field(mode):
    f = flow(mode)
    assert "pump_delivery_ul" not in f._applicable_options()
    await f.async_step_init({"pump_delivery_ul": 23.4})
    assert "pump_delivery_ul" not in f.hass.config_entries.async_update_entry.call_args.kwargs["data"]


@pytest.mark.asyncio
async def test_offline_validated_neo_can_keep_calibration():
    f = flow(None, data={"validated_neo_transport": True, "pump_delivery_ul": 23.4})
    f.config_entry.runtime_data = None
    assert "pump_delivery_ul" in f._applicable_options()
    await f.async_step_init({})
    assert f.hass.config_entries.async_update_entry.call_args.kwargs["data"]["pump_delivery_ul"] == 23.4


@pytest.mark.asyncio
async def test_unknown_pump_configuration_does_not_silently_become_22(monkeypatch):
    monkeypatch.setattr(config_flow, "section", Section)
    f = flow(0, neo=True)
    f.config_entry.runtime_data.data = {}
    form = await f.async_step_init()
    rates = next(v for k, v in form["data_schema"].schema.items() if k.schema == "fuel_rates")
    assert "pump_delivery_ul" not in rates.schema({})
    await f.async_step_init({"fuel_rates": rates.schema({})})
    saved = f.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert "pump_delivery_ul" not in saved


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, -1, True, "nan", "inf"])
async def test_invalid_direct_input_is_also_rejected(bad):
    f = flow(0, neo=True)
    result = await f.async_step_init({"pump_delivery_ul": bad})
    assert result["errors"] == {"fuel_rates": "invalid_pump_delivery"}
    f.hass.config_entries.async_update_entry.assert_not_called()


def test_calibration_is_per_heater_and_survives_coordinator_recreation():
    first = coordinator_for_layout(True)
    second = coordinator_for_layout(True)
    for c in (first, second):
        c.data.update(pump_type=1, pump_frequency=5.5, running_step=3)
    first.config_entry.data["pump_delivery_ul"] = 23.4
    first._is_running_for_tracking = lambda: True
    second._is_running_for_tracking = lambda: True
    assert first._calculate_fuel_consumption(3600) == pytest.approx(0.46332)
    assert second._calculate_fuel_consumption(3600) == pytest.approx(0.4356)
    replacement = coordinator_for_layout(True)
    replacement.config_entry.data = dict(first.config_entry.data)
    replacement.data = dict(first.data)
    replacement._is_running_for_tracking = lambda: True
    assert replacement._calculate_fuel_consumption(3600) == pytest.approx(0.46332)


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [{"mxr_config": True}, {"blf": True}])
async def test_separate_coordinators_do_not_offer_calibration(data):
    from custom_components.diesel_heater import mxr_protocol
    from custom_components.diesel_heater.blf import CONF_BLF

    key = mxr_protocol.MXR_CONFIG if "mxr_config" in data else CONF_BLF
    f = flow(None, data={key: True})
    assert "pump_delivery_ul" not in f._applicable_options()
