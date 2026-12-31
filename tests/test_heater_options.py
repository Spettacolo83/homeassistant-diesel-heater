"""Options must follow validated heater capabilities and preserve hidden data."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.diesel_heater.config_flow import VevorHeaterOptionsFlowHandler

COMMON = {"preset_away_temp", "preset_comfort_temp"}
OFFSET = {"external_temp_sensor", "auto_offset_max"}


def flow(mode, neo=False, data=None):
    result = VevorHeaterOptionsFlowHandler()
    result._config_entry = MagicMock()
    result._config_entry.data = {"external_temp_sensor": "sensor.room", **(data or {})}
    result._config_entry.runtime_data = SimpleNamespace(protocol_mode=mode, is_dz06_neo=neo)
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,expected",
    [
        (1, COMMON | OFFSET | {"pin"}),
        (2, COMMON | OFFSET | {"pin"}),
        (3, COMMON | OFFSET | {"pin"}),
        (4, COMMON | OFFSET | {"pin", "force_temp_unit"}),
        (5, COMMON | {"force_temp_unit"}),
        (6, COMMON | OFFSET | {"pin", "force_temp_unit"}),
        (7, COMMON | {"pin", "force_temp_unit"}),
        (8, COMMON),
        (9, {"cronus_heater_model"}),
    ],
)
async def test_detected_family_options(mode, expected):
    f = flow(mode)
    form = await f.async_step_init()
    if mode != 9:
        expected = expected | {"fuel_rates"}
    credentials = {"pin", "neo_password"}
    connection = {"connection_settings"}
    assert {k.schema for k in form["data_schema"].schema} == (expected - credentials) | connection


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [0, 5])
@pytest.mark.parametrize("controller_type", [None, "air", "water"])
async def test_split_transport_has_only_neo_password_and_presets(mode, controller_type):
    f = flow(mode, neo=True, data={"neo_controller_type": controller_type})
    form = await f.async_step_init()
    assert {k.schema for k in form["data_schema"].schema} == COMMON | {"connection_settings", "fuel_rates"}


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [5, 7, 8, 9])
async def test_saving_supported_options_does_not_clear_hidden_settings(mode):
    f = flow(mode, data={"auto_offset_max": 4, "neo_password": 123456789})
    await f.async_step_init({"preset_away_temp": 12, "cronus_heater_model": "unconfigured"})
    saved = f.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved["external_temp_sensor"] == "sensor.room"
    assert saved["auto_offset_max"] == 4
    assert saved["neo_password"] == 123456789
    assert ("cronus_heater_model" in saved) == (mode == 9)
    assert ("preset_away_temp" in saved) == (mode != 9)


@pytest.mark.asyncio
async def test_unloaded_entry_keeps_recovery_credentials_without_cronus_guess():
    f = flow(None)
    form = await f.async_step_init()
    keys = {k.schema for k in form["data_schema"].schema}
    assert keys == {"connection_settings"}
    assert "cronus_heater_model" not in keys


@pytest.mark.asyncio
async def test_saved_warm_drive_identity_recovers_password_without_coordinator():
    f = flow(None, data={"neo_controller_type": "water"})
    form = await f.async_step_init()
    assert {k.schema for k in form["data_schema"].schema} == COMMON | {"connection_settings", "fuel_rates"}


@pytest.mark.asyncio
async def test_validated_protocol_overrides_stale_stored_identity():
    f = flow(9, data={"neo_controller_type": "air"})
    form = await f.async_step_init()
    assert {k.schema for k in form["data_schema"].schema} == {"cronus_heater_model", "connection_settings"}


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [1, 2, 3, 4, 5, 6, 7, 8, 9])
async def test_unloaded_options_match_last_validated_family(mode):
    online = flow(mode)
    offline = flow(None, data={"validated_protocol_mode": mode})
    offline._config_entry.runtime_data = None
    assert offline._applicable_options() == online._applicable_options()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [1, 2, 3, 4])
async def test_vevor_never_shows_foreign_settings_even_if_stored(mode):
    f = flow(mode, data={"neo_password": 100000000, "cronus_heater_model": "air"})
    form = await f.async_step_init()
    keys = {key.schema for key in form["data_schema"].schema}
    assert not keys & {"neo_password", "cronus_heater_model"}


@pytest.mark.asyncio
async def test_unloaded_validated_neo_does_not_expose_aa_options():
    f = flow(None, data={"validated_protocol_mode": 0, "validated_neo_transport": True})
    f._config_entry.runtime_data = None
    assert f._applicable_options() == COMMON | {
        "neo_password",
        "neo_fan_rpm_fuel",
        "pump_delivery_ul",
        "automatic_adapter_recovery",
        "connection_policy",
        "bluetooth_source",
    }


@pytest.mark.asyncio
async def test_retry_without_family_can_repair_stored_pin():
    f = flow(None, data={"pin": 4321})
    f._config_entry.runtime_data = None
    form = await f.async_step_init()
    assert {k.schema for k in form["data_schema"].schema} == {"connection_settings"}


def test_connection_settings_section_has_field_labels():
    """Home Assistant reads Connection settings labels from the section."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components" / "diesel_heater"
    for name in ("strings.json", "translations/en.json"):
        data = json.loads((root / name).read_text(encoding="utf-8"))
        step = data["options"]["step"]["init"]
        section = step["sections"]["connection_settings"]
        expected = {
            key: step["data"][key]
            for key in (
                "connection_policy",
                "automatic_adapter_recovery",
                "pin",
                "neo_password",
                "bluetooth_source",
            )
            if key in step["data"]
        }
        assert expected
        assert section.get("data") == expected
