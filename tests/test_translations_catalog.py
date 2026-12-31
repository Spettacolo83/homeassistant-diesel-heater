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


def test_ha_language_file_count() -> None:
    catalog = json.loads(
        (Path(__file__).resolve().parents[1] / "scripts" / "ha_language_stems.json").read_text(
            encoding="utf-8"
        )
    )
    stems = {p.stem for p in TRANSLATIONS.glob("*.json")}
    assert stems == set(catalog)
