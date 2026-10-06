"""Shared selection logic for the Monte Carlo views (dashboard Uncertainty/Sensitivity).

Every MC iteration stores, per stock and recorded flow, the **final-year** value
(``S_<pid>_<element>``, ``Q_<flow>_<element>``) and the full series
(``…_timeseries``). The views all read that one result frame. To look at another
year, :func:`mc_at_year` writes the chosen year's values into the plain columns,
so the sensitivity, comparison and distribution code runs unchanged on it.

Mathematical notation (see bioDYM_mathematical_formulas.md):
    S_p^e(t)  ←→  column S_<p>_<e> (at the selected year) / S_<p>_<e>_timeseries
    F_f^e(t)  ←→  column Q_<f>_<e>  (only with mc_record_flows)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TIMESERIES = "_timeseries"
SAMPLE = "_sample"
#: Process logics whose "stock" is a running total of what crossed the system
#: boundary rather than material held inside the system.
BOUNDARY_LOGICS = ("Input", "Output")


# ── Year ──────────────────────────────────────────────────────────────────────

def years_of(mfa_system) -> list[int]:
    return [int(y) for y in mfa_system.IndexTable.Classification["Time"].Items]


def mc_at_year(mc_df: pd.DataFrame, year_index: int) -> pd.DataFrame:
    """Copy of ``mc_df`` whose ``S_*``/``Q_*`` columns hold the values at ``year_index``.

    ``year_index`` indexes the stored time series (``-1`` = final year, which is
    what the plain columns already hold). Columns without a stored series are
    left as they are; ``_sample`` and other columns are untouched.
    """
    if year_index == -1:
        return mc_df
    out = mc_df.copy()
    for col in mc_df.columns:
        ts = f"{col}{TIMESERIES}"
        if ts in mc_df.columns and col.startswith(("S_", "Q_")):
            out[col] = [
                (series[year_index] if isinstance(series, (list, tuple, np.ndarray)) and len(series) > abs(year_index) else np.nan)
                for series in mc_df[ts]
            ]
    return out


def paired_at_year(paired_results: dict, year_index: int) -> dict:
    return {k: (mc_at_year(v, year_index) if v is not None else None) for k, v in paired_results.items()}


# ── Elements ──────────────────────────────────────────────────────────────────

def ordered_elements(found, model_elements=None) -> list[str]:
    """Elements in model order with material first (never alphabetical).

    Alphabetical sorting put "DM" before "material" (upper case sorts first), so
    every MC view opened on dry matter.
    """
    found = list(dict.fromkeys(found))
    order = list(model_elements or [])
    ranked = [e for e in order if e in found] + [e for e in found if e not in order]
    if "material" in ranked:
        ranked.remove("material")
        ranked.insert(0, "material")
    return ranked


def element_of(column: str, elements) -> str | None:
    """Element suffix of a result column, matched against known names (longest first)."""
    base = column[: -len(TIMESERIES)] if column.endswith(TIMESERIES) else column
    for e in sorted(elements, key=len, reverse=True):
        if base.endswith(f"_{e}"):
            return e
    return None


# ── Columns ───────────────────────────────────────────────────────────────────

def boundary_ids(process_logic_map: dict | None) -> set[int]:
    out = set()
    for pid, logic in (process_logic_map or {}).items():
        try:
            if str(logic) in BOUNDARY_LOGICS:
                out.add(int(pid))
        except (TypeError, ValueError):
            continue
    return out


def _numeric(df, col):
    return pd.api.types.is_numeric_dtype(df[col])


def stock_columns(df, element, elements, boundary=(), include_boundary=False) -> list[str]:
    """``S_<pid>_<element>`` columns, optionally without boundary processes."""
    cols = []
    for c in df.columns:
        if not c.startswith("S_") or c.endswith((TIMESERIES, SAMPLE)) or not _numeric(df, c):
            continue
        if element_of(c, elements) != element:
            continue
        try:
            pid = int(c.split("_")[1])
        except (IndexError, ValueError):
            continue
        if not include_boundary and pid in boundary:
            continue
        cols.append(c)
    return cols


def flow_columns(df, element, elements) -> list[str]:
    return [
        c for c in df.columns
        if c.startswith("Q_") and not c.endswith(TIMESERIES) and _numeric(df, c)
        and element_of(c, elements) == element
    ]


def filter_frame(df, keep_columns) -> pd.DataFrame:
    """Only the chosen output columns (+ their series) and every non-output column."""
    keep = set(keep_columns) | {f"{c}{TIMESERIES}" for c in keep_columns}
    return df[[c for c in df.columns if not c.startswith(("S_", "Q_")) or c in keep]]


# ── Labels ────────────────────────────────────────────────────────────────────

def _window_suffix(parts) -> str:
    """Multi-window MC parameters carry '::<n>' or '::<start>::<end>' in their key."""
    if not parts:
        return ""
    if len(parts) == 2 and all(x.isdigit() for x in parts):
        return f" [{parts[0]}–{parts[1]}]"
    if len(parts) == 1 and parts[0].isdigit():
        return f" [window {int(parts[0]) + 1}]"
    return f" [{'/'.join(parts)}]"


class Labels:
    """Readable names for result columns and sampled inputs."""

    def __init__(self, mfa_system=None, windows=None):
        """``windows``: the MC uncertainty definitions ({key: {start_year, end_year}}),
        so a parameter sampled in several year windows names its years."""
        self.process = {}
        self.flow = {}
        self.elements = []
        self.windows = {}
        for key, spec in (windows or {}).items():
            if isinstance(spec, dict) and spec.get("start_year") is not None:
                self.windows[str(key)] = (spec.get("start_year"), spec.get("end_year"))
        if mfa_system is not None:
            from engine.element_utils import flow_display_labels

            self.process = {int(p.ID): p.Name for p in getattr(mfa_system, "ProcessList", [])}
            if getattr(mfa_system, "FlowDict", None):
                # Description, else route; the flow ID only tells twins apart.
                self.flow = flow_display_labels(mfa_system, route_fallback=True)
            self.elements = list(getattr(mfa_system, "Elements", []) or [])

    def _p(self, pid) -> str:
        return f"P{pid} {self.process.get(int(pid), '')}".strip()

    def output(self, col: str) -> str:
        """``S_2_material`` → ``P2 In-use stock``; ``Q_F_01_03_TC`` → ``To soil``."""
        e = element_of(col, self.elements)
        base = col[: -len(f"_{e}")] if e else col
        if col.startswith("S_"):
            try:
                return self._p(base.split("_")[1])
            except (IndexError, ValueError):
                return col
        if col.startswith("Q_"):
            fid = base[2:]
            return self.flow.get(fid, fid)
        return col

    def output_with_element(self, col: str) -> str:
        e = element_of(col, self.elements)
        return f"{self.output(col)} ({e})" if e else self.output(col)

    def input(self, param: str) -> str:
        """A sampled parameter in words; unknown patterns come back unchanged."""
        key = param[: -len(SAMPLE)] if param.endswith(SAMPLE) else param
        p, *window = key.split("::")
        if key in self.windows:
            start, end = self.windows[key]
            return self._input_base(p) + f" [{start}–{end if end is not None else '…'}]"
        return self._input_base(p) + _window_suffix(window)

    def _input_base(self, p: str) -> str:
        if p.startswith("TC_"):
            try:
                from systemdefiner.tc_names import parse

                t = parse(p)
            except Exception:
                t = None
            if t is not None:
                elem = self.elements[t.element_index - 1] if 0 < t.element_index <= len(self.elements) else f"E{t.element_index}"
                via = f", from P{t.via}" if getattr(t, "via", None) is not None else ""
                return (f"TC {self.process.get(t.from_process, f'P{t.from_process}')} → "
                        f"{self.process.get(t.to_process, f'P{t.to_process}')} ({elem}{via})")
        if p.startswith("F_"):
            return f"Flow: {self.flow.get(p, p)}"
        if p.startswith("P") and "_" in p:
            head, rest = p.split("_", 1)
            if head[1:].isdigit():
                return f"{self._p(int(head[1:]))}: {rest.replace('_', ' ')}"
        return p


# ── Deterministic values ──────────────────────────────────────────────────────

def deterministic_values(mfa_system, year_index: int = -1) -> dict[str, float]:
    """Baseline (non-MC) value of every ``S_*`` and ``Q_*`` column at a year."""
    out = {}
    if mfa_system is None:
        return out
    elements = list(mfa_system.Elements)
    for stock in getattr(mfa_system, "StockDict", {}).values():
        vals = getattr(stock, "Values", None)
        if vals is None:
            continue
        for i, e in enumerate(elements):
            out[f"{stock.Name}_{e}"] = float(vals[year_index, i])
    for fid, flow in getattr(mfa_system, "FlowDict", {}).items():
        vals = getattr(flow, "Values", None)
        if vals is None:
            continue
        for i, e in enumerate(elements):
            out[f"Q_{fid}_{e}"] = float(vals[year_index, i])
    return out


# ── Summary table (U-2) ───────────────────────────────────────────────────────

def summary_table(df, columns, deterministic: dict, labels: Labels) -> pd.DataFrame:
    """Deterministic · Median · 95 % interval · CV, most uncertain first."""
    rows = []
    for c in columns:
        v = pd.to_numeric(df[c], errors="coerce").dropna()
        if v.empty:
            continue
        mean = float(v.mean())
        lo, med, hi = (float(x) for x in np.percentile(v, [2.5, 50, 97.5]))
        det = deterministic.get(c)
        cv = float(v.std(ddof=1)) / abs(mean) if mean else np.nan
        rows.append({
            "Output": labels.output(c),
            "Deterministic": det,
            "Median": med,
            "P2.5": lo,
            "P97.5": hi,
            "CV": cv,
            "Outside 95 %": (det is not None and not (lo - 1e-12 <= det <= hi + 1e-12)),
            "column": c,
        })
    table = pd.DataFrame(rows)
    if not table.empty:
        table = table.sort_values("CV", ascending=False, na_position="last").reset_index(drop=True)
    return table


# ── Sentences (U-7, E-1) ──────────────────────────────────────────────────────

def comparison_sentence(summary: pd.DataFrame, ranking: dict, labels: Labels) -> str:
    """'A > B in 97.4 % of runs; ranking A > B > C holds in 91 %' from the comparison results."""
    parts = []
    adj = ranking.get("adjacent")
    if adj is not None and not adj.empty:
        for _, r in adj.iterrows():
            parts.append(f"{labels.output(r['a'])} > {labels.output(r['b'])} in {r['p_a_beats_b']:.1%} of runs")
    order = " > ".join(labels.output(c) for c in ranking.get("ranking", []))
    head = f"In {ranking.get('n', '?')} runs: " + "; ".join(parts)
    if len(ranking.get("ranking", [])) > 2:
        head += f". Ranking {order} holds in {ranking.get('probability', float('nan')):.1%}"
    return head + "."


def effect_sentences(stats: pd.DataFrame, labels: Labels, columns=None) -> list[str]:
    """Per scenario, the output with the largest relative effect, with band and sign share."""
    if stats is None or stats.empty:
        return []
    df = stats.copy()
    if columns is not None:
        df = df[df["Metric"].isin(columns)]
    if df.empty:
        return []
    rel = "Rel_Mean_Pct"
    key = df[rel].abs().fillna(df["Diff_Mean"].abs())
    df = df.assign(_k=key)
    out = []
    for scen, g in df.groupby("Scenario", sort=False):
        r = g.sort_values("_k", ascending=False).iloc[0]
        name = labels.output(r["Metric"])
        if pd.notna(r.get(rel)):
            lo, hi = r.get("Rel_CI95_Lower_Pct"), r.get("Rel_CI95_Upper_Pct")
            band = f" (95 %: {lo:+.1f} to {hi:+.1f} %)" if pd.notna(lo) and pd.notna(hi) else ""
            eff = f"{r[rel]:+.1f} %{band}"
        else:
            eff = f"{r['Diff_Mean']:+.4g} (absolute)"
        sign = r.get("Share_Same_Sign")
        tail = f", same direction in {sign:.0%} of runs" if pd.notna(sign) else ""
        out.append(f"{scen}: {name} {eff}{tail}")
    return out
