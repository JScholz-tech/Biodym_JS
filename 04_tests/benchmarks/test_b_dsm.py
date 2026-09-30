# -*- coding: utf-8 -*-
"""
Benchmarks B3/B4/B5 -- inflow-driven DSM against independent references.

Carrier: tutorial T04_Dynamic_Stock_Modelling (single pulse of 100 Mg in
2025; five lifetime categories at 20 % each: Fixed 20, Normal 20/5,
LogNormal 20/5, Weibull κ=3 λ=20, FoldedNormal 20/5; two outflows at a
static 50/50 split).

bioDYM's DSM runs ODYM's DynamicStockModel internally, so ODYM alone would
be a circular check (plan §3.2). The primary reference is an independent
numpy/scipy computation (``analytical.py``); ODYM is a second reference, and
ODYM's own published known results a third (B4).

B3  Fixed lifetime L          outflow = inflow shifted by L
B4  Weibull (Fixed → Weibull) survival convolved with the inflow; + ODYM;
                              + ODYM DSM_test_known_results.py
B5  Composition changing per cohort: each cohort's TC/DM/WC share is carried
    into its outflow (vintage), not the composition of the outflow year.
"""

import numpy as np
import pytest

import analytical as an
from _report import record
from _tutorials import (
    ODYM_KNOWN_RESULTS,
    T04,
    load_tutorial_yaml,
    process_cfg,
    set_flow_series,
)

RTOL = 1e-10
PID = 1
INFLOW = "F_00_01"
OUTFLOWS = ("F_01_02", "F_01_03")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _categories(cfg):
    return process_cfg(cfg, PID)["dsm"]["categories"]


def _single_category(**category):
    """YAML mutator: replace T04's five categories by one at split 1.0."""

    def mutate(cfg):
        base = dict(_categories(cfg)[0])
        base.update(category)
        base["inflow_split"] = 1.0
        process_cfg(cfg, PID)["dsm"]["categories"] = [base]

    return mutate


def _chain(*mutators):
    def mutate(cfg):
        for m in mutators:
            m(cfg)

    return mutate


def _inflow_series(kind):
    """YAML mutator setting the boundary inflow to a named test series."""

    def mutate(cfg):
        n = cfg["model"]["end_year"] - cfg["model"]["start_year"] + 1
        if kind == "pulse":
            return  # the tutorial as shipped
        if kind == "constant":
            series = np.full(n, 100.0)
        elif kind == "ramp":
            series = 10.0 + np.arange(n, dtype=float)
        else:
            raise ValueError(kind)
        set_flow_series(cfg, INFLOW, series)

    return mutate


def _outflow_total(res, element="material"):
    return sum(res.flow(f, element) for f in OUTFLOWS)


def _output_split(res):
    """Static material TC of each outflow, normalised (engine semantics)."""
    tcs = {
        tc["flow_id"]: float(tc["values"]["material"])
        for tc in res.cfg["transfer_coefficients"]
        if tc["process_id"] == PID
    }
    total = sum(tcs[f] for f in OUTFLOWS)
    return {f: tcs[f] / total for f in OUTFLOWS}


def _category_sf(cat, num_years, lognormal="lognormal"):
    t = cat["lifetime_type"]
    if t.lower() == "lognormal":
        t = lognormal
    return an.survival(
        t,
        num_years,
        mean=cat.get("lifetime_mean"),
        std=cat.get("lifetime_std"),
        shape=cat.get("lifetime_shape"),
        scale=cat.get("lifetime_scale"),
    )


def _compare(res, ref_stock, ref_outflow, element="material"):
    """Worst rel. error over stock, total outflow and each split outflow."""
    split = _output_split(res)
    errs = {
        "stock": an.max_rel_error(res.stock(PID, element), ref_stock),
        "outflow total": an.max_rel_error(_outflow_total(res, element), ref_outflow),
    }
    for f in OUTFLOWS:
        errs[f] = an.max_rel_error(res.flow(f, element), split[f] * ref_outflow)
    return errs


# ---------------------------------------------------------------------------
# B3 -- fixed lifetime
# ---------------------------------------------------------------------------
def test_b3_t04_is_single_pulse_with_fixed_category(run_variant):
    res = run_variant(T04)
    material_in = res.inflow(INFLOW)
    assert material_in[0] == pytest.approx(100.0)
    assert np.all(material_in[1:] == 0.0)
    types = [c["lifetime_type"] for c in _categories(res.cfg)]
    assert "Fixed" in types


@pytest.mark.parametrize("inflow_kind", ["pulse", "ramp"])
def test_b3_fixed_lifetime_is_a_shift(run_variant, inflow_kind):
    fixed = next(
        c for c in _categories(load_tutorial_yaml(T04)) if c["lifetime_type"] == "Fixed"
    )
    L = float(fixed["lifetime_mean"])
    res = run_variant(
        T04,
        mutate_yaml=_chain(_single_category(**fixed), _inflow_series(inflow_kind)),
    )
    inflow = res.inflow(INFLOW)
    ref_out = an.dsm_fixed_shift(inflow, L)
    ref_stock = np.cumsum(inflow) - np.cumsum(ref_out)

    errs = {}
    for element in res.elements:
        comp = res.inflow(INFLOW, element) / np.where(inflow > 0, inflow, 1.0)
        frac = comp[0]  # static composition in T04
        for name, e in _compare(res, frac * ref_stock, frac * ref_out, element).items():
            errs[f"{element} {name}"] = e
    worst = max(errs.values())
    record(
        f"B3 DSM fixed lifetime L={L:g} ({inflow_kind})",
        "inflow shifted by L",
        worst,
        RTOL,
    )
    assert worst <= RTOL, errs
    # the pulse must leave in exactly one year, 2025 + L
    if inflow_kind == "pulse":
        out = _outflow_total(res)
        assert np.flatnonzero(out).tolist() == [int(L)]


# ---------------------------------------------------------------------------
# B4 -- Weibull
# ---------------------------------------------------------------------------
def _weibull_params(cfg):
    w = next(c for c in _categories(cfg) if c["lifetime_type"] == "Weibull")
    return float(w["lifetime_shape"]), float(w["lifetime_scale"])


def _fixed_to_weibull(cfg):
    """Lifetime-type swap: T04's Fixed category becomes a Weibull category
    with the tutorial's own Weibull parameters (κ=3, λ=20)."""
    shape, scale = _weibull_params(cfg)
    fixed = next(c for c in _categories(cfg) if c["lifetime_type"] == "Fixed")
    fixed = dict(fixed)
    fixed.update(
        lifetime_type="Weibull",
        lifetime_mean=None,
        lifetime_std=None,
        lifetime_shape=shape,
        lifetime_scale=scale,
    )
    _single_category(**fixed)(cfg)


def _odym_dsm(time, inflow, lt):
    import dynamic_stock_model as odym_dsm  # ODYM, second reference only

    m = odym_dsm.DynamicStockModel(t=time, i=np.asarray(inflow, float), lt=lt)
    s_c = m.compute_s_c_inflow_driven()
    o_c = m.compute_o_c_from_s_c()
    return s_c.sum(axis=1), o_c.sum(axis=1)


@pytest.mark.parametrize("inflow_kind", ["pulse", "constant"])
def test_b4_weibull_convolution(run_variant, inflow_kind):
    res = run_variant(
        T04, mutate_yaml=_chain(_fixed_to_weibull, _inflow_series(inflow_kind))
    )
    shape, scale = _weibull_params(load_tutorial_yaml(T04))
    cat = _categories(res.cfg)[0]
    assert cat["lifetime_type"] == "Weibull" and len(_categories(res.cfg)) == 1

    inflow = res.inflow(INFLOW)
    T = len(inflow)
    sf = an.sf_weibull(np.arange(T), shape, scale)
    ref_stock, ref_out, _ = an.dsm_inflow_driven(inflow, sf)

    # Primary reference: independent closed-form Weibull + convolution
    errs = _compare(res, ref_stock, ref_out)
    worst = max(errs.values())
    record(
        f"B4 DSM Weibull κ={shape:g} λ={scale:g} ({inflow_kind})",
        "closed-form sf convolved with inflow",
        worst,
        RTOL,
    )
    assert worst <= RTOL, errs

    # Second reference: ODYM's DynamicStockModel called directly
    odym_stock, odym_out = _odym_dsm(
        np.arange(T),
        inflow,
        {"Type": "Weibull", "Shape": np.array([shape]), "Scale": np.array([scale])},
    )
    errs_odym = {
        "stock": an.max_rel_error(res.stock(PID), odym_stock),
        "outflow": an.max_rel_error(_outflow_total(res), odym_out),
    }
    worst_odym = max(errs_odym.values())
    record(
        f"B4 DSM Weibull κ={shape:g} λ={scale:g} ({inflow_kind})",
        "ODYM DynamicStockModel",
        worst_odym,
        RTOL,
    )
    assert worst_odym <= RTOL, errs_odym

    # Pulse response is the survival function itself (plan §4.5)
    if inflow_kind == "pulse":
        assert an.max_rel_error(res.stock(PID) / inflow[0], sf) <= RTOL


def test_b4_odym_known_results(run_variant):
    """Third reference: ODYM's published known results for a Weibull
    lifetime (κ = 1.2, λ = 1, inflow 1..10 over 10 years), run through bioDYM
    as a T04 variant and through the independent reference."""
    known = an.load_odym_known_results(
        ODYM_KNOWN_RESULTS,
        [
            "Inflow_T_FixedLT",
            "Stock_T_WeibullLT",
            "Outflow_T_WeibullLT",
            "lifetime_WeibullLT",
        ],
    )
    lt = known["lifetime_WeibullLT"]
    shape, scale = float(lt["Shape"][0]), float(lt["Scale"][0])
    inflow = known["Inflow_T_FixedLT"]

    def variant(cfg):
        cfg["model"]["end_year"] = cfg["model"]["start_year"] + len(inflow) - 1
        set_flow_series(cfg, INFLOW, inflow)
        _single_category(
            lifetime_type="Weibull",
            lifetime_mean=None,
            lifetime_std=None,
            lifetime_shape=shape,
            lifetime_scale=scale,
        )(cfg)

    res = run_variant(T04, mutate_yaml=variant)
    assert len(res.years) == len(inflow)

    # The known results are printed with 9-10 decimals (ODYM asserts 8-9).
    tol_known = 1e-8
    errs = {
        "stock": an.max_rel_error(res.stock(PID), known["Stock_T_WeibullLT"]),
        "outflow": an.max_rel_error(_outflow_total(res), known["Outflow_T_WeibullLT"]),
    }
    worst = max(errs.values())
    record(
        f"B4 DSM Weibull κ={shape:g} λ={scale:g} (ODYM test inflow 1..10)",
        "ODYM DSM_test_known_results.py",
        worst,
        tol_known,
        note="known results are tabulated to ~9-10 significant decimals",
    )
    assert worst <= tol_known, errs

    # ...and the independent reference reproduces the same table.
    ref_stock, ref_out, _ = an.dsm_inflow_driven(
        inflow, an.sf_weibull(np.arange(len(inflow)), shape, scale)
    )
    assert an.max_rel_error(ref_stock, known["Stock_T_WeibullLT"]) <= tol_known
    assert an.max_rel_error(ref_out, known["Outflow_T_WeibullLT"]) <= tol_known


# ---------------------------------------------------------------------------
# B3/B4 on the tutorial as shipped (all five categories)
# ---------------------------------------------------------------------------
def _t04_reference(res, lognormal):
    inflow = res.inflow(INFLOW)
    T = len(inflow)
    stock = np.zeros(T)
    out = np.zeros(T)
    for cat in _categories(res.cfg):
        s, o, _ = an.dsm_inflow_driven(
            inflow * float(cat["inflow_split"]), _category_sf(cat, T, lognormal)
        )
        stock += s
        out += o
    return stock, out


def test_b34_t04_as_shipped(run_variant):
    """All five T04 categories at once, LogNormal in ODYM's parametrisation
    (see ``test_b34_t04_lognormal_parametrisation``)."""
    res = run_variant(T04)
    ref_stock, ref_out = _t04_reference(res, lognormal="lognormal_odym")
    errs = _compare(res, ref_stock, ref_out)
    worst = max(errs.values())
    record(
        "B3/B4 DSM T04 as shipped (5 categories)",
        "per-category sf convolved with inflow",
        worst,
        RTOL,
        note="LogNormal category evaluated in ODYM's parametrisation",
    )
    assert worst <= RTOL, errs


def test_b34_t04_lognormal_follows_odym_convention(run_variant):
    """Pins a convention that matters for the paper.

    ODYM (2024-11-27) converts LogNormal Mean/StdDev with
    σ² = ln(1 + Mean²/StdDev²) where moment matching needs
    σ² = ln(1 + StdDev²/Mean²). bioDYM passes Mean/StdDev straight through,
    so T04's "LogNormal 20/5" is lognorm(s=√ln17, scale=20/√17): mean 20,
    std 80 (not 5), median 4.85 years.

    This test asserts (a) the engine matches the ODYM convention exactly and
    (b) it DIFFERS from the textbook parametrisation. If the engine is fixed,
    (b) fails -- update the reference then, do not loosen the tolerance.
    """
    lognormal = next(
        c
        for c in _categories(load_tutorial_yaml(T04))
        if c["lifetime_type"] == "LogNormal"
    )
    mean, std = float(lognormal["lifetime_mean"]), float(lognormal["lifetime_std"])
    res = run_variant(T04, mutate_yaml=_single_category(**lognormal))
    inflow = res.inflow(INFLOW)
    T = len(inflow)

    # (a) ODYM convention -- exact
    sf_odym = an.sf_lognormal_odym_convention(np.arange(T), mean, std)
    ref_stock, ref_out, _ = an.dsm_inflow_driven(inflow, sf_odym)
    errs = _compare(res, ref_stock, ref_out)
    worst = max(errs.values())
    record(
        f"B3/B4 DSM LogNormal {mean:g}/{std:g} (T04 category)",
        "ODYM-convention lognormal sf convolved with inflow",
        worst,
        RTOL,
        note="effective lifetime std = mean^2/std = "
        f"{mean**2 / std:g} yr, median {mean / np.sqrt(1 + (mean / std) ** 2):.2f} yr",
    )
    assert worst <= RTOL, errs

    # the distribution ODYM actually uses: mean kept, std = mean²/std
    sigma2 = np.log(1.0 + (mean / std) ** 2)
    median = mean / np.sqrt(1.0 + (mean / std) ** 2)
    eff_mean = median * np.exp(sigma2 / 2)
    eff_std = eff_mean * np.sqrt(np.expm1(sigma2))
    assert eff_mean == pytest.approx(mean, rel=1e-12)
    assert eff_std == pytest.approx(mean**2 / std, rel=1e-12)  # 80, not 5
    assert median == pytest.approx(4.851, abs=1e-3)

    # (b) textbook (moment-matched) parametrisation -- must DIFFER
    sf_text = an.sf_lognormal(np.arange(T), mean, std)
    t_stock, t_out, _ = an.dsm_inflow_driven(inflow, sf_text)
    diff_stock = an.max_rel_error(res.stock(PID), t_stock)
    record(
        f"B3/B4 DSM LogNormal {mean:g}/{std:g} (T04 category)",
        "textbook lognormal (moment matching) -- expected to differ",
        diff_stock,
        note="documents the ODYM parametrisation, see test docstring",
    )
    assert diff_stock > 0.1


# ---------------------------------------------------------------------------
# B5 -- composition changing between cohorts
# ---------------------------------------------------------------------------
def _changing_composition(dm_from, dm_to, tc_from, tc_to):
    """System mutator: the boundary inflow's DM share (of material) and TC
    share (of DM) change linearly over the years; WC = material - DM. The
    YAML schema only has static compositions, so this is written into the
    built system's inflow array."""

    def mutate(mfa_system):
        elements = list(mfa_system.Elements)
        vals = mfa_system.FlowDict[INFLOW].Values
        n = vals.shape[0]
        material = vals[:, elements.index("material")].copy()
        dm_share = np.linspace(dm_from, dm_to, n)
        tc_share = np.linspace(tc_from, tc_to, n)
        vals[:, elements.index("DM")] = material * dm_share
        vals[:, elements.index("WC")] = material * (1.0 - dm_share)
        vals[:, elements.index("TC")] = material * dm_share * tc_share

    return mutate


@pytest.mark.parametrize("lifetime", ["Fixed", "Weibull"])
def test_b5_cohort_composition_is_preserved(run_variant, lifetime):
    t04 = load_tutorial_yaml(T04)
    cat = dict(next(c for c in _categories(t04) if c["lifetime_type"] == lifetime))
    res = run_variant(
        T04,
        mutate_yaml=_chain(_single_category(**cat), _inflow_series("constant")),
        mutate_system=_changing_composition(0.5, 0.9, 0.40, 0.55),
    )
    inflow = res.inflow(INFLOW)
    T = len(inflow)
    sf = _category_sf(_categories(res.cfg)[0], T)

    errs = {}
    for element in res.elements:
        phi = res.inflow(INFLOW, element) / inflow  # per-cohort share of material
        ref_stock, ref_out = an.dsm_element_outflow(inflow, phi, sf)
        for name, e in _compare(res, ref_stock, ref_out, element).items():
            errs[f"{element} {name}"] = e
    worst = max(errs.values())
    record(
        f"B5 DSM cohort composition ({lifetime})",
        "per-cohort element outflow Σ_c I(c)·φ_e(c)·Δsf",
        worst,
        RTOL,
        note="DM share 0.5→0.9, TC/DM 0.40→0.55 linear over the cohorts",
    )
    assert worst <= RTOL, errs

    # Discrimination check: a model that applied the outflow YEAR's inflow
    # composition (no vintage tracking) would be far off -- the test above
    # would catch it.
    out_mat = _outflow_total(res)
    out_tc = _outflow_total(res, "TC")
    tc_share_now = res.inflow(INFLOW, "TC") / inflow
    live = out_mat > 1e-6 * out_mat.max()
    no_vintage = an.max_rel_error(out_tc[live], (out_mat * tc_share_now)[live])
    assert no_vintage > 1e-2
