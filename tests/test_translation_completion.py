"""Every non-English locale must not reuse English catalog strings."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TRANSLATIONS = ROOT / "custom_components" / "diesel_heater" / "translations"
ENGLISH = json.loads((TRANSLATIONS / "en.json").read_text(encoding="utf-8"))
SKIP_ENGLISH_CHECK = {"en", "en-GB"}


def _leaves(data, prefix=()):
    if isinstance(data, dict):
        return {
            path: value
            for key, child in data.items()
            for path, value in _leaves(child, (*prefix, key)).items()
        }
    assert isinstance(data, str), prefix
    return {".".join(prefix): data}


@pytest.mark.parametrize(
    "path", sorted(p for p in TRANSLATIONS.glob("*.json") if p.stem not in SKIP_ENGLISH_CHECK),
    ids=lambda p: p.stem,
)
def test_no_english_catalog_reuse(path):
    source = _leaves(ENGLISH)
    local = _leaves(json.loads(path.read_text(encoding="utf-8")))
    assert local.keys() == source.keys()
    english_reuse = sorted(key for key, text in local.items() if text == source[key])
    assert not english_reuse, {
        "locale": path.stem,
        "count": len(english_reuse),
        "examples": english_reuse[:25],
    }
