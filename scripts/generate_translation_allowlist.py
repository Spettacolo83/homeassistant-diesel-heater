#!/usr/bin/env python3
"""Build translation_identical_terms.json from en-identical leaves per locale.

Buckets are translation file stems (nb, zh-Hans, ...), matching what
tests/test_translation_completion.py looks up. Run from anywhere:

    python3 scripts/generate_translation_allowlist.py
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TRANS = REPO / "custom_components/diesel_heater/translations"
OUT = REPO / "tests/fixtures/translation_identical_terms.json"


def flat(d: dict, p: str = "") -> dict[str, str]:
    o: dict[str, str] = {}
    for k, v in d.items():
        path = f"{p}.{k}" if p else k
        if isinstance(v, dict):
            o.update(flat(v, path))
        else:
            o[path] = str(v)
    return o


def main() -> None:
    en = flat(json.loads((TRANS / "en.json").read_text(encoding="utf-8")))
    allowlist: dict[str, dict[str, dict[str, str]]] = {}
    for path in sorted(TRANS.glob("*.json")):
        code = path.stem
        if code == "en":
            continue
        loc = flat(json.loads(path.read_text(encoding="utf-8")))
        exemptions = {}
        for key in en:
            if loc.get(key) == en[key]:
                exemptions[key] = {
                    "text": en[key],
                    "reason": "Loanword/brand retained in machine translation",
                }
        if exemptions:
            allowlist[code] = exemptions
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(allowlist, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(allowlist)} locale buckets)")


if __name__ == "__main__":
    main()
