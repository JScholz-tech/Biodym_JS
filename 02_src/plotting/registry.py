# -*- coding: utf-8 -*-
"""Shown figures and the one place that exports them (plan 261006 D9).

Every plot module displays through :func:`display` instead of IPython's. It
shows the objects as before and remembers each plotly figure inside them —
with the plot function that drew it and the dashboard tab it belongs to — so
:func:`export_figures` can write all of them at once in the JIE spec. The
per-plot "Export …" buttons the plot functions still build are hidden here;
the dashboard's export panel and the workflow's export cell replace them.

    with plotting.registry.tab("Stocks"):
        plotting.plot_stock_bar_chart(mfa)
    plotting.export_figures(study="JIE_Wheat_Straw", tabs=["Stocks"])
"""
from __future__ import annotations

import contextlib
import inspect
import os
import re
from dataclasses import dataclass

import IPython.display as _ipd
from plotly.basedatatypes import BaseFigure


@dataclass
class Shown:
    tab: str
    kind: str
    figure: object  # live figure: an exported widget shows its current selection


_ENTRIES: list[Shown] = []
_CURRENT_TAB = "Figures"


@contextlib.contextmanager
def tab(name: str, keep: bool = False):
    """Figures displayed inside the block belong to dashboard tab ``name``.

    Re-rendering a tab replaces its earlier figures; ``keep=True`` adds to
    them instead (a tab drawn in several blocks).
    """
    global _CURRENT_TAB
    if not keep:
        clear(name)
    old, _CURRENT_TAB = _CURRENT_TAB, name
    try:
        yield
    finally:
        _CURRENT_TAB = old


def clear(tab_name: str | None = None) -> None:
    """Forget the figures of one tab, or all of them."""
    _ENTRIES[:] = [e for e in _ENTRIES if tab_name is not None and e.tab != tab_name]


def shown(tabs=None) -> list[Shown]:
    """Registered figures, optionally only those of ``tabs``."""
    return [e for e in _ENTRIES if tabs is None or e.tab in tabs]


def tabs() -> list[str]:
    """Tabs that currently hold figures, in the order they were drawn."""
    return list(dict.fromkeys(e.tab for e in _ENTRIES))


def _caller_kind() -> str:
    """Name of the plot function that displayed the figure (``plot_x`` → ``x``)."""
    for frame in inspect.stack()[2:8]:
        name = frame.function
        if name.startswith("plot_"):
            return name[5:]
    return "figure"


def _walk(obj, out):
    if isinstance(obj, BaseFigure):
        out.append(obj)
        return
    desc = getattr(obj, "description", None)
    if isinstance(desc, str) and desc.strip().lower().startswith("export"):
        # superseded by the central export (export_figures / dashboard panel)
        obj.layout.display = "none"
    for child in getattr(obj, "children", ()) or ():
        _walk(child, out)


def register(fig, kind: str | None = None) -> None:
    """Remember ``fig`` for export (for figures shown with ``fig.show()``)."""
    if not any(e.figure is fig for e in _ENTRIES):
        _ENTRIES.append(Shown(_CURRENT_TAB, kind or _caller_kind(), fig))


def display(*objs, **kwargs):
    """IPython's display, plus: remember figures, hide per-plot export buttons."""
    kind = _caller_kind()
    for obj in objs:
        found = []
        _walk(obj, found)
        for fig in found:
            register(fig, kind)
    return _ipd.display(*objs, **kwargs)  # looked up per call: tests patch it


# ── export ───────────────────────────────────────────────────────────────

def _slug(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))  # drop <br>, <sup>…
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")[:80]


def figure_name(entry: Shown) -> str:
    """File stem: plot kind + what the title names (object, element, year)."""
    fig = entry.figure
    title = (fig.layout.title.text if fig.layout.title else None) or ""
    if not title and isinstance(fig.layout.meta, dict):
        title = fig.layout.meta.get("title", "")  # JIE mode hides the title
    slug = _slug(title)
    return f"{entry.kind}__{slug}" if slug else entry.kind


def export_figures(study: str, tabs=None, formats=("svg", "png"), root: str | None = None,
                   verbose: bool = True) -> list[str]:
    """Export every shown figure (of ``tabs``) in the JIE spec; return the paths.

    Files go to ``02_output/<study>/figures/``. The plot settings in effect
    (theme, units, reference year, …) are recorded in that study's
    ``run_info.yaml`` under ``plots``, the files under ``figures``.
    """
    import config
    from .export_publication import export_figure
    from .themes import plot_settings

    folder = config.output_dir(study, "figures", root)
    written, used = [], set()
    for entry in shown(tabs):
        if not entry.figure.data:
            continue
        stem = figure_name(entry)
        name, k = stem, 2
        while name in used:  # two figures of one plot (e.g. paired effect)
            name, k = f"{stem}_{k}", k + 1
        used.add(name)
        written += export_figure(entry.figure, name, formats=list(formats),
                                 output_dir=folder, verbose=False)
    _record(study, root, written)
    if verbose:
        print(f"Exported {len(written)} file(s) to {folder}")
    return written


def _record(study, root, files) -> None:
    """Add plot settings and figure files to the study's run_info.yaml."""
    import config
    import yaml
    from reporting.run_manifest import MANIFEST_NAME, write_run_manifest
    from .themes import plot_settings

    folder = config.output_dir(study, "", root)
    path = os.path.join(folder, MANIFEST_NAME)
    manifest = {"study": study}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            manifest = yaml.safe_load(fh) or manifest
    manifest["plots"] = plot_settings()
    rel = sorted(os.path.relpath(f, folder).replace("\\", "/") for f in files)
    manifest["figures"] = sorted(set(manifest.get("figures") or []) | set(rel))
    write_run_manifest(folder, manifest)
