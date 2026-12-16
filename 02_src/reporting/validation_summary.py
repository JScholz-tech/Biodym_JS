# -*- coding: utf-8 -*-
"""Validation summary display for loaded BioDYM MFA systems."""

import numpy as np


def display_system_summary(
    mfa_system,
    config_obj,
    elements: list,
    regions: list,
    start_year: int,
    end_year: int,
    dsm_params: dict,
    fomp_params: dict,
    lfg_params: dict,
) -> None:
    """Print a structured summary of loaded data counts and configuration flags."""
    num_processes = len(mfa_system.ProcessList)
    num_flows = len(mfa_system.FlowDict)
    num_stocks = len(mfa_system.StockDict)
    num_elements = len(elements)
    time_span = end_year - start_year + 1

    num_static_tcs = sum(
        1
        for p in mfa_system.ParameterDict.values()
        if "TC" in p.Name and np.isscalar(p.Values)
    )
    num_dynamic_tcs = sum(
        1
        for p in mfa_system.ParameterDict.values()
        if "TC" in p.Name and isinstance(p.Values, np.ndarray)
    )
    num_dsm_processes = len(dsm_params) if dsm_params else 0
    num_fomp_processes = len(fomp_params) if fomp_params else 0
    num_lfg_processes = len(lfg_params) if lfg_params else 0

    print("\n📊 Configuration & Scope")
    print(f"  ✅ Time range: {start_year}-{end_year} ({time_span} years)")
    print(f"  ✅ Elements: {num_elements} defined ({', '.join(elements)})")
    print(f"  ✅ Regions: {len(regions)} ({', '.join(regions)})")

    print("\n🏗️  System Structure")
    print(f"  ✅ Processes: {num_processes} loaded")
    print(f"  ✅ Flows: {num_flows} defined")
    print(f"  ✅ Stocks: {num_stocks} configured")

    print("\n⚙️  Parameters")
    print("  ✅ Transfer Coefficients:")
    print(f"     • Static TCs: {num_static_tcs}")
    print(f"     • Dynamic TCs: {num_dynamic_tcs}")
    if num_dsm_processes > 0:
        print(f"  ✅ DSM Processes: {num_dsm_processes} configured")
    else:
        print("  ⚠️  DSM Processes: None configured")
    if num_fomp_processes > 0:
        print(f"  ✅ FOMP Processes: {num_fomp_processes} configured")
    else:
        print("  ⚠️  FOMP Processes: None configured")
    if num_lfg_processes > 0:
        print(f"  ✅ LFG Processes: {num_lfg_processes} configured")
    else:
        print("     LFG Processes: None configured (optional)")

    warnings_found = []
    if num_dsm_processes == 0 and config_obj.RUN_DSM_CALCULATION:
        warnings_found.append("DSM calculation enabled but no processes configured")
    if num_fomp_processes == 0 and config_obj.RUN_FOMP_CALCULATION:
        warnings_found.append("FOMP calculation enabled but no processes configured")

    print("\n📍 Overall Status")
    if not warnings_found:
        print("  🟢 ALL SYSTEMS GO - No warnings detected")
        print("  ✅ All required data loaded successfully")
    else:
        print(f"  🟡 READY WITH {len(warnings_found)} WARNING(S)")
        for warning in warnings_found:
            print(f"     ⚠️  {warning}")
        print("  ✅ Analysis can proceed (warnings are non-critical)")

    print()


# ── Mass-balance verdict (dashboard Checks tab) ──────────────────────────────

#: Status labels of :func:`mass_balance_table`.
MB_PASS = "PASS"
MB_WITHIN_SOLVER_TOL = "PASS (solver tolerance)"
MB_FAIL = "FAIL"

#: Absolute limit per year and constituent (display unit) for a plain PASS.
MB_ABSOLUTE_TOL_PER_YEAR = 1e-6


def mass_balance_table(fig, mfa_system, solver_info=None):
    """Per-process × constituent mass-balance table with a status per process.

    ``fig`` is the figure of ``plotting.plot_total_mass_balance_error``: it
    already holds Σ_t |inflow − outflow − ΔS| per process (x, in
    ``ProcessList`` order) and constituent (one trace each), boundary and
    Input_Substitution processes set to zero. The table reuses those numbers.

    Status per process:

    * ``MB_PASS``: every constituent below ``1e-6 × n_years``.
    * ``MB_WITHIN_SOLVER_TOL``: above that, but no larger than the residual the
      fixed-point solver's stop rule allows
      (:func:`engine.convergence.process_balance_bound` with the run's
      ``rtol``/``atol``). Typical for recycling loops at the default
      tolerance; a smaller ``solver_rtol`` shrinks it. Only granted when
      ``solver_info`` reports a converged run.
    * ``MB_FAIL``: anything larger.

    Returns
    -------
    (pandas.DataFrame, float)
        The table (index = process label, one column per constituent, plus
        ``Status``) and the absolute tolerance ``1e-6 × n_years``.
    """
    import pandas as pd

    from engine import convergence

    n_years = len(mfa_system.IndexTable.Classification["Time"].Items)
    data = {tr.name: [float(v) for v in tr.y] for tr in fig.data}
    df = pd.DataFrame(data, index=list(fig.data[0].x))
    df.index.name = "Process"
    tol = MB_ABSOLUTE_TOL_PER_YEAR * max(n_years, 1)

    bound = None
    info = solver_info or {}
    if info.get("converged"):
        bound = convergence.process_balance_bound(
            mfa_system,
            rtol=info.get("rtol", convergence.DEFAULT_RTOL),
            atol=info.get("atol", convergence.DEFAULT_ATOL),
        )

    status = []
    for pos, (_, row) in enumerate(df.iterrows()):
        errors = row.to_numpy(dtype=float)
        if errors.max() < tol:
            status.append(MB_PASS)
            continue
        pid = mfa_system.ProcessList[pos].ID
        if bound is not None and np.all(errors <= np.maximum(bound[pid], tol)):
            status.append(MB_WITHIN_SOLVER_TOL)
        else:
            status.append(MB_FAIL)
    df["Status"] = status
    return df, tol
