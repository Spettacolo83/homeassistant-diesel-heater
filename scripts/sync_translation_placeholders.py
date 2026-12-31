#!/usr/bin/env python3
# Community translators: replace English placeholder values in translations/*.json
# (copied from en.json) with proper localized strings.
#
# Locale stems come from homeassistant.generated.languages.LANGUAGES (same set
# Home Assistant uses for the UI). See:
# https://developers.home-assistant.io/docs/creating_integration_manifest/#translations-for-custom-integrations

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "diesel_heater"
STRINGS = INTEGRATION / "strings.json"
TRANSLATIONS = INTEGRATION / "translations"


def homeassistant_languages() -> list[str]:
    try:
        from homeassistant.generated.languages import LANGUAGES  # noqa: PLC0415
    except ImportError:
        print(
            "Install homeassistant in this environment to read generated LANGUAGES",
            file=sys.stderr,
        )
        raise
    return sorted(code for code in LANGUAGES if code != "en")


def main() -> None:
    en = json.loads(STRINGS.read_text(encoding="utf-8"))
    (TRANSLATIONS / "en.json").write_text(
        json.dumps(en, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    allowed = set(homeassistant_languages()) | {"en"}
    for path in list(TRANSLATIONS.glob("*.json")):
        if path.stem not in allowed:
            path.unlink()

    for code in homeassistant_languages():
        path = TRANSLATIONS / f"{code}.json"
        if code == "pl":
            continue
        if not path.exists():
            shutil.copyfile(TRANSLATIONS / "en.json", path)

    print("Synced", len(list(TRANSLATIONS.glob("*.json"))), "translation files (HA LANGUAGES)")


if __name__ == "__main__":
    main()