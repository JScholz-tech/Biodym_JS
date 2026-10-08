# -*- coding: utf-8 -*-
"""Regression tests for the engine bugs reported on 2026-10-09.

Each test builds a minimal YAML study, solves it through the same path as the
golden suite and checks a conservation property the bug violated. The tests
are deliberately small: one process logic per study, three to five years.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pytest
import yaml

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import golden_utils  # noqa: E402
from engine import initial_stock_engine  # noqa: E402


def _model(elements, **flags):
    model = {
        "start_year": 2025,
        "end_year": 2029,
        "elements": elements,
        "unit_of_measurement": "Mg",
        "run_dsm_calculation": False,
        "run_fomp_calculation": False,
        "run_monte_carlo": False,
        "run_scenario_analysis": False,
    }
    model.update(flags)
    return model


def _solve(tmp_path, study):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(study, sort_keys=False), encoding="utf-8")
    mfa_system, _dsm, _info = golden_utils.run_case_study_yaml(str(path))
    return mfa_system


def _balance_residual(mfa_system, pid):
    """Per-element (inflow - outflow - dS) of process ``pid``, all years."""
    flows = mfa_system.FlowDict.values()
    shape = next(iter(mfa_system.FlowDict.values())).Values.shape
    inflow = sum((f.Values for f in flows if f.P_End == pid), np.zeros(shape))
    outflow = sum((f.Values for f in flows if f.P_Start == pid), np.zeros(shape))
    stock = mfa_system.StockDict.get(f"S_{pid}")
    if stock is None:
        return inflow - outflow
    opening = initial_stock_engine.opening_stock(mfa_system, pid)
    s = stock.Values
    ds = np.vstack([s[:1] - opening, np.diff(s, axis=0)])
    return inflow - outflow - ds


# ── FOMP: inert Ash_content / TIC counted once ───────────────────────────────

_FOMP_ELEMENTS = ["material", "WC", "DM", "TC", "TOC", "TIC", "Ash_content"]
_FOMP_HIERARCHY = [
    {"parent": "material", "children": ["WC", "DM"]},
    {"parent": "DM", "children": ["TC", "Ash_content"]},
    {"parent": "TC", "children": ["TOC", "TIC"]},
]


def _fomp_study(elements=_FOMP_ELEMENTS, hierarchy=_FOMP_HIERARCHY, composition=None):
    return {
        "name": "fomp_inert",
        "model": _model(elements, run_fomp_calculation=True),
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input"},
            {
                "id": 1, "name": "Soil", "logic": "FOMP", "stock": "Stock",
                "fomp": {
                    "f_labile": 0.5, "k_labile": 1.0, "k_recalcitrant": 0.05,
                    "outflow_id": "F_01_00", "outflow_id_2": "F_01_00_2",
                },
            },
        ],
        "flows": [
            {"id": "F_00_01", "name": "straw", "from_process": 0, "to_process": 1},
            {"id": "F_01_00", "name": "co2", "from_process": 1, "to_process": 0},
            {"id": "F_01_00_2", "name": "env", "from_process": 1, "to_process": 0},
        ],
        "element_hierarchy": hierarchy,
        "flow_compositions": [{
            "flow_id": "F_00_01",
            "values": composition or {
                "material": 1.0, "WC": 0.2, "DM": 0.8,
                "TC": 0.5, "Ash_content": 0.5, "TOC": 0.9, "TIC": 0.1,
            },
        }],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: 100.0, 2029: 100.0}}],
    }


def test_fomp_counts_ash_and_tic_once(tmp_path):
    """Ash_content and TIC are inert: they stay in the stock and never decay
    into an outflow. The FOMP process must balance for every element."""
    mfa = _solve(tmp_path, _fomp_study())
    residual = _balance_residual(mfa, 1)
    for e, name in enumerate(mfa.Elements):
        assert np.allclose(residual[:, e], 0.0, atol=1e-9), (name, residual[:, e])

    out = mfa.FlowDict["F_01_00"].Values + mfa.FlowDict["F_01_00_2"].Values
    for inert in ("Ash_content", "TIC"):
        assert np.allclose(out[:, mfa.Elements.index(inert)], 0.0), inert


def test_fomp_runs_without_water_element(tmp_path):
    """The solver's pre-check requires only DM and TC; FOMP must not crash
    on a study without WC."""
    study = _fomp_study(
        elements=["material", "DM", "TC"],
        hierarchy=[
            {"parent": "material", "children": ["DM"]},
            {"parent": "DM", "children": ["TC"]},
        ],
        composition={"material": 1.0, "DM": 1.0, "TC": 0.45},
    )
    mfa = _solve(tmp_path, study)
    residual = _balance_residual(mfa, 1)
    assert np.allclose(residual, 0.0, atol=1e-9)


# ── solver: Pass-through with several outflows, zero-inflow processes ────────

def _chain_study(middle_logic="Splitter", second_outflow=True):
    """Env -> P1 (middle) -> P2 sink [-> P3 sink]."""
    processes = [
        {"id": 0, "name": "Env", "logic": "Input"},
        {"id": 1, "name": "Mid", "logic": middle_logic, "tc_config": "Static"},
        {"id": 2, "name": "A", "logic": "Output"},
        {"id": 3, "name": "B", "logic": "Output"},
    ]
    flows = [
        {"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1},
        {"id": "F_01_02", "name": "a", "from_process": 1, "to_process": 2},
    ]
    tcs = [{"process_id": 1, "flow_id": "F_01_02", "values": {"material": 0.6}}]
    if second_outflow:
        flows.append({"id": "F_01_03", "name": "b", "from_process": 1, "to_process": 3})
        tcs.append({"process_id": 1, "flow_id": "F_01_03", "values": {"material": 0.4}})
    return {
        "name": "chain",
        "model": _model(["material"]),
        "processes": processes,
        "flows": flows,
        "transfer_coefficients": tcs if middle_logic == "Splitter" else [],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {"material": 1.0}}],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: 100.0, 2029: 100.0}}],
    }


def test_pass_through_with_two_outflows_is_refused(tmp_path):
    """A Pass-through copied its full inflow onto every outflow (mass x2)."""
    with pytest.raises(ValueError, match="Pass-through"):
        _solve(tmp_path, _chain_study("Pass-through", second_outflow=True))


def test_pass_through_with_one_outflow_forwards_the_inflow(tmp_path):
    mfa = _solve(tmp_path, _chain_study("Pass-through", second_outflow=False))
    assert np.allclose(mfa.FlowDict["F_01_02"].Values, mfa.FlowDict["F_00_01"].Values)


def test_zero_inflow_clears_stale_outflows(tmp_path):
    """A TC-driven process whose inflow drops to zero was skipped and kept the
    outflows of an earlier solve."""
    from engine import solver

    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(_chain_study(), sort_keys=False), encoding="utf-8")
    parts = golden_utils.build_case_study_yaml(str(path))
    kwargs = dict(
        flow_tc_map=parts["flow_tc_map"],
        process_logic_map=parts["process_logic_map"],
        lfg_params=parts["lfg_params"],
        bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
    )
    args = (parts["dsm_params"], parts["fomp_params"], parts["config_obj"])
    mfa, _, _ = solver.run_mfa_calculation(parts["mfa_system"], *args, **kwargs)
    assert mfa.FlowDict["F_01_02"].Values[:, 0].sum() > 0

    mfa, _, _ = solver.run_mfa_calculation(
        mfa, *args, flow_updates=[("F_00_01", {"value": 0.0, "operation": "set"})],
        **kwargs,
    )
    assert np.allclose(mfa.FlowDict["F_00_01"].Values, 0.0)
    for fid in ("F_01_02", "F_01_03"):
        assert np.allclose(mfa.FlowDict[fid].Values, 0.0), fid


# ── DSM: initial stock across categories, zero outflow TCs ───────────────────

def _cat(name, split, mean=None, std=None, kind="Normal", shape=None, scale=None):
    return {
        "name": name, "inflow_split": split, "lifetime_type": kind,
        "lifetime_mean": mean, "lifetime_std": std,
        "lifetime_shape": shape, "lifetime_scale": scale,
    }


def _dsm_study(categories, stock="Stock_with_InitialStock_Cohort", tcs=(1.0,),
               inflow=0.0):
    out_ids = [f"F_01_0{2 + i}" for i in range(len(tcs))]
    initial = {
        "process_id": 1, "material_quantity": 1000.0,
        "composition": {"material": 1.0},
    }
    if stock == "Stock_with_InitialStock_Cohort":
        initial.update({
            "cohort_age_distribution_type": "Uniform",
            "cohort_max_age": 10,
        })
    return {
        "name": "dsm_cats",
        "model": {**_model(["material"], run_dsm_calculation=True),
                  "end_year": 2044},
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input"},
            {"id": 1, "name": "Use", "logic": "DSM", "stock": stock,
             "tc_config": "Static",
             "dsm": {"categories": categories, "components": []}},
        ] + [
            {"id": 2 + i, "name": f"Sink{i}", "logic": "Output"}
            for i in range(len(tcs))
        ],
        "flows": [{"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1}]
        + [
            {"id": fid, "name": f"out{i}", "from_process": 1, "to_process": 2 + i}
            for i, fid in enumerate(out_ids)
        ],
        "transfer_coefficients": [
            {"process_id": 1, "flow_id": fid, "values": {"material": tc}}
            for fid, tc in zip(out_ids, tcs)
        ],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {"material": 1.0}}],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: inflow, 2044: inflow}}],
        "initial_stocks": [initial],
    }


def _dsm_stock(tmp_path, name, categories, **kw):
    d = tmp_path / name
    d.mkdir()
    return _solve(d, _dsm_study(categories, **kw)).StockDict["S_1"].Values[:, 0]


@pytest.mark.parametrize("stock", [
    "Stock_with_InitialStock_Cohort", "Stock_with_InitialStock_Decay",
])
def test_initial_stock_uses_every_lifetime_category(tmp_path, stock):
    """The cohort path used only category 0. Both initial-stock methods must
    split the stock over the categories by inflow_split, like new inflow."""
    short = _cat("short", 1.0, mean=5.0, std=1.0)
    long_ = _cat("long", 1.0, mean=30.0, std=5.0)
    s_short = _dsm_stock(tmp_path, "s", [short], stock=stock)
    s_long = _dsm_stock(tmp_path, "l", [long_], stock=stock)
    s_mix = _dsm_stock(
        tmp_path, "m", [{**short, "inflow_split": 0.3}, {**long_, "inflow_split": 0.7}],
        stock=stock,
    )
    # Decay normalises the combined survival by its age-0 value (formulas
    # §3.3.1), not each category by its own: equal to ~1e-5 relative.
    assert np.allclose(s_mix, 0.3 * s_short + 0.7 * s_long, rtol=1e-4, atol=1e-6)


def test_decay_initial_stock_with_weibull_shape_scale_decays(tmp_path):
    """Guard: a Weibull category given only by shape and scale (no mean in
    the config) must still decay the initial stock."""
    weibull = _cat("w", 1.0, kind="Weibull", shape=2.5, scale=8.0)
    s = _dsm_stock(tmp_path, "w", [weibull], stock="Stock_with_InitialStock_Decay")
    assert s[-1] < 0.01 * 1000.0


def test_dsm_outflow_tcs_summing_to_zero_keep_the_mass(tmp_path):
    """All outflow TCs at 0: the outflow was multiplied by 0 and vanished while
    the stock still dropped."""
    mfa = _solve(
        tmp_path,
        _dsm_study([_cat("c", 1.0, mean=5.0, std=1.0)], tcs=(0.0, 0.0), inflow=10.0),
    )
    assert np.allclose(_balance_residual(mfa, 1), 0.0, atol=1e-6)
    out = mfa.FlowDict["F_01_02"].Values + mfa.FlowDict["F_01_03"].Values
    assert out[:, 0].sum() > 0


# ── BOM_Assembler: targets share the inflow; parent-relative fallback ────────

def _bom_study(n_targets):
    fr = {"WC": 0.5, "DM": 0.5, "TC": 0.5}
    targets = [f"F_01_0{2 + i}" for i in range(n_targets)]
    residue = f"F_01_0{2 + n_targets}"
    return {
        "name": "bom",
        "model": _model(["material", "WC", "DM", "TC"]),
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input"},
            {"id": 1, "name": "Assembly", "logic": "BOM_Assembler", "tc_config": "Static"},
        ] + [
            {"id": 2 + i, "name": f"Sink{i}", "logic": "Output"}
            for i in range(n_targets + 1)
        ],
        "flows": [{"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1}]
        + [
            {"id": fid, "name": f"out{i}", "from_process": 1, "to_process": 2 + i}
            for i, fid in enumerate(targets + [residue])
        ],
        "element_hierarchy": [
            {"parent": "material", "children": ["DM", "WC"]},
            {"parent": "DM", "children": ["TC"]},
        ],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {
            "material": 1.0, "WC": 0.5, "DM": 0.5, "TC": 0.5}}],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: 100.0, 2029: 100.0}}],
        "bom_assembly": [{
            "process_id": 1,
            "flows": [
                {"flow_id": fid, "output_flow_type": "target_Product", "fractions": fr}
                for fid in targets
            ] + [{"flow_id": residue, "output_flow_type": "Unused_Material", "fractions": {}}],
        }],
    }


def test_bom_targets_do_not_claim_the_same_mass(tmp_path):
    """Every target was sized against the full inflow: two targets with the
    inflow's own composition each took all of it (output 2x inflow)."""
    mfa = _solve(tmp_path, _bom_study(n_targets=2))
    assert np.allclose(_balance_residual(mfa, 1), 0.0, atol=1e-9)
    first, second = (mfa.FlowDict[f].Values[:, 0] for f in ("F_01_02", "F_01_03"))
    assert np.allclose(first, 100.0)
    assert np.allclose(second, 0.0)


def test_bom_child_of_a_zero_parent_stays_zero():
    """A child's fraction is parent-relative. With the parent at 0 it was read
    as a fraction of material instead."""
    from engine.bom_assembler import _compute_absolute_bom_fractions_ts

    elements = ["material", "WC", "DM", "TC"]
    hierarchy = {
        1: {"name": "WC", "parent": "material"},
        2: {"name": "DM", "parent": "material"},
        3: {"name": "TC", "parent": "DM"},
    }
    bom = np.array([[1.0, 1.0, 0.0, 0.5]])
    abs_bom = _compute_absolute_bom_fractions_ts(bom, elements, hierarchy)
    assert abs_bom[0, 3] == 0.0
    # Elements outside the hierarchy still use their value directly.
    abs_flat = _compute_absolute_bom_fractions_ts(
        np.array([[1.0, 0.3, 0.7, 0.2]]), elements, {1: {"name": "WC", "parent": "material"}}
    )
    assert np.allclose(abs_flat[0], [1.0, 0.3, 0.7, 0.2])


# ── Input_Substitution: passenger order, lagged supply without a stock ───────

def _substitution_study(elements, hierarchy, composition, lag_years=0):
    """T17 shape: P0 Input_Substitution, P1 Splitter returning half as supply."""
    return {
        "name": "subst",
        "model": _model(elements),
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input_Substitution", "stock": "No_Stock",
             "input_substitution": {
                 "supply_flow_ids": ["F_01_00"], "consumed_flow_id": "F_00_01_2",
                 "residual_flow_id": "F_00_01", "lag_years": lag_years,
             }},
            {"id": 1, "name": "Use", "logic": "Splitter", "tc_config": "Static"},
            {"id": 2, "name": "Sink", "logic": "Output", "stock": "Stock"},
        ],
        "flows": [
            {"id": "F_00_01", "name": "virgin", "from_process": 0, "to_process": 1},
            {"id": "F_00_01_2", "name": "secondary", "from_process": 0, "to_process": 1},
            {"id": "F_01_02", "name": "out", "from_process": 1, "to_process": 2},
            {"id": "F_01_00", "name": "return", "from_process": 1, "to_process": 0},
        ],
        "transfer_coefficients": [
            {"process_id": 1, "flow_id": "F_01_02", "values": {"material": 0.5}},
            {"process_id": 1, "flow_id": "F_01_00", "values": {"material": 0.5}},
        ],
        "element_hierarchy": hierarchy,
        "flow_compositions": [{"flow_id": "F_00_01", "values": composition}],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: 100.0, 2029: 100.0}}],
    }


def test_substitution_passenger_listed_before_its_passenger_parent(tmp_path):
    """TOC (passenger) listed before its parent TC (also a passenger) read TC's
    consumed values while they were still 0, so no TOC was ever consumed."""
    study = _substitution_study(
        elements=["material", "WC", "DM", "TOC", "TC"],
        hierarchy=[
            {"parent": "material", "children": ["DM", "WC"]},
            {"parent": "DM", "children": ["TC"]},
            {"parent": "TC", "children": ["TOC"]},
        ],
        composition={"material": 1.0, "WC": 0.3, "DM": 0.7, "TC": 0.5, "TOC": 1.0},
    )
    mfa = _solve(tmp_path, study)
    consumed = mfa.FlowDict["F_00_01_2"].Values
    toc, tc = mfa.Elements.index("TOC"), mfa.Elements.index("TC")
    assert consumed[:, tc].sum() > 0
    # TOC is all of TC in the supply, so it is consumed in the same amount.
    assert np.allclose(consumed[:, toc], consumed[:, tc])


# ── MC flow updates: 'add'/'set' on a flow that had no material ──────────────

@pytest.mark.parametrize("op", ["set", "add"])
def test_mc_add_or_set_on_empty_years_keeps_the_composition(tmp_path, op):
    """'add'/'set' scaled the elements by new/old material; with old material
    0 the elements stayed 0, so material no longer equalled WC + DM."""
    from engine import solver

    study = {
        "name": "mc_set",
        "model": _model(["material", "WC", "DM"]),
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input"},
            {"id": 1, "name": "Sink", "logic": "Output"},
        ],
        "flows": [{"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1}],
        "element_hierarchy": [{"parent": "material", "children": ["WC", "DM"]}],
        "flow_compositions": [{"flow_id": "F_00_01",
                               "values": {"material": 1.0, "WC": 0.3, "DM": 0.7}}],
        "flow_data": [{"flow_id": "F_00_01",
                       "values": {2025: 0.0, 2026: 0.0, 2027: 100.0, 2029: 100.0}}],
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(study, sort_keys=False), encoding="utf-8")
    parts = golden_utils.build_case_study_yaml(str(path))
    mfa, _, _ = solver.run_mfa_calculation(
        parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
        flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
        flow_updates=[("F_00_01", {"value": 50.0, "operation": op,
                                   "start_year": 2025, "end_year": 2026})],
    )
    v = mfa.FlowDict["F_00_01"].Values
    assert np.allclose(v[:2, 0], 50.0)
    assert np.allclose(v[:2, 1], 15.0) and np.allclose(v[:2, 2], 35.0)
    assert np.allclose(v[:, 1] + v[:, 2], v[:, 0])


# ── LFG: DOC-derived carbon vs the TC actually entering ──────────────────────

def _lfg_study(tc_fraction):
    return {
        "name": "lfg",
        "model": _model(["material", "WC", "DM", "TC"]),
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input"},
            {"id": 1, "name": "Landfill", "logic": "LFG", "stock": "Stock",
             "tc_config": "No TC",
             "lfg": {
                 "mcf": 1.0, "doc_f": 0.5, "f_ch4": 0.5, "ox": 0.1, "phi": 1.0,
                 "outflow_ch4_id": "F_01_00", "outflow_co2_id": "F_01_00_2",
                 "outflow_leachate_id": "F_01_00_3",
                 "fractions": [{"name": "Paper", "k_j": 0.06, "doc_j": 0.4,
                                "f_input_j": 1.0, "f_ash_j": 0.05}],
             }},
        ],
        "flows": [
            {"id": "F_00_01", "name": "waste", "from_process": 0, "to_process": 1},
            {"id": "F_01_00", "name": "ch4", "from_process": 1, "to_process": 0},
            {"id": "F_01_00_2", "name": "co2", "from_process": 1, "to_process": 0},
            {"id": "F_01_00_3", "name": "leachate", "from_process": 1, "to_process": 0},
        ],
        "element_hierarchy": [
            {"parent": "material", "children": ["WC", "DM"]},
            {"parent": "DM", "children": ["TC"]},
        ],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {
            "material": 1.0, "WC": 0.2, "DM": 0.8, "TC": tc_fraction}}],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: 100.0, 2029: 100.0}}],
    }


@pytest.mark.parametrize("tc_fraction, warns", [(0.01, True), (0.5, False)])
def test_lfg_warns_when_doc_carbon_exceeds_tc_inflow(tmp_path, capsys, tc_fraction, warns):
    """Gas carbon comes from DOC_j x DOCf, not from the TC flow. DOC carbon here
    is 100 x 0.4 x 0.5 = 20 Mg C/yr; a TC inflow below that cannot supply it."""
    _solve(tmp_path, _lfg_study(tc_fraction))
    out = capsys.readouterr().out
    assert ("exceeds the TC entering" in out) is warns
