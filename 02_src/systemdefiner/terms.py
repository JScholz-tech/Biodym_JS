"""Term catalogue (content/terms.yaml): dropdown labels, help boxes, Glossary.

One file feeds all three, so an explanation is written once. Templates use:

    {{ term_label("logic", value) }}   ->  "DSM — dynamic stock with product lifetimes"
    <select data-terms="logic"> + <div class="term-help"></div>   (base.html fills it)
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import yaml

_PATH = Path(__file__).parent / "content" / "terms.yaml"


@lru_cache(maxsize=1)
def catalogue() -> list[dict]:
    with _PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)["sections"]


def _section(section_id: str) -> dict:
    return next(s for s in catalogue() if s["id"] == section_id)


def term(section_id: str, key) -> dict:
    """The entry for a stored value; an empty dict for an unknown one."""
    key = getattr(key, "value", key)
    return next((t for t in _section(section_id)["terms"] if t["key"] == key), {})


def term_label(section_id: str, key) -> str:
    """Dropdown label: the stored value plus its one-line explanation."""
    value = getattr(key, "value", key)
    short = term(section_id, key).get("short")
    return f"{value} — {short}" if short else str(value)


@lru_cache(maxsize=1)
def help_json() -> str:
    """{section: {key: long text}} for the help boxes under dropdowns."""
    return json.dumps({
        s["id"]: {t["key"]: t.get("long", "").strip() for t in s["terms"]}
        for s in catalogue()
    })
