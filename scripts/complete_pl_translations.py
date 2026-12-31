#!/usr/bin/env python3
"""Fill pl.json leaves that still match en.json (post-i18n state keys)."""
from __future__ import annotations

import json
import time
from pathlib import Path

REPO = Path("/root/codex-work/diesel-frenck-high-altitude-20261231")
PL_PATH = REPO / "custom_components/diesel_heater/translations/pl.json"
EN_PATH = REPO / "custom_components/diesel_heater/translations/en.json"
CACHE = REPO / "scripts" / "pl_translation_cache.json"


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


def translate_map(texts: list[str]) -> dict[str, str]:
    from deep_translator import GoogleTranslator  # noqa: PLC0415
    from deep_translator.exceptions import TooManyRequests  # noqa: PLC0415

    if CACHE.is_file():
        cached: dict[str, str] = json.loads(CACHE.read_text(encoding="utf-8"))
    else:
        cached = {}

    translator = GoogleTranslator(source="en", target="pl")
    for text in texts:
        if text in cached and cached[text] != text:
            continue
        for attempt in range(8):
            try:
                result = translator.translate(text)
                if result:
                    cached[text] = result
                    CACHE.write_text(
                        json.dumps(cached, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                    print(f"OK {text[:50]!r} -> {result[:50]!r}")
                break
            except TooManyRequests:
                wait = 15 * (attempt + 1)
                print(f"rate limit, sleep {wait}s")
                time.sleep(wait)
            except Exception as err:  # noqa: BLE001
                print(f"skip {text[:40]!r}: {err}")
                break
        else:
            cached.setdefault(text, text)
        time.sleep(2)
    return cached


def main() -> None:
    en = flatten(json.loads(EN_PATH.read_text(encoding="utf-8")))
    pl = flatten(json.loads(PL_PATH.read_text(encoding="utf-8")))
    todo_keys = [k for k in en if pl.get(k) == en.get(k)]
    unique = sorted({en[k] for k in todo_keys})
    print(f"translating {len(unique)} unique strings for {len(todo_keys)} keys")
    mapping = translate_map(unique)
    updated = 0
    for key in todo_keys:
        src = en[key]
        dst = mapping.get(src, src)
        if dst != pl.get(key):
            pl[key] = dst
            updated += 1
    PL_PATH.write_text(
        json.dumps(unflatten(pl), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"updated {updated} keys in pl.json")


if __name__ == "__main__":
    main()
