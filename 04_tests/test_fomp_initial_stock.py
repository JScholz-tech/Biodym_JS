# -*- coding: utf-8 -*-
"""FOMP initial pool stock (an ``initial_stocks`` entry on a FOMP process).

The initial stock is the pool at the end of the year before the first
simulation year (ODYM convention). Each pool follows
    S(t) = e^-k S(t-1) + g(k) I(t),   S(-1) = S0
so an initial stock decays on its own, independent of (and additive to) the
inflow's contribution — the model stays linear. A pool that starts at the
steady state S* = I g(k) / (1 - e^-k) of a constant inflow I stays there.
"""
import textwrap

import numpy as np
import pytest

import data_loader
from engine import fomp_model, initial_stock_engine, solver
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
# Integration: initial_stocks entry -> calculate_fomp -> solver final balance
# ---------------------------------------------------------------------------

ELEMENTS = ["material", "WC", "DM", "TC"]


def _system(initial=None):
    """Env (0) -> Soil (1, FOMP) -> Env, constant inflow. ``initial`` is an
    initial_stock_engine config entry for P1 (or None)."""
    import ODYM_Classes as msc
    import system_setup

    model_class, index_table = system_setup.define_model_scope(2020, 2029, ELEMENTS)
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
    if initial is not None:
        initial_stock_engine.apply_initial_stock_values(mfa, {1: initial})
    return mfa


def _entry(material=1000.0, dm=1.0, tc=0.45, wc=0.0, labile_share=None):
    cfg = {"process_id": 1, "elements": ELEMENTS, "initial_stock_values": {
        "Initial_Stock_material": material, "Initial_Stock_WC[%]": wc,
        "Initial_Stock_DM[%]": dm, "Initial_Stock_TC[%]": tc}}
    if labile_share is not None:
        cfg["labile_share"] = labile_share
    return cfg


FOMP = {1: {"Inflow_fraction_f (Labile pool)": F_L, "decay_k1 (Labile pool)": K_L,
            "decay_k2 (Recalcitrant pool)": K_R, "outflow_id": "F_1_0",
            "outflow_id_2": "F_1_0_2"}}


def test_calculate_fomp_uses_initial_stock_entry_and_balances():
    mfa = _system(_entry(labile_share=0.1))
    _, pools = fomp_model.calculate_fomp(mfa, FOMP, None)
    # 1000 Mg DM / 450 Mg C at the opening, 10 % of it labile
    first = (100 * 0.8 * (1 - F_L) + 900.0) * np.exp(-K_R)
    assert pools["stock_recalcitrant"][0] == pytest.approx(first)
    opening = initial_stock_engine.opening_stock(mfa, 1)
    assert list(opening) == [1000.0, 0.0, 1000.0, 450.0]

    solver.calculate_final_balances(mfa, fomp_processes={1})
    S = mfa.StockDict["S_1"].Values
    dS = mfa.StockDict["dS_1"].Values
    assert np.allclose(dS[0], S[0] - opening)
    net = (mfa.FlowDict["F_0_1"].Values - mfa.FlowDict["F_1_0"].Values
           - mfa.FlowDict["F_1_0_2"].Values)
    for e in range(4):  # every element balances every year, the first included
        assert np.allclose(net[:, e], dS[:, e], atol=1e-8), e


def test_no_entry_is_bit_identical_to_empty_pool():
    a, b = _system(), _system(_entry(material=0.0))
    fomp_model.calculate_fomp(a, FOMP, None)
    fomp_model.calculate_fomp(b, FOMP, None)
    assert np.array_equal(a.StockDict["S_1"].Values, b.StockDict["S_1"].Values)


def test_repeated_calls_do_not_grow_the_initial_stock():
    """The solver calls FOMP every iteration; the opening must not drift."""
    mfa = _system(_entry())
    first = fomp_model.calculate_fomp(mfa, FOMP, None)[0].StockDict["S_1"].Values.copy()
    for _ in range(3):
        fomp_model.calculate_fomp(mfa, FOMP, None)
    assert np.array_equal(mfa.StockDict["S_1"].Values, first)


def test_water_in_entry_is_ignored_with_warning(capsys):
    mfa = _system(_entry(dm=0.8, tc=0.36, wc=0.2))
    _, pools = fomp_model.calculate_fomp(mfa, FOMP, None)
    assert "IGNORED" in capsys.readouterr().out
    assert initial_stock_engine.opening_stock(mfa, 1)[0] == 800.0  # pool: DM only


@pytest.mark.parametrize("entry, match", [
    (_entry(tc=1.2), "exceeds"),
    (_entry(labile_share=1.5), r"\[0, 1\]"),
])
def test_invalid_initial_stock_is_rejected(entry, match):
    with pytest.raises(ValueError, match=match):
        fomp_model.calculate_fomp(_system(entry), FOMP, None)


# ---------------------------------------------------------------------------
# YAML wiring: labile_share survives both loader paths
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
  stock: Stock_with_InitialStock_Decay
  tc_config: No TC
  fomp: {f_labile: 0.4, k_labile: 0.8, k_recalcitrant: 0.02, outflow_id: F_01_00}
flows:
- {id: F_00_01, name: In, from_process: 0, to_process: 1}
- {id: F_01_00, name: Out, from_process: 1, to_process: 0}
initial_stocks:
- process_id: 1
  material_quantity: 1000.0
  composition: {material: 1.0, WC: 0.0, DM: 1.0, TC: 0.45}
  labile_share: 0.1
"""


def test_yaml_initial_stock_carries_labile_share(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(textwrap.dedent(YAML), encoding="utf-8")
    sheets = data_loader.yaml_to_excel_dataframes(str(path))
    cfgs = initial_stock_engine.load_initial_stock_parameters(sheets, ELEMENTS)
    assert cfgs[1]["labile_share"] == 0.1
    assert cfgs[1]["initial_stock_values"]["Initial_Stock_material"] == 1000.0


def test_schema_default_labile_share_is_zero():
    from systemdefiner.models.config_schema import InitialStockEntry

    assert InitialStockEntry(process_id=1).labile_share == 0.0
