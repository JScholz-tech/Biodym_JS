# -*- coding: utf-8 -*-
"""FOMP inflow timing: start (default) | middle | uniform.

How much of a year's inflow is still in the pool at the end of that year:
    start    e^-k            whole inflow on 1 January (RothC, AM-Tool-04; the default)
    middle   e^-k/2          whole inflow on 1 July (flodym's default inflow_at="middle")
    uniform  (1 - e^-k)/k    inflow spread evenly over the year (IPCC 2006 Vol. 4 Eq. 12.1)
Each pool then follows  S(t) = e^-k S(t-1) + g(k) I(t).
"""
import numpy as np
import pytest
import yaml

from engine.fomp_model import _calculate_fomp_series

K_L, K_R, F_L, CC = 0.8, 0.0198, 0.4, 0.5


def _params(timing=None):
    p = {"f_labile": F_L, "k_labile": K_L, "k_recalcitrant": K_R, "cc_dm": CC}
    if timing is not None:
        p["inflow_timing"] = timing
    return p


def _retention(k, timing):
    return {"start": np.exp(-k), "middle": np.exp(-k / 2), "uniform": (1 - np.exp(-k)) / k}[timing]


def _reference(inflow, k, timing):
    s, out = 0.0, []
    for x in inflow:
        s = np.exp(-k) * s + _retention(k, timing) * x
        out.append(s)
    return np.array(out)


INFLOWS = {
    "pulse": np.r_[100.0, np.zeros(59)],
    "constant": np.full(60, 100.0),
    "ramp": np.linspace(10.0, 200.0, 60),
}


@pytest.mark.parametrize("timing", ["start", "middle", "uniform"])
@pytest.mark.parametrize("kind", list(INFLOWS))
def test_pools_follow_closed_form(timing, kind):
    x = INFLOWS[kind]
    r = _calculate_fomp_series(x, _params(timing), 0.0, 0.0)
    ref_l = _reference(x * F_L, K_L, timing)
    ref_r = _reference(x * (1 - F_L), K_R, timing)
    assert np.allclose(r["stock_labile"], ref_l, rtol=1e-12, atol=1e-12)
    assert np.allclose(r["stock_recalcitrant"], ref_r, rtol=1e-12, atol=1e-12)
    assert np.allclose(r["stock_tc_labile"], CC * ref_l, rtol=1e-12, atol=1e-12)
    assert np.allclose(r["stock_tc_recalcitrant"], CC * ref_r, rtol=1e-12, atol=1e-12)
    # mass balance: inflow = stock change + decay (DM and carbon)
    stock = r["stock_labile"] + r["stock_recalcitrant"]
    decay = r["outflow_carbon"] + r["outflow_environmental"]
    assert np.allclose(np.diff(np.r_[0.0, stock]) + decay, x, rtol=1e-12, atol=1e-9)


def test_default_is_start_and_bit_identical():
    """No inflow_timing key = 'start', and 'start' reproduces the previous arithmetic exactly."""
    x = INFLOWS["ramp"]
    a = _calculate_fomp_series(x, _params(), 5.0, 50.0)
    b = _calculate_fomp_series(x, _params("start"), 5.0, 50.0)
    for key in a:
        assert np.array_equal(a[key], b[key]), key
    # previous implementation: decay = (stock + inflow) * (1 - e^-k)
    s = 50.0
    for t, xi in enumerate(x):
        pre = s + xi * (1 - F_L)
        s = pre - pre * (1 - np.exp(-K_R))
        assert a["stock_recalcitrant"][t] == s


def test_uniform_is_ipcc_eq_12_1():
    """IPCC 2006 Vol. 4 Eq. 12.1: C(i+1) = e^-k C(i) + (1 - e^-k)/k Inflow(i) (sawnwood, HL 35 a)."""
    k = np.log(2) / 35.0
    x = INFLOWS["ramp"]
    p = {"f_labile": 0.0, "k_labile": 1.0, "k_recalcitrant": k, "cc_dm": 1.0, "inflow_timing": "uniform"}
    r = _calculate_fomp_series(x, p, 0.0, 0.0)
    c = np.zeros(len(x) + 1)
    for i, xi in enumerate(x):
        c[i + 1] = np.exp(-k) * c[i] + (1 - np.exp(-k)) / k * xi
    assert np.allclose(r["stock_recalcitrant"], c[1:], rtol=1e-13)


def test_uniform_without_decay_keeps_everything():
    p = {"f_labile": 0.0, "k_labile": 1.0, "k_recalcitrant": 0.0, "cc_dm": 1.0, "inflow_timing": "uniform"}
    r = _calculate_fomp_series(INFLOWS["constant"], p, 0.0, 0.0)
    assert np.allclose(r["stock_recalcitrant"], np.cumsum(INFLOWS["constant"]))


def test_unknown_timing_is_rejected():
    with pytest.raises(ValueError, match="inflow_timing"):
        _calculate_fomp_series(INFLOWS["pulse"], _params("end"), 0.0, 0.0)


# ---------------------------------------------------------------------------
# configuration path: YAML -> schema -> loader -> engine parameters
# ---------------------------------------------------------------------------
def _fomp_study(tmp_path, timing):
    from systemdefiner.models.config_schema import CaseStudyConfig

    cfg = {
        "name": "fomp_timing", "model": {"start_year": 2000, "end_year": 2010,
                                         "elements": ["material", "WC", "DM", "TC"]},
        "processes": [
            {"id": 0, "name": "In", "logic": "Input", "stock": "Stock", "tc_config": "No TC"},
            {"id": 1, "name": "Pool", "logic": "FOMP", "stock": "Stock", "tc_config": "No TC",
             "fomp": {"f_labile": 0.0, "k_labile": 1.0, "k_recalcitrant": 0.1,
                      "outflow_id": "F_01_00", **({"inflow_timing": timing} if timing else {})}},
        ],
        "flows": [{"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1},
                  {"id": "F_01_00", "name": "out", "from_process": 1, "to_process": 0}],
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path, CaseStudyConfig(**cfg)


@pytest.mark.parametrize("timing, expected", [(None, "start"), ("middle", "middle"), ("uniform", "uniform")])
def test_schema_and_loaders_carry_inflow_timing(tmp_path, timing, expected):
    from data_loader import load_fomp_from_yaml, yaml_to_excel_dataframes

    path, cfg = _fomp_study(tmp_path, timing)
    assert cfg.processes[1].fomp.inflow_timing == expected
    assert load_fomp_from_yaml(str(path))[1]["inflow_timing"] == expected
    sheet = yaml_to_excel_dataframes(str(path))["3_2_Definition_FOMP"]
    row = sheet[(sheet["Process_ID"] == 1) & (sheet["Parameter_Name"] == "inflow_timing")]
    assert list(row["Value"]) == [expected]


def test_schema_rejects_unknown_timing():
    from pydantic import ValidationError
    from systemdefiner.models.config_schema import FompParams

    with pytest.raises(ValidationError):
        FompParams(inflow_timing="end")


def test_uniform_reaches_the_engine_end_to_end(tmp_path):
    """YAML -> loader -> solver -> engine: a pure-carbon FOMP pool with
    inflow_timing: uniform reproduces IPCC Eq. 12.1 exactly."""
    import contextlib
    import io

    from engine import solver
    from golden_utils import build_case_study_yaml

    k = 0.1
    years = list(range(2000, 2031))
    inflow = {str(y): float(10 + 3 * i) for i, y in enumerate(years)}
    cfg = {
        "name": "fomp_uniform_e2e",
        "model": {"start_year": years[0], "end_year": years[-1], "elements": ["material", "WC", "DM", "TC"],
                  "run_fomp_calculation": True},
        "processes": [
            {"id": 0, "name": "In", "logic": "Input", "stock": "Stock", "tc_config": "No TC"},
            {"id": 1, "name": "Pool", "logic": "FOMP", "stock": "Stock", "tc_config": "No TC",
             "fomp": {"f_labile": 0.0, "k_labile": 1.0, "k_recalcitrant": k, "outflow_id": "F_01_00",
                      "outflow_id_2": "F_01_02", "inflow_timing": "uniform"}},
            {"id": 2, "name": "Rest", "logic": "Output", "stock": "Stock", "tc_config": "No TC"},
        ],
        "flows": [{"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1},
                  {"id": "F_01_00", "name": "carbon", "from_process": 1, "to_process": 0},
                  {"id": "F_01_02", "name": "rest", "from_process": 1, "to_process": 2}],
        "element_hierarchy": [{"parent": "material", "children": ["DM", "WC"]},
                              {"parent": "DM", "children": ["TC"]}],
        "flow_compositions": [{"flow_id": "F_00_01",
                               "values": {"material": 1.0, "WC": 0.0, "DM": 1.0, "TC": 1.0}}],
        "flow_data": [{"flow_id": "F_00_01", "element": "material", "values": inflow}],
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(str(path))
        mfa, _, _ = solver.run_mfa_calculation(
            parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
            flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
            lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
            flow_cap_params=parts["flow_cap_params"], substitution_params=parts["substitution_params"])
    stock = mfa.StockDict["S_1"].Values[:, list(mfa.Elements).index("TC")]
    c = np.zeros(len(years) + 1)
    for i, y in enumerate(years):
        c[i + 1] = np.exp(-k) * c[i] + (1 - np.exp(-k)) / k * inflow[str(y)]
    assert np.allclose(stock, c[1:], rtol=1e-12)


def test_form_parses_inflow_timing():
    from systemdefiner.forms import _parse_fomp

    class _Form(dict):
        def getlist(self, key):
            return []

    assert _parse_fomp(_Form(fomp_inflow_timing="uniform")).inflow_timing == "uniform"
    assert _parse_fomp(_Form()).inflow_timing == "start"
