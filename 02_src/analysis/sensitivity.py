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
    R²_rank             ←→  "r2_rank" — R² of R(y) regressed on all R(x_j)
    m                   ←→  number of tests in the table (Bonferroni)
    p_adj = min(1, m·p) ←→  "prcc_p_adj"
    Δ_{AB} = y_A − y_B  ←→  pairwise_differences(), per run
    P(Δ_{AB} > 0)       ←→  "p_positive"

Limitations (state them wherever the numbers are reported):

* PRCC measures **monotonic** influence only. A non-monotonic effect (an input
  that raises the output over part of its range and lowers it elsewhere) is
  under-reported or missed. ``r2_rank`` checks this per output: it is the
  share of the rank variance of y that an additive monotonic rank model
  explains. Below ``r2_threshold`` (default 0.7) a warning is issued — PRCC
  then tells only part of the story; look at scatter plots.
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
* A normalized group with **three or more** members is not rank-collinear
  pairwise, so the alias screen does not catch it — but each member is nearly
  determined by the others (x_a = 1 − x_b − x_c), its PRCC residual is mostly
  rank-transform noise, and the coefficient is **biased towards zero**. Such
  groups are detected from the data (an exact linear relation among the
  inputs) and reported in the ``group`` column with a warning. Pass
  ``reference_members`` to leave one member per group out: the PRCC of the
  others then reads as a *shift of mass from the reference member* to that
  input. The choice of reference changes the meaning, and for some outputs
  the sign — name it wherever the numbers are reported.
* With many runs, negligible coefficients become statistically significant:
  the modeller sets n. ``relevant`` therefore requires both an effect size
  (|coefficient| ≥ ``min_abs``, default 0.2) and a Bonferroni-corrected
  p-value below ``alpha`` (default 0.05), corrected over all m tests in the
  table (inputs × outputs).
"""

import warnings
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


def _strip(col):
    return col[: -len(SAMPLE_SUFFIX)] if str(col).endswith(SAMPLE_SUFFIX) else col


def _dependent_groups(df, columns, tol=1e-8):
    """Groups of inputs bound by an exact linear relation (e.g. sum to one).

    The null space of the centred, scaled input matrix holds every exact
    relation. Its projector P = N·Nᵀ is basis-independent and P_ij = 0 for
    inputs in unrelated relations, so the connected components of |P_ij| > 0
    are the groups. Needs n > k + 1 rows; with fewer, the matrix is rank
    deficient for lack of data and nothing is reported.
    """
    if len(columns) < 3:
        return []
    x = df[columns].to_numpy(dtype=float)
    x = x[np.isfinite(x).all(axis=1)]
    n, k = x.shape
    if n <= k + 1:
        return []
    x = x - x.mean(axis=0)
    x = x / x.std(axis=0)
    _, s, vt = np.linalg.svd(x, full_matrices=False)
    null = vt[s <= tol * s[0]]
    if not len(null):
        return []
    proj = np.abs(null.T @ null) > 1e-6
    groups, seen = [], set()
    for i in range(k):
        if i in seen or not proj[i, i]:
            continue
        stack, members = [i], []
        seen.add(i)
        while stack:
            a = stack.pop()
            members.append(a)
            for b in np.flatnonzero(proj[a]):
                if b not in seen:
                    seen.add(b)
                    stack.append(b)
        groups.append([columns[m] for m in sorted(members)])
    return groups


def _rank_r2(ranked_x, ranked_y):
    """R² of R(y) regressed on [1, R(x_1) … R(x_k)] — how much of the rank
    variance an additive monotonic model explains."""
    design = np.column_stack([np.ones(len(ranked_y)), ranked_x])
    beta, *_ = np.linalg.lstsq(design, ranked_y, rcond=None)
    resid = ranked_y - design @ beta
    var_y = np.var(ranked_y)
    return float(1.0 - np.var(resid) / var_y) if var_y > 0 else float("nan")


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
    reference_members=None,
    min_abs=0.2,
    alpha=0.05,
    r2_threshold=0.7,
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
    reference_members : iterable of str, optional
        One member per normalized group (TCs of one process, DSM splits) to
        leave out, with or without the ``_sample`` suffix. The coefficients of
        the other members then read as a shift of mass from the reference to
        that input. Without it, a group of three or more members stays in and
        its coefficients are biased towards zero (a warning says so). For a
        two-member group the reference is the member that becomes the alias.
    min_abs, alpha : float
        Relevance rule: ``relevant`` is True when |coefficient| ≥ ``min_abs``
        and the Bonferroni-corrected p-value < ``alpha``.
    r2_threshold : float
        Warn for outputs whose ``r2_rank`` falls below this value.

    Returns
    -------
    pd.DataFrame
        Tidy, one row per (output, parameter): ``output``, ``parameter``
        (sample column without the ``_sample`` suffix), ``aliases``, ``group``
        (normalized group and its reference, empty otherwise), then for each
        method ``prcc`` / ``prcc_p``, ``spearman`` / ``spearman_p``,
        ``pearson`` / ``pearson_p``; ``<head>_p_adj`` (Bonferroni over every
        test in the table) and ``relevant``, where ``<head>`` is PRCC if
        computed, else the first method; ``rank`` (1 = largest |coefficient|
        within the output, by ``<head>``), ``r2_rank`` (per output) and ``n``.
        ``attrs`` carries ``dropped_constant``, ``aliases``,
        ``dependent_groups``, ``skipped_outputs``, ``methods``, ``r2_rank``
        (per output) and ``relevance`` (the rule and the number of tests).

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
    head = "prcc" if "prcc" in methods else methods[0]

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

    references = []
    for ref in reference_members or ():
        col = ref if ref in params else f"{ref}{SAMPLE_SUFFIX}"
        if col not in params:
            raise ValueError(f"reference_members: {ref!r} is not a sampled input.")
        references.append(col)
    # References go last so that, in a two-member group, the alias screen keeps
    # the other member as the representative.
    params = [c for c in params if c not in references] + references

    kept, dropped_constant, aliases = _screen_inputs(mc_results_df, params)
    if not kept:
        raise ValueError(
            "compute_sensitivity: every sampled input is constant — nothing varies."
        )

    groups = _dependent_groups(mc_results_df, kept)
    group_label, dependent_groups = {}, []
    for i, members in enumerate(groups, start=1):
        refs = [c for c in members if c in references]
        dependent_groups.append({"members": members, "reference": refs})
        if refs:
            label = f"G{i} (reference: {', '.join(_strip(c) for c in refs)})"
        else:
            label = f"G{i} (no reference)"
            warnings.warn(
                f"compute_sensitivity: inputs {', '.join(_strip(c) for c in members)} "
                "are bound by an exact linear relation (e.g. a normalized TC "
                "group of three or more members). Each is nearly determined by "
                "the others, so its PRCC is biased towards zero. Pass "
                "reference_members=[<one of them>] to leave one out; the others "
                "then read as a shift against that reference.",
                UserWarning,
                stacklevel=2,
            )
        for c in members:
            if c not in refs:
                group_label[c] = label
    in_group = {c for g in groups for c in g}
    stray = [c for c in references if c in kept and c not in in_group]
    if stray:
        warnings.warn(
            f"compute_sensitivity: reference member(s) {', '.join(_strip(c) for c in stray)} "
            "are not part of any normalized group and stay in the analysis.",
            UserWarning,
            stacklevel=2,
        )
    kept = [c for c in kept if not (c in references and c in in_group)]
    k = len(kept)

    rows, skipped_outputs, r2_by_output = [], [], {}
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
        rx = np.column_stack([stats.rankdata(x[:, j]) for j in range(k)])
        ry = stats.rankdata(y)
        r2 = _rank_r2(rx, ry)
        r2_by_output[label] = r2
        result = {}
        if "prcc" in methods:
            result["prcc"] = _prcc(rx, ry)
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
                "parameter": _strip(pcol),
                "aliases": ", ".join(_strip(a) for a in aliases.get(pcol, [])),
                "group": group_label.get(pcol, ""),
            }
            for m in methods:
                row[m] = result[m][0][j]
                row[f"{m}_p"] = result[m][1][j]
            row["r2_rank"] = r2
            row["n"] = n
            rows.append(row)

    p_adj = f"{head}_p_adj"
    columns = ["output", "parameter", "aliases", "group"]
    for m in methods:
        columns += [m, f"{m}_p"]
    columns += [p_adj, "relevant", "rank", "r2_rank", "n"]
    table = pd.DataFrame(
        rows, columns=[c for c in columns if c not in (p_adj, "relevant", "rank")]
    )
    n_tests = int(table[f"{head}_p"].notna().sum()) if not table.empty else 0
    if not table.empty:
        table[p_adj] = (table[f"{head}_p"] * n_tests).clip(upper=1.0)
        table["relevant"] = (
            (table[head].abs() >= min_abs) & (table[p_adj] < alpha)
        ).fillna(False).astype(bool)
        table["rank"] = (
            table[head].abs().groupby(table["output"])
            .rank(ascending=False, method="min", na_option="bottom")
            .astype(int)
        )
        table = table.sort_values(["output", "rank"], kind="stable").reset_index(drop=True)
    table = table.reindex(columns=columns)

    low_fit = {o: r for o, r in r2_by_output.items() if np.isfinite(r) and r < r2_threshold}
    if low_fit:
        warnings.warn(
            "compute_sensitivity: the monotonic rank model explains little of "
            + ", ".join(f"{o} (R²_rank = {r:.2f})" for o, r in low_fit.items())
            + f" — below {r2_threshold:g}. Non-monotonic effects or interactions "
            "dominate there; PRCC tells only part of the story. Check scatter plots.",
            UserWarning,
            stacklevel=2,
        )

    table.attrs["methods"] = methods
    table.attrs["dropped_constant"] = dropped_constant
    table.attrs["aliases"] = aliases
    table.attrs["dependent_groups"] = dependent_groups
    table.attrs["skipped_outputs"] = skipped_outputs
    table.attrs["r2_rank"] = r2_by_output
    table.attrs["r2_threshold"] = r2_threshold
    table.attrs["relevance"] = {
        "method": head,
        "min_abs": min_abs,
        "alpha": alpha,
        "correction": "bonferroni",
        "n_tests": n_tests,
    }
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


def sensitivity_options(config=None, mc_results_df=None, reference_members=None):
    """Keyword arguments for :func:`compute_sensitivity` from a study config.

    The study stores the choice (SystemDefiner, 5 · Sensitivity): a
    ``sensitivity_reference`` flag on the reference member's MC row, and the
    relevance rule in a ``sensitivity`` block; ``config.load_config_from_yaml``
    exposes them as ``Sensitivity_*`` attributes. A config without them (Excel
    studies, older YAML) gives the defaults.

    Parameters
    ----------
    config : Config, optional
        The loaded study configuration.
    mc_results_df : pd.DataFrame, optional
        When given, reference members that are not sampled in it (disabled,
        scenario-only) are dropped instead of raising in ``compute_sensitivity``.
    reference_members : list of str, optional
        Overrides the study's reference members (the workflow's
        ``SENS_REFERENCE_MEMBERS``).

    Returns
    -------
    dict
        ``reference_members``, ``min_abs``, ``alpha``, ``r2_threshold``.
    """
    refs = (
        list(reference_members) if reference_members is not None
        else list(getattr(config, "Sensitivity_Reference_Members", None) or [])
    )
    if mc_results_df is not None:
        cols = set(sample_columns(mc_results_df))
        refs = [r for r in refs if r in cols or f"{r}{SAMPLE_SUFFIX}" in cols]
    return {
        "reference_members": refs,
        "min_abs": float(getattr(config, "Sensitivity_Min_Abs", 0.2)),
        "alpha": float(getattr(config, "Sensitivity_Alpha", 0.05)),
        "r2_threshold": float(getattr(config, "Sensitivity_R2_Threshold", 0.7)),
    }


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
    ("Groups", "A normalized group of three or more members is detected from the "
               "data (`group` column). Without a reference member its PRCCs are "
               "biased towards zero; with one, each other member's PRCC reads as a "
               "shift of mass from the reference to that input."),
    ("Model fit", "R²_rank: share of the rank variance of the output explained by "
                  "an additive monotonic rank model of all inputs. Low values "
                  "(< 0.7) mean non-monotonic effects or interactions; PRCC is "
                  "then incomplete."),
    ("Relevance", "`relevant` = |coefficient| ≥ min_abs and Bonferroni-corrected "
                  "p < alpha, corrected over every test in the table "
                  "(inputs × outputs). With many runs, negligible effects become "
                  "significant; the effect size is the binding criterion."),
]


def export_sensitivity_excel(
    result_df, path, pairwise_summary=None, ranking=None, source="Not specified"
):
    """Writes a :func:`compute_sensitivity` table (plus optional uncertainty
    summaries) to one Excel workbook.

    Sheets: ``0_Export_Info``, ``1_Sensitivity`` (tidy table),
    ``1b_Rank_R2`` (R²_rank per output),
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
            ("Normalized groups", "; ".join(
                f"{', '.join(_strip(c) for c in g['members'])}"
                f" (reference: {', '.join(_strip(c) for c in g['reference']) or 'none'})"
                for g in attrs.get("dependent_groups", [])
            ) or "-"),
            ("Relevance rule", (
                f"|{rel['method'].upper()}| >= {rel['min_abs']:g} and Bonferroni p < "
                f"{rel['alpha']:g} over {rel['n_tests']} tests"
            ) if (rel := attrs.get("relevance")) else "-"),
        ],
        columns=["Attribute", "Value"],
    )

    sheets = [("1_Sensitivity", result_df, False)]
    if attrs.get("r2_rank"):
        threshold = attrs.get("r2_threshold", 0.7)
        sheets.append(("1b_Rank_R2", pd.DataFrame(
            [(o, r, "yes" if r >= threshold else f"no (< {threshold:g})")
             for o, r in attrs["r2_rank"].items()],
            columns=["output", "r2_rank", "monotonic model adequate"],
        ), False))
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
