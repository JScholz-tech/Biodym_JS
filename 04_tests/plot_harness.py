# -*- coding: utf-8 -*-
"""Render every dashboard plot headless and check it (plan 261006 §2).

Used by ``test_plot_rendering.py`` and by the ``plot-check`` skill::

    uv run python 04_tests/plot_harness.py --out <dir> [--theme jie] [--study T13_LFG ...]

writes one PNG + JSON per figure and a ``report.md`` with every rule
violation. Figures are captured by replacing ``IPython.display.display`` and
``Figure.show``; widgets are walked for the figures they hold, and each one is
snapshotted *after* the plot function returned (its update callbacks have run).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
for p in (_ROOT, _ROOT / "02_src", Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import plotly.graph_objects as go  # noqa: E402
from plotly.basedatatypes import BaseFigure  # noqa: E402

CASE_STUDIES = _ROOT / "01_data" / "01_input" / "case_studies"

#: Tutorials that together reach every plot the dashboard draws.
DEFAULT_STUDIES = ["T04_Dynamic_Stock_Modelling", "T06_First_Order_Decay", "T13_LFG",
                   "T10_BOM_Manufacturing", "T17_Input_Substitution", "T30_MC_Scenarios"]
MC_ITERATIONS = 30


# ── solving ──────────────────────────────────────────────────────────────

def solve(study: str) -> dict:
    """Baseline solve (+ scenarios, + a small MC) of one case study."""
    import golden_utils
    from engine import mc_simulation, scenario_engine, solver

    yaml_path = str(CASE_STUDIES / study / "config.yaml")
    parts = golden_utils.build_case_study_yaml(yaml_path)
    cfg = parts["config_obj"]
    kw = dict(lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
              flow_cap_params=parts["flow_cap_params"],
              substitution_params=parts["substitution_params"])
    with contextlib.redirect_stdout(io.StringIO()):
        mfa, dsm_details, info = solver.run_mfa_calculation(
            parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], cfg,
            flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"], **kw)
        out = dict(parts, study=study, mfa=mfa, dsm_details=dsm_details, solver_info=info,
                   scenarios=None, scenario_defs=None, mc=None, paired=None)
        args = (cfg, parts["mfa_system"], parts["all_excel_data"], parts["dsm_params"],
                parts["fomp_params"], parts["flow_tc_map"], parts["process_logic_map"])
        if getattr(cfg, "Run_Scenario_Analysis", False):
            out["scenarios"], out["scenario_defs"] = scenario_engine.run_scenario_analysis(*args, **kw)
            for attr in ("MC_Iterations", "MC_ITERATIONS"):
                setattr(cfg, attr, MC_ITERATIONS)
            paired = scenario_engine.run_paired_mc_analysis(*args, **kw)
            out["paired"] = paired or None
        if getattr(cfg, "RUN_MONTE_CARLO", False):
            for attr in ("MC_Iterations", "MC_ITERATIONS"):
                setattr(cfg, attr, MC_ITERATIONS)
            setattr(cfg, "MC_RECORD_FLOWS", True)
            out["mc"] = mc_simulation.run_mc_simulation(
                parts["mfa_system"], parts["all_excel_data"], parts["dsm_params"],
                parts["fomp_params"], cfg, parts["process_logic_map"], parts["flow_tc_map"], **kw)
    return out


# ── capturing ────────────────────────────────────────────────────────────

def _collect(obj, out):
    if isinstance(obj, BaseFigure):
        out.append(obj)
    for child in getattr(obj, "children", ()) or ():
        _collect(child, out)
    # Output widgets (tornado) hold a rendered bundle, not a figure
    for o in getattr(obj, "outputs", ()) or ():
        data = (o or {}).get("data", {}) if isinstance(o, dict) else {}
        spec = data.get("application/vnd.plotly.v1+json")
        if spec:
            out.append(go.Figure(spec))
    if getattr(obj, "figure", None) is not None and isinstance(obj.figure, BaseFigure):
        out.append(obj.figure)


@contextlib.contextmanager
def capture():
    """Collect every figure displayed or shown inside the block."""
    import IPython.display
    from plotting import dynamics, monte_carlo, scenario, validation, sankey

    shown, saved = [], []

    def _display(*objs, **kwargs):
        shown.extend(objs)

    targets = [(IPython.display, "display")] + [
        (m, "display") for m in (dynamics, monte_carlo, scenario, validation, sankey)
        if hasattr(m, "display")]
    for mod, attr in targets:
        saved.append((mod, attr, getattr(mod, attr)))
        setattr(mod, attr, _display)
    old_show = go.Figure.show
    go.Figure.show = lambda self, *a, **k: shown.append(self)
    try:
        yield shown
    finally:
        go.Figure.show = old_show
        for mod, attr, val in saved:
            setattr(mod, attr, val)


def _figures(shown, result):
    figs = []
    for obj in list(shown) + [result]:
        _collect(obj, figs)
    unique, seen = [], set()
    for f in figs:
        if id(f) not in seen:
            seen.add(id(f))
            unique.append(go.Figure(f))  # snapshot: widgets keep changing
    return unique


# ── the dashboard's plots ────────────────────────────────────────────────

def plot_calls(s: dict) -> list:
    """(kind, callable) for every dashboard plot the solved study supports."""
    import plotting
    from reporting import mc_views

    m, calls = s["mfa"], []
    add = lambda kind, fn: calls.append((kind, fn))  # noqa: E731
    from plotting.composition import plot_flow_composition, plot_flow_composition_sunburst

    add("interactive_sankey", lambda: plotting.plot_interactive_sankey(
        m, s["dsm_params"], s["fomp_params"], bom_params=s["bom_params"]))
    add("flow_composition", lambda: plot_flow_composition(m))
    add("flow_composition_sunburst", lambda: plot_flow_composition_sunburst(m))
    add("optimized_mass_balance_error", lambda: plotting.plot_optimized_mass_balance_error(
        m, enable_export=False, dsm_params=s["dsm_params"], fomp_params=s["fomp_params"],
        lfg_params=s["lfg_params"], substitution_params=s["substitution_params"]))
    add("flow_dynamics", lambda: plotting.plot_flow_dynamics(m))
    add("stock_bar_chart", lambda: plotting.plot_stock_bar_chart(m, title="Stock Levels Over Time"))
    add("system_stock_composition", lambda: plotting.plot_system_stock_composition(m))
    add("stock_overview", lambda: plotting.plot_stock_overview(m))
    add("process_dynamics", lambda: plotting.plot_process_dynamics(
        m, s["all_excel_data"]["2_1_Definition_Processes"]))
    add("total_mass_balance_error", lambda: plotting.plot_total_mass_balance_error(
        m, enable_export=False, dsm_params=s["dsm_params"], fomp_params=s["fomp_params"],
        lfg_params=s["lfg_params"], substitution_params=s["substitution_params"]))
    add("dynamic_process_balance", lambda: plotting.plot_dynamic_process_balance(
        m, s["dsm_params"], s["fomp_params"], s["lfg_params"]))
    if s["dsm_params"]:
        add("dsm_stock_details", lambda: plotting.plot_dsm_stock_details(m, s["dsm_params"], s["dsm_details"]))
        add("dsm_process_dynamics", lambda: plotting.plot_dsm_process_dynamics(
            m, s["dsm_params"], s["dsm_details"]))
    if s["fomp_params"]:
        fd = (s["solver_info"] or {}).get("fomp_details", {})
        add("fomp_stock_details", lambda: plotting.plot_fomp_stock_details(m, s["fomp_params"]))
        add("fomp_dynamics", lambda: plotting.plot_fomp_dynamics(m, s["fomp_params"]))
        add("fomp_pool_breakdown", lambda: plotting.plot_fomp_pool_breakdown(m, s["fomp_params"], fd))
    if s["lfg_params"]:
        for k in ("gas_production", "stock_details", "fraction_breakdown", "ipcc_vs_mfa_comparison"):
            add(f"lfg_{k}", lambda k=k: getattr(plotting, f"plot_lfg_{k}")(m, s["lfg_params"]))
    if s["bom_params"]:
        add("bom_assembly_flows", lambda: plotting.plot_bom_assembly_flows(m, s["bom_params"]))
    if s["substitution_params"]:
        add("input_substitution_dynamics", lambda: plotting.plot_input_substitution_dynamics(
            m, s["substitution_params"]))
        add("input_substitution_rate", lambda: plotting.plot_input_substitution_rate(
            m, s["substitution_params"]))
    if s["scenarios"]:
        for k in ("multi_scenario_comparison", "scenario_flow_dynamics", "scenario_stock_dynamics"):
            add(k, lambda k=k: getattr(plotting, f"plot_{k}")(m, s["scenarios"], s["scenario_defs"]))
    if s["mc"] is not None and not s["mc"].empty:
        mc = s["mc"]
        add("mc_histogram", lambda: plotting.plot_interactive_mc_histogram(mc, m))
        add("mc_paths", lambda: plotting.plot_interactive_mc_paths(mc, m))
        add("mc_multiple_histograms", lambda: plotting.plot_interactive_mc_multiple_histograms(mc, m))
        add("mc_stock_comparison", lambda: plotting.plot_interactive_mc_stock_comparison(mc, m))
        add("mc_boxplot", lambda: plotting.plot_interactive_mc_boxplot(mc, m))
        add("mc_flow_intervals", lambda: plotting.plot_interactive_mc_flow_intervals(mc, m))
        labels = mc_views.Labels(m)
        stocks = [c for c in mc.columns if c.startswith("S_") and not c.endswith("_timeseries")]
        add("mc_tornado", lambda: plotting.plot_interactive_tornado(
            mc, method="prcc", outputs={labels.output(c): c for c in stocks[:4]},
            methods=("prcc", "spearman"), top_n=15, input_label=labels.input))
        def _heatmap():
            # as the dashboard: a labelled table, the MC frame for the run note
            from analysis.sensitivity import compute_sensitivity

            table = compute_sensitivity(mc, method=("prcc",), verbose=False)
            table["output"] = table["output"].map(labels.output)
            table["parameter"] = table["parameter"].map(labels.input)
            return plotting.plot_sensitivity_heatmap(table, method="prcc", run_info=mc)
        add("mc_sensitivity_heatmap", _heatmap)
    if s["paired"]:
        add("paired_scenario_effect", lambda: plotting.plot_paired_scenario_effect(s["paired"], m))
    return calls


def study_names(s: dict) -> set:
    """Process names and flow descriptions as the study itself spells them."""
    m = s["mfa"]
    names = {str(p.Name) for p in getattr(m, "ProcessList", []) if p.Name}
    names |= {str(v) for v in (getattr(m, "_flow_descriptions", {}) or {}).values() if v}
    return names


@dataclass
class Rendered:
    study: str
    kind: str
    figures: list = field(default_factory=list)
    error: str | None = None


def render_study(s: dict) -> list:
    out = []
    for kind, fn in plot_calls(s):
        r = Rendered(s["study"], kind)
        try:
            with contextlib.redirect_stdout(io.StringIO()), capture() as shown:
                result = fn()
            r.figures = _figures(shown, result)
        except Exception as e:  # noqa: BLE001 — a crashing plot is a finding
            r.error = f"{type(e).__name__}: {e}"
        out.append(r)
    return out


# ── rules ────────────────────────────────────────────────────────────────

_RAW_ID = re.compile(r"\bS_\d+\b|\bF_\d+_\d+(?:_\d+)?\b|\bProcess \d+\b")
_SUFFIX = re.compile(r" \[[^\]]+\]$")
_UNITLESS = re.compile(r"%|frequency|iterations|count|^flow$|^process|^output$|coefficient|^year$"
                       r"|parameter|ratio|share|efficiency|rate \(|^$", re.I)
_MC = re.compile(r"^mc_|^paired")
_THREE_PANEL = {"process_dynamics", "fomp_dynamics", "dsm_process_dynamics"}
YR = "yr⁻¹"


def _texts(fig):
    """Every human-readable string of a figure, with where it sits."""
    out = []
    if fig.layout.title and fig.layout.title.text:
        out.append(("title", fig.layout.title.text))
    for ax_name in [k for k in fig.layout if re.match(r"[xy]axis\d*$", k)]:
        ax = fig.layout[ax_name]
        if ax.title and ax.title.text:
            out.append((ax_name, ax.title.text))
    for a in fig.layout.annotations or ():
        if a.text:
            out.append(("annotation", a.text))
    for t in fig.data:
        if getattr(t, "name", None) and getattr(t, "showlegend", None) is not False:
            out.append(("legend", t.name))
        for axis in ("x", "y"):
            vals = getattr(t, axis, None)
            if isinstance(vals, (list, tuple)) and vals and isinstance(vals[0], str):
                out.extend(("category", v) for v in vals)
        if t.type == "sunburst" and t.labels is not None:
            out.extend(("label", v) for v in t.labels)
    return out


def _element_codes():
    from element_names import DEFAULT_ELEMENT_LABELS

    return {k.lower() for k in DEFAULT_ELEMENT_LABELS}


def _rotated_categories(fig):
    """x axes with rotated category labels (they hang far below the plot)."""
    cats = any(isinstance(getattr(t, "x", None), (list, tuple)) and t.x
               and isinstance(t.x[0], str) for t in fig.data)
    return cats and any((fig.layout[k].tickangle or 0) not in (0, None)
                        for k in fig.layout if re.match(r"xaxis\d*$", k))


def _panel_text(fig, k):
    """y-axis title of panel k plus the subplot title above it."""
    ax = fig.layout["yaxis" if k == 1 else f"yaxis{k}"]
    text = (ax.title.text or "") if ax.title else ""
    xa = fig.layout["xaxis" if k == 1 else f"xaxis{k}"]
    lo, hi = (xa.domain or (0, 1))
    for a in fig.layout.annotations or ():
        if a.xref == "paper" and a.x is not None and lo <= a.x <= hi and (a.y or 0) >= 0.9:
            text += " " + (a.text or "")
    return text


def _colors(trace):
    found = []
    for path in ("line.color", "marker.color", "fillcolor"):
        obj = trace
        for part in path.split("."):
            obj = getattr(obj, part, None) if obj is not None else None
        if isinstance(obj, str):
            found.append(obj)
        elif isinstance(obj, (list, tuple)) and obj and isinstance(obj[0], str):
            found.extend(obj)
    return found


def _hex(color: str) -> str | None:
    c = color.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", c):
        return c
    m = re.fullmatch(r"rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*[\d.]+)?\)", c)
    if m:
        return "#" + "".join(f"{int(v):02x}" for v in m.groups())
    return None


def check(kind: str, fig, names=(), jie=None) -> list:
    """Rule violations of one figure, as readable sentences.

    ``names``: the study's own process/flow names. A tutorial may really call a
    process "Process 1 (Construction Material)"; that is data, not a raw ID.
    ``jie``: judge as JIE output (default: the active theme).
    """
    from plotting.themes import PALETTE_COLORS

    issues = []
    palette = {c.lower() for c in PALETTE_COLORS}
    special = any(t.type in ("sankey", "sunburst", "heatmap", "table") for t in fig.data)

    # 1 every y axis that carries data has a title, and a mass title has a unit
    used_y = {getattr(t, "yaxis", None) or "y" for t in fig.data if t.type not in ("sankey", "table")}
    for ref in ([] if kind in _THREE_PANEL else used_y):  # panels: rule 6
        ax = fig.layout["yaxis" + ref[1:]] if ref != "y" else fig.layout.yaxis
        title = (ax.title.text or "").strip() if ax.title else ""
        horizontal = any(getattr(t, "orientation", None) == "h" for t in fig.data)
        if not title and not horizontal and not special:
            issues.append(f"y axis '{ref}' has no title")
        elif title and "(" not in title and not _UNITLESS.search(title) and not horizontal:
            issues.append(f"y title without unit: '{title}'")

    # 2 no raw IDs outside the twin-suffix
    for where, text in _texts(fig):
        bare = _SUFFIX.sub("", str(text))
        for n in sorted(names, key=len, reverse=True):
            bare = bare.replace(n, "")
        m = _RAW_ID.search(bare)
        if m:
            issues.append(f"raw ID '{m.group(0)}' in {where}: '{str(text)[:80]}'")

    # 3 palette-only colours (categorical figures)
    if not special:
        for t in fig.data:
            for c in _colors(t):
                h = _hex(c)
                if h and h not in palette and h not in ("#ffffff", "#f8f9fa"):
                    issues.append(f"colour {c} outside the palette (trace '{t.name}')")

    # 4 year axes without thousands separators
    for ax_name in [k for k in fig.layout if re.match(r"xaxis\d*$", k)]:
        ax = fig.layout[ax_name]
        if (ax.title and (ax.title.text or "").strip().lower() == "year"
                and ax.tickformat in (",", ",d", ",.0f")):
            issues.append(f"{ax_name}: year axis uses thousands separators")

    # 5 the legend sits outside the plot area
    lg = fig.layout.legend
    if fig.layout.showlegend is not False and sum(1 for t in fig.data if getattr(t, "showlegend", None) is not False) > 1:
        inside = (lg.x is not None and 0 < lg.x < 1) and (lg.y is not None and 0 < lg.y < 1)
        if inside and not (lg.orientation == "h"):
            issues.append(f"legend inside the plot area (x={lg.x}, y={lg.y})")

    # 6 inflow | stock | outflow panels: flows per year, the stock not (the
    #   unit may sit in the y title or, in JIE mode, in the subplot title)
    if kind in _THREE_PANEL:
        titles = [_panel_text(fig, k) for k in (1, 2, 3)]
        if YR in titles[1] or not (YR in titles[0] and YR in titles[2]):
            issues.append(f"panel units wrong (flows need {YR}, the stock not): {titles}")

    # 6a element codes where a readable name exists (legend, labels, title)
    from element_names import DEFAULT_ELEMENT_LABELS

    codes = _element_codes()
    readable = set(DEFAULT_ELEMENT_LABELS.values())
    for where, text in _texts(fig):
        word = str(text).strip()
        bare = re.sub(r"^Remaining\s+", "", word)
        if where in ("legend", "label") and bare.lower() in codes and bare not in readable:
            issues.append(f"element code '{word}' in {where} — use element_label()")
        elif where == "title":
            m = re.search(r"(?:Element|Constituent):? (\w+)", word)
            if m and m.group(1).lower() in codes and m.group(1) not in readable:
                issues.append(f"element code in title: '{word[:60]}'")

    # 6b nothing hangs below rotated category labels (legend, footnotes)
    if _rotated_categories(fig):
        lg = fig.layout.legend
        if (fig.layout.showlegend is not False and lg.y is not None and lg.y < 0
                and sum(1 for t in fig.data if getattr(t, "showlegend", None) is not False) > 1):
            issues.append("legend below rotated category labels")
        for a in fig.layout.annotations or ():
            if a.yref == "paper" and a.y is not None and a.y < 0:
                issues.append(f"annotation below rotated category labels: '{(a.text or '')[:40]}'")

    # 6b' no empty layout entries: an empty annotation is drawn as an arrow at
    #     (0, 0) and stretches the axis (lost additions inside batch_update)
    if any(not a.to_plotly_json() for a in fig.layout.annotations or ()):
        issues.append("empty annotation (drawn as an arrow at 0, 0)")
    if any(sh.type is None for sh in fig.layout.shapes or ()):
        issues.append("empty shape")

    # 6c an empty figure says why
    _plain =[t for t in fig.data if t.type in ("scatter", "bar", "histogram", "box")]
    if _plain and not special:
        import math

        def _has_data(t):
            vals = t.x if t.type in ("histogram", "box") or getattr(t, "orientation", None) == "h" else t.y
            try:
                return any(v is not None and not (isinstance(v, float) and math.isnan(v)) and v != 0
                           for v in (vals if vals is not None else ()))
            except TypeError:
                return True
        if not any(_has_data(t) for t in _plain) and not fig.layout.annotations:
            issues.append("empty figure without a note")

    # 7 JIE figures carry no title (the caption is the paper's) and no
    #   screen-only notes
    from plotting.themes import active_theme_name
    if jie is None:
        jie = active_theme_name() == "jie"
    if jie and fig.layout.title and (fig.layout.title.text or "").strip():
        issues.append(f"title in JIE mode: '{fig.layout.title.text[:60]}'")
    if jie and any(a.name == "screen_note" for a in fig.layout.annotations or ()):
        issues.append("screen-only note in JIE output")

    # 8 MC figures name their run
    if _MC.search(kind) and not special:
        if not any((a.text or "").startswith("n = ") for a in fig.layout.annotations or ()):
            issues.append("MC figure without 'n = … iterations, seed …'")
    return issues


# ── CLI for the plot-check skill ─────────────────────────────────────────

def _slug(text):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="output folder for PNG/JSON/report.md")
    ap.add_argument("--study", action="append", help="case study (repeatable); default: tutorials")
    ap.add_argument("--theme", default="exploratory", choices=("exploratory", "jie"))
    ap.add_argument("--no-png", action="store_true", help="skip PNG export (faster)")
    a = ap.parse_args(argv)

    import plotting

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    lines, n_figs, n_issues = [f"# plot-check — theme `{a.theme}`", ""], 0, 0
    for study in a.study or DEFAULT_STUDIES:
        s = solve(study)
        plotting.apply_plot_settings(s["config_obj"], theme=a.theme)
        lines.append(f"## {study}")
        for r in render_study(s):
            if r.error:
                lines.append(f"- **{r.kind}: CRASH** — {r.error}")
                n_issues += 1
                continue
            if not r.figures:
                lines.append(f"- **{r.kind}: no figure**")
                n_issues += 1
                continue
            for i, fig in enumerate(r.figures):
                n_figs += 1
                stem = _slug(f"{study}__{r.kind}__{i}")
                (out / f"{stem}.json").write_text(fig.to_json(), encoding="utf-8")
                if not a.no_png:
                    try:
                        size = {k: v for k, v in (("width", fig.layout.width),
                                                  ("height", fig.layout.height)) if v}
                        fig.write_image(str(out / f"{stem}.png"), **size)
                    except Exception as e:  # noqa: BLE001
                        lines.append(f"- {r.kind}[{i}]: PNG failed — {e}")
                issues = check(r.kind, fig, study_names(s))
                if a.theme != "jie":  # what the export writes
                    from plotting.themes import apply_jie_layout
                    issues += [f"[export] {m}" for m in
                               check(r.kind, apply_jie_layout(fig), study_names(s), jie=True)]
                n_issues += len(issues)
                status = "ok" if not issues else "; ".join(issues)
                lines.append(f"- `{stem}` — {status}")
        lines.append("")
    lines.insert(1, f"{n_figs} figures, {n_issues} findings.")
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{n_figs} figures, {n_issues} findings → {out / 'report.md'}")


if __name__ == "__main__":
    main()
