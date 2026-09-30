# -*- coding: utf-8 -*-
"""
Benchmarks B6-B8 -- recycling loops: bioDYM's same-year fixed point against
closed forms and against the one-step-lag workaround.

Carrier: tutorial T32_Circular_Flows (constant inflow I = 100 Mg/yr per part,
Splitters only, 2025-2050).

* Part A (single loop): P1 -> P2 (all); P2 -> P1 share r = 0.5 (F_02_01),
  P2 -> Sink A 1 - r (F_02_03). Same-year solution X1 = I / (1 - r).
* Part B (two coupled loops): P4 -> P5 (all); P5 -> P4 0.3, P5 -> P6 0.4,
  P5 -> Sink 0.3; P6 -> P5 0.5, P6 -> Sink 0.5. Same-year solution
  x = (Id - A)^-1 u per year, (X4, X5, X6) = (160, 200, 80).

B6  Part A at a tight solver tolerance (rtol 1e-12, atol 0) vs I / (1 - r),
    plus a test that documents the shortfall under the default tolerance.
B7  One-step lag (recycle flow from the previous year) vs bioDYM: start-up
    error r^(n+1) under constant inflow, permanent offset r·dx*/(1 - r) under
    growing inflow; bioDYM itself matches the same-year solution.
B8  Part B vs (Id - A)^-1 u, per year (constant and growing inflow).

Variants (recycle share, inflow series, solver tolerance) are applied to a
copy of the YAML in ``tmp_path``; T32 and its golden stay untouched.
"""

import numpy as np
import pytest

import analytical as an
from _report import record
from _tutorials import set_flow_series

T32 = "T32_Circular_Flows"
INFLOW = 100.0
GROWTH = 5.0  # Mg/yr per year, growing-inflow variants

#: bioDYM vs closed form at the tight solver tolerance.
RTOL = 1e-10
TIGHT = {"solver_rtol": 1e-12, "solver_atol": 0.0, "solver_max_iterations": 1000}

#: Default convergence tolerance (numpy.allclose) and what T32 then yields.
DEFAULT_RTOL = 1e-5
DEFAULT_ITERATIONS = 17


# ---------------------------------------------------------------------------
# Variant helpers
# ---------------------------------------------------------------------------
def _tc(cfg, flow_id):
    return next(t for t in cfg["transfer_coefficients"] if t["flow_id"] == flow_id)


def _variant(r=None, tight=True, growing=False):
    """YAML mutation: recycle share of Part A, solver tolerance, inflow."""

    def mutate(cfg):
        if r is not None:
            _tc(cfg, "F_02_01")["values"]["material"] = r
            _tc(cfg, "F_02_03")["values"]["material"] = 1.0 - r
        if tight:
            cfg["model"].update(TIGHT)
        if growing:
            n = cfg["model"]["end_year"] - cfg["model"]["start_year"] + 1
            series = INFLOW + GROWTH * np.arange(n)
            set_flow_series(cfg, "F_00_01", series)
            set_flow_series(cfg, "F_00_04", series)

    return mutate


def _part_a(res):
    """Throughput of Processing A (X1) and the flows around the loop."""
    return {
        "X1": res.flow("F_01_02"),
        "recycle": res.flow("F_02_01"),
        "sink": res.flow("F_02_03"),
    }


def _part_b(res):
    """Throughputs (X4, X5, X6) as a (T, 3) array, from the solved flows."""
    x4 = res.flow("F_04_05")
    x5 = res.flow("F_04_05") + res.flow("F_06_05")
    x6 = res.flow("F_05_06")
    return np.column_stack([x4, x5, x6])


def _iters(res):
    return res.solver_info["iterations"]


# ---------------------------------------------------------------------------
# B6 -- single loop vs I / (1 - r)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("r", [0.5, 0.8, 0.9])
def test_b6_single_loop_steady_state(run_variant, r):
    res = run_variant(T32, mutate_yaml=_variant(r=r))
    assert res.solver_info["rtol"] == TIGHT["solver_rtol"]
    assert res.solver_info["atol"] == TIGHT["solver_atol"]

    u = res.inflow("F_00_01")
    x_star = an.same_year_solution(u, r)[:, 0]
    np.testing.assert_allclose(x_star, INFLOW / (1 - r), rtol=1e-14)
    a = _part_a(res)
    errors = {
        "X1": an.max_rel_error(a["X1"], x_star),
        "recycle": an.max_rel_error(a["recycle"], r * x_star),
        "sink": an.max_rel_error(a["sink"], u),
    }
    # Composition is carried through the loop unchanged (Splitters). The YAML
    # fractions are parent-relative: TC 0.25 = 25 % of DM = 12.5 % of material.
    for element, share in (("WC", 0.5), ("DM", 0.5), ("TC", 0.125)):
        errors[element] = an.max_rel_error(res.flow("F_01_02", element), share * x_star)
    err = max(errors.values())
    record(
        f"B6 single loop r={r} (T32 Part A)",
        "I/(1-r)",
        err,
        RTOL,
        note=f"rtol 1e-12, atol 0; {_iters(res)} iterations",
    )
    assert err <= RTOL, errors


def test_b6_default_tolerance_shortfall(run_variant):
    """Documents what the default tolerance (rtol 1e-5) leaves: the fixed
    point stops after 17 passes, 0.5^17 ≈ 7.6e-6 short of I / (1 - r), from
    below, and the sink misses the inflow by the same share (the mass that is
    still "circulating" when the iteration stops)."""
    res = run_variant(T32)  # shipped config, default tolerance
    r = 0.5
    assert res.solver_info["rtol"] == DEFAULT_RTOL
    assert _iters(res) == DEFAULT_ITERATIONS

    a = _part_a(res)
    rel = (INFLOW / (1 - r) - a["X1"]) / (INFLOW / (1 - r))
    assert np.all(rel > 0), "fixed point approaches from below"
    err = float(rel.max())
    assert err == pytest.approx(r**DEFAULT_ITERATIONS, rel=1e-6)
    # Error bound of a geometric fixed point stopped at relative step rtol.
    assert err <= DEFAULT_RTOL * r / (1 - r)
    sink_gap = float(((INFLOW - a["sink"]) / INFLOW).max())
    assert sink_gap == pytest.approx(err, rel=1e-6)
    record(
        "B6 single loop r=0.5, default tolerance (T32 as shipped)",
        "I/(1-r)",
        err,
        DEFAULT_RTOL,
        note=f"documented shortfall; {_iters(res)} iterations",
    )


# ---------------------------------------------------------------------------
# B7 -- one-step lag vs same-year closure
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("r", [0.5, 0.9])
def test_b7_bioDYM_matches_same_year_solution(run_variant, r):
    res = run_variant(T32, mutate_yaml=_variant(r=r, growing=True))
    u = res.inflow("F_00_01")
    assert u[-1] > u[0]
    x_star = an.same_year_solution(u, r)[:, 0]
    err = an.max_rel_error(_part_a(res)["X1"], x_star)
    record(
        f"B7 single loop r={r}, growing inflow",
        "same-year (Id-A)^-1 u",
        err,
        RTOL,
        note=f"{_iters(res)} iterations",
    )
    assert err <= RTOL


@pytest.mark.parametrize("r", [0.5, 0.9])
def test_b7_lag_startup_error(run_variant, r):
    """Constant inflow: the lagged model is short by exactly r^(n+1)."""
    res = run_variant(T32, mutate_yaml=_variant(r=r))
    u = res.inflow("F_00_01")
    x_bio = _part_a(res)["X1"]
    x_lag = an.one_step_lag_solution(u, r)[:, 0]
    rel_lag = (x_bio - x_lag) / x_bio
    expected = an.lag_startup_error(r, len(u))
    # Deviation of the lag error from r^(n+1), relative to the throughput:
    # the lag error itself falls to ~1e-8 of X1 (r = 0.5), so relative to
    # the error it would only resolve ~1e-4.
    err = float(np.max(np.abs(rel_lag - expected)))
    record(
        f"B7 lag start-up error r={r}, constant inflow",
        "r^(n+1) (abs. deviation of (x*-x_lag)/x*)",
        err,
        RTOL,
        note=(
            f"lag error year 1 {rel_lag[0]:.3g}, year 5 {rel_lag[4]:.3g}, "
            f"year {len(u)} {rel_lag[-1]:.3g}"
        ),
    )
    assert err <= RTOL
    assert rel_lag[0] == pytest.approx(r, rel=RTOL)


@pytest.mark.parametrize("r", [0.5, 0.9])
def test_b7_lag_offset_under_growing_inflow(run_variant, r):
    """Growing inflow: the lag error tends to r·dx*/(1 - r), not to zero."""
    res = run_variant(T32, mutate_yaml=_variant(r=r, growing=True))
    u = res.inflow("F_00_01")
    x_bio = _part_a(res)["X1"]
    x_lag = an.one_step_lag_solution(u, r)[:, 0]
    dx_star = GROWTH / (1 - r)
    expected = an.lag_error_linear_growth(r, INFLOW / (1 - r), dx_star, len(u))
    err = an.max_rel_error(x_bio - x_lag, expected)
    offset = r * dx_star / (1 - r)
    record(
        f"B7 lag error r={r}, growing inflow",
        "r*dx*(1-r^n)/(1-r) + r^(n+1)*x*(0)",
        err,
        RTOL,
        note=(
            f"final-year gap {x_bio[-1] - x_lag[-1]:.4f} Mg/yr, "
            f"permanent offset r*dx*/(1-r) = {offset:.4f}"
        ),
    )
    assert err <= RTOL
    if r == 0.5:  # transient 0.5^26 ≈ 1.5e-8 -- gone by the final year
        assert x_bio[-1] - x_lag[-1] == pytest.approx(offset, rel=1e-6)


# ---------------------------------------------------------------------------
# B8 -- two coupled loops vs (Id - A)^-1 u
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("growing", [False, True], ids=["constant", "growing"])
def test_b8_coupled_loops(run_variant, growing):
    res = run_variant(T32, mutate_yaml=_variant(growing=growing))
    u = np.zeros((len(res.years), 3))
    u[:, 0] = res.inflow("F_00_04")
    x_star = an.same_year_solution(u, an.T32_B_FORWARD + an.T32_B_RECYCLE)
    if not growing:
        np.testing.assert_allclose(x_star, [[160.0, 200.0, 80.0]] * len(u), rtol=1e-14)

    x = _part_b(res)
    x5 = x_star[:, 1]
    errors = {
        "X": an.max_rel_error(x, x_star),
        "F_05_04": an.max_rel_error(res.flow("F_05_04"), 0.3 * x5),
        "F_06_05": an.max_rel_error(res.flow("F_06_05"), 0.5 * x_star[:, 2]),
        "sink": an.max_rel_error(
            res.flow("F_05_07") + res.flow("F_06_07"), u[:, 0]
        ),
    }
    err = max(errors.values())
    record(
        f"B8 coupled loops, {'growing' if growing else 'constant'} inflow "
        "(T32 Part B)",
        "(Id-A)^-1 u",
        err,
        RTOL,
        note=f"rtol 1e-12, atol 0; {_iters(res)} iterations",
    )
    assert err <= RTOL, errors


def test_b7_figure_smoke(tmp_path):
    """The SI figure builds: one marker series + one closed-form line per r."""
    import figures

    fig = figures.figure_b7_lag_error(workdir=tmp_path)
    ax = fig.axes[0]
    assert ax.get_yscale() == "log"
    assert len(ax.lines) == 4
