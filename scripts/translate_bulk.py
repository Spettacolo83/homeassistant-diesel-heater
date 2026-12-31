#!/usr/bin/env python3
"""Bulk locale fill: Bing only, high parallelism (~minutes total)."""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO = Path("/root/codex-work/homeassistant-diesel-heater-i18n")
TRANS = REPO / "custom_components/diesel_heater/translations"
STEMS = REPO / "scripts/ha_language_stems.json"
LANG_PARALLEL = 8
STR_WORKERS = 32

TARGET: dict[str, str] = {
    "zh-Hans": "zh-Hans",
    "zh-Hant": "zh-Hant",
    "pt-BR": "pt",
    "en-GB": "en-GB",
    "gsw": "de",
    "nn": "no",
    "nb": "no",
    "sr": "sr-Cyrl",
    "sr-Latn": "sr-Latn",
    "eo": "eo",
}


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


def tgt(ha: str) -> str:
    return TARGET.get(ha, ha.split("-")[0])


def bing(text: str, lang: str) -> str:
    import translators as ts  # noqa: PLC0415

    if not text.strip():
        return text
    for name in ("bing", "google", "alibaba"):
        for _ in range(2):
            try:
                r = ts.translate_text(
                    text, translator=name, from_language="en", to_language=lang
                )
                if r and str(r) != text:
                    return str(r)
            except Exception:
                time.sleep(0.3)
    return text


def translate_list(texts: list[str], ha_lang: str) -> dict[str, str]:
    lang = tgt(ha_lang)
    out: dict[str, str] = {}

    def job(t: str) -> tuple[str, str]:
        return t, bing(t, lang)

    with ThreadPoolExecutor(max_workers=STR_WORKERS) as pool:
        futs = [pool.submit(job, t) for t in texts]
        for i, fut in enumerate(as_completed(futs), 1):
            s, d = fut.result()
            out[s] = d
            if i % 100 == 0:
                print(f"    {ha_lang} {i}/{len(texts)}", flush=True)
    return out


def one_locale(ha: str, flat_en: dict[str, str], unique: list[str]) -> str:
    if ha == "pl":
        loc = flat(json.loads((TRANS / "pl.json").read_text(encoding="utf-8")))
        if sum(1 for k in flat_en if loc.get(k) == flat_en[k]) == 0:
            return f"skip {ha}"
    print(f"=== {ha} ===", flush=True)
    mapping = translate_list(unique, ha)
    out = {path: mapping.get(txt, txt) for path, txt in flat_en.items()}
    (TRANS / f"{ha}.json").write_text(
        json.dumps(unflat(out), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    same = sum(1 for k, v in out.items() if v == flat_en[k])
    return f"{ha} unchanged={same}"


def main() -> None:
    langs = [c for c in json.loads(STEMS.read_text(encoding="utf-8")) if c != "en"]
    if sys.argv[1:]:
        langs = [c for c in langs if c in set(sys.argv[1:])]
    flat_en = flat(json.loads((TRANS / "en.json").read_text(encoding="utf-8")))
    unique = sorted(set(flat_en.values()))
    print(f"{len(unique)} strings, {len(langs)} locales", flush=True)
    with ThreadPoolExecutor(max_workers=LANG_PARALLEL) as pool:
        futs = [pool.submit(one_locale, ha, flat_en, unique) for ha in langs]
        for fut in as_completed(futs):
            print(fut.result(), flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
