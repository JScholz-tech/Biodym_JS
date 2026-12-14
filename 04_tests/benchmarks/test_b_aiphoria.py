# -*- coding: utf-8 -*-
"""
Benchmark BM10 -- aiphoria's illustrative sawnwood example rebuilt in bioDYM.

Reference: aiphoria 1.1.1 (Orfanidou and Järvikylä 2026, JOSS 11(126) 11039,
doi:10.21105/joss.11039), ``example_scenario.xlsx`` run locally with
``aiphoria.example.run_example()``; results in ``bm10_aiphoria_reference.csv``
next to this file (source sheets named in its header).

Study: ``01_data/01_input/case_studies/BM10_aiphoria_Sawnwood`` -- roundwood
60 Mm3/yr to sawmilling (residues 10 absolute, FlowCap), sawnwood import 10 and
export 20 (FlowCap), 60/40 to construction (DSM Normal 10 ± 1 a) and furniture
(DSM Normal 5 ± 1 a); 40 % of construction end-of-life wood returns to
sawmilling (second use cycle). Carbon is the child element TC with 0.225 Mt C
per Mm3 (aiphoria's indicator factor). Scenario: residues -50 %, linear
2025-2030 (aiphoria constrained mode).

* Baseline and scenario: every compared series (stocks, stock outflows, the
  recycled flow, incineration inflow, residues; material and carbon) equals
  aiphoria within RTOL, relative to the series maximum. Pointwise relative
  differences are larger only where a value is below ~1e-8 of its series:
  both tools compute the outflow as the difference of two cohort stocks of
  ~5 Mt C, so those entries are round-off (eps · 5.4 ≈ 1e-15).
* Paper table: the rounded carbon stocks of aiphoria's paper.
* Solver passes: the loop through the construction stock costs one extra
  pass (4 instead of 3 with the recycling share set to 0), because wood that
  enters the stock in year t leaves it at the earliest in t+1 (Normal(10, 1):
  survival at age 0 is 1 - 7.6e-24). Without the stock the same loop closes
  within the year: 22 passes at rtol 1e-12, against the closed form. aiphoria
  1.1.1 stops on that variant with "Unsolvable loop detected" (loop of purely
  relative flows, checked by hand 2026-12-14; not run here, aiphoria is not a
  project dependency).
* Timing convention (variant: construction Normal(1, 1), 16 % of a cohort
  leaves in its entry year). aiphoria evaluates every stock outflow at the
  start of the year from the earlier cohorts; the share of the new cohort that
  leaves in its entry year is added to the reported outflow later, after the
  sawmill has been solved, and the surplus goes to a virtual sink
  ("VP_Sawmilling", 1.52-1.91 Mm3/yr). bioDYM routes it back within the year
  (16 passes). A plain recursion reproduces both: same-year closure = bioDYM,
  start-of-year rule = the aiphoria values stored below (run 2026-12-14).
"""

import contextlib
import io
import os

import numpy as np
import pandas as pd
import pytest
import yaml

import analytical as an
from _report import record
from _tutorials import CASE_STUDIES_DIR
from engine import scenario_engine, solver
from golden_utils import build_case_study_yaml

BM10 = "BM10_aiphoria_Sawnwood"
SCENARIO = "Reduce sawmilling residues by 50%"
REFERENCE_CSV = os.path.join(os.path.dirname(__file__), "bm10_aiphoria_reference.csv")

#: bioDYM vs aiphoria, max |difference| / max |aiphoria| per series.
RTOL = 1e-10

#: aiphoria quantity -> (StockDict process id) or (FlowDict ids summed).
QUANTITIES = {
    "stock_construction": ("stock", 6),
    "stock_furniture": ("stock", 7),
    "stock_outflow_construction": ("flows", ("F_06_01", "F_06_08")),
    "stock_outflow_furniture": ("flows", ("F_07_08",)),
    "flow_recycled_construction_to_sawmilling": ("flows", ("F_06_01",)),
    "incineration_inflow": ("flows", ("F_06_08", "F_07_08")),
    "flow_sawmill_residues": ("flows", ("F_01_02",)),
}
ELEMENTS = {"material": "material", "carbon": "TC"}

#: aiphoria paper, carbon stock table of the illustrative example [Mt C].
PAPER = {
    "stock_construction_carbon": {2021: 5.4, 2024: 21.6, 2027: 37.8, 2030: 53.2},
    "stock_furniture_carbon": {2021: 3.6, 2024: 14.3, 2027: 19.7, 2030: 20.0},
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _reference():
    return pd.read_csv(REFERENCE_CSV, comment="#")


def _load_cfg():
    with open(os.path.join(CASE_STUDIES_DIR, BM10, "config.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _write(cfg, tmp_path):
    path = tmp_path / BM10 / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return str(path)


def _solve(yaml_path):
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(yaml_path)
        system, _, info = solver.run_mfa_calculation(
            parts["mfa_system"],
            parts["dsm_params"],
            parts["fomp_params"],
            parts["config_obj"],
            flow_tc_map=parts["flow_tc_map"],
            process_logic_map=parts["process_logic_map"],
            lfg_params=parts["lfg_params"],
            bom_params=parts["bom_params"],
            flow_cap_params=parts["flow_cap_params"],
            substitution_params=parts["substitution_params"],
        )
    assert info["converged"]
    return system, info


def _solve_scenario(yaml_path):
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(yaml_path)
        results, _ = scenario_engine.run_scenario_analysis(
            parts["config_obj"],
            parts["mfa_system"],
            parts["all_excel_data"],
            parts["dsm_params"],
            parts["fomp_params"],
            parts["flow_tc_map"],
            parts["process_logic_map"],
            lfg_params=parts["lfg_params"],
            bom_params=parts["bom_params"],
            flow_cap_params=parts["flow_cap_params"],
            substitution_params=parts["substitution_params"],
        )
    return results[SCENARIO]


def _series(system, quantity):
    base, element = quantity.rsplit("_", 1)
    kind, what = QUANTITIES[base]
    e = list(system.Elements).index(ELEMENTS[element])
    if kind == "stock":
        return np.asarray(system.StockDict[f"S_{what}"].Values[:, e], dtype=float)
    return sum(np.asarray(system.FlowDict[f].Values[:, e], dtype=float) for f in what)


def _tc(cfg, flow_id, value):
    next(t for t in cfg["transfer_coefficients"] if t["flow_id"] == flow_id)["values"][
        "material"
    ] = value


def _compare(system, scenario):
    ref = _reference()
    ref = ref[ref.scenario == scenario]
    years = np.asarray(system.IndexTable.Classification["Time"].Items)
    errors = {}
    for quantity, grp in ref.groupby("quantity"):
        grp = grp.sort_values("year")
        assert np.array_equal(grp["year"].to_numpy(), years)
        # floor = 1: error relative to the series maximum (see module docstring)
        errors[quantity] = an.max_rel_error(
            _series(system, quantity), grp["value"].to_numpy(), floor=1.0
        )
    return errors


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("scenario", ["Baseline", SCENARIO])
def test_bm10_matches_aiphoria(tmp_path, scenario):
    path = _write(_load_cfg(), tmp_path)
    if scenario == "Baseline":
        system, _ = _solve(path)
    else:
        system = _solve_scenario(path)
    errors = _compare(system, scenario)
    assert len(errors) == 13
    err = max(errors.values())
    record(
        f"BM10 aiphoria sawnwood example ({scenario})",
        "aiphoria 1.1.1",
        err,
        RTOL,
        note="13 series 2021-2030, relative to series maximum",
    )
    assert err <= RTOL, errors


def test_bm10_paper_table(tmp_path):
    """The rounded carbon stocks printed in aiphoria's paper."""
    system, _ = _solve(_write(_load_cfg(), tmp_path))
    years = list(system.IndexTable.Classification["Time"].Items)
    for quantity, table in PAPER.items():
        values = _series(system, quantity)
        for year, expected in table.items():
            assert round(values[years.index(year)], 1) == pytest.approx(expected), (
                quantity,
                year,
            )


def test_bm10_second_use_cycle_costs_one_pass(tmp_path):
    """Recycling through the construction stock: one extra solver pass, and
    the recovered wood is processed again in the same year it leaves the stock
    (F_06_01 in year t raises the sawnwood output of year t)."""
    system, info = _solve(_write(_load_cfg(), tmp_path))
    recycled = _series(system, "flow_recycled_construction_to_sawmilling_material")
    residues = _series(system, "flow_sawmill_residues_material")
    sawnwood = np.asarray(system.FlowDict["F_01_03"].Values[:, 0])
    assert recycled[-1] == pytest.approx(1.523090, abs=1e-6)
    np.testing.assert_allclose(sawnwood, 60.0 + recycled - residues, rtol=1e-13)

    cfg = _load_cfg()
    _tc(cfg, "F_06_01", 0.0)
    _tc(cfg, "F_06_08", 1.0)
    _, info_open = _solve(_write(cfg, tmp_path))
    assert (info["iterations"], info_open["iterations"]) == (4, 3)


def test_bm10_loop_without_stock(tmp_path):
    """Construction as a Splitter (no stock): the 40 % return closes within the
    year. Sawmill throughput X = 60 + 0.4 · 0.6 · (X - 20), so
    X = 55.2 / 0.76 (aiphoria 1.1.1 cannot solve this variant)."""
    cfg = _load_cfg()
    proc = next(p for p in cfg["processes"] if p["id"] == 6)
    proc.update(logic="Splitter", dsm=None, stock="No_Stock")
    system, info = _solve(_write(cfg, tmp_path))
    x = 55.2 / 0.76
    inflow_sawmill = np.asarray(system.FlowDict["F_00_01"].Values[:, 0]) + np.asarray(
        system.FlowDict["F_06_01"].Values[:, 0]
    )
    err = an.max_rel_error(inflow_sawmill, np.full_like(inflow_sawmill, x))
    record(
        "BM10 variant: same loop without stock",
        "X = 55.2/0.76",
        err,
        RTOL,
        note=f"{info['iterations']} iterations, loop gain 0.24",
    )
    assert err <= RTOL
    assert info["iterations"] > 10  # a same-year loop needs real iteration


# ---------------------------------------------------------------------------
# Timing convention: a stock with outflow in the entry year inside the loop
# ---------------------------------------------------------------------------
#: aiphoria 1.1.1, example with construction lifetime mean 1 (Processes!F8 = 1,
#: stddev 1), scenarios off, run 2026-12-14. Total_stock Construction:FI [Mm3]
#: and the virtual flow Sawmilling:FI -> VP_Sawmilling:FI [Mm3], 2021-2030.
AIPHORIA_AGE0_STOCK = [
    20.19227390564503, 33.84648029177356, 40.42700275905078, 43.28930636512661,
    44.64435712689956, 45.28176995784454, 45.57663519432181, 45.71409508525053,
    45.77821866816936, 45.80807513114226,
]
AIPHORIA_AGE0_VIRTUAL = [
    1.523090437741985, 1.647866178232505, 1.782863889151784, 1.853824231841315,
    1.882589396653856, 1.896285156747467, 1.902822505838046, 1.905826507936439,
    1.907226094604738, 1.907880065407724,
]


def _loop_recursion(mean, same_year, n=10):
    """BM10 loop in plain numpy: construction inflow I, stock S, recycled
    flow f and the part of f that never reaches the sawmill (virtual)."""
    from scipy.stats import norm

    sf = norm.sf(np.arange(n), loc=mean, scale=1.0)  # ODYM: ages 0, 1, ...
    a0 = 1.0 - sf[0]
    inflow, f, virtual = np.zeros(n), np.zeros(n), np.zeros(n)
    for t in range(n):
        o_prev = sum(inflow[c] * (sf[t - 1 - c] - sf[t - c]) for c in range(t))
        # construction = 0.6 (60 + recycled - 10 residues + 10 import - 20 export)
        if same_year:
            inflow[t] = 0.6 * (40.0 + 0.4 * o_prev) / (1.0 - 0.24 * a0)
        else:
            inflow[t] = 0.6 * (40.0 + 0.4 * o_prev)
            virtual[t] = 0.4 * a0 * inflow[t]
        f[t] = 0.4 * (o_prev + a0 * inflow[t])
    stock = np.array([sum(inflow[c] * sf[t - c] for c in range(t + 1)) for t in range(n)])
    return stock, f, virtual


def test_bm10_timing_convention_age0_outflow(tmp_path):
    cfg = _load_cfg()
    proc = next(p for p in cfg["processes"] if p["id"] == 6)
    proc["dsm"]["categories"][0]["lifetime_mean"] = 1.0
    system, info = _solve(_write(cfg, tmp_path))

    stock_same, f_same, _ = _loop_recursion(1.0, same_year=True)
    err_biodym = max(
        an.max_rel_error(_series(system, "stock_construction_material"), stock_same),
        an.max_rel_error(np.asarray(system.FlowDict["F_06_01"].Values[:, 0]), f_same),
    )
    stock_start, _, virtual = _loop_recursion(1.0, same_year=False)
    err_aiphoria = max(
        an.max_rel_error(stock_start, AIPHORIA_AGE0_STOCK),
        an.max_rel_error(virtual, AIPHORIA_AGE0_VIRTUAL),
    )
    record(
        "BM10 variant: construction lifetime 1 a (age-0 outflow in the loop)",
        "same-year recursion / aiphoria start-of-year rule",
        max(err_biodym, err_aiphoria),
        RTOL,
        note=f"{info['iterations']} iterations; aiphoria stock 2030 "
        f"{AIPHORIA_AGE0_STOCK[-1]:.2f} vs bioDYM {stock_same[-1]:.2f} Mm3",
    )
    assert err_biodym <= RTOL
    assert err_aiphoria <= RTOL
    # same-year closure keeps 5.0 % more wood in the 2030 stock in this variant
    assert stock_same[-1] / AIPHORIA_AGE0_STOCK[-1] - 1 == pytest.approx(0.05, abs=0.005)
