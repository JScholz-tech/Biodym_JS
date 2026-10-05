# -*- coding: utf-8 -*-
"""One initial-stock convention for every process logic (ODYM's).

Stocks are measured at the END of a year, flows occur during the year
(ODYM, dynamic_stock_model.compute_stock_driven_model_initialstock), and the
initial stock is the stock at the end of the year before the first simulation
year. Consequences pinned here:

* the balance  inflow - outflow = S[t] - S[t-1]  holds in every year with
  S[-1] = initial stock — the first year included (it used to be off by the
  whole initial stock for DSM);
* a DSM initial stock already releases in the first year;
* the initial stock is read once from the opening register, so the solver's
  fixed-point iterations cannot re-add the first year's inflow to it
  (Stock_with_InitialStock_Decay used to grow by one inflow cohort per
  iteration);
* a scenario that changes an initial stock reaches the engine.
"""
import contextlib
import copy
import io

import numpy as np
import pytest
import yaml

import golden_utils
from engine import scenario_engine

YEARS = list(range(2020, 2031))
COMP = {"material": 1.0, "WC": 0.5, "DM": 0.5, "TC": 0.25}

BASE = {
    "name": "is_convention",
    "model": {
        "start_year": YEARS[0], "end_year": YEARS[-1],
        "elements": ["material", "WC", "DM", "TC"],
        "run_dsm_calculation": True, "run_fomp_calculation": False,
        "run_monte_carlo": False, "run_scenario_analysis": False,
        "solver_max_iterations": 200,
    },
    "processes": [
        {"id": 0, "name": "Env", "logic": "Input", "stock": "No_Stock", "tc_config": "No TC"},
        {"id": 1, "name": "Cohort stock", "logic": "DSM",
         "stock": "Stock_with_InitialStock_Cohort", "tc_config": "No TC",
         "dsm": {"categories": [{"name": "c", "inflow_split": 1.0, "lifetime_type": "Normal",
                                 "lifetime_mean": 8.0, "lifetime_std": 2.0}]}},
        {"id": 2, "name": "Decay stock", "logic": "DSM",
         "stock": "Stock_with_InitialStock_Decay", "tc_config": "No TC",
         "dsm": {"categories": [{"name": "c", "inflow_split": 1.0, "lifetime_type": "Normal",
                                 "lifetime_mean": 8.0, "lifetime_std": 2.0}]}},
    ],
    "element_hierarchy": [
        {"parent": "material", "children": ["WC", "DM"]},
        {"parent": "DM", "children": ["TC"]},
    ],
    "flows": [
        {"id": "F_01_00", "name": "out", "from_process": 1, "to_process": 0},
        {"id": "F_02_00", "name": "out", "from_process": 2, "to_process": 0},
    ],
    "flow_compositions": [],
    "flow_data": [],
    "initial_stocks": [
        {"process_id": 1, "material_quantity": 1000.0, "composition": COMP,
         "cohort_age_distribution_type": "Normal", "cohort_mean_age": 4.0,
         "cohort_std_age": 1.5, "cohort_max_age": 10},
        {"process_id": 2, "material_quantity": 1000.0, "composition": COMP},
    ],
}


def _config(inflow=True, initial=True):
    c = copy.deepcopy(BASE)
    if inflow:
        for pid in (1, 2):
            fid = f"F_00_0{pid}"
            c["flows"].append({"id": fid, "name": "in", "from_process": 0, "to_process": pid})
            c["flow_compositions"].append({"flow_id": fid, "values": COMP})
            c["flow_data"].append({"flow_id": fid, "element": "material",
                                   "values": {str(y): 100.0 for y in YEARS}})
    if not initial:
        for p in c["processes"]:
            if p["id"] in (1, 2):
                p["stock"] = "Stock"
        c["initial_stocks"] = []
    return c


def _run(tmp_path, cfg, name="config.yaml"):
    path = tmp_path / name
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        mfa, _, info = golden_utils.run_case_study_yaml(str(path))
    return mfa, info


def _net(mfa, pid):
    inflow = sum((f.Values for f in mfa.FlowDict.values() if f.P_End == pid), 0.0)
    outflow = sum((f.Values for f in mfa.FlowDict.values() if f.P_Start == pid), 0.0)
    return inflow - outflow


@pytest.mark.parametrize("pid", [1, 2])
def test_balance_holds_in_the_first_year(tmp_path, pid):
    mfa, _ = _run(tmp_path, _config())
    dS = mfa.StockDict[f"dS_{pid}"].Values
    assert np.allclose(_net(mfa, pid), dS, atol=1e-8)


@pytest.mark.parametrize("pid", [1, 2])
def test_initial_stock_releases_in_the_first_year(tmp_path, pid):
    mfa, _ = _run(tmp_path, _config(inflow=False))
    S = mfa.StockDict[f"S_{pid}"].Values[:, 0]
    out = mfa.FlowDict[f"F_0{pid}_00"].Values[:, 0]
    assert S[0] < 1000.0
    assert out[0] == pytest.approx(1000.0 - S[0])


@pytest.mark.parametrize("pid", [1, 2])
def test_initial_stock_and_inflow_add_up(tmp_path, pid):
    """Linear: (initial + inflow) = (initial only) + (inflow only), every year.
    Broke for the Decay variant, which re-read the initial stock from S[0]."""
    both, info = _run(tmp_path, _config(), "both.yaml")
    init_only, _ = _run(tmp_path, _config(inflow=False), "init.yaml")
    flow_only, _ = _run(tmp_path, _config(initial=False), "flow.yaml")
    S = lambda m: m.StockDict[f"S_{pid}"].Values
    assert np.allclose(S(both), S(init_only) + S(flow_only), rtol=1e-10, atol=1e-8)
    assert info["iterations"] < 10


def test_scenario_change_of_an_initial_stock_reaches_the_engine(tmp_path):
    cfg = _config(inflow=False)
    cfg["model"]["run_scenario_analysis"] = True
    cfg["model"]["selected_scenarios"] = ["Double"]
    cfg["scenarios"] = [{"name": "Double", "modifications": [{
        "parameter_name": "P02_IS_material_quantity[UoM]", "parameter_type": "IS",
        "operation": "multiply", "new_value": 2.0}]}]
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        parts = golden_utils.build_case_study_yaml(str(path))
        base, _, _ = golden_utils.run_case_study_yaml(str(path))
        results, _ = scenario_engine.run_scenario_analysis(
            parts["config_obj"], parts["mfa_system"], parts["all_excel_data"],
            parts["dsm_params"], parts["fomp_params"], parts["flow_tc_map"],
            parts["process_logic_map"],
        )
    scen = results["Double"]
    assert np.allclose(scen.StockDict["S_2"].Values, 2 * base.StockDict["S_2"].Values)


def test_cohort_ages_are_not_mirrored():
    """A young stock (mean age 2 of max 12, lifetime ~10 a) must last ~8 years.
    The age vector was handed to ODYM in age order, which ODYM reads in birth
    order: the stock was retired as if 10 years old (67 % gone in year 1)."""
    from engine.dsm_model import _calculate_outflow_from_initial_stock_cohort

    params = {"lifetimes": {"Type": ["Normal"], "Mean": [10.0], "StdDev": [1.0]},
              "inflow_split": [1.0]}
    cfg = {"process_id": 1, "elements": ["material"],
           "initial_stock_values": {"Initial_Stock_material": 1000.0},
           "cohort_age_distribution_type": "normal", "cohort_mean_age": 2.0,
           "cohort_std_age": 0.5, "cohort_max_age": 12}
    with contextlib.redirect_stdout(io.StringIO()):
        S, O = _calculate_outflow_from_initial_stock_cohort(
            cfg, params, 15, 1, np.arange(2025, 2040))
    # Bucket a is a + 1 years old at the start (mean ~3): nothing leaves for
    # three years, half is gone when the mean reaches the 10-year lifetime.
    assert S[2, 0] > 995.0
    assert S[6, 0] == pytest.approx(500.0, abs=5.0)
    assert int(np.argmax(O[:, 0])) in (6, 7)
