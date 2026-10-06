# -*- coding: utf-8 -*-
"""Shared-draw groups (MC_Flow_Group) for FOMP and DSM constants.

Two processes that model the same thing — e.g. two SOC pools of one soil,
split only to keep straw origins apart — must take the same value in every
Monte Carlo run; drawn independently, the same soil would decay at two rates.
Flows could already share a draw; FOMP and DSM constants now can too. TCs
cannot: they are renormalised across their siblings.
"""
import contextlib
import io

import numpy as np
import pytest
import yaml

import golden_utils
import mc_validation
from engine import mc_simulation
from engine.mc_simulation import _sample_parameters_paired, _share_group_draws

KL = {"distribution": "uniform", "min": 10.0, "max": 20.0, "operation": "set",
      "flow_group": "soil_kL"}


def _errors(params):
    return [i.message for i in mc_validation.errors(mc_validation.definitions_issues(params))]


def test_fomp_and_dsm_groups_are_valid():
    assert _errors({"P09_decay_k1 (Labile pool)": dict(KL),
                    "P15_decay_k1 (Labile pool)": dict(KL)}) == []
    dsm = {"distribution": "normal", "mean": 28.0, "std": 2.8, "operation": "set",
           "flow_group": "roof"}
    assert _errors({"P11_DSM_Lifetime_Scale_Cat_1": dict(dsm),
                    "P21_DSM_Lifetime_Scale_Cat_1": dict(dsm)}) == []


def test_tc_group_is_rejected():
    msgs = _errors({"TC_E1_01_02": {"distribution": "normal", "mean": 0.3, "std": 0.1,
                                    "flow_group": "g"}})
    assert any("transfer coefficients are renormalised" in m for m in msgs)


def test_group_cannot_mix_kinds():
    msgs = _errors({"P09_decay_k1 (Labile pool)": dict(KL),
                    "F_00_02": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                                "operation": "multiply", "flow_group": "soil_kL"}})
    assert any("cannot mix parameter kinds" in m for m in msgs)


def test_fomp_group_members_must_share_the_distribution():
    other = dict(KL, max=25.0)
    msgs = _errors({"P09_decay_k1 (Labile pool)": dict(KL),
                    "P15_decay_k1 (Labile pool)": other})
    assert any("same distribution and parameters" in m for m in msgs)


def test_flow_groups_keep_their_historic_rule():
    """Flows with different distributions stay a warning (engine), not an error."""
    assert _errors({"F_00_02": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                                "operation": "multiply", "flow_group": "in"},
                    "F_01_02": {"distribution": "uniform", "min": 0.9, "max": 1.1,
                                "operation": "multiply", "flow_group": "in"}}) == []


def test_both_samplers_give_group_members_one_value():
    params = {"P15_decay_k1 (Labile pool)": dict(KL),
              "P09_decay_k1 (Labile pool)": dict(KL),
              "P09_decay_k2 (Recalcitrant pool)": {"distribution": "uniform", "min": 0.01,
                                                   "max": 0.09, "operation": "set"}}
    for it in range(5):
        paired = _sample_parameters_paired(params, seed=42, iteration=it)
        assert paired["P09_decay_k1 (Labile pool)"] == paired["P15_decay_k1 (Labile pool)"]
    unpaired = {"P09_decay_k1 (Labile pool)": 11.0, "P15_decay_k1 (Labile pool)": 17.0,
                "P09_decay_k2 (Recalcitrant pool)": 0.05}
    _share_group_draws(unpaired, params)
    # same representative as the paired sampler: the alphabetically first member
    assert unpaired["P15_decay_k1 (Labile pool)"] == 11.0
    assert unpaired["P09_decay_k2 (Recalcitrant pool)"] == 0.05


# --- end to end: two pools of one soil -----------------------------------------

YEARS = list(range(2020, 2031))
FOMP = {"f_labile": 0.8, "k_labile": 15.0, "k_recalcitrant": 0.05,
        "outflow_id": None, "outflow_id_2": None}


def _pool(pid, out_c, out_e):
    return {"id": pid, "name": f"Soil {pid}", "logic": "FOMP", "stock": "Stock",
            "tc_config": "No TC", "fomp": dict(FOMP, outflow_id=out_c, outflow_id_2=out_e)}


def _study(tmp_path):
    comp = {"material": 1.0, "WC": 0.2, "DM": 0.8, "TC": 0.36}
    mc_row = lambda pid, field, lo, hi, grp: {
        "parameter_id": f"P0{pid}_{field}", "distribution": "uniform", "min": lo, "max": hi,
        "operation": "set", "flow_group": grp, "enabled": True}
    cfg = {
        "name": "two_pools",
        "model": {"start_year": YEARS[0], "end_year": YEARS[-1],
                  "elements": ["material", "WC", "DM", "TC"],
                  "run_fomp_calculation": True, "run_dsm_calculation": False,
                  "run_monte_carlo": True, "mc_iterations": 6, "mc_seed": "7"},
        "element_hierarchy": [{"parent": "material", "children": ["WC", "DM"]},
                              {"parent": "DM", "children": ["TC"]}],
        "processes": [
            {"id": 0, "name": "Atmosphere", "logic": "Input", "stock": "No_Stock", "tc_config": "No TC"},
            {"id": 1, "name": "Water", "logic": "Input", "stock": "No_Stock", "tc_config": "No TC"},
            _pool(2, "F_02_00", "F_02_01"), _pool(3, "F_03_00", "F_03_01"),
        ],
        "flows": [{"id": f, "name": f, "from_process": int(f[2:4]), "to_process": int(f[5:7])}
                  for f in ("F_00_02", "F_00_03", "F_02_00", "F_02_01", "F_03_00", "F_03_01")],
        "flow_compositions": [{"flow_id": f, "values": comp} for f in ("F_00_02", "F_00_03")],
        "flow_data": [{"flow_id": f, "element": "material",
                       "values": {str(y): v for y in YEARS}}
                      for f, v in (("F_00_02", 100.0), ("F_00_03", 40.0))],
        "mc_parameters": [mc_row(2, "decay_k2 (Recalcitrant pool)", 0.01, 0.09, "soil_kR"),
                          mc_row(3, "decay_k2 (Recalcitrant pool)", 0.01, 0.09, "soil_kR")],
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return str(path)


def test_two_pools_of_one_soil_share_every_draw(tmp_path):
    path = _study(tmp_path)
    with contextlib.redirect_stdout(io.StringIO()):
        parts = golden_utils.build_case_study_yaml(path)
        golden_utils.run_case_study_yaml(path)
        df = mc_simulation.run_mc_simulation(
            parts["mfa_system"], parts["all_excel_data"], parts["dsm_params"],
            parts["fomp_params"], parts["config_obj"], parts["process_logic_map"],
            parts["flow_tc_map"])
    a = df["P02_decay_k2 (Recalcitrant pool)_sample"].to_numpy()
    b = df["P03_decay_k2 (Recalcitrant pool)_sample"].to_numpy()
    assert len(a) == 6 and np.array_equal(a, b)
    assert len(np.unique(a)) > 1  # it is still sampled, just once per run
