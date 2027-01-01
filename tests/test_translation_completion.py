"""Non-English locales must not reuse English strings unless documented.

Locales other than Polish are English fallbacks until community review (`pl.json`
is the only human-reviewed translation). Those files must match `en.json` exactly.

Polish reuses some English loanwords/brands; those leaves are listed in
tests/fixtures/translation_identical_terms.json (regenerate with
scripts/generate_translation_allowlist.py when `pl.json` or `en.json` changes).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TRANSLATIONS = ROOT / "custom_components" / "diesel_heater" / "translations"
ENGLISH_PATH = TRANSLATIONS / "en.json"
ENGLISH_TEXT = ENGLISH_PATH.read_text(encoding="utf-8")
ENGLISH = json.loads(ENGLISH_TEXT)
ALLOWLIST = json.loads(
    (ROOT / "tests" / "fixtures" / "translation_identical_terms.json").read_text(encoding="utf-8")
)


def _leaves(data, prefix=()):
    if isinstance(data, dict):
        return {path: value for key, child in data.items() for path, value in _leaves(child, (*prefix, key)).items()}
    assert isinstance(data, str), prefix
    return {".".join(prefix): data}


def test_allowlist_only_covers_polish() -> None:
    assert set(ALLOWLIST.keys()) <= {"pl"}


@pytest.mark.parametrize(
    "path",
    sorted(p for p in TRANSLATIONS.glob("*.json") if p.stem not in {"en", "pl"}),
    ids=lambda p: p.stem,
)
def test_english_fallback_locales_match_en(path: Path) -> None:
    assert path.read_text(encoding="utf-8") == ENGLISH_TEXT


def test_polish_identical_terms_are_documented() -> None:
    path = TRANSLATIONS / "pl.json"
    source = _leaves(ENGLISH)
    local = _leaves(json.loads(path.read_text(encoding="utf-8")))
    assert local.keys() == source.keys()
    identical = {key for key, text in local.items() if text == source[key]}
    documented = ALLOWLIST.get("pl", {})
    assert identical == set(documented), {
        "locale": "pl",
        "undocumented_english": sorted(identical - set(documented))[:25],
        "stale_allowlist_entries": sorted(set(documented) - identical)[:25],
    }
    for key in identical:
        assert documented[key]["text"] == source[key]
        assert documented[key]["reason"]
