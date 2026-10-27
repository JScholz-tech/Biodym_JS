"""Study navigation: the numbered sections and their sub-pages, in one place.

Every study page renders the same two-level tab bar from this definition, so
the numbering on the tabs, the overview and the docs cannot drift apart. A
section's number is its position in ``SECTIONS``; everything else (health
issues, overview rows, private tracks) refers to a section by its ``key``.

A sub-page is matched to the current request by URL prefix (``match``); the
longest matching prefix wins, so ``/tcs`` pages light up "Transfer
Coefficients" and every other per-process page lights up "Processes".

Private tracks add sections and sub-pages without editing this file::

    from systemdefiner import nav
    nav.register_section(nav.Section("frameworks", "Indicator Frameworks", "Indicators",
                                     [nav.Page("example", "Example", "/example")]),
                         before="references")
    nav.register_subtab("frameworks", "other", "Other framework", "/other")

Paths are relative to the study (``/{study}`` is prepended). A section whose
pages all have ``path=None`` is shown greyed out until its page exists.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Page:
    key: str
    label: str
    path: str | None                  # relative to /{study}; None = not built yet
    match: tuple[str, ...] = ()          # extra URL prefixes that select this page


@dataclass
class Section:
    key: str
    title: str
    short: str                           # tab label
    pages: list[Page] = field(default_factory=list)

    @property
    def num(self) -> int:
        """Tab number = position in SECTIONS (1-based)."""
        return next(i for i, s in enumerate(SECTIONS, 1) if s.key == self.key)


SECTIONS: list[Section] = [
    Section("general", "General System Configuration", "General", [
        Page("general", "General", "/general", ("/diagram",)),
        Page("elements", "Constituents & Hierarchy", "/elements", ("/hierarchy",)),
    ]),
    Section("calculation", "Calculation Settings", "Calculation", [
        Page("calculation", "Calculation Settings", "/calculation"),
    ]),
    Section("processes", "Process Definition", "Processes", [
        Page("processes", "Processes", "/processes", ("/bom", "/initial_stock")),
        Page("tcs", "Transfer Coefficients", "/tcs"),
    ]),
    Section("flows", "Flow Definition", "Flows", [
        Page("flows", "Flows", "/flows"),
        Page("compositions", "Compositions", "/compositions"),
        Page("flow_data", "Input Data", "/flow_data"),
    ]),
    Section("scenarios", "Scenario, Uncertainty & Sensitivity Management", "Scenarios & Uncertainty", [
        Page("scenarios", "Scenarios", "/scenarios"),
        Page("mc", "MC Parameters", "/mc_parameters"),
        Page("sensitivity", "Sensitivity", "/sensitivity"),
    ]),
    Section("references", "Reference Manager", "References", [
        Page("references", "References", "/references"),
    ]),
]

#: Keys of the public sections, fixed before any private track registers its own.
CORE_KEYS: tuple[str, ...] = tuple(s.key for s in SECTIONS)


def section(key: str) -> Section:
    """The section with this key (KeyError naming the known keys otherwise)."""
    for s in SECTIONS:
        if s.key == key:
            return s
    raise KeyError(f"no study section {key!r}; known: {[s.key for s in SECTIONS]}")


def register_section(new: Section, before: str | None = None) -> None:
    """Insert a section (used by private tracks); later sections renumber.

    ``before`` is the key of the section it goes in front of; None appends.
    Idempotent per key, so re-importing a router does not duplicate the tab.
    """
    if any(s.key == new.key for s in SECTIONS):
        return
    index = SECTIONS.index(section(before)) if before else len(SECTIONS)
    SECTIONS.insert(index, new)


def register_subtab(section_key: str, key: str, label: str, path: str,
                    match: tuple[str, ...] = ()) -> None:
    """Add a sub-page to a section (used by private tracks).

    Idempotent per key, so re-importing a router does not duplicate the tab.
    """
    target = section(section_key)
    if any(p.key == key for p in target.pages):
        return
    target.pages.append(Page(key, label, path, match))


def _href(study: str, path: str | None) -> str | None:
    # "/elements" -> "/S/elements"; "#section-1" -> "/S#section-1"
    return None if path is None else f"/{study}{path}"


def study_nav(study: str, url_path: str) -> dict:
    """Tab-bar model for one request: sections, sub-pages, and what is active."""
    rel = url_path.removeprefix(f"/{study}")
    best: tuple[int, Section | None, Page | None] = (0, None, None)
    for s in SECTIONS:
        for p in s.pages:
            prefixes = ((p.path,) if p.path and p.path.startswith("/") else ()) + p.match
            for pre in prefixes:
                if (rel == pre or rel.startswith(pre + "/")) and len(pre) > best[0]:
                    best = (len(pre), s, p)
    _, active_s, active_p = best
    sections = []
    for num, s in enumerate(SECTIONS, 1):
        pages = [
            {"key": p.key, "label": p.label, "href": _href(study, p.path),
             "active": p is active_p}
            for p in s.pages
        ]
        first = next((pg["href"] for pg in pages if pg["href"]), None)
        sections.append({
            "num": num, "key": s.key, "title": s.title, "short": s.short,
            "href": first, "active": s is active_s, "pages": pages,
        })
    current = next((sec for sec in sections if sec["active"]), None)
    return {
        "overview_href": f"/{study}",
        "overview_active": active_s is None and rel in ("", "/"),
        "sections": sections,
        "current": current,
        # Second row only where the active section has several pages.
        "subtabs": current["pages"] if current and len(current["pages"]) > 1 else [],
    }


def process_tabs(cfg, process) -> list[dict]:
    """Tabs shown on every per-process page, only where they apply.

    Parameters always; Transfer Coefficients for TC-driven logics that the TC
    editor can open (dynamic input-specific matrices stay YAML-authored); BOM
    for BOM_Assembler; Initial Stock for the two initial-stock configurations.
    """
    from systemdefiner.models.config_schema import (
        INPUT_SPECIFIC_LOGICS,
        TC_ELIGIBLE_LOGICS,
        ProcessLogic,
        StockConfig,
        TCConfig,
    )

    base = f"/{cfg.name}"
    tabs = [{"key": "params", "label": "Parameters",
             "href": f"{base}/processes/{process.id}/edit"}]
    has_outflows = any(f.from_process == process.id for f in cfg.flows)
    tc_editable = process.logic in TC_ELIGIBLE_LOGICS and not (
        process.logic in INPUT_SPECIFIC_LOGICS and process.tc_config == TCConfig.dynamic
    )
    if tc_editable and has_outflows:
        tabs.append({"key": "tcs", "label": "Transfer Coefficients",
                     "href": f"{base}/tcs/{process.id}"})
    if process.logic == ProcessLogic.bom_assembler:
        tabs.append({"key": "bom", "label": "BOM",
                     "href": f"{base}/bom/{process.id}"})
    if process.stock in (StockConfig.initial_stock_cohort, StockConfig.initial_stock_decay):
        tabs.append({"key": "initial_stock", "label": "Initial Stock",
                     "href": f"{base}/initial_stock/{process.id}"})
    return tabs
