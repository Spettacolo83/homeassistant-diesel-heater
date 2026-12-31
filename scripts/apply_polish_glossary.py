#!/usr/bin/env python3
"""Apply offline Polish glossaries where pl.json still matches en.json."""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path("/root/codex-work/diesel-frenck-high-altitude-20261231")
PL_PATH = REPO / "custom_components/diesel_heater/translations/pl.json"
EN_PATH = REPO / "custom_components/diesel_heater/translations/en.json"
CACHE = REPO / "scripts/pl_translation_cache.json"
BULK = REPO / "scripts/pl_bulk_glossary.json"


# English -> Polish for strings auto-translation could not reach (rate limits).
# Community translator can refine in follow-up PRs.
GLOSSARY: dict[str, str] = {
    "Standby": "Tryb gotowości",
    "Heating": "Grzanie",
    "Ventilation": "Wentylacja",
    "Boost": "Doładowanie",
    "Eco": "Eco",
    "Cooldown": "Schładzanie",
    "Ignition": "Zapłon",
    "Running": "Praca",
    "Self-test": "Autotest",
    "Manual Control": "Sterowanie ręczne",
    "Manual Fuel Pump": "Ręczna pompa paliwa",
    "Temperature Control": "Regulacja temperatury",
    "Start/Stop Mode": "Tryb start/stop",
    "Resetting": "Resetowanie",
    "Error": "Błąd",
    "Fault": "Usterka",
    "No fault": "Brak usterek",
    "Unknown": "Nieznane",
    "Off": "Wyłączone",
    "Level": "Poziom",
    "Temperature": "Temperatura",
    "Max Heat": "Maks. grzanie",
    "Mode": "Tryb",
    "English": "Angielski",
    "Chinese": "Chiński",
    "Russian": "Rosyjski",
    "German": "Niemiecki",
    "Turkish": "Turecki",
    "Korean": "Koreański",
    "French": "Francuski",
    "Polish": "Polski",
    "Silent": "Cichy",
    "None": "Brak",
    "Overheating": "Przegrzanie",
    "Voltage fault": "Usterka napięcia",
    "Fan fault": "Usterka wentylatora",
    "Fuel pump fault": "Usterka pompy paliwa",
    "Igniter fault": "Usterka żarówki",
    "Ignition unit fault": "Usterka modułu zapłonu",
    "Low battery": "Niskie napięcie akumulatora",
    "CO warning": "Ostrzeżenie CO",
    "Flame-out": "Zgaśnięcie płomienia",
    "Startup failure": "Nieudany rozruch",
    "Second startup failure": "Drugi nieudany rozruch",
    "Interlock": "Blokada",
    "Problem": "Problem",
    "Continuous Run": "Ciągła praca",
    "Timer": "Timer",
    "Adapter": "Adapter",
    "Duration": "Czas trwania",
    "Auxiliary Temperature": "Temperatura pomocnicza",
    "Motor Speed": "Prędkość silnika",
    "Pump Frequency": "Częstotliwość pompy",
    "Air Pressure": "Ciśnienie powietrza",
    "Target Temperature": "Temperatura zadana",
    "Last Fault": "Ostatnia usterka",
    "High Altitude Disabled": "Wysokość wyłączona",
    "High Altitude Mode": "Tryb wysokiej wysokości",
    "High Altitude Mode 1": "Tryb wysokiej wysokości 1",
    "High Altitude Mode 2": "Tryb wysokiej wysokości 2",
    "Select Level Mode": "Wybierz tryb poziomu",
    "Select Temperature Mode": "Wybierz tryb temperatury",
    "Level Up": "Poziom wyżej",
    "Level Down": "Poziom niżej",
    "Prime Fuel Pump": "Zasadź pompę paliwa",
    "Stop Fuel Priming": "Zatrzymaj zasysanie paliwa",
    "Send Command": "Wyślij polecenie",
    "Set Timer": "Ustaw timer",
    "Recover Bluetooth adapter": "Odzyskaj adapter Bluetooth",
    "Bluetooth source": "Źródło Bluetooth",
    "Bluetooth connection policy": "Polityka połączenia Bluetooth",
    "Persistent (default)": "Stałe (domyślnie)",
    "Release between polls (experimental)": "Zwalniaj między odpytaniami (eksperymentalne)",
    "16µl": "16 µl",
    "22µl": "22 µl",
    "28µl": "28 µl",
    "32µl": "32 µl",
}


def flatten(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(flatten(value, path))
        else:
            out[path] = value
    return out


def unflatten(flat: dict[str, str]) -> dict:
    root: dict = {}
    for path, value in flat.items():
        parts = path.split(".")
        cur = root
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value
    return root


def main() -> None:
    cache = {}
    if CACHE.is_file():
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    cache.update(GLOSSARY)
    if BULK.is_file():
        cache.update(json.loads(BULK.read_text(encoding="utf-8")))

    en = flatten(json.loads(EN_PATH.read_text(encoding="utf-8")))
    pl = flatten(json.loads(PL_PATH.read_text(encoding="utf-8")))
    updated = 0
    for key in en:
        if pl.get(key) != en.get(key):
            continue
        src = en[key]
        dst = cache.get(src, src)
        if dst != src:
            pl[key] = dst
            updated += 1
    PL_PATH.write_text(json.dumps(unflatten(pl), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    CACHE.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"glossary updated {updated} pl keys; still English: {sum(1 for k in en if pl.get(k)==en.get(k))}")


if __name__ == "__main__":
    main()
