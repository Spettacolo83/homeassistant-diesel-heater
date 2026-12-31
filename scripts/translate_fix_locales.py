#!/usr/bin/env python3
"""Re-fill locales where Bing left English (eo, en-GB). Uses google/alibaba fallback."""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO = Path("/root/codex-work/homeassistant-diesel-heater-i18n")
TRANS = REPO / "custom_components/diesel_heater/translations"
WORKERS = 6
BACKENDS = ("google", "alibaba", "bing")

TARGET = {"en-GB": "en-GB", "eo": "eo"}


def flat(d: dict, p: str = "") -> dict[str, str]:
    o: dict[str, str] = {}
    for k, v in d.items():
        path = f"{p}.{k}" if p else k
        if isinstance(v, dict):
            o.update(flat(v, path))
        else:
            o[path] = str(v)
    return o


def unflat(f: dict[str, str]) -> dict:
    root: dict = {}
    for path, val in f.items():
        cur = root
        for part in path.split(".")[:-1]:
            cur = cur.setdefault(part, {})
        cur[path.split(".")[-1]] = val
    return root


def translate(text: str, lang: str) -> str:
    if not text.strip():
        return text
    import translators as ts  # noqa: PLC0415

    for name in BACKENDS:
        for attempt in range(3):
            try:
                out = ts.translate_text(
                    text,
                    translator=name,
                    from_language="en",
                    to_language=lang,
                )
                if out and str(out) != text:
                    return str(out)
            except Exception:
                time.sleep(0.4 * (attempt + 1))
    return text


def fill(ha_lang: str) -> None:
    lang = TARGET.get(ha_lang, ha_lang)
    flat_en = flat(json.loads((TRANS / "en.json").read_text(encoding="utf-8")))
    unique = sorted(set(flat_en.values()))
    cache: dict[str, str] = {}

    def job(t: str) -> tuple[str, str]:
        return t, translate(t, lang)

    print(f"=== {ha_lang} ({len(unique)} strings) ===", flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = [pool.submit(job, t) for t in unique]
        for i, fut in enumerate(as_completed(futs), 1):
            s, d = fut.result()
            cache[s] = d
            if i % 50 == 0:
                print(f"  {i}/{len(unique)}", flush=True)

    out = {path: cache.get(txt, txt) for path, txt in flat_en.items()}
    (TRANS / f"{ha_lang}.json").write_text(
        json.dumps(unflat(out), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    same = sum(1 for k, v in out.items() if v == flat_en[k])
    print(f"wrote {ha_lang}.json unchanged_vs_en={same}", flush=True)


def main() -> None:
    langs = sys.argv[1:] or ["eo", "en-GB"]
    for ha in langs:
        fill(ha)


if __name__ == "__main__":
    main()
