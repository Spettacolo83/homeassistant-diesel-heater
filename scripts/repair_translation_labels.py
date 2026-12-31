#!/usr/bin/env python3
"""Ensure strings.json state labels are human-readable English, then resync catalogs."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path("/root/codex-work/diesel-frenck-high-altitude-20261231")
INTEGRATION = REPO / "custom_components/diesel_heater"
STRINGS = INTEGRATION / "strings.json"

# FDIK fault display strings (ABBA-style numbering).
FDIK_LABELS: dict[str, str] = {
    "fdik_e02_voltage": "E02 - Voltage",
    "fdik_e03_glow_plug": "E03 - Glow plug",
    "fdik_e04_fuel_pump": "E04 - Fuel pump",
    "fdik_e05_overheating": "E05 - Overheating",
    "fdik_e06_fan": "E06 - Fan",
    "fdik_e08_flameout": "E08 - Flameout",
    "fdik_e09_temperature_sensor": "E09 - Temperature sensor",
    "fdik_e10_ignition_failed": "E10 - Ignition failed",
}


def build_label_map() -> dict[str, str]:
    from custom_components.diesel_heater.const import (  # noqa: PLC0415
        HIGH_ALTITUDE_MODE_OPTIONS,
        LANGUAGE_OPTIONS,
        PUMP_TYPE_OPTIONS,
        TANK_VOLUME_OPTIONS,
        WARM_DRIVE_PUMP_FLOW_OPTIONS,
        WARM_DRIVE_TANK_VOLUME_OPTIONS,
    )
    from custom_components.diesel_heater.state_keys import (  # noqa: PLC0415
        CBFF_LANGUAGE_OPTION_KEYS,
        CRONUS_MODE_OPTION_KEYS,
        HIGH_ALTITUDE_MODE_OPTION_KEYS,
        LANGUAGE_OPTION_KEYS,
        PUMP_TYPE_OPTION_KEYS,
        STATE_LABELS,
        TANK_VOLUME_OPTION_KEYS,
        WARM_DRIVE_PUMP_FLOW_OPTION_KEYS,
        WARM_DRIVE_TANK_VOLUME_OPTION_KEYS,
    )

    labels = dict(STATE_LABELS)
    labels.update(FDIK_LABELS)

    def add_options(wire: dict[int, str], keys: dict[int, str]) -> None:
        for code, key in keys.items():
            labels.setdefault(key, wire.get(code, key.replace("_", " ").title()))

    add_options(LANGUAGE_OPTIONS, LANGUAGE_OPTION_KEYS)
    add_options(LANGUAGE_OPTIONS, CBFF_LANGUAGE_OPTION_KEYS)
    add_options(PUMP_TYPE_OPTIONS, PUMP_TYPE_OPTION_KEYS)
    add_options(WARM_DRIVE_PUMP_FLOW_OPTIONS, WARM_DRIVE_PUMP_FLOW_OPTION_KEYS)
    add_options(TANK_VOLUME_OPTIONS, TANK_VOLUME_OPTION_KEYS)
    add_options(WARM_DRIVE_TANK_VOLUME_OPTIONS, WARM_DRIVE_TANK_VOLUME_OPTION_KEYS)
    add_options(HIGH_ALTITUDE_MODE_OPTIONS, HIGH_ALTITUDE_MODE_OPTION_KEYS)

    language_names = {
        "off": "Off",
        "english": "English",
        "chinese": "Chinese",
        "russian": "Russian",
        "german": "German",
        "turkish": "Turkish",
        "korean": "Korean",
        "french": "French",
        "polish": "Polish",
        "silent": "Silent",
    }
    labels.update(language_names)

    for _mode, key in CRONUS_MODE_OPTION_KEYS.items():
        labels.setdefault(key, key.removeprefix("cronus_").replace("_", " ").title())

    labels.setdefault("backlight_off", "Off")
    labels.setdefault("tank_none", "None")
    tank_liters = {
        "tank_4l": "4 L",
        "tank_5l": "5 L",
        "tank_7l": "7 L",
        "tank_9l": "9 L",
        "tank_10l": "10 L",
        "tank_15l": "15 L",
        "tank_20l": "20 L",
        "tank_25l": "25 L",
        "tank_30l": "30 L",
        "tank_35l": "35 L",
        "tank_40l": "40 L",
        "tank_45l": "45 L",
        "tank_50l": "50 L",
    }
    labels.update(tank_liters)

    return labels


def repair_entity_states(strings: dict, labels: dict[str, str]) -> int:
    entity = strings.setdefault("entity", {})
    updated = 0
    for platform in entity.values():
        if not isinstance(platform, dict):
            continue
        for entry in platform.values():
            if not isinstance(entry, dict):
                continue
            states = entry.get("state")
            if not isinstance(states, dict):
                continue
            for key, value in list(states.items()):
                if value != key:
                    continue
                if key in labels:
                    states[key] = labels[key]
                    updated += 1
                else:
                    human = key.replace("_", " ").replace("aa55 ", "").title()
                    states[key] = human
                    updated += 1
    return updated


def main() -> None:
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / "diesel_heater_ble" / "src"))
    strings = json.loads(STRINGS.read_text(encoding="utf-8"))
    labels = build_label_map()
    count = repair_entity_states(strings, labels)
    STRINGS.write_text(json.dumps(strings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"repaired {count} state labels in strings.json")
    subprocess.run([sys.executable, str(REPO / "scripts" / "finish_i18n_translations.py")], check=True)
    subprocess.run([sys.executable, str(REPO / "scripts" / "apply_polish_glossary.py")], check=False)


if __name__ == "__main__":
    main()
