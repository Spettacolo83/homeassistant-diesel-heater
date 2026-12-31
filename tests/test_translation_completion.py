"""Non-English locales must not reuse English strings unless documented.

English-identical leaves (brands, loanwords, units such as "45L") are listed
per locale in tests/fixtures/translation_identical_terms.json. Regenerate it
with scripts/generate_translation_allowlist.py when catalogs change; the test
fails on undocumented English reuse and on stale allowlist entries.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TRANSLATIONS = ROOT / "custom_components" / "diesel_heater" / "translations"
ENGLISH = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
ALLOWLIST = json.loads((ROOT / "tests" / "fixtures" / "translation_identical_terms.json").read_text(encoding="utf-8"))


def _leaves(data, prefix=()):
    if isinstance(data, dict):
        return {path: value for key, child in data.items() for path, value in _leaves(child, (*prefix, key)).items()}
    assert isinstance(data, str), prefix
    return {".".join(prefix): data}


def test_allowlist_locales_are_real_translation_files() -> None:
    stems = {path.stem for path in TRANSLATIONS.glob("*.json")} - {"en"}
    assert set(ALLOWLIST) <= stems


@pytest.mark.parametrize(
    "path",
    sorted(p for p in TRANSLATIONS.glob("*.json") if p.stem != "en"),
    ids=lambda p: p.stem,
)
def test_no_undocumented_english_catalog_reuse(path):
    source = _leaves(ENGLISH)
    local = _leaves(json.loads(path.read_text(encoding="utf-8")))
    assert local.keys() == source.keys()
    identical = {key for key, text in local.items() if text == source[key]}
    documented = ALLOWLIST.get(path.stem, {})
    assert identical == set(documented), {
        "locale": path.stem,
        "undocumented_english": sorted(identical - set(documented))[:25],
        "stale_allowlist_entries": sorted(set(documented) - identical)[:25],
    }
    for key in identical:
        assert documented[key]["text"] == source[key]
        assert documented[key]["reason"]
