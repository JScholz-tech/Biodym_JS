# -*- coding: utf-8 -*-
"""Mass-balance verdict of the dashboard Checks tab (shipped tutorials T14, T32).

Two tutorials showed "✗ Mass balance" for different reasons:

* T14_References: its FOMP process had no stock, so the carbon its decay pools
  retain was booked nowhere (633 Mg over 101 years). A real loss, fixed in the
  tutorial config.
* T32_Circular_Flows: the recycling loops converge at the default solver
  tolerance (rtol 1e-5), so each process keeps the residual of the solver's
  last pass (~8e-4 Mg/yr). The check compared that with an absolute 1e-6 Mg/yr.
  The verdict now accepts a residual the solver's own stop rule allows, and
  says so, but keeps failing anything above it.
"""

import os

import golden_utils
import numpy as np
import plotting
import pytest
import yaml
from engine import convergence, solver
from reporting.validation_summary import (
    MB_FAIL,
    MB_PASS,
    MB_WITHIN_SOLVER_TOL,
    mass_balance_table,
)

_CASES = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "01_data", "01_input", "case_studies",
)


def _solve(yaml_path):
    parts = golden_utils.build_case_study_yaml(yaml_path)
    m, _, info = solver.run_mfa_calculation(
        parts["mfa_system"], parts["dsm_params"], parts["fomp_params"],
        parts["config_obj"],
        flow_tc_map=parts["flow_tc_map"],
        process_logic_map=parts["process_logic_map"],
        lfg_params=parts["lfg_params"],
        bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
    )
    fig = plotting.plot_total_mass_balance_error(
        m, enable_export=False,
        dsm_params=parts["dsm_params"], fomp_params=parts["fomp_params"],
        lfg_params=parts["lfg_params"],
        substitution_params=parts["substitution_params"],
    )
    return m, info, fig


def _variant(tmp_path, study, edit):
    """Copy a tutorial config into tmp_path, apply ``edit(cfg)``, return its path."""
    src = os.path.join(_CASES, study, "config.yaml")
    with open(src, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    edit(cfg)
    folder = tmp_path / study
    folder.mkdir()
    dst = folder / "config.yaml"
    with open(dst, "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, allow_unicode=True, sort_keys=False)
    return str(dst)


@pytest.fixture(scope="module")
def t32():
    return _solve(os.path.join(_CASES, "T32_Circular_Flows", "config.yaml"))


def _status(df):
    return dict(zip(df.index, df["Status"]))


# ── Bound from the solver's stop rule ─────────────────────────────────────────

def test_bound_covers_t32_loop_residual(t32):
    m, info, fig = t32
    bound = convergence.process_balance_bound(m, rtol=info["rtol"], atol=info["atol"])
    residual = {tr.name: np.asarray(tr.y, dtype=float) for tr in fig.data}
    elements = list(residual)
    for pos, p in enumerate(m.ProcessList):
        for e_idx, el in enumerate(elements):
            assert residual[el][pos] <= bound[p.ID][e_idx], (p.Name, el)


def test_bound_scales_with_tolerance(t32):
    m, info, _ = t32
    loose = convergence.process_balance_bound(m, rtol=1e-5, atol=0.0)
    tight = convergence.process_balance_bound(m, rtol=1e-10, atol=0.0)
    np.testing.assert_allclose(tight[1], loose[1] * 1e-5)


# ── Verdict ───────────────────────────────────────────────────────────────────

def test_t32_loops_pass_within_solver_tolerance(t32):
    m, info, fig = t32
    df, tol = mass_balance_table(fig, m, solver_info=info)
    status = _status(df)
    assert MB_FAIL not in status.values()
    for name in ("Processing A", "Processing B", "Sorting B"):
        assert status[name] == MB_WITHIN_SOLVER_TOL, name
    assert status["Sorting A"] == MB_PASS
    assert tol == pytest.approx(1e-6 * 26)


def test_unconverged_run_gets_no_solver_tolerance(t32):
    m, info, fig = t32
    df, _ = mass_balance_table(fig, m, solver_info={**info, "converged": False})
    assert _status(df)["Processing A"] == MB_FAIL


def test_without_solver_info_only_absolute_check(t32):
    m, _, fig = t32
    df, _ = mass_balance_table(fig, m)
    assert _status(df)["Processing A"] == MB_FAIL


def test_t14_balances():
    m, info, fig = _solve(os.path.join(_CASES, "T14_References", "config.yaml"))
    df, _ = mass_balance_table(fig, m, solver_info=info)
    assert set(df["Status"]) == {MB_PASS}


def test_fomp_without_stock_still_fails(tmp_path):
    """The solver-tolerance tier must not hide real lost mass (old T14)."""
    def no_stock(cfg):
        for p in cfg["processes"]:
            if p["logic"] == "FOMP":
                p["stock"] = "No_Stock"

    m, info, fig = _solve(_variant(tmp_path, "T14_References", no_stock))
    df, _ = mass_balance_table(fig, m, solver_info=info)
    row = df.loc["Soil (FOMP) [FOMP]"]
    assert row["Status"] == MB_FAIL
    assert row.iloc[0] == pytest.approx(633.46, abs=0.01)  # material column
