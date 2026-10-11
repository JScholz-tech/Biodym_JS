"""Tutorial catalogue for the start page: topic, order and card text.

Grouped by **folder name**, not number: T17/T18 are reserved on several
branches and T02b–T02e/T03b are equivalence fixtures, so a number says little
(see the tutorial_numbering_reservations memory). A tutorial missing from
``TOPICS`` still appears, under "More tutorials".
"""
from __future__ import annotations

import re

#: (topic, [folder names in reading order])
TOPICS: list[tuple[str, list[str]]] = [
    ("Getting started", [
        "T01_First_MFA", "T02_Splitting_a_flow", "T03_Transforming_a_Flow",
    ]),
    ("Stocks and decay", [
        "T04_Dynamic_Stock_Modelling", "T06_First_Order_Decay", "T07_Initial_Stock",
        "T13_LFG", "T15_DSM_Components",
    ]),
    ("Time-varying data and scenarios", [
        "T05_Dynamic_TCs", "T08_Scenarios",
    ]),
    ("Uncertainty", [
        "T11_Monte_Carlo", "T12_Monte_Carlo_Process", "T05b_Multiwindow_TC_MC",
        "T30_MC_Scenarios",
    ]),
    ("Routing and special process logics", [
        "T09_FlowCap", "T10_BOM_Manufacturing", "T16_Complex_Flow_Composition",
        "T17_Input_Substitution", "T31_Input_Specific_TCs", "T32_Circular_Flows",
        "T33_Transformer_Flow_Roles", "T34_Splitter_Remainder",
    ]),
    ("Provenance", [
        "T14_References",
    ]),
]

#: Regression fixtures that live next to the tutorials but teach nothing on
#: their own; shown collapsed at the very end.
FIXTURES: list[str] = [
    "T02b_Splitter_InputSpecific_SingleInflow",
    "T02c_Splitter_InputSpecific_MultiInflow",
    "T02d_Splitter_MultiInflow_Aggregate",
    "T02e_Splitter_InputSpecific_Routing",
    "T03b_Transformer_InputSpecific",
]

#: Card titles where the description's first line is wrong or missing.
TITLE_OVERRIDES: dict[str, str] = {
    # Its description still starts with T04's title (copy-paste).
    "T15_DSM_Components": "DSM components",
}

def register_topic(topic: str, names: list[str]) -> None:
    """Add tutorials to a topic (private tracks register theirs, as with nav).

    Idempotent: names already placed under the topic are not added twice.
    """
    for existing, listed in TOPICS:
        if existing == topic:
            listed.extend(n for n in names if n not in listed)
            return
    TOPICS.append((topic, list(names)))


_TITLE_RE = re.compile(r"Tutorial\s+T\d+[a-z]?\s*[—–-]\s*(.+)", re.IGNORECASE)
_NUM_RE = re.compile(r"^T(\d{2}[a-z]?)_")


def _card(study: dict) -> dict:
    name = study["name"]
    text = (study.get("description") or "").replace("\r\n", "\n").strip()
    lines = [ln.strip() for ln in text.split("\n")]
    title, summary = None, ""
    if lines:
        m = _TITLE_RE.search(lines[0])
        if m:
            title = m.group(1).strip()
            rest = lines[1:]
        else:
            rest = lines
        para = []
        for ln in rest:
            if not ln:
                if para:
                    break
                continue
            para.append(ln)
        summary = " ".join(para)
    if len(summary) > 160:
        summary = summary[:157].rsplit(" ", 1)[0] + "…"
    title = TITLE_OVERRIDES.get(name) or title or _NUM_RE.sub("", name).replace("_", " ")
    num = _NUM_RE.match(name)
    return {**study, "num": f"T{num.group(1)}" if num else "", "title": title,
            "summary": summary}


def grouped(tutorial_studies: list[dict]) -> tuple[list[tuple[str, list[dict]]], list[dict]]:
    """(topics with their cards in reading order, fixture cards)."""
    by_name = {s["name"]: s for s in tutorial_studies}
    placed: set[str] = set()
    topics = []
    for topic, names in TOPICS:
        cards = [_card(by_name[n]) for n in names if n in by_name]
        placed.update(n for n in names if n in by_name)
        if cards:
            topics.append((topic, cards))
    fixtures = [_card(by_name[n]) for n in FIXTURES if n in by_name]
    placed.update(n for n in FIXTURES if n in by_name)
    rest = sorted((s for n, s in by_name.items() if n not in placed), key=lambda s: s["name"])
    if rest:
        topics.append(("More tutorials", [_card(s) for s in rest]))
    return topics, fixtures
