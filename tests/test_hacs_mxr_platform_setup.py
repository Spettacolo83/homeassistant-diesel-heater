"""Regression coverage for MXR platform dispatch and legacy file migration."""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components import diesel_heater
from custom_components.diesel_heater import mxr_protocol as wire
from custom_components.diesel_heater import select, sensor
from custom_components.diesel_heater.connection_source_sensor import ConnectionSourceSensor
from custom_components.diesel_heater.mxr_entities import MXRExchanger, MXRProtocol, MXRSelect, MXRSignalStrength


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", [select, sensor])
@pytest.mark.parametrize("transport", [wire.A201, wire.FD50])
async def test_mxr_platform_setup_without_generic_protocol_mode(platform, transport):
    coordinator = SimpleNamespace(
        address="11:22:33:44:55:66",
        data={wire.MODE: 1, wire.LEVEL: 2},
        async_add_listener=MagicMock(),
        last_update_success=True,
        session=SimpleNamespace(identity=SimpleNamespace(service=transport)),
    )
    entry = SimpleNamespace(data={wire.MXR_CONFIG: True}, runtime_data=coordinator)
    add = MagicMock()
    await platform.async_setup_entry(MagicMock(), entry, add)
    add.assert_called_once()
    entities = add.call_args.args[0]
    assert len(entities) == (2 if platform is select else 4)
    assert all(entity.coordinator is coordinator for entity in entities)
    if platform is select:
        assert all(isinstance(entity, MXRSelect) for entity in entities)
        assert [entity.dp for entity in entities] == [wire.MODE, wire.LEVEL]
        assert [entity._attr_options for entity in entities] == [
            ["smart", "auto"],
            ["1", "2", "3"],
        ]
    else:
        assert [type(entity) for entity in entities] == [
            MXRExchanger,
            MXRProtocol,
            MXRSignalStrength,
            ConnectionSourceSensor,
        ]
        assert entities[1].native_value == "Tuya BLE"


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", [False, True])
async def test_legacy_storage_filesystem_operations_run_in_executor(tmp_path, monkeypatch, missing):
    import os
    import shutil

    storage = tmp_path / "storage"
    if not missing:
        storage.mkdir()
        (storage / "vevor_heater_one").write_text("original")
        (storage / "vevor_heater_two").write_text("do not replace")
        (storage / "diesel_heater_two").write_text("new data")
        (storage / "vevor_heater_directory").mkdir()
        (storage / "unrelated").write_text("leave alone")
    main_thread = threading.get_ident()
    calls = []

    def checked(function):
        def run(*args):
            assert threading.get_ident() != main_thread
            calls.append(function.__name__)
            return function(*args)

        return run

    monkeypatch.setattr(
        diesel_heater,
        "os",
        SimpleNamespace(
            path=SimpleNamespace(exists=checked(os.path.exists), isfile=checked(os.path.isfile), join=os.path.join),
            listdir=checked(os.listdir),
        ),
    )
    monkeypatch.setattr(diesel_heater, "shutil", SimpleNamespace(copy2=checked(shutil.copy2)))
    hass = SimpleNamespace(
        config=SimpleNamespace(path=lambda _: str(storage)),
        async_add_executor_job=asyncio.to_thread,
    )
    await diesel_heater.async_migrate_from_old_domain(hass)
    assert calls
    if missing:
        assert not storage.exists()
    else:
        assert (storage / "diesel_heater_one").read_text() == "original"
        assert (storage / "vevor_heater_one").read_text() == "original"
        assert (storage / "diesel_heater_two").read_text() == "new data"
        assert not (storage / "diesel_heater_directory").exists()
        assert (storage / "unrelated").read_text() == "leave alone"


@pytest.mark.asyncio
async def test_legacy_migration_continues_after_copy_failure(tmp_path, monkeypatch):
    import shutil

    (tmp_path / "vevor_heater_failed").write_text("failed")
    (tmp_path / "vevor_heater_next").write_text("next")
    real_copy = shutil.copy2

    def copy(source, destination):
        if source.endswith("_failed"):
            raise OSError("simulated permission failure")
        return real_copy(source, destination)

    monkeypatch.setattr(diesel_heater, "shutil", SimpleNamespace(copy2=copy))
    hass = SimpleNamespace(
        config=SimpleNamespace(path=lambda _: str(tmp_path)),
        async_add_executor_job=asyncio.to_thread,
    )
    await diesel_heater.async_migrate_from_old_domain(hass)
    assert not (tmp_path / "diesel_heater_failed").exists()
    assert (tmp_path / "diesel_heater_next").read_text() == "next"
