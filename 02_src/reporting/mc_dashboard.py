# -*- coding: utf-8 -*-
"""
Monte Carlo Control Board.

Provides functions to display MC parameter overviews, validation reports,
and post-run summary statistics in the Jupyter notebook.
"""

import pandas as pd

from engine.mc_simulation import validate_mc_parameters


def build_parameter_overview_df(mc_params_df):
    """Build a display-ready parameter overview from the uncertainty sheet.

    Parameters
    ----------
    mc_params_df : pd.DataFrame
        Raw DataFrame from the 4_1_Uncertainty_Parameters Excel sheet.

    Returns
    -------
    pd.DataFrame
        Formatted overview with columns: Parameter, Category, Distribution,
        Min, Max, Mean, StdDev, Mode.
    """
    id_col = (
        "MC_Parameter_ID"
        if "MC_Parameter_ID" in mc_params_df.columns
        else "Parameter_Name"
    )
    df = mc_params_df.dropna(subset=[id_col]).copy()

    def classify(name):
        if name.startswith("TC_"):
            return "Transfer Coefficient"
        elif "_DSM_" in name:
            return "DSM Parameter"
        elif name.startswith("P") and (
            "_decay_" in name or "_Inflow_fraction_f" in name
        ):
            return "FOMP Parameter"
        return "Other"

    df["Category"] = df[id_col].apply(classify)
    df = df.rename(columns={id_col: "Parameter", "Distribution_Type": "Distribution"})
    df["Distribution"] = df["Distribution"].str.capitalize()

    display_cols = ["Min", "Max", "Mean", "StdDev", "Mode"]
    for col in display_cols:
        if col in df.columns:
            df[col] = df[col].apply(lambda x: f"{x:.4f}" if pd.notna(x) else "--")

    cols = ["Parameter", "Category", "Distribution"]
    cols += [c for c in display_cols if c in df.columns]
    return df[cols].reset_index(drop=True)


def generate_validation_report(
    uncertainty_params, mfa_system, dsm_params, fomp_params, mc_params_df
):
    """Generate a structured MC validation report.

    Parameters
    ----------
    uncertainty_params : dict
        Dictionary of uncertainty definitions from load_uncertainty_definitions().
    mfa_system : odym.MFAsystem
        The configured MFA system.
    dsm_params : dict
        DSM process parameters.
    fomp_params : dict
        FOMP process parameters.
    mc_params_df : pd.DataFrame
        Raw DataFrame from the 4_1_Uncertainty_Parameters Excel sheet.

    Returns
    -------
    dict
        Keys: "mapping_df" (pd.DataFrame), "warnings" (list[str]),
        "n_params" (int).
    """
    process_name_map = {p.ID: p.Name for p in mfa_system.ProcessList}

    # Build parameter-to-model mapping
    rows = []
    for name in uncertainty_params:
        target = "Unknown"
        if name.startswith("TC_"):
            try:
                parts = name.split("_")
                if parts[1].startswith("E") and len(parts) >= 4:
                    element_id = parts[1]
                    p_start, p_end = int(parts[2]), int(parts[3])
                    start_name = process_name_map.get(p_start, f"ID {p_start}")
                    end_name = process_name_map.get(p_end, f"ID {p_end}")
                    target = f"TC ({element_id}): {start_name} -> {end_name}"
                else:
                    p_start, p_end = int(parts[1]), int(parts[2])
                    start_name = process_name_map.get(p_start, f"ID {p_start}")
                    end_name = process_name_map.get(p_end, f"ID {p_end}")
                    target = f"TC: {start_name} -> {end_name}"
            except (ValueError, IndexError):
                target = "TC (could not parse)"
        elif "_DSM_" in name:
            try:
                process_id = int(name.split("_")[0][1:])
                proc_name = process_name_map.get(process_id, f"ID {process_id}")
                param_type = "_".join(name.split("_")[1:])
                if process_id in dsm_params:
                    target = f"DSM: {proc_name} ({param_type})"
                else:
                    target = f"DSM: {proc_name} ({param_type}) - IGNORED"
            except (ValueError, IndexError):
                target = "DSM (could not parse)"
        elif name.startswith("P") and (
            "_decay_" in name or "_Inflow_fraction_f" in name
        ):
            try:
                process_id = int(name[1:].split("_")[0])
                proc_name = process_name_map.get(process_id, f"ID {process_id}")
                param_type = name.split("_", 1)[1]
                if process_id in fomp_params:
                    target = f"FOMP: {proc_name} ({param_type})"
                else:
                    target = f"FOMP: {proc_name} ({param_type}) - IGNORED"
            except (ValueError, IndexError):
                target = "FOMP (could not parse)"

        rows.append({"Parameter": name, "Target": target})

    mapping_df = pd.DataFrame(rows)

    # Validation warnings (pass uncertainty_params for TC bounds checking)
    _, warnings = validate_mc_parameters(mc_params_df, mfa_system, uncertainty_params)

    return {
        "mapping_df": mapping_df,
        "warnings": warnings,
        "n_params": len(uncertainty_params),
    }


def compute_mc_summary_stats(mc_results_df, mfa_system=None):
    """Compute summary statistics for MC stock results.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        Results DataFrame from run_mc_simulation().
    mfa_system : odym.MFAsystem, optional
        MFA system for process name mapping.

    Returns
    -------
    pd.DataFrame
        Summary with columns: Stock, Element, Mean, Std, Median,
        CI95_Lower, CI95_Upper, Min, Max.
    """
    # Identify stock columns (S_* but not dS_*, _timeseries, or _sample)
    stock_cols = [
        col
        for col in mc_results_df.columns
        if col.startswith("S_")
        and not col.startswith("dS_")
        and not col.endswith("_timeseries")
        and "_sample" not in col
    ]

    # Build process name map
    process_name_map = {}
    if mfa_system and hasattr(mfa_system, "ProcessList"):
        process_name_map = {p.ID: p.Name for p in mfa_system.ProcessList}

    rows = []
    for col in sorted(stock_cols):
        # Parse column name: S_7_material -> process_id=7, element=material
        parts = col.split("_")
        try:
            process_id = int(parts[1])
        except (ValueError, IndexError):
            process_id = None
        element = "_".join(parts[2:]) if len(parts) >= 3 else "?"

        proc_name = process_name_map.get(process_id, f"Process {process_id}")

        data = pd.to_numeric(mc_results_df[col], errors="coerce").dropna()
        if data.empty:
            continue

        rows.append(
            {
                "Stock": f"{proc_name} ({element})",
                "Element": element,
                "Mean": data.mean(),
                "Std": data.std(),
                "Median": data.median(),
                "CI95_Lower": data.quantile(0.025),
                "CI95_Upper": data.quantile(0.975),
                "Min": data.min(),
                "Max": data.max(),
            }
        )

    return pd.DataFrame(rows)


def compute_mc_mass_balance_report(mc_results_df):
    """Compute mass balance statistics across all MC iterations.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        Results DataFrame from run_mc_simulation(), expected to contain
        ``mass_balance_error_abs`` and ``mass_balance_error_rel`` columns,
        plus per-element columns ``mb_error_{element}`` and
        ``mb_input_{element}``.

    Returns
    -------
    dict
        Keys:
        - ``"summary"`` (pd.DataFrame): Single-row system-level summary.
        - ``"per_element"`` (pd.DataFrame): Per-element breakdown with
          mean error, mean input, and relative error.
        Returns ``None`` if mass balance columns are not present.
    """
    if "mass_balance_error_abs" not in mc_results_df.columns:
        return None

    abs_err = mc_results_df["mass_balance_error_abs"]
    rel_err = mc_results_df["mass_balance_error_rel"]

    summary_df = pd.DataFrame(
        [
            {
                "Mean Abs. Error": abs_err.mean(),
                "Max Abs. Error": abs_err.max(),
                "Mean Rel. Error (%)": rel_err.mean() * 100,
                "Max Rel. Error (%)": rel_err.max() * 100,
                "Iterations with Error > 1%": int((rel_err > 0.01).sum()),
            }
        ]
    )

    # Per-element breakdown
    element_cols = [
        c.replace("mb_error_", "")
        for c in mc_results_df.columns
        if c.startswith("mb_error_")
    ]

    element_rows = []
    for elem in element_cols:
        err = mc_results_df[f"mb_error_{elem}"]
        inp = mc_results_df[f"mb_input_{elem}"]
        mean_input = inp.mean()
        mean_abs_err = err.abs().mean()
        rel_pct = (mean_abs_err / mean_input * 100) if mean_input > 0 else 0.0

        element_rows.append(
            {
                "Element": elem,
                "Mean Input": mean_input,
                "Mean Abs. Error": mean_abs_err,
                "Max Abs. Error": err.abs().max(),
                "Rel. Error (%)": rel_pct,
            }
        )

    element_df = pd.DataFrame(element_rows)

    return {"summary": summary_df, "per_element": element_df}


# ---------------------------------------------------------------------------
# Display helpers — return ready-to-``display`` pandas Stylers so the notebook
# stays free of inline formatting dicts.
# ---------------------------------------------------------------------------
def style_parameter_overview(param_overview_df):
    """Style the MC uncertainty-parameter overview table for display."""
    return (
        param_overview_df.style.set_caption(
            "Monte Carlo Uncertainty Parameter Definitions"
        )
        .set_table_styles(
            [
                {
                    "selector": "caption",
                    "props": [("font-weight", "bold"), ("font-size", "14px")],
                }
            ]
        )
        .hide(axis="index")
    )


def style_parameter_mapping(mapping_df):
    """Style the parameter-to-model mapping table for display."""
    return mapping_df.style.set_caption("Parameter Target Mapping").hide(axis="index")


# Column headers shown in the styled tables. The CI95_* column names stay (CSV
# exports and callers read them); on screen the bounds are named as what they
# are — percentiles of the iterations, not a confidence interval.
_INTERVAL_HEADERS = {
    "CI95_Lower": "95 % interval low",
    "CI95_Upper": "95 % interval high",
    "Rel_CI95_Lower_Pct": "Rel. 95 % interval low",
    "Rel_CI95_Upper_Pct": "Rel. 95 % interval high",
}


def _interval_headers(styler):
    return styler.format_index(lambda c: _INTERVAL_HEADERS.get(c, c), axis=1)


def style_summary_stats(mc_summary_df, n_iterations=100):
    """Style the MC stock summary-statistics table for display."""
    fmt = {
        col: "{:,.2f}"
        for col in ("Mean", "Std", "Median", "CI95_Lower", "CI95_Upper", "Min", "Max")
    }
    return _interval_headers(
        mc_summary_df.style.format(fmt)
        .set_caption(f"Stock Summary Statistics ({n_iterations} iterations)")
        .hide(axis="index")
    )


def style_mass_balance_summary(summary_df):
    """Style the system-level MC mass-balance summary for display."""
    return summary_df.style.format(
        {
            "Mean Abs. Error": "{:.2e}",
            "Max Abs. Error": "{:.2e}",
            "Mean Rel. Error (%)": "{:.2e}",
            "Max Rel. Error (%)": "{:.2e}",
            "Iterations with Error > 1%": "{:d}",
        }
    ).hide(axis="index")


def style_mass_balance_per_element(per_element_df):
    """Style the per-element MC mass-balance breakdown for display."""
    return per_element_df.style.format(
        {
            "Mean Input": "{:,.2f}",
            "Mean Abs. Error": "{:.2e}",
            "Max Abs. Error": "{:.2e}",
            "Rel. Error (%)": "{:.2e}",
        }
    ).hide(axis="index")


def compute_paired_scenario_stats(paired_results, metrics=None):
    """Per-metric distribution of the scenario-minus-baseline DIFFERENCE.

    The point of running Monte Carlo inside scenarios is not to put an error bar
    on each scenario separately — it is to ask whether the *effect* survives
    uncertainty. Those are different questions, and the second is the one a
    reviewer asks. When a large share of the spread comes from inputs the
    baseline and the scenario share, the level distributions overlap heavily
    while the difference is sharply determined; differencing per iteration is
    what exposes that, and it is only valid because the draws are paired (see
    ``engine.mc_simulation``).

    Parameters
    ----------
    paired_results : dict
        ``{"baseline": DataFrame, "<scenario>": DataFrame, ...}`` from
        ``engine.scenario_engine.run_paired_mc_analysis``.
    metrics : list of str, optional
        Result columns to report. Defaults to every numeric stock column
        (``S_*``, excluding ``dS_*``, ``*_timeseries`` and sample columns) that
        is present in the baseline and in every scenario.

    Returns
    -------
    pd.DataFrame
        One row per (scenario, metric) with:

        ``Baseline_Mean``/``Scenario_Mean``  the two level means
        ``Baseline_CV``/``Scenario_CV``      level coefficients of variation
        ``Diff_Mean``                        mean of the per-iteration difference
        ``Diff_Std``, ``Diff_CV``            its spread
        ``CI95_Lower``/``CI95_Upper``        2.5th/97.5th percentile of the difference
        ``Rel_Mean_Pct``                     mean of the PER-ITERATION relative
            effect ``(scenario − baseline)/baseline``, in percent
        ``Rel_Std_Pct``, ``Rel_CI95_*_Pct``  its spread and 95% interval — a
            different random variable from the absolute difference, not a
            rescaling of it. Under multiplicative shared uncertainty the
            absolute difference scales with the shared input (so ``Diff_CV``
            equals ``Baseline_CV`` and nothing looks like it cancels) while the
            relative effect can have almost no spread at all, because the common
            factor divides out iteration by iteration. For a ratio claim —
            "policy X raises retention by 8.8%" — this is the row to read.
        ``Share_Same_Sign``                  fraction of iterations in which the
            effect keeps the sign of its mean — the headline number: 0.98 means
            the direction held in 98% of draws, and it stays informative even
            when the level distributions overlap almost completely.
        ``N_Paired``                         iterations contributing to the pair
    """
    import numpy as np

    if not paired_results or "baseline" not in paired_results:
        return pd.DataFrame()

    base_df = paired_results["baseline"]
    scenarios = [k for k in paired_results if k != "baseline"]
    if base_df.empty or not scenarios:
        return pd.DataFrame()

    def _numeric_stock_cols(df):
        return [
            c
            for c in df.columns
            if c.startswith("S_")
            and not c.startswith("dS_")
            and not c.endswith("_timeseries")
            and "_sample" not in c
            and pd.api.types.is_numeric_dtype(df[c])
        ]

    if metrics is None:
        metrics = _numeric_stock_cols(base_df)
        for name in scenarios:
            metrics = [m for m in metrics if m in paired_results[name].columns]

    rows = []
    for name in scenarios:
        scen_df = paired_results[name]
        if scen_df.empty:
            continue

        # Align on the iteration id so a dropped iteration cannot silently
        # shift one series against the other — the failure that would quietly
        # unpair the comparison.
        if "_iteration" in base_df.columns and "_iteration" in scen_df.columns:
            shared = sorted(set(base_df["_iteration"]) & set(scen_df["_iteration"]))
            b = base_df.set_index("_iteration").loc[shared]
            s = scen_df.set_index("_iteration").loc[shared]
        else:
            n = min(len(base_df), len(scen_df))
            b, s = base_df.iloc[:n], scen_df.iloc[:n]

        for metric in metrics:
            if metric not in b.columns or metric not in s.columns:
                continue
            bv = pd.to_numeric(b[metric], errors="coerce")
            sv = pd.to_numeric(s[metric], errors="coerce")
            diff = (sv - bv).dropna()
            if diff.empty:
                continue

            diff_mean = float(diff.mean())
            diff_std = float(diff.std(ddof=1)) if len(diff) > 1 else 0.0
            base_mean = float(bv.mean())
            scen_mean = float(sv.mean())
            base_std = float(bv.std(ddof=1)) if len(bv) > 1 else 0.0
            scen_std = float(sv.std(ddof=1)) if len(sv) > 1 else 0.0

            if diff_mean > 0:
                same_sign = float((diff > 0).mean())
            elif diff_mean < 0:
                same_sign = float((diff < 0).mean())
            else:
                same_sign = float((diff == 0).mean())

            # Per-iteration RELATIVE effect. This is usually the claim being
            # made ("policy X raises retention by 8.8%"), and it is a different
            # random variable from the absolute difference — not a rescaling of
            # it.
            #
            # With multiplicative shared uncertainty the absolute difference
            # scales with the shared input, so Diff_CV equals Baseline_CV and
            # nothing appears to cancel. The relative effect of the same run can
            # still have almost no spread, because the common factor divides
            # out iteration by iteration. Reporting only the absolute difference
            # therefore understates how well determined a ratio claim is.
            #
            # Computed per iteration and then summarised — NOT mean(diff) /
            # mean(baseline), which throws the distribution away.
            with np.errstate(divide="ignore", invalid="ignore"):
                rel = (diff / bv).replace([np.inf, -np.inf], np.nan).dropna()
            if len(rel):
                rel_mean = float(rel.mean())
                rel_std = float(rel.std(ddof=1)) if len(rel) > 1 else 0.0
                rel_lo = float(rel.quantile(0.025))
                rel_hi = float(rel.quantile(0.975))
            else:
                rel_mean = rel_std = rel_lo = rel_hi = np.nan

            rows.append(
                {
                    "Scenario": name,
                    "Metric": metric,
                    "Baseline_Mean": base_mean,
                    "Scenario_Mean": scen_mean,
                    "Baseline_CV": (base_std / abs(base_mean)) if base_mean else np.nan,
                    "Scenario_CV": (scen_std / abs(scen_mean)) if scen_mean else np.nan,
                    "Diff_Mean": diff_mean,
                    "Diff_Std": diff_std,
                    "Diff_CV": (diff_std / abs(diff_mean)) if diff_mean else np.nan,
                    "CI95_Lower": float(diff.quantile(0.025)),
                    "CI95_Upper": float(diff.quantile(0.975)),
                    # Relative effect, summarised from the per-iteration values.
                    "Rel_Mean_Pct": 100.0 * rel_mean,
                    "Rel_Std_Pct": 100.0 * rel_std,
                    "Rel_CI95_Lower_Pct": 100.0 * rel_lo,
                    "Rel_CI95_Upper_Pct": 100.0 * rel_hi,
                    "Share_Same_Sign": same_sign,
                    "N_Paired": int(len(diff)),
                }
            )

    return pd.DataFrame(rows)


def style_paired_scenario_stats(paired_stats_df):
    """Format ``compute_paired_scenario_stats`` output for notebook display."""
    if paired_stats_df is None or paired_stats_df.empty:
        return paired_stats_df
    return _interval_headers(
        paired_stats_df.style.format(
            {
                "Baseline_Mean": "{:,.1f}",
                "Scenario_Mean": "{:,.1f}",
                "Baseline_CV": "{:.3f}",
                "Scenario_CV": "{:.3f}",
                "Diff_Mean": "{:,.1f}",
                "Diff_Std": "{:,.1f}",
                "Diff_CV": "{:.3f}",
                "CI95_Lower": "{:,.1f}",
                "CI95_Upper": "{:,.1f}",
                "Rel_Mean_Pct": "{:+.2f}%",
                "Rel_Std_Pct": "{:.2f}%",
                "Rel_CI95_Lower_Pct": "{:+.2f}%",
                "Rel_CI95_Upper_Pct": "{:+.2f}%",
                "Share_Same_Sign": "{:.1%}",
            }
        )
        .background_gradient(subset=["Share_Same_Sign"], cmap="RdYlGn", vmin=0.5, vmax=1.0)
        .set_caption(
            "Paired scenario effects — Share_Same_Sign is the fraction of "
            "iterations in which the effect kept its direction."
        )
    )


def style_sensitivity_table(sens_df, p_threshold=0.05, grey_rows=False, sort=False):
    """Style an ``analysis.sensitivity.compute_sensitivity`` table for display.

    Coefficients get a diverging background, p-values above ``p_threshold``
    are greyed out, and a ``flag`` column marks rows that are not relevant by
    the table's own rule (``relevant``: effect size and Bonferroni-corrected
    p-value) and says why; for a table without that column, rows whose PRCC
    (or first method) has p > ``p_threshold``. ``grey_rows`` greys such rows
    entirely; ``sort`` orders the table by |coefficient| of the first method.
    """
    df = sens_df.copy()
    methods = [m for m in ("prcc", "spearman", "pearson") if m in df.columns]
    head = methods[0] if methods else None
    if sort and head:
        df = df.reindex(df[head].abs().sort_values(ascending=False).index)
    rel = (getattr(sens_df, "attrs", {}) or {}).get("relevance")
    if head and "relevant" in df.columns and rel:
        def _why(row):
            if row["relevant"]:
                return ""
            if pd.isna(row[head]) or abs(row[head]) < rel["min_abs"]:
                return f"|{head}| < {rel['min_abs']:g}"
            return f"p_adj ≥ {rel['alpha']:g}"
        df["flag"] = df.apply(_why, axis=1)
    elif head:
        df["flag"] = [
            f"p > {p_threshold:g}" if pd.notna(p) and p > p_threshold else ""
            for p in df[f"{head}_p"]
        ]
    fmt = {m: "{:+.3f}" for m in methods}
    fmt.update({f"{m}_p": "{:.3g}" for m in methods})
    fmt.update({c: "{:.3g}" for c in df.columns if str(c).endswith("_p_adj")})
    if "r2_rank" in df.columns:
        fmt["r2_rank"] = "{:.2f}"
    styler = df.style.format(fmt, na_rep="–").hide(axis="index")
    if methods:
        styler = styler.background_gradient(
            cmap="RdBu", vmin=-1, vmax=1, subset=methods
        )
        for m in methods:
            styler = styler.map(
                lambda v: "color:#999" if pd.notna(v) and v > p_threshold else "",
                subset=[f"{m}_p"],
            )
        styler = styler.map(
            lambda v: "color:#b00;font-weight:bold" if v else "", subset=["flag"]
        )
        if grey_rows:
            text_cols = [c for c in df.columns if c not in methods]
            styler = styler.apply(
                lambda row: ["color:#aaa" if row.get("flag") else "" for _ in row],
                axis=1, subset=text_cols + ["flag"] if "flag" not in text_cols else text_cols,
            )
    return styler.set_caption(
        "Global sensitivity — "
        + ", ".join(m.upper() if m == "prcc" else m.capitalize() for m in methods)
    )
