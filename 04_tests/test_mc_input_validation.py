# -*- coding: utf-8 -*-
"""MC input validation: invalid rows fail at LOAD, never mid-run.

One test per rule (JIE revision R2.2 "how does the software handle invalid
inputs"). Every error case asserts that the ValueError is raised by the
loader or the pre-flight check — i.e. before a single iteration is solved.
"""
from __future__ import annotations

import os
import re
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import yaml

import data_loader
import mc_validation
from engine import mc_simulation, solver
from engine.mc_simulation import (
    apply_dsm_parameter_updates,
    apply_fomp_parameter_updates,
    preflight_validate,
    run_mc_simulation,
    validate_mc_parameters,
)
from golden_utils import build_case_study_yaml

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
CASE_STUDIES = os.path.join(os.path.dirname(_TESTS_DIR), "01_data", "01_input", "case_studies")
T04 = os.path.join(CASE_STUDIES, "T04_Dynamic_Stock_Modelling", "config.yaml")


# ── helpers ──────────────────────────────────────────────────────────────────


def _sheet(*rows):
    """A 4_1_Uncertainty_Parameters frame from partial row dicts."""
    cols = [
        "MC_Parameter_ID", "MC_Parameter_Selection", "Distribution_Type", "Mean",
        "StdDev", "Min", "Max", "Mode", "MC_Operation", "MC_Start_Year",
        "MC_End_Year", "MC_Flow_Group",
    ]
    full = []
    for r in rows:
        row = {c: None for c in cols}
        row["MC_Parameter_Selection"] = "✓"
        row.update(r)
        full.append(row)
    return {"4_1_Uncertainty_Parameters": pd.DataFrame(full, columns=cols)}


def _load(*rows):
    return data_loader.load_uncertainty_definitions(_sheet(*rows))


def _yaml_load(tmp_path, *rows):
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({"mc_parameters": list(rows)}), encoding="utf-8")
    return data_loader.load_uncertainty_definitions_from_yaml(str(p))


def _t04_with_mc(tmp_path, mc_rows, iterations=3):
    d = yaml.safe_load(open(T04, encoding="utf-8"))
    d["mc_parameters"] = mc_rows
    d.setdefault("model", {})
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    parts = build_case_study_yaml(str(p))
    parts["config_obj"].MC_ITERATIONS = iterations
    return parts


def _run(parts):
    return run_mc_simulation(
        parts["mfa_system"], parts["all_excel_data"], parts["dsm_params"],
        parts["fomp_params"], parts["config_obj"], parts["process_logic_map"],
        parts["flow_tc_map"],
    )


@pytest.fixture
def no_iterations(monkeypatch):
    """Fail the test if any MC iteration is attempted."""
    def boom(*a, **k):
        raise AssertionError("an MC iteration ran — validation must fail first")
    monkeypatch.setattr(mc_simulation, "_run_single_mc_iteration", boom)


# ── 1. distribution rules (loader, Excel + YAML path) ────────────────────────


def test_reversed_uniform_fails_at_load():
    with pytest.raises(ValueError, match=r"F_00_01.*min=5.*must be < max=2"):
        _load({"MC_Parameter_ID": "F_00_01", "Distribution_Type": "uniform",
               "Min": 5.0, "Max": 2.0, "MC_Operation": "multiply"})


def test_reversed_uniform_fails_at_load_yaml(tmp_path):
    with pytest.raises(ValueError, match="uniform range is reversed"):
        _yaml_load(tmp_path, {"parameter_id": "F_00_01", "distribution": "uniform",
                              "min": 5.0, "max": 2.0, "operation": "multiply"})


def test_degenerate_uniform_only_warns(capsys):
    params = _load({"MC_Parameter_ID": "F_00_01", "Distribution_Type": "uniform",
                    "Min": 1.0, "Max": 1.0, "MC_Operation": "multiply"})
    assert "F_00_01" in params
    assert "degenerate uniform" in capsys.readouterr().out


@pytest.mark.parametrize("lo, mode, hi, needle", [
    (0.1, 0.9, 0.5, "mode=0.9 — must lie within"),
    (0.5, 0.5, 0.5, "must be < max"),
    (0.6, 0.5, 0.4, "must be < max"),
])
def test_bad_triangular_fails_at_load(lo, mode, hi, needle):
    with pytest.raises(ValueError, match=needle):
        _load({"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "triangular",
               "Min": lo, "Mode": mode, "Max": hi})


def test_triangular_without_mode_fails_at_load():
    with pytest.raises(ValueError, match="mode=.*required for a triangular"):
        _load({"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "triangular",
               "Min": 0.1, "Max": 0.5})


def test_negative_std_fails_at_load():
    with pytest.raises(ValueError, match="std=-0.1 — standard deviation must be >= 0"):
        _load({"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "normal",
               "Mean": 0.3, "StdDev": -0.1})


def test_reversed_truncnorm_fails_at_load():
    with pytest.raises(ValueError, match="truncation range is reversed"):
        _load({"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "normal",
               "Mean": 0.3, "StdDev": 0.1, "Min": 0.5, "Max": 0.2})


def test_bad_lognormal_fails_at_load():
    with pytest.raises(ValueError, match=r"sigma \(log space\) must be >= 0"):
        _load({"MC_Parameter_ID": "P01_decay_k1 (Labile pool)",
               "Distribution_Type": "lognormal", "Mean": -1.0, "StdDev": -0.2})
    # A linear value typed into the log-space mean overflows exp(mu).
    with pytest.raises(ValueError, match="LOG space"):
        _load({"MC_Parameter_ID": "F_00_01", "Distribution_Type": "lognormal",
               "Mean": 35833.0, "StdDev": 0.1, "MC_Operation": "set"})


def test_lognormal_log_space_mean_is_valid_and_median_checked(capsys):
    # mu = ln(0.3) < 0 is perfectly valid (log space, commit c801f73).
    params = _load({"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "lognormal",
                    "Mean": np.log(0.3), "StdDev": 0.1, "Min": 0.0, "Max": 1.0})
    assert "TC_E1_01_02" in params
    assert "WARNING" not in capsys.readouterr().out
    # median exp(2) = 7.4 outside the clip band [0, 1] -> warning only
    _load({"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "lognormal",
           "Mean": 2.0, "StdDev": 0.1, "Min": 0.0, "Max": 1.0})
    assert "median exp(mu)" in capsys.readouterr().out


def test_unknown_distribution_fails_at_load(tmp_path):
    with pytest.raises(ValueError, match="unknown distribution"):
        _load({"MC_Parameter_ID": "F_00_01", "Distribution_Type": "beta",
               "Mean": 1.0, "StdDev": 0.1, "MC_Operation": "multiply"})
    with pytest.raises(ValueError, match="unknown distribution"):
        _yaml_load(tmp_path, {"parameter_id": "F_00_01", "distribution": "weibull",
                              "mean": 1.0, "std": 0.1, "operation": "multiply"})


def test_all_bad_rows_are_listed_in_one_error():
    with pytest.raises(ValueError) as exc:
        _load(
            {"MC_Parameter_ID": "F_00_01", "Distribution_Type": "uniform",
             "Min": 5.0, "Max": 2.0, "MC_Operation": "multiply"},
            {"MC_Parameter_ID": "TC_E1_01_02", "Distribution_Type": "normal",
             "Mean": 0.3, "StdDev": -1.0},
            {"MC_Parameter_ID": "F_00_02", "Distribution_Type": "gamma",
             "MC_Operation": "multiply"},
        )
    msg = str(exc.value)
    assert msg.startswith("3 invalid")
    for needle in ("F_00_01", "TC_E1_01_02", "F_00_02"):
        assert needle in msg


def test_disabled_rows_are_not_validated():
    params = _load({"MC_Parameter_ID": "F_00_01", "MC_Parameter_Selection": None,
                    "Distribution_Type": "uniform", "Min": 5.0, "Max": 2.0})
    assert params == {}


def test_replace_is_normalised_to_set_on_the_yaml_path(tmp_path):
    """'replace' used to reach the solver, which silently ignored it on flows."""
    params = _yaml_load(tmp_path, {"parameter_id": "F_00_01", "distribution": "normal",
                                   "mean": 5.0, "std": 0.1, "operation": "replace"})
    assert params["F_00_01"]["operation"] == "set"
    # A blank flow operation follows the engine: multiply (D3, 2026-10-20).
    params = _yaml_load(tmp_path, {"parameter_id": "F_00_01", "distribution": "normal",
                                   "mean": 1.0, "std": 0.1})
    assert params["F_00_01"]["operation"] == "multiply"


# ── 2. recalcitrant fraction rows ────────────────────────────────────────────


def test_recalcitrant_fraction_row_fails_at_load():
    with pytest.raises(ValueError, match=r"1 − f_labile.*Labile pool\)'\) instead"):
        _load({"MC_Parameter_ID": "P07_Inflow_fraction_f (Recalcitrant pool)",
               "Distribution_Type": "uniform", "Min": 0.84, "Max": 0.99})


def test_recalcitrant_decay_constant_is_still_allowed():
    params = _load({"MC_Parameter_ID": "P07_decay_k2 (Recalcitrant pool)",
                    "Distribution_Type": "uniform", "Min": 0.001, "Max": 0.003})
    assert "P07_decay_k2 (Recalcitrant pool)" in params


# ── 3. gap 2: multiply on a DSM lifetime ─────────────────────────────────────


def test_multiply_on_lifetime_scales_the_baseline(tmp_path):
    """Reproduces PolyTHF B4: the factor (~1.0) used to become the lifetime.

    With a factor of exactly 1 (std 0) the MC stock must equal the
    deterministic stock in every year. Before the fix category 1 (20 yr,
    20 % of the inflow) left after ~1 year: years 2-19 were 20 units low.
    """
    parts = _t04_with_mc(tmp_path, [{
        "parameter_id": "P01_DSM_Lifetime_Mean_Cat_1", "enabled": True,
        "distribution": "normal", "mean": 1.0, "std": 0.0, "operation": "multiply",
    }], iterations=2)
    res = _run(parts)
    assert res.attrs["mc_summary"]["n_success"] == 2

    d = yaml.safe_load(open(T04, encoding="utf-8"))
    p = tmp_path / "det" / "config.yaml"
    p.parent.mkdir()
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    det = build_case_study_yaml(str(p))
    m, _, _ = solver.run_mfa_calculation(
        det["mfa_system"], det["dsm_params"], det["fomp_params"], det["config_obj"],
        flow_tc_map=det["flow_tc_map"], process_logic_map=det["process_logic_map"],
    )
    det_series = m.StockDict["S_1"].Values[:, 0]
    mc_series = np.array(res["S_1_material_timeseries"].iloc[0])
    np.testing.assert_allclose(mc_series, det_series, rtol=1e-9, atol=1e-9)


def test_apply_dsm_updates_multiply_uses_factor_times_baseline():
    dsm = {1: {"lifetimes": {"Mean": [20.0, 10.0], "StdDev": [5.0, None]},
               "inflow_split": [0.5, 0.5], "output_splits": [[1.0], [1.0]]}}
    uparams = {"P01_DSM_Lifetime_Mean_Cat_2": {"distribution": "normal",
                                                "operation": "multiply"},
               "P01_DSM_Lifetime_Mean_Cat_1": {"distribution": "normal",
                                                "operation": "set"}}
    out = apply_dsm_parameter_updates(
        dsm, {"P01_DSM_Lifetime_Mean_Cat_2": 1.5, "P01_DSM_Lifetime_Mean_Cat_1": 7.0},
        uncertainty_params=uparams,
    )
    assert out[1]["lifetimes"]["Mean"] == [7.0, 15.0]
    assert dsm[1]["lifetimes"]["Mean"] == [20.0, 10.0]  # baseline untouched


def test_apply_fomp_updates_multiply_uses_factor_times_baseline():
    fomp = {7: {"decay_k1 (Labile pool)": 2.0, "Inflow_fraction_f (Labile pool)": 0.1}}
    uparams = {"P07_decay_k1 (Labile pool)": {"distribution": "normal",
                                              "operation": "multiply"}}
    out = apply_fomp_parameter_updates(
        fomp, {"P07_decay_k1 (Labile pool)": 0.5}, uncertainty_params=uparams
    )
    assert out[7]["decay_k1 (Labile pool)"] == pytest.approx(1.0)


def test_add_on_lifetime_fails_at_load():
    with pytest.raises(ValueError, match="'add' is not supported"):
        _load({"MC_Parameter_ID": "P01_DSM_Lifetime_Mean_Cat_1",
               "Distribution_Type": "normal", "Mean": 0.0, "StdDev": 2.0,
               "MC_Operation": "add"})


def test_multiply_without_baseline_fails_before_any_iteration(tmp_path, no_iterations):
    # T04 category 1 is a Fixed lifetime: it has no Weibull shape to scale.
    parts = _t04_with_mc(tmp_path, [{
        "parameter_id": "P01_DSM_Lifetime_Shape_Cat_1", "enabled": True,
        "distribution": "normal", "mean": 1.0, "std": 0.05, "operation": "multiply",
    }])
    with pytest.raises(ValueError, match="no \\(non-zero\\) baseline"):
        _run(parts)


def test_validate_mc_parameters_errors_raise():
    """Every "ERROR" the validation path used to print now raises."""
    system = SimpleNamespace(FlowDict={}, ProcessList=[], ParameterDict={})
    df = pd.DataFrame({"MC_Parameter_ID": ["TC_E1_01_02"]})
    uparams = {"TC_E1_01_02": {"distribution": "normal", "mean": 0.3, "std": 0.1,
                               "operation": "multiply"}}
    with pytest.raises(ValueError, match="not valid for a TC parameter"):
        validate_mc_parameters(df, system, uparams)
    uparams = {"P01_DSM_Lifetime_Mean_Cat_1": {
        "distribution": "normal", "mean": 20, "std": 2, "start_year": 2030}}
    with pytest.raises(ValueError, match="year windows do not apply"):
        validate_mc_parameters(df, system, uparams)
    uparams = {"TC_E1_01_02": {"distribution": "normal", "mean": 0.3, "std": 0.1,
                               "flow_group": "g"}}
    with pytest.raises(ValueError, match="transfer coefficients are renormalised"):
        validate_mc_parameters(df, system, uparams)


# ── 4. gap 3: partial coverage of a TC group ─────────────────────────────────


def _flow(pid_from, pid_to):
    return SimpleNamespace(P_Start=pid_from, P_End=pid_to)


def _three_way_system():
    flows = {"F_01_02": _flow(1, 2), "F_01_03": _flow(1, 3), "F_01_04": _flow(1, 4),
             "F_00_01": _flow(0, 1)}
    procs = [SimpleNamespace(ID=i, Name=f"Proc{i}") for i in range(5)]
    tcs = {f"TC_E1_01_0{k}": SimpleNamespace(Values=0.3) for k in (2, 3, 4)}
    return SimpleNamespace(FlowDict=flows, ProcessList=procs, ParameterDict=tcs)


def test_partial_nway_coverage_warns_at_preflight(capsys):
    uparams = {
        "TC_E1_01_02": {"distribution": "normal", "mean": 0.3, "std": 0.05},
        "TC_E1_01_03": {"distribution": "normal", "mean": 0.3, "std": 0.05},
    }
    issues = preflight_validate(uparams, _three_way_system(), {}, {}, {1: "Transformer"})
    out = capsys.readouterr().out
    assert "cover 2 of 3 outflows" in out
    assert "covered: F_01_02, F_01_03" in out
    assert "not covered: F_01_04" in out
    assert "P1 Proc1" in out
    assert all(i.level == "warn" for i in issues)


def test_full_nway_coverage_is_quiet(capsys):
    uparams = {f"TC_E1_01_0{k}": {"distribution": "normal", "mean": 0.3, "std": 0.05}
               for k in (2, 3, 4)}
    preflight_validate(uparams, _three_way_system(), {}, {}, {1: "Transformer"})
    assert "outflows" not in capsys.readouterr().out


def test_partial_coverage_on_dsm_is_quiet(capsys):
    """DSM renormalises its own outflow TCs — a partial group is fine there."""
    uparams = {"TC_E1_01_02": {"distribution": "normal", "mean": 0.3, "std": 0.05}}
    preflight_validate(uparams, _three_way_system(), {}, {}, {1: "DSM"})
    assert "outflows" not in capsys.readouterr().out


# ── 5. set-row baseline outside its band ─────────────────────────────────────


def test_set_baseline_outside_band_warns(tmp_path, capsys):
    parts = _t04_with_mc(tmp_path, [{
        "parameter_id": "P01_DSM_Lifetime_Mean_Cat_1", "enabled": True,
        "distribution": "uniform", "min": 30.0, "max": 40.0, "operation": "set",
    }], iterations=1)
    capsys.readouterr()
    preflight_validate(
        data_loader.load_uncertainty_definitions(parts["all_excel_data"]),
        parts["mfa_system"], parts["dsm_params"], parts["fomp_params"],
        parts["process_logic_map"],
    )
    out = capsys.readouterr().out
    assert "P01_DSM_Lifetime_Mean_Cat_1: baseline=20" in out
    assert "[30, 40]" in out


def test_set_baseline_inside_band_is_quiet():
    defn = {"distribution": "uniform", "min": 10.0, "max": 30.0, "operation": "set"}
    assert mc_validation.baseline_band_issue("P01_DSM_Lifetime_Mean_Cat_1", defn, 20.0) is None
    # multiply rows are factors, not values: no band comparison
    defn = {"distribution": "uniform", "min": 0.9, "max": 1.1, "operation": "multiply"}
    assert mc_validation.baseline_band_issue("F_00_01", defn, 500.0) is None


def test_fomp_baseline_outside_band_warns(capsys):
    """JIE_Wheat_Straw_AD §13.2 pattern: f_labile 0.0006 vs band [0.01, 0.16]."""
    uparams = {"P07_Inflow_fraction_f (Labile pool)": {
        "distribution": "uniform", "min": 0.01, "max": 0.16, "operation": "set"}}
    fomp = {7: {"Inflow_fraction_f (Labile pool)": 0.0006}}
    system = SimpleNamespace(FlowDict={}, ProcessList=[], ParameterDict={})
    preflight_validate(uparams, system, {}, fomp, {})
    assert "baseline=0.0006" in capsys.readouterr().out


# ── Tutorials stay clean ─────────────────────────────────────────────────────


# Tutorials only (the golden-suite glob T##_*): private study folders that
# happen to sit in a checkout are not shipped and may legitimately be invalid.
@pytest.mark.parametrize("study", sorted(
    d for d in os.listdir(CASE_STUDIES)
    if re.match(r"T\d\d_", d)
    and os.path.isfile(os.path.join(CASE_STUDIES, d, "config.yaml"))
))
def test_tutorials_pass_mc_validation(study, capsys):
    parts = build_case_study_yaml(os.path.join(CASE_STUDIES, study, "config.yaml"))
    uparams = data_loader.load_uncertainty_definitions(parts["all_excel_data"])
    capsys.readouterr()
    issues = preflight_validate(
        uparams, parts["mfa_system"], parts["dsm_params"], parts["fomp_params"],
        parts["process_logic_map"],
    )
    assert issues == [], [i.message for i in issues]


# ── 6. TC row that names no TC of the model ──────────────────────────────────


def _system_with_tcs(*tc_ids):
    sysm = _three_way_system()
    sysm.ParameterDict = {t: SimpleNamespace(Values=0.3) for t in tc_ids}
    return sysm


def test_unknown_tc_id_raises_at_preflight():
    """A legacy-format ID (TC_01_02) when the model's TCs are element-prefixed
    (TC_E1_01_02) used to be drawn, recorded and never applied — silently."""
    uparams = {"TC_01_02": {"distribution": "normal", "mean": 0.3, "std": 0.05}}
    sysm = _system_with_tcs("TC_E1_01_02", "TC_E1_01_03", "TC_E1_01_04")
    with pytest.raises(ValueError) as exc:
        preflight_validate(uparams, sysm, {}, {}, {1: "Transformer"})
    msg = str(exc.value)
    assert "TC_01_02" in msg and "matches no transfer coefficient" in msg
    assert "TC_E1_01_02" in msg  # the likely intended ID is suggested


def test_known_tc_ids_pass_the_existence_check(capsys):
    ids = ("TC_E1_01_02", "TC_E1_01_03", "TC_E1_01_04")
    uparams = {t: {"distribution": "normal", "mean": 0.3, "std": 0.05} for t in ids}
    preflight_validate(uparams, _system_with_tcs(*ids), {}, {}, {1: "Transformer"})


def test_windowed_tc_key_is_checked_by_its_real_id():
    uparams = {"TC_E1_01_09::1": {"distribution": "normal", "mean": 0.3, "std": 0.05,
                                  "tc_id": "TC_E1_01_09", "start_year": 2030}}
    with pytest.raises(ValueError, match="TC_E1_01_09"):
        preflight_validate(uparams, _system_with_tcs("TC_E1_01_02"), {}, {}, {1: "Transformer"})
