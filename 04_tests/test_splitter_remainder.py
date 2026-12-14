# -*- coding: utf-8 -*-
"""T34_Splitter_Remainder — the tutorial's own claims, asserted.

Closed form per year (inflow 100 Mg/yr: WC 20, DM 80, TC 36):

    recycling       share alpha = 0.60   -> every element x 0.60
    energy recovery share beta  = 0.15   -> every element x 0.15
    landfill        remainder = 1 - alpha - beta = 0.25 of every element

Plus what the logic is for: in Monte Carlo only alpha is drawn, the remainder
follows in every draw (mass closes, alpha keeps its distribution), and a draw
with shares above 1 is redrawn and counted.
"""
from __future__ import annotations

import contextlib
import copy
import io
import os
import sys
import warnings

import numpy as np
import pytest
import yaml

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import data_loader  # noqa: E402
import golden_utils  # noqa: E402
from engine import flow_roles, mc_simulation, scenario_engine  # noqa: E402
from engine.flow_roles import FlowRoleError  # noqa: E402

YAML = os.path.join(
    _ROOT, "01_data", "01_input", "case_studies", "T34_Splitter_Remainder", "config.yaml"
)
YEARS = np.arange(2025, 2076)
N_YEARS = len(YEARS)
IN = {"material": 100.0, "WC": 20.0, "DM": 80.0, "TC": 36.0}
ALPHA, BETA = 0.6, 0.15


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def _solve(path):
    parts = _quiet(golden_utils.build_case_study_yaml, path)
    mfa, _, info = _quiet(golden_utils.run_case_study_yaml, path)
    return parts, mfa, info


def _col(mfa, flow, element):
    return mfa.FlowDict[flow].Values[:, list(mfa.Elements).index(element)]


def _variant(tmp_path, name, edit):
    data = copy.deepcopy(yaml.safe_load(open(YAML, encoding="utf-8")))
    data["name"] = name
    edit(data)
    path = tmp_path / name / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return str(path)


def _tc(data, flow_id):
    return next(t for t in data["transfer_coefficients"] if t["flow_id"] == flow_id)


@pytest.fixture(scope="module")
def solved():
    return _solve(YAML)


# --- One name ----------------------------------------------------------------


def test_logic_name_is_spelled_consistently():
    """A rename is one constant (+ the schema enum value, pinned here)."""
    import system_setup
    from systemdefiner.models.config_schema import FLOW_ROLE_LOGICS, ProcessLogic

    name = flow_roles.SPLITTER_REMAINDER_LOGIC
    assert ProcessLogic.splitter_remainder.value == name
    assert name in system_setup._KNOWN_PROCESS_LOGICS
    assert name in flow_roles.ROLE_LOGICS
    assert ProcessLogic.splitter_remainder in FLOW_ROLE_LOGICS
    assert yaml.safe_load(open(YAML, encoding="utf-8"))["processes"][1]["logic"] == name


# --- Deterministic closed form -----------------------------------------------


def test_every_flow_matches_the_closed_form(solved):
    _, mfa, info = solved
    assert info["converged"]
    for element, total in IN.items():
        np.testing.assert_allclose(_col(mfa, "F_01_02", element), ALPHA * total, rtol=1e-12)
        np.testing.assert_allclose(_col(mfa, "F_01_03", element), BETA * total, rtol=1e-12)
        np.testing.assert_allclose(
            _col(mfa, "F_01_04", element), (1 - ALPHA - BETA) * total, rtol=1e-12,
            err_msg=element,
        )


def test_share_is_the_same_for_every_element(solved):
    _, mfa, _ = solved
    for flow, share in (("F_01_02", ALPHA), ("F_01_03", BETA), ("F_01_04", 1 - ALPHA - BETA)):
        ratios = {e: _col(mfa, flow, e)[0] / IN[e] for e in IN}
        assert all(r == pytest.approx(share, rel=1e-12) for r in ratios.values()), (flow, ratios)


def test_remainder_closes_the_balance_of_every_element(solved):
    _, mfa, _ = solved
    for element in IN:
        total = sum(_col(mfa, f, element) for f in ("F_01_02", "F_01_03", "F_01_04"))
        np.testing.assert_allclose(total, _col(mfa, "F_00_01", element), rtol=1e-12, atol=1e-12)


def test_single_share_plus_remainder_is_one_minus_alpha(tmp_path):
    def one_share(data):
        data["flows"] = [f for f in data["flows"] if f["id"] != "F_01_03"]
        data["transfer_coefficients"] = [
            t for t in data["transfer_coefficients"] if t["flow_id"] != "F_01_03"
        ]
        data["scenarios"] = []
        data["model"].update(run_scenario_analysis=False, run_monte_carlo=False)
        data["model"]["selected_scenarios"] = []
        data["mc_parameters"] = []

    _, mfa, _ = _solve(_variant(tmp_path, "one_share", one_share))
    for element, total in IN.items():
        np.testing.assert_allclose(_col(mfa, "F_01_04", element), (1 - ALPHA) * total, rtol=1e-12)


def test_time_varying_inflow_is_split_in_every_year(tmp_path):
    def varying(data):
        data["flow_data"][0]["values"] = {"2025": 100.0, "2075": 200.0}

    _, mfa, _ = _solve(_variant(tmp_path, "varying", varying))
    inflow = _col(mfa, "F_00_01", "material")
    np.testing.assert_allclose(_col(mfa, "F_01_04", "TC"), 0.25 * 0.36 * inflow, rtol=1e-12)


# --- Setup errors ------------------------------------------------------------


def test_shares_above_one_are_an_error_in_a_deterministic_run(tmp_path):
    def too_much(data):
        _tc(data, "F_01_02")["values"] = {"material": 0.9}

    with pytest.raises(FlowRoleError, match=r"Process 1, flow F_01_04, .*derived amount .* < 0"):
        _solve(_variant(tmp_path, "too_much", too_much))


def test_no_remainder_is_rejected_naming_the_process(tmp_path):
    def none(data):
        t = _tc(data, "F_01_04")
        t.pop("amount")
        t["values"] = {"material": 0.25}

    with pytest.raises(FlowRoleError, match=r"Process 1 \(Splitter_Remainder\) has no remainder"):
        _solve(_variant(tmp_path, "none", none))


def test_two_remainders_are_rejected(tmp_path):
    def two(data):
        _tc(data, "F_01_03").update(values={}, amount="remainder")

    with pytest.raises(FlowRoleError, match=r"Process 1: .* exactly one remainder .* \(found 2\)"):
        _solve(_variant(tmp_path, "two", two))


def test_pure_flow_is_rejected(tmp_path):
    def pure(data):
        _tc(data, "F_01_03").update(scope="pure", pure_elements=["TC"])

    with pytest.raises(FlowRoleError, match=r"Process 1 .*'pure'"):
        _solve(_variant(tmp_path, "pure", pure))


def test_remainder_with_a_coefficient_is_rejected(tmp_path):
    def coeff(data):
        _tc(data, "F_01_04")["values"] = {"material": 0.25}

    with pytest.raises(FlowRoleError, match=r"Process 1, flow F_01_04: the remainder flow"):
        _solve(_variant(tmp_path, "coeff", coeff))


def test_share_without_a_coefficient_is_rejected(tmp_path):
    def missing(data):
        _tc(data, "F_01_03")["values"] = {}

    with pytest.raises(FlowRoleError, match=r"Process 1, flow F_01_03: a share flow"):
        _solve(_variant(tmp_path, "missing", missing))


def test_roles_on_a_plain_splitter_are_rejected(tmp_path):
    def plain(data):
        next(p for p in data["processes"] if p["id"] == 1)["logic"] = "Splitter"

    with pytest.raises(FlowRoleError, match="or Splitter_Remainder\) has"):
        _solve(_variant(tmp_path, "plain", plain))


# --- Scenario ----------------------------------------------------------------


def test_scenario_on_a_share_moves_the_remainder(solved):
    parts, _, _ = solved
    results, _ = _quiet(
        scenario_engine.run_scenario_analysis,
        parts["config_obj"], parts["mfa_system"], parts["all_excel_data"],
        parts["dsm_params"], parts["fomp_params"], parts["flow_tc_map"],
        parts["process_logic_map"],
        lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
    )
    high = results["High recycling"]
    for element, total in IN.items():
        np.testing.assert_allclose(_col(high, "F_01_02", element), 0.8 * total, rtol=1e-12)
        np.testing.assert_allclose(_col(high, "F_01_04", element), 0.05 * total, rtol=1e-12)


def test_remainder_is_not_addressable_in_the_scenario_catalog():
    from systemdefiner.models.config_schema import CaseStudyConfig
    from systemdefiner.scenario_params import _build_scenario_params

    cfg = CaseStudyConfig(**yaml.safe_load(open(YAML, encoding="utf-8")))
    names = {p["name"] for p in _build_scenario_params(cfg) if p["type"] == "TC"}
    assert names == {"TC_E1_01_02", "TC_E1_01_03"}  # no TC_E1_01_04


# --- Monte Carlo -------------------------------------------------------------


def _run_mc(parts):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = _quiet(
            mc_simulation.run_mc_simulation,
            parts["mfa_system"], parts["all_excel_data"], parts["dsm_params"],
            parts["fomp_params"], parts["config_obj"], parts["process_logic_map"],
            parts["flow_tc_map"], lfg_params=parts["lfg_params"],
            bom_params=parts["bom_params"], flow_cap_params=parts["flow_cap_params"],
            substitution_params=parts["substitution_params"],
        )
    return result, caught


@pytest.fixture(scope="module")
def mc(solved):
    parts, _, _ = solved
    return _run_mc(parts)


def test_mc_runs_without_coverage_or_normalisation_warnings(mc):
    result, caught = mc
    assert result.attrs["mc_summary"]["n_failed"] == 0
    bad = [
        str(w.message) for w in caught
        if "normalize_tc_updates" in str(w.message) or "covers" in str(w.message)
    ]
    assert not bad


def test_mc_drawn_share_keeps_its_distribution_exactly(mc):
    result, _ = mc
    alpha = result["TC_E1_01_02_sample"]
    assert alpha.between(0.5, 0.7).all()
    assert alpha.std() > 0.02  # actually drawn, not pinned
    # The sibling share is never touched or rescaled.
    assert "TC_E1_01_03_sample" not in result.columns or (
        result["TC_E1_01_03_sample"] == BETA
    ).all()


def test_mc_remainder_follows_every_draw_and_mass_closes(mc):
    result, _ = mc
    alpha = result["TC_E1_01_02_sample"].to_numpy()
    total = IN["material"] * N_YEARS
    np.testing.assert_allclose(result["S_2_material"], alpha * total, rtol=1e-12)
    np.testing.assert_allclose(result["S_4_material"], (1 - alpha - BETA) * total, rtol=1e-12)
    for element in ("WC", "DM", "TC"):
        np.testing.assert_allclose(
            result[f"S_4_{element}"], (1 - alpha - BETA) * IN[element] * N_YEARS, rtol=1e-12
        )
    closing = result["S_2_material"] + result["S_3_material"] + result["S_4_material"]
    np.testing.assert_allclose(closing, total, rtol=1e-12)
    assert (result["role_redraws"] == 0).all()


def test_mc_share_sum_above_one_is_redrawn_and_counted(tmp_path):
    def wide(data):
        data["mc_parameters"][0].update(distribution="uniform", min=0.5, max=1.0)
        data["mc_parameters"][0].pop("mode", None)

    parts = _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "wide", wide))
    result, _ = _run_mc(parts)
    alpha = result["TC_E1_01_02_sample"]
    assert result.attrs["mc_summary"]["n_failed"] == 0
    assert (alpha <= 1 - BETA + 1e-12).all()  # remainder never negative
    assert result.attrs["mc_summary"]["n_role_redraws"] > 0
    assert (result["S_4_material"] >= -1e-9).all()


def _windowed(data):
    """beta 0.35 up to 2049, 0.15 from 2050; alpha drawn U(0.5, 0.8) only 2050-2075."""
    next(p for p in data["processes"] if p["id"] == 1)["tc_config"] = "Dynamic"
    alpha = _tc(data, "F_01_02")   # a window needs a time series to mask
    alpha.update(tc_type="dynamic", values={}, time_series=[
        {"year": 2025, "values": {"material": ALPHA}}, {"year": 2075, "values": {"material": ALPHA}}])
    beta = _tc(data, "F_01_03")
    beta.update(tc_type="dynamic", values={}, time_series=[
        {"year": 2025, "values": {"material": 0.35}}, {"year": 2049, "values": {"material": 0.35}},
        {"year": 2050, "values": {"material": BETA}}, {"year": 2075, "values": {"material": BETA}}])
    data["mc_parameters"][0].update(distribution="uniform", min=0.5, max=0.8,
                                    start_year=2050, end_year=2075)
    data["mc_parameters"][0].pop("mode", None)


def test_windowed_draw_is_checked_only_in_its_window(tmp_path):
    """A draw is feasible when the shares leave room in the years it applies to.

    Before 2050 alpha + beta would exceed 1 for any alpha > 0.65, but alpha is
    drawn only for 2050-2075, where beta is 0.15. Checking every year rejected
    every alpha above 0.65 and trimmed the distribution (12.12.2026).
    """
    parts = _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "windowed", _windowed))
    result, _ = _run_mc(parts)
    alpha = result["TC_E1_01_02_sample"]
    assert result.attrs["mc_summary"]["n_failed"] == 0
    assert (result["role_redraws"] == 0).all()
    assert alpha.max() > 0.7  # the upper part of U(0.5, 0.8) survives
    assert (result["S_4_material"] >= -1e-9).all()


def test_windowed_draw_infeasible_in_its_window_is_still_redrawn(solved):
    parts, _, _ = solved
    defn = {"TC_E1_01_02": {"distribution": "uniform", "min": 0.5, "max": 0.84,
                            "start_year": 2030, "end_year": 2040}}
    updates = {"TC_E1_01_02": 0.9}   # 0.9 + 0.15 > 1 inside the window
    stats = {}
    mc_simulation._redraw_infeasible_role_tcs(
        updates, parts["mfa_system"], defn, rng=np.random.default_rng(3), stats=stats)
    assert updates["TC_E1_01_02"] <= 0.85
    assert stats["role_redraws"][1] >= 1


def test_redraw_gives_up_when_no_draw_leaves_room(solved):
    parts, _, _ = solved
    impossible = {"TC_E1_01_02": {"distribution": "uniform", "min": 0.9, "max": 1.0}}
    with pytest.raises(ValueError, match="Process 1 .* no draw"):
        mc_simulation._redraw_infeasible_role_tcs(
            {"TC_E1_01_02": 0.95}, parts["mfa_system"], impossible,
            rng=np.random.default_rng(1),
        )


def test_role_process_is_not_normalised(solved):
    parts, _, _ = solved
    updates = {"TC_E1_01_02": 0.7, "TC_E1_01_03": 0.2}
    mc_simulation.normalize_tc_updates(updates, parts["mfa_system"])
    assert updates == {"TC_E1_01_02": 0.7, "TC_E1_01_03": 0.2}


def test_consistency_reports_no_mc_coverage_gap():
    from systemdefiner.consistency import mc_parameter_issues
    from systemdefiner.models.config_schema import CaseStudyConfig

    cfg = CaseStudyConfig(**yaml.safe_load(open(YAML, encoding="utf-8")))
    assert not [i for i in mc_parameter_issues(cfg) if "TC_E1_01" in str(i)]


# --- Data path ---------------------------------------------------------------


def test_roles_sheet_from_yaml():
    roles = data_loader.load_flow_roles(_quiet(data_loader.yaml_to_excel_dataframes, YAML))
    assert roles == {1: {"F_01_04": {"scope": "all", "pure_elements": [], "amount": "remainder"}}}


def test_excel_import_keeps_the_remainder():
    """Workbook sheets -> model_to_yaml -> editor objects: shares and remainder survive."""
    from systemdefiner.forms import _parse_tcs_from_yaml
    from systemdefiner.yaml_schema import model_to_yaml

    sheets = _quiet(data_loader.yaml_to_excel_dataframes, YAML)
    sheets["0_Configuration"] = sheets["0_Configuration"].rename(
        columns={"_key": "Setting_Name", "_val": "Value"}
    )
    imported = {
        t.flow_id: t
        for t in _parse_tcs_from_yaml(_quiet(model_to_yaml, sheets)["transfer_coefficients"])
    }
    assert imported["F_01_04"].amount == "remainder" and imported["F_01_04"].values == {}
    assert imported["F_01_02"].values == {"material": ALPHA}
    assert imported["F_01_02"].amount == "share"
    assert imported["F_01_03"].values == {"material": BETA}


def test_save_roundtrip_keeps_shares_and_remainder(tmp_path, monkeypatch):
    from systemdefiner import storage
    from systemdefiner.models.config_schema import CaseStudyConfig

    cfg = CaseStudyConfig(**yaml.safe_load(open(YAML, encoding="utf-8")))
    target = tmp_path / "saved.yaml"
    monkeypatch.setattr(storage, "_config_path", lambda name: target)
    storage.save_case_study(cfg)
    saved = {
        t["flow_id"]: t
        for t in yaml.safe_load(target.read_text(encoding="utf-8"))["transfer_coefficients"]
    }
    assert saved["F_01_04"]["amount"] == "remainder"
    assert "amount" not in saved["F_01_02"] and saved["F_01_02"]["values"] == {"material": ALPHA}


# --- Dynamic shares ------------------------------------------------------------


def test_dynamic_share_moves_the_remainder_every_year(tmp_path):
    def dynamic(data):
        next(p for p in data["processes"] if p["id"] == 1)["tc_config"] = "Dynamic"
        for t in data["transfer_coefficients"]:
            t["tc_type"] = "dynamic"
            if t["flow_id"] == "F_01_02":
                t.update(values={}, time_series=[
                    {"year": 2025, "values": {"material": 0.5}},
                    {"year": 2075, "values": {"material": 0.7}},
                ])
            elif t["flow_id"] == "F_01_03":
                t.update(values={}, time_series=[
                    {"year": 2025, "values": {"material": BETA}},
                    {"year": 2075, "values": {"material": BETA}},
                ])

    _, mfa, _ = _solve(_variant(tmp_path, "dyn", dynamic))
    alpha = np.linspace(0.5, 0.7, N_YEARS)
    np.testing.assert_allclose(_col(mfa, "F_01_02", "material"), 100 * alpha, rtol=1e-12)
    np.testing.assert_allclose(_col(mfa, "F_01_04", "material"), 100 * (1 - alpha - BETA), rtol=1e-12)
    np.testing.assert_allclose(_col(mfa, "F_01_04", "TC"), 36 * (1 - alpha - BETA), rtol=1e-12)


def test_paired_role_redraw_does_not_depend_on_the_system(tmp_path):
    """Paired mode: the Σ > 1 redraw of a role group is keyed per group.

    Same iteration, same seed, two system keys: the redrawn share must be the
    same. Until 2026-10-20 the redraw stream was keyed per system, so every
    redrawn iteration differed between baseline and scenario.
    """
    def wide(data):
        data["mc_parameters"][0].update(distribution="uniform", min=0.5, max=1.0)
        data["mc_parameters"][0].pop("mode", None)

    parts = _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "wide", wide))
    defs = data_loader.load_uncertainty_definitions(parts["all_excel_data"])
    redrawn = 0
    for it in range(1, 41):
        values = {}
        for key in ("baseline", "SomeScenario"):
            row = _quiet(
                mc_simulation._run_single_mc_iteration,
                it, parts["mfa_system"], defs, parts["dsm_params"],
                parts["fomp_params"], parts["config_obj"], parts["flow_tc_map"],
                parts["process_logic_map"], paired_seed=42, system_key=key,
            )
            values[key] = row["TC_E1_01_02_sample"]
            redrawn += row["role_redraws"] if key == "baseline" else 0
        assert values["baseline"] == values["SomeScenario"], f"iteration {it}"
    assert redrawn > 0, "the test must exercise the redraw path"
