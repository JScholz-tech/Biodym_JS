# -*- coding: utf-8 -*-
"""
Global sensitivity analysis on Monte Carlo results — separate from uncertainty.

One MC run answers two different questions, and this module keeps them apart:

* **Uncertainty analysis** — *how uncertain is the output?* The existing MC
  plots (distributions, 95 % intervals) plus :func:`pairwise_differences` and
  :func:`ranking_probability` here: per-run differences between outputs (e.g.
  two pathways) and the share of runs in which their ranking holds.
* **Sensitivity analysis** — *which inputs drive that uncertainty?*
  :func:`compute_sensitivity` ranks the sampled inputs by the partial rank
  correlation coefficient (PRCC), with Spearman's ρ as a cross-check.

No new MC run is needed: every iteration already records its draws as
``<param>_sample`` columns, and those are the *effective* values the solver
used — TCs after per-process normalization, DSM splits after renormalization,
lifetimes and decay constants after physical-bounds rejection.

Mathematical notation (see bioDYM_mathematical_formulas.md §5):
    Paper symbol        Code variable
    x_j                 ←→  "<param>_sample" column (effective sampled input j)
    y                   ←→  output column (default: final-year stock S_p^e(T))
    R(·)                ←→  scipy.stats.rankdata (average ranks for ties)
    PRCC(x_j, y)        ←→  "prcc"   — corr of R(x_j), R(y) after regressing
                                        both on R(x_i), i ≠ j (least squares)
    ρ_S(x_j, y)         ←→  "spearman"
    n, k                ←→  runs used, inputs kept
    ν = n − 2 − (k − 1) ←→  degrees of freedom of the PRCC t-test
    Δ_{AB} = y_A − y_B  ←→  pairwise_differences(), per run
    P(Δ_{AB} > 0)       ←→  "p_positive"

Limitations (state them wherever the numbers are reported):

* PRCC measures **monotonic** influence only. A non-monotonic effect (an input
  that raises the output over part of its range and lowers it elsewhere) is
  under-reported or missed.
* PRCC **ranks** inputs; it does not apportion output variance and does not
  capture interactions. Variance-based indices (Sobol) would need a dedicated
  Saltelli design (≈ N·(k + 2) runs) and independent inputs.
* The inputs are **not independent**: members of a normalized TC group sum to
  one, as do DSM inflow/output splits. PRCC is computed on the effective
  (post-normalization) values, so each coefficient is the influence of that
  input *given the others*, including its normalization partners. A two-member
  group is perfectly rank-collinear; such exact aliases (and flow-group members
  that share one draw) are collapsed onto one representative, see the
  ``aliases`` column.
"""

from datetime import datetime
from itertools import combinations

import numpy as np
import pandas as pd
from scipy import stats

SAMPLE_SUFFIX = "_sample"
TIMESERIES_SUFFIX = "_timeseries"
METHODS = ("prcc", "spearman", "pearson")

_METHOD_LABELS = {
    "prcc": "PRCC (partial rank correlation)",
    "spearman": "Spearman rank correlation ρ",
    "pearson": "Pearson correlation r",
}


# ─── Column discovery ─────────────────────────────────────────────────────────

def sample_columns(mc_results_df):
    """Returns the ``<param>_sample`` input columns of an MC results frame."""
    return [
        c for c in mc_results_df.columns
        if str(c).endswith(SAMPLE_SUFFIX)
        and pd.api.types.is_numeric_dtype(mc_results_df[c])
    ]


def default_output_columns(mc_results_df):
    """Final-year stock columns ``S_*`` (the ``_timeseries`` lists excluded)."""
    return [
        c for c in mc_results_df.columns
        if str(c).startswith("S_")
        and not str(c).endswith(TIMESERIES_SUFFIX)
        and pd.api.types.is_numeric_dtype(mc_results_df[c])
    ]


def _is_constant(values):
    finite = values[np.isfinite(values)]
    return finite.size == 0 or np.ptp(finite) <= 1e-12 * max(1.0, np.max(np.abs(finite)))


def _screen_inputs(df, columns):
    """Drops constant inputs and collapses exact rank-aliases.

    Returns ``(kept, dropped_constant, aliases)`` where ``aliases`` maps a kept
    column to the columns it stands for. Two columns are aliases when their
    ranks are perfectly (±1) correlated — flow-group members sharing one draw,
    or a two-member normalized TC group (x_b = 1 − x_a). Leaving both in makes
    the PRCC regression singular.
    """
    dropped_constant, kept, aliases = [], [], {}
    ranked = {}
    for col in columns:
        vals = df[col].to_numpy(dtype=float)
        if _is_constant(vals):
            dropped_constant.append(col)
            continue
        r = stats.rankdata(vals)
        match = None
        for k in kept:
            if abs(np.corrcoef(r, ranked[k])[0, 1]) > 1 - 1e-12:
                match = k
                break
        if match is not None:
            aliases.setdefault(match, []).append(col)
            continue
        kept.append(col)
        ranked[col] = r
    return kept, dropped_constant, aliases


# ─── PRCC ─────────────────────────────────────────────────────────────────────

def _prcc(ranked_x, ranked_y):
    """PRCC and two-sided p-value for every column of ``ranked_x``.

    For input j: regress R(x_j) and R(y) on [1, R(x_i) for i ≠ j] by least
    squares, correlate the two residual vectors; test with
    t = r·sqrt(ν / (1 − r²)), ν = n − 2 − (k − 1).
    """
    n, k = ranked_x.shape
    dof = n - 2 - (k - 1)
    coeffs = np.full(k, np.nan)
    pvals = np.full(k, np.nan)
    for j in range(k):
        others = np.delete(ranked_x, j, axis=1)
        design = np.column_stack([np.ones(n), others])
        beta_x, *_ = np.linalg.lstsq(design, ranked_x[:, j], rcond=None)
        beta_y, *_ = np.linalg.lstsq(design, ranked_y, rcond=None)
        res_x = ranked_x[:, j] - design @ beta_x
        res_y = ranked_y - design @ beta_y
        sx, sy = np.std(res_x), np.std(res_y)
        # A residual with no variance left means x_j (or y) is fully explained
        # by the other inputs: the partial correlation is undefined.
        if sx <= 1e-10 * max(1.0, np.std(ranked_x[:, j])) or sy <= 1e-10 * max(
            1.0, np.std(ranked_y)
        ):
            continue
        r = float(np.clip(np.corrcoef(res_x, res_y)[0, 1], -1.0, 1.0))
        coeffs[j] = r
        if abs(r) >= 1.0:
            pvals[j] = 0.0
        else:
            t = r * np.sqrt(dof / (1.0 - r * r))
            pvals[j] = float(2.0 * stats.t.sf(abs(t), dof))
    return coeffs, pvals


def compute_sensitivity(
    mc_results_df,
    outputs=None,
    method=("prcc", "spearman"),
    parameters=None,
    verbose=True,
):
    """Global sensitivity table: every sampled input against every output.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        Detailed MC results (``run_mc_simulation`` / a paired-MC system frame).
    outputs : list of str or dict, optional
        Output columns. A dict maps a display label to a column. Default: the
        final-year stock columns ``S_*``. Any numeric column works — ``Q_*``
        flow columns (``mc_record_flows``) or a derived column the caller added
        (e.g. a pathway difference ``df["PI_minus_CM"] = ...``).
    method : str or sequence of str
        Any of ``"prcc"``, ``"spearman"``, ``"pearson"``. Default both rank
        methods; PRCC is the headline, Spearman the cross-check.
    parameters : list of str, optional
        Input columns (``*_sample``). Default: all of them.
    verbose : bool
        Print a note on dropped/aliased inputs and skipped outputs.

    Returns
    -------
    pd.DataFrame
        Tidy, one row per (output, parameter): ``output``, ``parameter``
        (sample column without the ``_sample`` suffix), ``aliases``, then for
        each method ``prcc`` / ``prcc_p``, ``spearman`` / ``spearman_p``,
        ``pearson`` / ``pearson_p``; ``rank`` (1 = largest |coefficient| within
        the output, by PRCC if computed, else the first method) and ``n``.
        ``attrs`` carries ``dropped_constant``, ``aliases``,
        ``skipped_outputs`` and ``methods``.

    Raises
    ------
    ValueError
        On an unknown method, missing columns, or when there are too few runs
        for the number of inputs (PRCC needs n ≥ k + 2, i.e. ν ≥ 1).

    Notes
    -----
    Rows with a non-finite value in the output or any kept input are dropped
    per output. See the module docstring for the limitations (monotonic only,
    no variance apportioning or interactions, dependent inputs from TC-group
    and DSM-split normalization — computed on effective values).
    """
    if isinstance(method, str):
        method = (method,)
    methods = tuple(m.lower() for m in method)
    unknown = [m for m in methods if m not in METHODS]
    if unknown or not methods:
        raise ValueError(f"Unknown method(s) {unknown}; choose from {METHODS}.")

    if mc_results_df is None or len(mc_results_df) == 0:
        raise ValueError("compute_sensitivity: empty MC results.")

    if outputs is None:
        output_map = {c: c for c in default_output_columns(mc_results_df)}
    elif isinstance(outputs, dict):
        output_map = dict(outputs)
    else:
        output_map = {c: c for c in outputs}
    missing = [c for c in output_map.values() if c not in mc_results_df.columns]
    if missing:
        raise ValueError(f"Output column(s) not in the MC results: {missing}")
    if not output_map:
        raise ValueError("compute_sensitivity: no output columns found (S_*).")

    params = list(parameters) if parameters is not None else sample_columns(mc_results_df)
    missing = [c for c in params if c not in mc_results_df.columns]
    if missing:
        raise ValueError(f"Parameter column(s) not in the MC results: {missing}")
    if not params:
        raise ValueError("compute_sensitivity: no '*_sample' input columns found.")

    kept, dropped_constant, aliases = _screen_inputs(mc_results_df, params)
    if not kept:
        raise ValueError(
            "compute_sensitivity: every sampled input is constant — nothing varies."
        )
    k = len(kept)

    rows, skipped_outputs = [], []
    for label, col in output_map.items():
        sub = mc_results_df[kept + [col]].apply(pd.to_numeric, errors="coerce")
        sub = sub[np.isfinite(sub.to_numpy(dtype=float)).all(axis=1)]
        n = len(sub)
        y = sub[col].to_numpy(dtype=float)
        if n < 3 or _is_constant(y):
            skipped_outputs.append(label)
            continue
        if "prcc" in methods and n - 2 - (k - 1) < 1:
            raise ValueError(
                f"PRCC needs more runs than inputs: n = {n} runs, k = {k} inputs "
                f"gives ν = n − k − 1 = {n - k - 1} degrees of freedom. Use at "
                f"least {k + 2} runs, or pass fewer `parameters`."
            )
        x = sub[kept].to_numpy(dtype=float)
        result = {}
        if "prcc" in methods:
            rx = np.column_stack([stats.rankdata(x[:, j]) for j in range(k)])
            result["prcc"] = _prcc(rx, stats.rankdata(y))
        for m, fn in (("spearman", stats.spearmanr), ("pearson", stats.pearsonr)):
            if m not in methods:
                continue
            coef, pv = np.full(k, np.nan), np.full(k, np.nan)
            for j in range(k):
                if _is_constant(x[:, j]):
                    continue
                res = fn(x[:, j], y)
                coef[j], pv[j] = float(res[0]), float(res[1])
            result[m] = (coef, pv)

        for j, pcol in enumerate(kept):
            row = {
                "output": label,
                "parameter": pcol[: -len(SAMPLE_SUFFIX)]
                if pcol.endswith(SAMPLE_SUFFIX) else pcol,
                "aliases": ", ".join(
                    a[: -len(SAMPLE_SUFFIX)] if a.endswith(SAMPLE_SUFFIX) else a
                    for a in aliases.get(pcol, [])
                ),
            }
            for m in methods:
                row[m] = result[m][0][j]
                row[f"{m}_p"] = result[m][1][j]
            row["n"] = n
            rows.append(row)

    columns = ["output", "parameter", "aliases"]
    for m in methods:
        columns += [m, f"{m}_p"]
    columns += ["rank", "n"]
    table = pd.DataFrame(rows, columns=[c for c in columns if c != "rank"])
    if not table.empty:
        rank_by = "prcc" if "prcc" in methods else methods[0]
        table["rank"] = (
            table[rank_by].abs().groupby(table["output"])
            .rank(ascending=False, method="min", na_option="bottom")
            .astype(int)
        )
        table = table.sort_values(["output", "rank"], kind="stable").reset_index(drop=True)
    table = table.reindex(columns=columns)

    table.attrs["methods"] = methods
    table.attrs["dropped_constant"] = dropped_constant
    table.attrs["aliases"] = aliases
    table.attrs["skipped_outputs"] = skipped_outputs
    if verbose:
        if dropped_constant:
            print(f"   [sensitivity] {len(dropped_constant)} constant input(s) dropped: "
                  f"{', '.join(dropped_constant)}")
        for keep, al in aliases.items():
            print(f"   [sensitivity] {keep} stands for identical-rank input(s): "
                  f"{', '.join(al)}")
        if skipped_outputs:
            print(f"   [sensitivity] {len(skipped_outputs)} constant/empty output(s) "
                  f"skipped: {', '.join(skipped_outputs)}")
    return table


def sensitivity_matrix(result_df, method="prcc"):
    """Pivot a :func:`compute_sensitivity` table to parameters × outputs."""
    return result_df.pivot_table(
        index="parameter", columns="output", values=method, aggfunc="first", sort=False
    )


# ─── Uncertainty: pairwise differences and ranking probability ───────────────

def _resolve_outputs(mc_results_df, outputs):
    if isinstance(outputs, dict):
        output_map = dict(outputs)
    else:
        output_map = {c: c for c in outputs}
    if len(output_map) < 2:
        raise ValueError("Need at least two outputs to compare.")
    missing = [c for c in output_map.values() if c not in mc_results_df.columns]
    if missing:
        raise ValueError(f"Output column(s) not in the MC results: {missing}")
    frame = pd.DataFrame(
        {label: pd.to_numeric(mc_results_df[col], errors="coerce")
         for label, col in output_map.items()}
    )
    return frame[np.isfinite(frame.to_numpy(dtype=float)).all(axis=1)]


def pairwise_differences(mc_results_df, outputs, pairs=None):
    """Per-run differences between outputs and their summary.

    All outputs must come from the **same** MC run (the same draws per
    iteration), e.g. three pathway stocks of one baseline run, so that shared
    uncertainty cancels in the difference.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        MC results.
    outputs : dict or list
        ``{label: column}`` or a list of columns (label = column).
    pairs : list of (label_a, label_b), optional
        Differences to form, each as ``a − b``. Default: every pair in the
        given output order (``itertools.combinations``).

    Returns
    -------
    (pd.DataFrame, pd.DataFrame)
        ``differences`` — one column ``"a - b"`` per pair, one row per run;
        ``summary`` — one row per pair: ``pair``, ``a``, ``b``, ``mean``,
        ``median``, ``p2_5``, ``p97_5``, ``p_positive`` (share of runs with
        a − b > 0), ``n``.
    """
    frame = _resolve_outputs(mc_results_df, outputs)
    labels = list(frame.columns)
    if pairs is None:
        pairs = list(combinations(labels, 2))
    bad = [p for p in pairs if p[0] not in labels or p[1] not in labels]
    if bad:
        raise ValueError(f"Pair label(s) not among the outputs {labels}: {bad}")

    diffs = pd.DataFrame(
        {f"{a} - {b}": frame[a] - frame[b] for a, b in pairs}, index=frame.index
    )
    summary = pd.DataFrame(
        [
            {
                "pair": f"{a} - {b}",
                "a": a,
                "b": b,
                "mean": float(d.mean()),
                "median": float(d.median()),
                "p2_5": float(np.percentile(d, 2.5)),
                "p97_5": float(np.percentile(d, 97.5)),
                "p_positive": float((d > 0).mean()),
                "n": int(d.size),
            }
            for (a, b), d in zip(pairs, (diffs[c] for c in diffs.columns))
        ]
    )
    return diffs, summary


def ranking_probability(mc_results_df, outputs, reference=None, descending=True):
    """Share of runs in which a ranking of the outputs holds.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        MC results (all outputs from the same run).
    outputs : dict or list
        ``{label: column}`` or a list of columns.
    reference : None, dict or list, optional
        The ranking to test. ``None`` — order by the MC **median**; a dict
        ``{label: value}`` — order by those values (e.g. the deterministic
        results); a list — that explicit order (first = top).
    descending : bool
        Rank largest first (default). Ignored when ``reference`` is a list.

    Returns
    -------
    dict
        ``ranking`` (labels, top first), ``probability`` (share of runs whose
        strict ordering equals ``ranking``), ``n``, and ``adjacent`` — a
        DataFrame with P(``a`` beats ``b``) for each consecutive pair of the
        ranking (which link of the ranking is the weak one).
    """
    frame = _resolve_outputs(mc_results_df, outputs)
    labels = list(frame.columns)
    if reference is None:
        ref_values = frame.median()
        ranking = sorted(labels, key=lambda l: ref_values[l], reverse=descending)
    elif isinstance(reference, dict):
        missing = [l for l in labels if l not in reference]
        if missing:
            raise ValueError(f"Reference values missing for: {missing}")
        ranking = sorted(labels, key=lambda l: reference[l], reverse=descending)
    else:
        ranking = list(reference)
        if sorted(ranking) != sorted(labels):
            raise ValueError(f"Reference order {ranking} must list exactly {labels}.")

    ordered = frame[ranking].to_numpy(dtype=float)
    # Strict: each entry beats the next. "Beats" = larger, unless an ascending
    # ranking was built from values (then smaller is "top").
    if descending or isinstance(reference, list):
        beats = ordered[:, :-1] > ordered[:, 1:]
    else:
        beats = ordered[:, :-1] < ordered[:, 1:]
    holds = beats.all(axis=1)
    adjacent = pd.DataFrame(
        {
            "a": ranking[:-1],
            "b": ranking[1:],
            "p_a_beats_b": beats.mean(axis=0) if len(frame) else np.nan,
        }
    )
    return {
        "ranking": ranking,
        "probability": float(holds.mean()) if len(frame) else float("nan"),
        "n": int(len(frame)),
        "adjacent": adjacent,
    }


# ─── Excel export ─────────────────────────────────────────────────────────────

_NOTES = [
    ("Question", "Which sampled inputs drive the spread of each output?"),
    ("Method", "PRCC: rank-transform inputs and output, regress out the other "
               "ranked inputs from both (least squares), correlate the residuals. "
               "Spearman ρ as a cross-check."),
    ("p-value", "Two-sided t-test, ν = n − 2 − (k − 1) degrees of freedom (PRCC); "
                "scipy.stats.spearmanr / pearsonr otherwise."),
    ("Rank", "1 = largest |PRCC| within an output."),
    ("Inputs", "`<param>_sample` columns: effective values the solver used (TCs "
               "after normalization, DSM splits after renormalization)."),
    ("Limitation", "Monotonic influence only; no variance apportioning, no "
                   "interactions (Sobol would need a Saltelli design and "
                   "independent inputs)."),
    ("Limitation", "Dependent inputs: normalized TC groups and DSM splits sum to "
                   "one — each PRCC is conditional on its normalization partners."),
]


def export_sensitivity_excel(
    result_df, path, pairwise_summary=None, ranking=None, source="Not specified"
):
    """Writes a :func:`compute_sensitivity` table (plus optional uncertainty
    summaries) to one Excel workbook.

    Sheets: ``0_Export_Info``, ``1_Sensitivity`` (tidy table),
    ``2_PRCC_Matrix`` (parameters × outputs, when PRCC was computed),
    ``3_Pairwise_Differences`` (``pairwise_summary`` from
    :func:`pairwise_differences`), ``4_Ranking`` (``ranking`` dict from
    :func:`ranking_probability`), ``5_Notes`` (method and limitations).

    Returns
    -------
    str
        The written path.
    """
    import os

    from reporting.parameter_export import _write_sheet

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    attrs = getattr(result_df, "attrs", {}) or {}
    methods = attrs.get("methods") or tuple(m for m in METHODS if m in result_df.columns)

    info = pd.DataFrame(
        [
            ("Export date", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            ("Source", source),
            ("Methods", ", ".join(_METHOD_LABELS.get(m, m) for m in methods)),
            ("Outputs", result_df["output"].nunique() if not result_df.empty else 0),
            ("Inputs kept", result_df["parameter"].nunique() if not result_df.empty else 0),
            ("Runs used (max n)", int(result_df["n"].max()) if not result_df.empty else 0),
            ("Constant inputs dropped", ", ".join(attrs.get("dropped_constant", [])) or "-"),
            ("Outputs skipped (constant)", ", ".join(attrs.get("skipped_outputs", [])) or "-"),
        ],
        columns=["Attribute", "Value"],
    )

    sheets = [("1_Sensitivity", result_df, False)]
    if "prcc" in methods and not result_df.empty:
        sheets.append(("2_PRCC_Matrix", sensitivity_matrix(result_df, "prcc"), True))
    if pairwise_summary is not None and len(pairwise_summary):
        sheets.append(("3_Pairwise_Differences", pairwise_summary, False))
    if ranking is not None:
        rank_df = pd.DataFrame(
            [("Ranking (top first)", " > ".join(ranking["ranking"])),
             ("P(ranking holds)", ranking["probability"]),
             ("Runs", ranking["n"])],
            columns=["Attribute", "Value"],
        )
        sheets.append(("4_Ranking", rank_df, False))
        if "adjacent" in ranking and len(ranking["adjacent"]):
            sheets.append(("4b_Ranking_Links", ranking["adjacent"], False))
    sheets.append(("5_Notes", pd.DataFrame(_NOTES, columns=["Topic", "Note"]), False))

    with pd.ExcelWriter(path, engine="xlsxwriter") as writer:
        header_format = writer.book.add_format(
            {"bold": True, "bottom": 2, "bg_color": "#F0F0F0"})
        _write_sheet(writer, header_format, "0_Export_Info", info)
        for name, df, with_index in sheets:
            _write_sheet(writer, header_format, name, df, index=with_index)

    print(f"   ✓ Sensitivity table: {len(result_df)} rows -> {path}")
    return path
