"""Term catalogue (content/terms.yaml): dropdown labels, help boxes, Glossary.

One file feeds all three, so an explanation is written once. Templates use:

    {{ term_label("logic", value) }}   ->  "DSM: dynamic stock with product lifetimes"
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


def grouped_options(section_id: str, options) -> list[tuple[str | None, list]]:
    """``[(group, [options])]`` in catalogue order, for ``<optgroup>`` menus.

    Order and groups come from the catalogue (``group:`` on each term), so the
    dropdown and the Glossary cannot drift apart. Options the catalogue does not
    list come last, under ``None``.
    """
    options = list(options)
    value = lambda o: getattr(o, "value", o)  # noqa: E731
    by_value = {value(o): o for o in options}
    groups: list[tuple[str | None, list]] = []
    for t in _section(section_id)["terms"]:
        if t["key"] not in by_value:
            continue
        g = t.get("group")
        if not groups or groups[-1][0] != g:
            groups.append((g, []))
        groups[-1][1].append(by_value.pop(t["key"]))
    if by_value:
        groups.append((None, list(by_value.values())))
    return groups


def term_label(section_id: str, key) -> str:
    """Dropdown label: the stored value plus its one-line explanation."""
    value = getattr(key, "value", key)
    short = term(section_id, key).get("short")
    return f"{value}: {short}" if short else str(value)


@lru_cache(maxsize=1)
def help_json() -> str:
    """{section: {key: long text}} for the help boxes under dropdowns."""
    return json.dumps({
        s["id"]: {t["key"]: t.get("long", "").strip() for t in s["terms"]}
        for s in catalogue()
    })
