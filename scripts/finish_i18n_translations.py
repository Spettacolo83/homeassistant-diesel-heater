#!/usr/bin/env python3
"""Sync strings.json, every HA UI language, and merged community pl.json."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path("/root/codex-work/diesel-frenck-high-altitude-20261231")
INTEGRATION = REPO / "custom_components" / "diesel_heater"
TRANSLATIONS = INTEGRATION / "translations"
STRINGS = INTEGRATION / "strings.json"
PL_SOURCE = Path("/tmp/pl-234/pl.json")
SYNC = REPO / "scripts" / "sync_translation_placeholders.py"


def deep_merge(base: dict, extra: dict) -> None:
    for key, value in extra.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            deep_merge(base[key], value)
        else:
            base[key] = value


def merge_polish(en: dict) -> dict:
    if not PL_SOURCE.is_file():
        raise SystemExit(f"missing community Polish file: {PL_SOURCE}")
    pl = json.loads(PL_SOURCE.read_text(encoding="utf-8"))
    merged = json.loads(json.dumps(en))
    for section in ("entity", "config", "options", "exceptions", "selector", "services"):
        if section in pl:
            merged.setdefault(section, {})
            deep_merge(merged[section], pl[section])
    return merged


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    en = json.loads(STRINGS.read_text(encoding="utf-8"))
    write_json(TRANSLATIONS / "en.json", en)
    write_json(TRANSLATIONS / "pl.json", merge_polish(en))

    # English placeholders for every HA UI language (see homeassistant.generated.languages).
    subprocess.run([sys.executable, str(SYNC)], check=True, cwd=REPO)
    write_json(TRANSLATIONS / "pl.json", merge_polish(en))

    count = len(list(TRANSLATIONS.glob("*.json")))
    from homeassistant.generated.languages import LANGUAGES  # noqa: PLC0415

    print(f"translations: {count} files (HA LANGUAGES has {len(LANGUAGES)} including en)")


if __name__ == "__main__":
    main()