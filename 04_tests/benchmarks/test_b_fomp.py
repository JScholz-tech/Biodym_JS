# -*- coding: utf-8 -*-
"""
Benchmarks B1/B2 -- FOMP two-pool first-order decay against closed forms.

Carrier: tutorial T06_First_Order_Decay (single pulse of 100 Mg in 2025,
α_L = 0.5, k_L = 1.0, k_R = 0.01, WC 30 %, DM 70 %, TC/DM 0.35).

B1  T06 as shipped (single pulse)  vs  exact discrete closed form.
B2  T06 with constant inflow       vs  exact discrete closed form, plus the
    deviation from the continuous solution I/k·(1 - e^-kt), which must equal
    δ(k) = k/(e^k - 1) - 1 (plan §3.1: k = 0.05 → ≈ -2.5 %, biochar
    k = 0.0025 → ≈ -0.1 %, labile k = 15.95 → ≈ 0 left instead of ≈ 6 %).
"""

import numpy as np
import pytest

import analytical as an
from _report import record
from _tutorials import T06, flow_composition, process_cfg, set_flow_series

RTOL = 1e-10
PID = 1
INFLOW = "F_00_01"


def _fomp_setup(cfg):
    """Parameters and inflow composition as the tutorial config states them."""
    fomp = process_cfg(cfg, PID)["fomp"]
    comp = flow_composition(cfg, INFLOW)
    # element_hierarchy: material → {DM, WC}, DM → {TC}; TC is parent-relative.
    return {
        "f_labile": float(fomp["f_labile"]),
        "k_labile": float(fomp["k_labile"]),
        "k_recalcitrant": float(fomp["k_recalcitrant"]),
        "dm_frac": float(comp["DM"]),
        "wc_frac": float(comp["WC"]),
        "cc_dm": float(comp["TC"]),
        "carbon_out": fomp["outflow_id"],
        "env_out": fomp["outflow_id_2"],
    }


def _check_against(res, p, ref, case, reference):
    """Compare every FOMP output of the solved system with ``ref``."""
    material_in = res.inflow(INFLOW)
    wc_in = material_in * p["wc_frac"]
    details = res.solver_info["fomp_details"][PID]

    pairs = {
        "stock_labile": (details["stock_labile"], ref["stock_labile"]),
        "stock_recalcitrant": (
            details["stock_recalcitrant"],
            ref["stock_recalcitrant"],
        ),
        "S_1 DM": (res.stock(PID, "DM"), ref["stock_dm"]),
        "S_1 material": (res.stock(PID, "material"), ref["stock_dm"]),
        "S_1 TC": (res.stock(PID, "TC"), ref["stock_tc"]),
        "carbon outflow TC": (res.flow(p["carbon_out"], "TC"), ref["decay_tc"]),
        "carbon outflow material": (
            res.flow(p["carbon_out"], "material"),
            ref["decay_tc"],
        ),
        "env outflow DM": (res.flow(p["env_out"], "DM"), ref["decay_non_carbon"]),
        "env outflow WC": (res.flow(p["env_out"], "WC"), wc_in),
        "env outflow material": (
            res.flow(p["env_out"], "material"),
            ref["decay_non_carbon"] + wc_in,
        ),
    }
    errors = {name: an.max_rel_error(a, r) for name, (a, r) in pairs.items()}
    tols = {name: RTOL for name in pairs}
    # The engine forms the end-of-year pool as ``pre - pre·(1 - e^-k)``. For a
    # fast pool (k = 15.95 → e^-k ≈ 1e-7) that subtraction cancels ~7 digits,
    # so the relative error of the (tiny) labile stock is bounded by
    # eps·e^k ≈ 2e-9, not by 1e-10. It is round-off, not a modelling error:
    # the absolute error is < 1e-15 Mg. Widen only that quantity, by exactly
    # the documented condition number.
    tols["stock_labile"] = max(RTOL, np.finfo(float).eps * np.exp(p["k_labile"]))
    worst = max(errors.values())
    note = ""
    if tols["stock_labile"] > RTOL:
        note = (
            f"labile pool stock rel. err {errors['stock_labile']:.1e} "
            f"(cancellation bound eps*e^k = {tols['stock_labile']:.1e}); "
            f"all other quantities <= "
            f"{max(v for n, v in errors.items() if n != 'stock_labile'):.1e}"
        )
    record(case, reference, worst, RTOL, note=note)
    failing = {n: e for n, e in errors.items() if e > tols[n]}
    assert not failing, f"{case}: max rel. error per quantity {errors}"
    return worst


# ---------------------------------------------------------------------------
# B1 -- single pulse
# ---------------------------------------------------------------------------
def test_b1_t06_is_a_single_pulse(run_variant):
    res = run_variant(T06)
    material_in = res.inflow(INFLOW)
    assert material_in[0] == pytest.approx(100.0)
    assert np.all(material_in[1:] == 0.0)


def test_b1_fomp_single_pulse_closed_form(run_variant):
    res = run_variant(T06)
    p = _fomp_setup(res.cfg)
    num_years = len(res.years)
    i0_dm = res.inflow(INFLOW)[0] * p["dm_frac"]

    s_l, d_l = an.fomp_pool_pulse(i0_dm, p["f_labile"], p["k_labile"], num_years)
    s_r, d_r = an.fomp_pool_pulse(
        i0_dm, 1 - p["f_labile"], p["k_recalcitrant"], num_years
    )
    r = p["cc_dm"]
    ref = {
        "stock_labile": s_l,
        "stock_recalcitrant": s_r,
        "stock_dm": s_l + s_r,
        "stock_tc": r * (s_l + s_r),
        "decay_tc": r * (d_l + d_r),
        "decay_non_carbon": (1 - r) * (d_l + d_r),
    }
    # The closed form and the general cohort-sum reference must agree too.
    general = an.fomp_two_pool(
        res.inflow(INFLOW) * p["dm_frac"],
        p["f_labile"],
        p["k_labile"],
        p["k_recalcitrant"],
        r,
    )
    assert an.max_rel_error(general["stock_dm"], ref["stock_dm"]) <= RTOL
    assert an.max_rel_error(general["decay_tc"], ref["decay_tc"]) <= RTOL

    _check_against(
        res, p, ref, "B1 FOMP single pulse (T06)", "exact discrete closed form"
    )


# ---------------------------------------------------------------------------
# B2 -- constant inflow
# ---------------------------------------------------------------------------
#: (label, k_labile, k_recalcitrant, expected relative stock deviation of the
#:  recalcitrant pool from the continuous solution, tolerance on that number)
B2_CASES = [
    ("T06 parameters", None, None, None, None),
    ("recalcitrant k=0.05", 15.95, 0.05, -0.025, 1e-3),
    ("biochar k=0.0025", 15.95, 0.0025, -0.00125, 1e-4),
]


@pytest.mark.parametrize(
    "label,k_l,k_r,expected_dev,dev_tol",
    B2_CASES,
    ids=[c[0] for c in B2_CASES],
)
def test_b2_fomp_constant_inflow(run_variant, label, k_l, k_r, expected_dev, dev_tol):
    annual = 100.0

    def constant_inflow(cfg):
        years = cfg["model"]["end_year"] - cfg["model"]["start_year"] + 1
        set_flow_series(cfg, INFLOW, np.full(years, annual))
        fomp = process_cfg(cfg, PID)["fomp"]
        if k_l is not None:
            fomp["k_labile"] = k_l
            fomp["k_recalcitrant"] = k_r

    res = run_variant(T06, mutate_yaml=constant_inflow)
    p = _fomp_setup(res.cfg)
    num_years = len(res.years)
    assert np.allclose(res.inflow(INFLOW), annual, rtol=0, atol=0)

    i_dm = annual * p["dm_frac"]
    r = p["cc_dm"]
    s_l, d_l = an.fomp_pool_constant(i_dm, p["f_labile"], p["k_labile"], num_years)
    s_r, d_r = an.fomp_pool_constant(
        i_dm, 1 - p["f_labile"], p["k_recalcitrant"], num_years
    )
    ref = {
        "stock_labile": s_l,
        "stock_recalcitrant": s_r,
        "stock_dm": s_l + s_r,
        "stock_tc": r * (s_l + s_r),
        "decay_tc": r * (d_l + d_r),
        "decay_non_carbon": (1 - r) * (d_l + d_r),
    }
    case = f"B2 FOMP constant inflow ({label})"
    _check_against(res, p, ref, case, "exact discrete closed form")

    # --- deviation of the start-of-year-pulse scheme from continuous inflow ---
    details = res.solver_info["fomp_details"][PID]
    for pool, share, k in (
        ("stock_labile", p["f_labile"], p["k_labile"]),
        ("stock_recalcitrant", 1 - p["f_labile"], p["k_recalcitrant"]),
    ):
        continuous = an.fomp_pool_continuous(i_dm, share, k, num_years)
        deviation = details[pool] / continuous - 1.0
        delta = an.fomp_discretisation_deviation(k)
        # The relative deviation is the same in every year (not only at
        # steady state): discrete/continuous = k/(e^k - 1) identically.
        err = an.max_rel_error(deviation, np.full(num_years, delta))
        record(
            f"{case} {pool}",
            "continuous inflow I/k(1-e^-kt)",
            abs(delta),
            note=f"deviation {delta:+.4%} (k={k}), constant over time; "
            f"engine vs δ(k) rel. err {err:.1e}",
        )
        assert err <= 1e-8, f"{case} {pool}: deviation not δ(k) = {delta}"

    if expected_dev is not None:
        dev_r = an.fomp_discretisation_deviation(p["k_recalcitrant"])
        assert dev_r == pytest.approx(expected_dev, abs=dev_tol)
        # Labile k = 15.95: continuous leaves I/k ≈ 6.3 % of a year's labile
        # input in the pool; the discrete scheme leaves ≈ e^-15.95 ≈ 1e-7.
        labile_input = i_dm * p["f_labile"]
        cont_share = 1.0 / p["k_labile"]
        disc_share = details["stock_labile"][-1] / labile_input
        assert cont_share == pytest.approx(0.0627, abs=5e-4)
        assert disc_share < 1e-6


# ---------------------------------------------------------------------------
# Engine findings made while building B1/B2 (pinned as strict xfails: they
# turn into a failure -- XPASS -- once the engine is fixed; drop the marker then)
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    reason=(
        "solver._calculate_fomp_flows detects a change only on outflows carrying "
        "a `_fomp_protected` attribute, which nothing sets: fomp_changed is always "
        "False. A process downstream of a FOMP outflow is evaluated (from zeros) "
        "before FOMP runs in pass 1, and the solver then stops after 1 iteration."
    ),
)
def test_finding_fomp_outflow_reaches_downstream_splitter(run_variant):
    def downstream_splitter(cfg):
        cfg["processes"].append(
            {
                "id": 4,
                "name": "Process 4",
                "logic": "Splitter",
                "stock": "No_Stock",
                "tc_config": "Static",
                "fomp": None,
                "dsm": None,
                "lfg": None,
                "flowcap": None,
                "expected_inflow_composition": None,
            }
        )
        for f in cfg["flows"]:
            if f["id"] == "F_01_02":
                f["to_process"] = 4
        cfg["flows"].append(
            {"id": "F_04_02", "name": "x", "from_process": 4, "to_process": 2}
        )
        cfg["transfer_coefficients"].append(
            {
                "ref": "",
                "refs": [],
                "process_id": 4,
                "flow_id": "F_04_02",
                "tc_type": "static",
                "values": {"material": 1.0, "WC": 1.0, "DM": 1.0, "TC": 1.0},
                "time_series": [],
            }
        )

    res = run_variant(T06, mutate_yaml=downstream_splitter)
    assert res.flow("F_01_02").sum() > 0
    assert an.max_rel_error(res.flow("F_04_02"), res.flow("F_01_02")) <= RTOL


@pytest.mark.xfail(
    strict=True,
    reason=(
        "solver._calculate_fomp_flows skips a FOMP process unless ALL its inflows "
        "are non-zero (`all(np.any(f.Values != 0) ...)`): one all-zero inflow "
        "(placeholder flow, scenario/MC setting it to 0) silently drops the decay "
        "of every other inflow -- outflows and stock stay 0."
    ),
)
def test_finding_fomp_runs_with_an_all_zero_second_inflow(run_variant):
    def zero_second_inflow(cfg):
        cfg["flows"].append(
            {
                "id": "F_00_01b",
                "name": "second input",
                "from_process": 0,
                "to_process": 1,
            }
        )
        cfg["flow_data"].append(
            {
                "ref": "",
                "refs": [],
                "flow_id": "F_00_01b",
                "element": "material",
                "values": {"2025": 0.0},
            }
        )
        cfg["flow_compositions"].append(
            {
                "ref": "",
                "refs": [],
                "flow_id": "F_00_01b",
                "values": dict(flow_composition(cfg, INFLOW)),
            }
        )

    res = run_variant(T06, mutate_yaml=zero_second_inflow)
    p = _fomp_setup(res.cfg)
    ref = an.fomp_two_pool(
        res.inflow(INFLOW) * p["dm_frac"],
        p["f_labile"],
        p["k_labile"],
        p["k_recalcitrant"],
        p["cc_dm"],
    )
    assert an.max_rel_error(res.stock(PID, "DM"), ref["stock_dm"]) <= RTOL


def test_analytical_module_is_independent():
    """analytical.py must not import bioDYM or ODYM (plan §4.6)."""
    import ast
    import os

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "analytical.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or ".").split(".")[0])
    assert imported <= {"ast", "numpy", "scipy"}, imported
