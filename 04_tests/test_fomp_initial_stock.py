# -*- coding: utf-8 -*-
"""FOMP initial pool stock (initial_stock_dm / initial_stock_tc / initial_labile_share).

The pool stock before the first year. Each pool follows
    S(t) = e^-k S(t-1) + g(k) I(t),   S(-1) = S0
so an initial stock decays on its own, independent of (and additive to) the
inflow's contribution — the model stays linear. A pool that starts at the
steady state S* = I g(k) / (1 - e^-k) of a constant inflow I stays there.
"""
import textwrap

import numpy as np
import pytest

import data_loader
from engine import fomp_model, solver
from engine.fomp_model import _calculate_fomp_series, equilibrium_stock

K_L, K_R, F_L, CC = 0.8, 0.0198, 0.4, 0.5


def _params(timing="start"):
    return {"f_labile": F_L, "k_labile": K_L, "k_recalcitrant": K_R,
            "cc_dm": CC, "inflow_timing": timing}


@pytest.mark.parametrize("timing", ["start", "middle", "uniform"])
def test_equilibrium_start_stays_flat(timing):
    inflow = 100.0
    s_l, s_r = equilibrium_stock(inflow, F_L, K_L, K_R, timing)
    r = _calculate_fomp_series(
        np.full(80, inflow), _params(timing), s_l, s_r,
        initial_tc_labile=CC * s_l, initial_tc_recalcitrant=CC * s_r,
    )
    assert np.allclose(r["stock_labile"], s_l, rtol=1e-12)
    assert np.allclose(r["stock_recalcitrant"], s_r, rtol=1e-12)
    assert np.allclose(r["stock_tc_recalcitrant"], CC * s_r, rtol=1e-12)
    # in steady state the decay equals the inflow, in DM and in carbon
    decay_dm = r["outflow_carbon"] + r["outflow_environmental"]
    assert np.allclose(decay_dm, inflow, rtol=1e-12)
    assert np.allclose(r["outflow_carbon"], CC * inflow, rtol=1e-12)


def test_initial_stock_decays_without_inflow():
    s0_l, s0_r = 30.0, 70.0
    r = _calculate_fomp_series(np.zeros(50), _params(), s0_l, s0_r,
                               initial_tc_labile=12.0, initial_tc_recalcitrant=28.0)
    t = np.arange(1, 51)
    assert np.allclose(r["stock_labile"], s0_l * np.exp(-K_L * t), rtol=1e-12)
    assert np.allclose(r["stock_recalcitrant"], s0_r * np.exp(-K_R * t), rtol=1e-12)
    assert np.allclose(r["stock_tc_recalcitrant"], 28.0 * np.exp(-K_R * t), rtol=1e-12)


def test_initial_stock_is_additive_increments_unchanged():
    """Linearity: the initial stock adds the same trajectory to every run, so
    the difference between two inflow series does not depend on it."""
    a, b = np.linspace(50, 150, 60), np.full(60, 80.0)
    with0 = [_calculate_fomp_series(x, _params(), 0.0, 0.0) for x in (a, b)]
    withs = [_calculate_fomp_series(x, _params(), 40.0, 900.0,
                                    initial_tc_labile=20.0,
                                    initial_tc_recalcitrant=450.0) for x in (a, b)]
    for key in ("stock_labile", "stock_recalcitrant", "stock_tc_recalcitrant",
                "outflow_carbon"):
        assert np.allclose(withs[0][key] - withs[1][key],
                           with0[0][key] - with0[1][key], rtol=1e-12, atol=1e-9)


def test_tc_initial_stock_was_not_silently_zero():
    """Before this feature a DM initial stock left the TC pools at 0."""
    r = _calculate_fomp_series(np.zeros(3), _params(), 0.0, 100.0,
                               initial_tc_recalcitrant=45.0)
    assert r["stock_tc_recalcitrant"][0] == pytest.approx(45.0 * np.exp(-K_R))


# ---------------------------------------------------------------------------
# Integration: calculate_fomp + solver final balance
# ---------------------------------------------------------------------------

def _system():
    import ODYM_Classes as msc
    import system_setup

    model_class, index_table = system_setup.define_model_scope(
        2020, 2029, ["material", "WC", "DM", "TC"]
    )
    mfa = system_setup.initialize_mfa_system(model_class, index_table)
    for pid, name in [(0, "Env"), (1, "Soil")]:
        mfa.ProcessList.append(msc.Process(Name=name, ID=pid))
    for key in ("S_1", "dS_1"):
        mfa.StockDict[key] = msc.Stock(Name=key, P_Res=1, Type=0, Indices="t,e")
    inflow = np.zeros((10, 4))
    inflow[:, 0], inflow[:, 1], inflow[:, 2], inflow[:, 3] = 100.0, 20.0, 80.0, 32.0
    for fid, a, b in [("F_0_1", 0, 1), ("F_1_0", 1, 0), ("F_1_0_2", 1, 0)]:
        mfa.FlowDict[fid] = msc.Flow(Name=fid, P_Start=a, P_End=b, Indices="t,e")
    mfa.Initialize_FlowValues()
    mfa.FlowDict["F_0_1"].Values = inflow.copy()
    mfa.Initialize_StockValues()
    return mfa


def _fomp(**extra):
    p = {"Inflow_fraction_f (Labile pool)": F_L, "decay_k1 (Labile pool)": K_L,
         "decay_k2 (Recalcitrant pool)": K_R, "outflow_id": "F_1_0",
         "outflow_id_2": "F_1_0_2"}
    p.update(extra)
    return {1: p}


def test_calculate_fomp_writes_initial_stock_and_balances():
    mfa = _system()
    mfa, _ = fomp_model.calculate_fomp(
        mfa, _fomp(Initial_stock_DM=1000.0, Initial_stock_TC=450.0,
                   Initial_stock_labile_share=0.1), None)
    init = mfa._fomp_initial_stocks[1]
    assert init[2] == 1000.0 and init[3] == 450.0 and init[0] == 1000.0

    solver.calculate_final_balances(mfa, fomp_processes={1})
    S = mfa.StockDict["S_1"].Values
    dS = mfa.StockDict["dS_1"].Values
    assert np.allclose(dS[0], S[0] - init)
    net = (mfa.FlowDict["F_0_1"].Values - mfa.FlowDict["F_1_0"].Values
           - mfa.FlowDict["F_1_0_2"].Values)
    # every element balances every year, including the first
    for e in (0, 1, 2, 3):
        assert np.allclose(net[:, e], dS[:, e], atol=1e-8), e
    # the initial carbon shows up in the stock, not as first-year accumulation
    assert S[0, 3] > 400.0 and dS[0, 3] < 0.0


def test_no_initial_stock_is_bit_identical_to_before():
    a, b = _system(), _system()
    fomp_model.calculate_fomp(a, _fomp(), None)
    fomp_model.calculate_fomp(b, _fomp(Initial_stock_DM=0.0, Initial_stock_TC=0.0), None)
    for fid in ("F_1_0", "F_1_0_2"):
        assert np.array_equal(a.FlowDict[fid].Values, b.FlowDict[fid].Values)
    assert np.array_equal(a.StockDict["S_1"].Values, b.StockDict["S_1"].Values)


@pytest.mark.parametrize("extra, match", [
    ({"Initial_stock_DM": 10.0, "Initial_stock_TC": 20.0}, "exceeds"),
    ({"Initial_stock_DM": -1.0}, ">= 0"),
    ({"Initial_stock_DM": 10.0, "Initial_stock_labile_share": 1.5}, r"\[0, 1\]"),
])
def test_invalid_initial_stock_is_rejected(extra, match):
    with pytest.raises(ValueError, match=match):
        fomp_model.calculate_fomp(_system(), _fomp(**extra), None)


def test_nan_and_blank_mean_no_initial_stock():
    a, b = _system(), _system()
    fomp_model.calculate_fomp(a, _fomp(), None)
    fomp_model.calculate_fomp(b, _fomp(Initial_stock_DM=float("nan"),
                                       Initial_stock_TC="",
                                       Initial_stock_labile_share=None), None)
    assert np.array_equal(a.StockDict["S_1"].Values, b.StockDict["S_1"].Values)


# ---------------------------------------------------------------------------
# YAML wiring: both loader paths carry the three fields
# ---------------------------------------------------------------------------

YAML = """
name: fomp_init
model:
  start_year: 2020
  end_year: 2025
  elements: [material, WC, DM, TC]
processes:
- {id: 0, name: Env, logic: Input, stock: No_Stock, tc_config: No TC}
- id: 1
  name: Soil
  logic: FOMP
  stock: Stock
  tc_config: No TC
  fomp: {f_labile: 0.4, k_labile: 0.8, k_recalcitrant: 0.02, outflow_id: F_01_00,
         initial_stock_dm: 1000.0, initial_stock_tc: 450.0, initial_labile_share: 0.1}
flows:
- {id: F_00_01, name: In, from_process: 0, to_process: 1}
- {id: F_01_00, name: Out, from_process: 1, to_process: 0}
"""


def test_yaml_loaders_carry_initial_stock(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(textwrap.dedent(YAML), encoding="utf-8")

    direct = data_loader.load_fomp_from_yaml(str(path))[1]
    assert direct["Initial_stock_DM"] == 1000.0
    assert direct["Initial_stock_TC"] == 450.0
    assert direct["Initial_stock_labile_share"] == 0.1

    sheets = data_loader.yaml_to_excel_dataframes(str(path))
    via_excel = data_loader.load_fomp_parameters(sheets)[1]
    assert via_excel["Initial_stock_DM"] == 1000.0
    assert via_excel["Initial_stock_TC"] == 450.0
    assert via_excel["Initial_stock_labile_share"] == 0.1


def test_schema_default_is_empty_pool():
    from systemdefiner.models.config_schema import FompParams

    fp = FompParams()
    assert (fp.initial_stock_dm, fp.initial_stock_tc, fp.initial_labile_share) == (0.0, 0.0, 0.0)
