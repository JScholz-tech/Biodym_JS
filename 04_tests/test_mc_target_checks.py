"""MC and scenario rows that are drawn (or written) but never reach the result.

Found 2026-10-30 by perturbing every flow and parameter kind of the tutorials
and checking the solved system:

* a change on a flow the solver recomputes (any outflow of a non-boundary
  process logic) is overwritten in the first pass;
* a windowed MC draw on a static TC is dropped; an unwindowed one on a
  time-varying dynamic TC flattens the series;
* DSM/FOMP names the logic does not read, flow content fractions, initial
  stocks and unknown names were sampled without effect;
* a FlowCap cap without ``cap_tc_id`` was offered as ``TC_Cap_<pid>`` but never
  registered.

Every case is now reported (MC pre-flight, ``apply_scenario``, SystemDefiner);
results of correct models are unchanged.
"""
import contextlib
import io
from pathlib import Path

import numpy as np
import pytest
import yaml

import golden_utils as gu
from engine import mc_simulation as mc
from engine import solver
from systemdefiner.consistency import check_config_consistency
from systemdefiner.health import _model_health
from systemdefiner.models.config_schema import CaseStudyConfig, ScenarioModification, StockConfig

CASES = Path(__file__).resolve().parents[1] / "01_data" / "01_input" / "case_studies"


def _parts(tutorial):
    with contextlib.redirect_stdout(io.StringIO()):
        return gu.build_case_study_yaml(CASES / tutorial / "config.yaml")


def _targets(parts, uparams):
    return mc._target_issues(
        uparams, parts["mfa_system"], parts["dsm_params"], parts["fomp_params"],
        parts["process_logic_map"], parts["substitution_params"],
    )


def _row(**kw):
    return {"distribution": "uniform", "min": 0.9, "max": 1.1, **kw}


def _messages(issues, level):
    return [i.message for i in issues if i.level == level]


def _cfg(tutorial):
    return CaseStudyConfig(**yaml.safe_load(open(CASES / tutorial / "config.yaml", encoding="utf-8")))


# ── Engine pre-flight ─────────────────────────────────────────────────────────


def test_mc_row_on_a_computed_flow_is_an_error():
    parts = _parts("T02_Splitting_a_flow")
    errs = _messages(_targets(parts, {"F_01_02": _row(), "F_00_01": _row()}), "error")
    assert len(errs) == 1 and "F_01_02" in errs[0] and "Splitter" in errs[0]


def test_preflight_raises_on_a_computed_flow():
    parts = _parts("T02_Splitting_a_flow")
    with pytest.raises(ValueError, match="F_01_02"):
        mc.preflight_validate(
            {"F_01_02": _row()}, parts["mfa_system"], parts["dsm_params"],
            parts["fomp_params"], parts["process_logic_map"],
        )


def test_static_tc_window_is_an_error_and_dynamic_flattening_a_warning():
    static = _parts("T02_Splitting_a_flow")
    errs = _messages(_targets(static, {
        "TC_E1_01_02": _row(min=0.2, max=0.4, start_year=2030, end_year=2040, tc_id="TC_E1_01_02"),
    }), "error")
    assert errs and "static" in errs[0] and "dropped" in errs[0]

    dynamic = _parts("T05_Dynamic_TCs")
    warns = _messages(_targets(dynamic, {"TC_E1_01_02": _row(min=0.2, max=0.6)}), "warn")
    assert warns and "one constant" in warns[0]
    windowed = _targets(dynamic, {
        "TC_E1_01_02": _row(min=0.2, max=0.6, start_year=2030, end_year=2040, tc_id="TC_E1_01_02"),
    })
    assert windowed == []


def test_content_fraction_initial_stock_and_unknown_names_are_errors():
    parts = _parts("T02_Splitting_a_flow")
    errs = _messages(_targets(parts, {
        "WC_F_00_01": _row(), "P01_IS_material_quantity[UoM]": _row(), "Nonsense": _row(),
    }), "error")
    assert any("content fraction" in e for e in errs)
    assert any("initial stock" in e for e in errs)
    assert any("Nonsense" in e and "matches no parameter" in e for e in errs)


def test_dsm_and_fomp_names_the_logic_does_not_read():
    dsm = _parts("T04_Dynamic_Stock_Modelling")
    issues = _targets(dsm, {
        "P01_DSM_Lifetime_Shape_Cat_1": _row(min=1, max=2),
        "P01_DSM_Lifetime_Mean_Cat_9": _row(min=1, max=2),
        "P01_DSM_Lifetime_Average_Cat_1": _row(min=1, max=2),
    })
    assert any("does not use the Weibull" in m for m in _messages(issues, "warn"))
    errs = _messages(issues, "error")
    assert any("category 9 does not exist" in e for e in errs)
    assert any("'DSM_Lifetime_Average' is not a DSM parameter" in e for e in errs)

    fomp = _parts("T06_First_Order_Decay")
    errs = _messages(_targets(fomp, {
        "P01_decay_K1 (labile pool)": _row(min=0.1, max=0.2),
        "P01_decay_k1 (Labile pool)": _row(min=0.1, max=0.2),
    }), "error")
    assert len(errs) == 1 and "exact spelling" in errs[0]


def test_tutorial_mc_rows_pass_the_target_checks():
    for tutorial in ("T11_Monte_Carlo", "T12_Monte_Carlo_Process", "T30_MC_Scenarios"):
        parts = _parts(tutorial)
        import data_loader

        with contextlib.redirect_stdout(io.StringIO()):
            uparams = data_loader.load_uncertainty_definitions(parts["all_excel_data"])
        assert _messages(_targets(parts, uparams), "error") == [], tutorial


# ── FlowCap cap without an ID ────────────────────────────────────────────────


def test_flowcap_cap_without_id_is_registered_and_sampleable():
    parts = _parts("T09_FlowCap")
    assert "TC_Cap_01" in parts["mfa_system"].ParameterDict
    kw = dict(
        flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
        lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
    )
    args = (parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"])
    with contextlib.redirect_stdout(io.StringIO()):
        base, _, _ = solver.run_mfa_calculation(*args, **kw)
        half, _, _ = solver.run_mfa_calculation(*args, tc_updates={"TC_Cap_01": 50.0}, **kw)
    assert np.allclose(half.FlowDict["F_01_02"].Values[:, 0], 50.0)
    assert not np.allclose(base.FlowDict["F_01_02"].Values, half.FlowDict["F_01_02"].Values)


# ── Scenario engine ──────────────────────────────────────────────────────────


def test_apply_scenario_warns_on_a_computed_flow(capsys):
    from system_setup import apply_scenario

    parts = _parts("T02_Splitting_a_flow")
    mod = {"Parameter_Name": "F_01_02", "Parameter_Type": "Flow", "Operation": "multiply",
           "New_Value": 1.5}
    apply_scenario(parts["mfa_system"], {"S": [mod]}, "S")
    out = capsys.readouterr().out
    assert "WARNING" in out and "F_01_02" in out and "no effect" in out


# ── SystemDefiner ────────────────────────────────────────────────────────────


def test_r9_scenario_change_on_a_computed_flow_is_an_error():
    cfg = _cfg("T08_Scenarios")
    cfg.scenarios[0].modifications.append(
        ScenarioModification(parameter_name="F_01_02", operation="multiply", new_value=1.2)
    )
    errs = [i["message"] for i in check_config_consistency(cfg) if i["level"] == "error"]
    assert any("F_01_02" in e and "recomputes" in e for e in errs)


def test_systemdefiner_reports_the_mc_targets_like_the_engine():
    from systemdefiner.models.config_schema import McParameter

    cfg = _cfg("T05_Dynamic_TCs")
    cfg.mc_parameters = [
        McParameter(parameter_id="F_01_02", distribution="uniform", min=0.9, max=1.1),
        McParameter(parameter_id="TC_E1_01_02", distribution="uniform", min=0.2, max=0.6),
        McParameter(parameter_id="P01_IS_material_quantity[UoM]", distribution="uniform",
                    min=1, max=2),
    ]
    issues = check_config_consistency(cfg)
    errs = [i["message"] for i in issues if i["level"] == "error"]
    warns = [i["message"] for i in issues if i["level"] == "warn"]
    assert any("F_01_02" in e and "recomputes" in e for e in errs)
    assert any("initial stock" in e for e in errs)
    assert any("TC_E1_01_02" in w and "one constant" in w for w in warns)


def test_fomp_without_stock_is_a_health_warning():
    cfg = _cfg("T06_First_Order_Decay")
    assert not any("FOMP process has no stock" in i["message"] for i in _model_health(cfg))
    fomp = next(p for p in cfg.processes if p.logic.value == "FOMP")
    fomp.stock = StockConfig.no_stock
    assert any("FOMP process has no stock" in i["message"] for i in _model_health(cfg))
