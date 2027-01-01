"""Translation catalogs share en.json structure (Home Assistant custom integration)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "diesel_heater"
TRANSLATIONS = INTEGRATION / "translations"


def leaf_keys(data: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out |= leaf_keys(value, path)
        else:
            out.add(path)
    return out


@pytest.fixture(name="en_keys")
def en_keys_fixture() -> set[str]:
    en = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    return leaf_keys(en)


def test_strings_json_matches_en() -> None:
    strings = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))
    en = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    assert strings == en


@pytest.mark.parametrize(
    "path",
    sorted(p for p in TRANSLATIONS.glob("*.json") if p.name != "en.json"),
    ids=lambda p: p.stem,
)
def test_locale_has_same_keys_as_en(path: Path, en_keys: set[str]) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    keys = leaf_keys(data)
    assert keys == en_keys


def test_translation_locale_file_set() -> None:
    """Translation stems match the integration fixture (HA UI langs + documented extras)."""
    catalog = json.loads(
        (Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "expected_translation_locales.json").read_text(
            encoding="utf-8"
        )
    )
    stems = {p.stem for p in TRANSLATIONS.glob("*.json")}
    assert stems == set(catalog)


def _leaves(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_leaves(value, path))
        else:
            out[path] = value
    return out


@pytest.mark.parametrize(
    "path",
    sorted(p for p in TRANSLATIONS.glob("*.json") if p.name != "en.json"),
    ids=lambda p: p.stem,
)
def test_locale_placeholders_match_en(path: Path) -> None:
    """Placeholder names must not be translated; code supplies them by name."""
    import re

    en = _leaves(json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8")))
    local = _leaves(json.loads(path.read_text(encoding="utf-8")))
    placeholders = lambda text: sorted(re.findall(r"\{[^}]+\}", text))  # noqa: E731
    mismatched = [key for key in en if placeholders(local[key]) != placeholders(en[key])]
    assert not mismatched, {"locale": path.stem, "keys": mismatched}


def test_entity_translation_keys_exist_in_catalog() -> None:
    """Every entity translation_key used in code needs a catalog entry.

    Covers literal keys plus the dynamic-key call sites (aux sensors,
    HeatGenie component binary sensors, FDIK buttons, BLF entities) that a
    literal scan cannot see.
    """
    import re

    en = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    entity_keys = {key for platform in en["entity"].values() for key in platform}
    other_keys = set(en.get("exceptions", {})) | set(en.get("selector", {}))

    literal_keys: set[str] = set()
    for source in INTEGRATION.glob("*.py"):
        text = source.read_text(encoding="utf-8")
        literal_keys.update(re.findall(r'translation_key\s*=\s*"([a-z0-9_]+)"', text))
    assert literal_keys <= entity_keys | other_keys, sorted(literal_keys - entity_keys - other_keys)

    dynamic_keys = {
        # HeatGenie component binary sensors
        "pump_active",
        "fan_active",
        "glow_plug_active",
        # Aux temperature / Cronus duration sensors
        "cronus_external_temperature",
        "cronus_coolant_temperature",
        "cronus_duration",
        "cronus_max_duration",
        "fire_temperature",
        "hot_water_temperature",
        "water_temperature",
        "intake_temperature",
        "outlet_temperature",
        # FDIK control buttons
        "level_up",
        "level_down",
        "level_mode",
        "temperature_mode",
        # BLF entities
        "blf_running_mode",
        "blf_water_preset",
        "blf_error",
        "stop",
        "room_target",
        "water_target",
        "target_coolant_temperature",
    }
    assert dynamic_keys <= entity_keys, sorted(dynamic_keys - entity_keys)


def test_state_and_option_keys_exist_in_catalog() -> None:
    """Static state/option keys from state_keys.py need state translations."""
    from custom_components.diesel_heater import state_keys

    en = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    state_leaf_keys: set[str] = set()
    for platform in en["entity"].values():
        for body in platform.values():
            if isinstance(body, dict) and isinstance(body.get("state"), dict):
                state_leaf_keys.update(body["state"])

    mappings = [
        value
        for name, value in vars(state_keys).items()
        if name.endswith(("_STATE_KEYS", "_OPTION_KEYS")) and isinstance(value, dict)
    ]
    assert mappings
    used = {key for mapping in mappings for key in mapping.values()}
    assert used <= state_leaf_keys, sorted(used - state_leaf_keys)
    # Backlight off option and HeatGenie running steps are not in state_keys
    # mappings but are shown to users as state values.
    assert "backlight_off" in en["entity"]["select"]["backlight_select"]["state"]
    assert "unknown_step" in en["entity"]["sensor"]["running_step"]["state"]
    assert "unknown_mode" in en["entity"]["sensor"]["running_mode"]["state"]
    running_step_states = en["entity"]["sensor"]["running_step"]["state"]
    assert {key for key in en["entity"]["sensor"]["running_mode"]["state"] if key.startswith("heatgenie_")} <= set(
        running_step_states
    )


def test_protocol_fault_keys_exist_in_error_code_catalog() -> None:
    """Every fault key emitters can return must appear in error_code.state."""
    from custom_components.diesel_heater.state_keys import (
        AA55_FAULT_STATE_KEYS,
        AA66_FAULT_STATE_KEYS,
        ABBA_FAULT_STATE_KEYS,
        FAULT_NO_FAULT,
        FAULT_UNRECOGNISED,
        FDIK_FAULT_STATE_KEYS,
        HEATGENIE_FAULT_STATE_KEYS,
        WARM_DRIVE_FAULT_STATE_KEYS,
        _hcalory_fault_key,
    )

    en = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
    fault_states = en["entity"]["sensor"]["error_code"]["state"]
    fault_states |= en["entity"]["sensor"]["fdik_fault_code"]["state"]
    emitted: set[str] = {FAULT_NO_FAULT, FAULT_UNRECOGNISED}
    for table in (
        AA55_FAULT_STATE_KEYS,
        AA66_FAULT_STATE_KEYS,
        ABBA_FAULT_STATE_KEYS,
        HEATGENIE_FAULT_STATE_KEYS,
        WARM_DRIVE_FAULT_STATE_KEYS,
    ):
        emitted.update(table.values())
    emitted.update(FDIK_FAULT_STATE_KEYS.values())
    for code in range(1, 12):
        emitted.add(_hcalory_fault_key(code, False))
    for major in range(16):
        for minor in range(16):
            err = (major << 4) | minor
            if err:
                emitted.add(_hcalory_fault_key(err, True))
    missing = sorted(emitted - set(fault_states))
    assert not missing, missing[:20]
