# -*- coding: utf-8 -*-
"""T33_Transformer_Flow_Roles — the tutorial's own claims, asserted.

Closed form per year t (h = residue input, 0 → 100 Mg/yr over 2025–2125):

    inflow to Drying   WC = 30 + 0.1 h    DM = 70 + 0.9 h    C = 31.5 + 0.495 h
    vapour (pure {WC}, share 0.8)        WC = 0.8 WC_in, nothing else
    char   (normal)                      DM = 0.336 DM,  C = 0.4854 C
    gas    (pure {TC} + remainder)       C = DM = 0.5146 C
    rest   (all + remainder)             WC = 0.2 WC_in,  DM = 0.664 DM − 0.5146 C,  C = 0

Plus the integration around the engine: roles reach the solver from YAML,
the role-specific errors fire at setup, the SystemDefiner keeps role-free TC
rows as they were, and roles match hand-fitted coefficients exactly where those
are still right (constant composition).
"""
from __future__ import annotations

import copy
import io
import contextlib
import os
import sys

import numpy as np
import pytest
import yaml

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import data_loader  # noqa: E402
import golden_utils  # noqa: E402
from engine import mc_simulation, scenario_engine, solver  # noqa: E402
from engine.element_utils import find_children_exceeding_parent  # noqa: E402
from engine.flow_roles import FlowRoleError  # noqa: E402

YAML = os.path.join(
    _ROOT, "01_data", "01_input", "case_studies", "T33_Transformer_Flow_Roles", "config.yaml"
)
YEARS = np.arange(2025, 2126)
H = (YEARS - 2025).astype(float)  # residue input, Mg/yr
WC_IN, DM_IN, C_IN = 30 + 0.1 * H, 70 + 0.9 * H, 31.5 + 0.495 * H
Y, R = 0.336, 0.4854  # char DM yield, char carbon retention


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def _solve(yaml_path):
    parts = _quiet(golden_utils.build_case_study_yaml, yaml_path)
    mfa, _, info = _quiet(golden_utils.run_case_study_yaml, yaml_path)
    return parts, mfa, info


def _col(mfa, flow, element):
    return mfa.FlowDict[flow].Values[:, list(mfa.Elements).index(element)]


@pytest.fixture(scope="module")
def solved():
    return _solve(YAML)


def _variant(tmp_path, name, edit):
    data = yaml.safe_load(open(YAML, encoding="utf-8"))
    data = copy.deepcopy(data)
    data["name"] = name
    edit(data)
    path = tmp_path / name / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return str(path)


def _tc(data, flow_id):
    return next(t for t in data["transfer_coefficients"] if t["flow_id"] == flow_id)


def _regular_transformers(data):
    """Fixed per-element coefficients need the regular Transformer logic."""
    for p in data["processes"]:
        if p["logic"] == "Transformer_InflowCompositionBased":
            p["logic"] = "Transformer"


# ─── Closed form ─────────────────────────────────────────────────────────────


def test_inflow_composition_rises_as_described(solved):
    _, mfa, _ = solved
    inflow = mfa.FlowDict["F_00_01"].Values + mfa.FlowDict["F_06_01"].Values
    ratio = inflow[:, 3] / inflow[:, 2]
    assert ratio[0] == pytest.approx(0.45)
    assert ratio[-1] == pytest.approx(81 / 160)  # 0.50625


def test_every_flow_matches_the_closed_form(solved):
    _, mfa, info = solved
    assert info["converged"] and info["hierarchy_over_flow_years"] == 0
    expect = {
        ("F_01_05", "WC"): 0.8 * WC_IN,
        ("F_01_05", "DM"): 0 * H,
        ("F_01_05", "material"): 0.8 * WC_IN,
        ("F_02_03", "DM"): Y * DM_IN,
        ("F_02_03", "TC"): R * C_IN,
        ("F_02_03", "WC"): 0 * H,
        ("F_02_05", "TC"): (1 - R) * C_IN,
        ("F_02_05", "DM"): (1 - R) * C_IN,
        ("F_02_05", "WC"): 0 * H,
        ("F_02_04", "WC"): 0.2 * WC_IN,
        ("F_02_04", "DM"): (1 - Y) * DM_IN - (1 - R) * C_IN,
        ("F_02_04", "TC"): 0 * H,
    }
    for (flow, element), values in expect.items():
        np.testing.assert_allclose(
            _col(mfa, flow, element), values, rtol=1e-12, atol=1e-10, err_msg=f"{flow} {element}"
        )


def test_gas_is_pure_carbon_every_year_hand_coefficients_are_not(solved):
    _, mfa, _ = solved
    np.testing.assert_allclose(_col(mfa, "F_02_05", "DM"), _col(mfa, "F_02_05", "TC"), rtol=1e-14)
    hand_gas_dm = (1 - R) * 0.45 * DM_IN  # what 0.2316 × DM would give
    assert np.all((1 - R) * C_IN[1:] > hand_gas_dm[1:])


# ─── Scenario ────────────────────────────────────────────────────────────────


def test_scenario_gas_takes_what_the_char_no_longer_keeps(solved):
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
    hot = results["Hot pyrolysis"]
    np.testing.assert_allclose(_col(hot, "F_02_05", "TC"), 0.60 * C_IN, rtol=1e-12)
    np.testing.assert_allclose(_col(hot, "F_02_05", "DM"), 0.60 * C_IN, rtol=1e-12)
    np.testing.assert_allclose(
        _col(hot, "F_02_04", "DM"), 0.72 * DM_IN - 0.60 * C_IN, rtol=1e-12
    )


# ─── Monte Carlo ─────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def mc(solved):
    parts, _, _ = solved
    return _quiet(
        mc_simulation.run_mc_simulation,
        parts["mfa_system"], parts["all_excel_data"], parts["dsm_params"],
        parts["fomp_params"], parts["config_obj"], parts["process_logic_map"],
        parts["flow_tc_map"], lfg_params=parts["lfg_params"],
        bom_params=parts["bom_params"], flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
    )


def test_mc_never_puts_more_carbon_than_dry_matter_anywhere(mc):
    assert mc.attrs["mc_summary"]["n_hierarchy_over"] == 0
    assert (mc["hierarchy_over_flow_years"] == 0).all()
    assert (mc["role_redraws"] == 0).all()  # the char ranges never exceed the inflow


def test_mc_atmosphere_dry_matter_is_its_carbon_in_every_run(mc):
    # Dry matter reaches the atmosphere only through the pure-carbon gas.
    np.testing.assert_allclose(mc["S_5_DM"], mc["S_5_TC"], rtol=1e-12)
    np.testing.assert_allclose(mc["S_4_TC"], 0.0, atol=1e-8)


def test_mc_char_stock_follows_the_sampled_coefficients(mc):
    c_total, dm_total = C_IN.sum(), DM_IN.sum()
    np.testing.assert_allclose(mc["S_3_TC"], mc["TC_E4_02_03_sample"] * c_total, rtol=1e-12)
    np.testing.assert_allclose(mc["S_3_DM"], mc["TC_E3_02_03_sample"] * dm_total, rtol=1e-12)


def test_mc_draws_are_not_renormalised(mc):
    # A normal process would scale the char coefficients to sum to 1 with their
    # siblings; with roles the drawn value is used as drawn.
    assert mc["TC_E4_02_03_sample"].between(0.36, 0.52).all()
    assert mc["TC_E4_02_03_sample"].std() > 0.01


def test_infeasible_draws_are_redrawn_and_counted(solved):
    parts, _, _ = solved
    params = {
        "TC_E3_02_03": {"distribution": "uniform", "min": 0.5, "max": 1.5, "tc_id": "TC_E3_02_03"},
    }
    rng = np.random.default_rng(1)
    updates = {"TC_E3_02_03": 1.4}
    stats = {}
    mc_simulation._redraw_infeasible_role_tcs(
        updates, parts["mfa_system"], params, rng=rng, stats=stats
    )
    assert updates["TC_E3_02_03"] <= 1.0
    assert stats["role_redraws"][2] >= 1

    impossible = {"TC_E3_02_03": {"distribution": "uniform", "min": 1.1, "max": 1.5}}
    with pytest.raises(ValueError, match="Process 2 .* no draw"):
        mc_simulation._redraw_infeasible_role_tcs(
            {"TC_E3_02_03": 1.2}, parts["mfa_system"], impossible, rng=rng
        )


# ─── Equivalence with hand coefficients where those are right ───────────────


def _constant_composition(data):
    for entry in data["flow_data"]:
        if entry["flow_id"] == "F_00_06":
            entry["values"] = {"2025": 0.0, "2125": 0.0}


def test_roles_equal_exact_hand_coefficients_at_constant_composition(tmp_path):
    roles_path = _variant(tmp_path, "roles", _constant_composition)

    def hand(data):
        _constant_composition(data)
        _regular_transformers(data)
        c = 0.45
        _tc(data, "F_01_05").update(values={"WC": 0.8, "DM": 0.0, "TC": 0.0}, scope="all", pure_elements=[])
        _tc(data, "F_01_02").update(values={"WC": 0.2, "DM": 1.0, "TC": 1.0}, amount="share")
        _tc(data, "F_02_05").update(
            values={"WC": 0.0, "DM": (1 - R) * c, "TC": 1 - R}, scope="all", pure_elements=[], amount="share"
        )
        _tc(data, "F_02_04").update(
            values={"WC": 1.0, "DM": 1 - Y - (1 - R) * c, "TC": 0.0}, amount="share"
        )
    hand_path = _variant(tmp_path, "hand", hand)

    _, roles, _ = _solve(roles_path)
    _, handm, _ = _solve(hand_path)
    for fid in roles.FlowDict:
        np.testing.assert_allclose(
            roles.FlowDict[fid].Values, handm.FlowDict[fid].Values, rtol=1e-12, atol=1e-12,
            err_msg=fid,
        )


def test_hand_coefficients_break_once_the_composition_changes(tmp_path):
    def hand(data):
        next(p for p in data["processes"] if p["id"] == 2)["logic"] = "Transformer"
        _tc(data, "F_02_05").update(
            values={"WC": 0.0, "DM": (1 - R) * 0.45, "TC": 1 - R},
            scope="all", pure_elements=[], amount="share",
        )
        _tc(data, "F_02_04").update(
            values={"WC": 1.0, "DM": 1 - Y - (1 - R) * 0.45, "TC": 0.0}, amount="share"
        )
    data_path = _variant(tmp_path, "hand_varying", hand)
    parts = _quiet(golden_utils.build_case_study_yaml, data_path)
    parts["config_obj"].SOLVER_STRICT = False
    mfa, _, info = _quiet(
        solver.run_mfa_calculation,
        parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
        flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
    )
    over = find_children_exceeding_parent(mfa)
    assert info["hierarchy_over_flow_years"] > 0 and "DM" in over
    assert {row[0] for row in over["DM"]} == {"Pyrolysis gas carbon (to Atmosphere)"}


# ─── Setup errors ────────────────────────────────────────────────────────────


def test_roles_on_a_splitter_are_rejected(tmp_path):
    def splitter(data):
        next(p for p in data["processes"] if p["id"] == 2)["logic"] = "Splitter"
    with pytest.raises(FlowRoleError, match="which only the logic Transformer_InflowCompositionBased"):
        _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "split", splitter))


def test_roles_on_a_regular_transformer_are_rejected(tmp_path):
    def regular(data):
        next(p for p in data["processes"] if p["id"] == 2)["logic"] = "Transformer"
    with pytest.raises(FlowRoleError, match="Switch the process to Transformer_InflowCompositionBased"):
        _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "regular", regular))


def test_rule_based_logic_without_a_remainder_is_rejected(tmp_path):
    def plain(data):
        for t in data["transfer_coefficients"]:
            if t["process_id"] == 2:
                t.pop("scope", None); t.pop("pure_elements", None); t.pop("amount", None)
        _tc(data, "F_02_05")["values"] = {"WC": 0.0, "DM": 0.2, "TC": 0.5146}
        _tc(data, "F_02_04")["values"] = {"WC": 1.0, "DM": 0.464, "TC": 0.0}
    with pytest.raises(FlowRoleError, match="has no remainder outflow"):
        _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "plain", plain))


def test_remainder_flow_with_coefficients_is_rejected(tmp_path):
    def coeffs(data):
        _tc(data, "F_02_04")["values"] = {"WC": 1.0, "DM": 0.4, "TC": 0.0}
    with pytest.raises(FlowRoleError, match="remainder flow .* also has coefficients"):
        _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "rest_tc", coeffs))


def test_share_flow_missing_an_element_coefficient_is_rejected(tmp_path):
    def missing(data):
        _tc(data, "F_02_03")["values"] = {"DM": 0.336, "TC": 0.4854}
    with pytest.raises(FlowRoleError, match=r"missing \['WC'\]"):
        _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "no_wc", missing))


def test_overlapping_pure_flows_are_rejected(tmp_path):
    def overlap(data):
        _tc(data, "F_02_03").update(values={}, scope="pure", pure_elements=["DM"], amount="remainder")
    with pytest.raises(FlowRoleError, match="must not overlap"):
        _quiet(golden_utils.build_case_study_yaml, _variant(tmp_path, "overlap", overlap))


# ─── Data path ───────────────────────────────────────────────────────────────


def test_roles_sheet_from_yaml_round_trip():
    sheets = _quiet(data_loader.yaml_to_excel_dataframes, YAML)
    roles = data_loader.load_flow_roles(sheets)
    assert roles == {
        1: {
            "F_01_05": {"scope": "pure", "pure_elements": ["WC"], "amount": "share"},
            "F_01_02": {"scope": "all", "pure_elements": [], "amount": "remainder"},
        },
        2: {
            "F_02_05": {"scope": "pure", "pure_elements": ["TC"], "amount": "remainder"},
            "F_02_04": {"scope": "all", "pure_elements": [], "amount": "remainder"},
        },
    }
    assert data_loader.load_flow_roles({}) == {}


def test_save_keeps_role_free_rows_unchanged_and_roles_intact(tmp_path, monkeypatch):
    from systemdefiner import storage
    from systemdefiner.models.config_schema import CaseStudyConfig

    cfg = CaseStudyConfig(**yaml.safe_load(open(YAML, encoding="utf-8")))
    target = tmp_path / "saved.yaml"
    monkeypatch.setattr(storage, "_config_path", lambda name: target)
    storage.save_case_study(cfg)
    saved = {t["flow_id"]: t for t in yaml.safe_load(target.read_text(encoding="utf-8"))["transfer_coefficients"]}
    assert not {"scope", "pure_elements", "amount"} & set(saved["F_02_03"])
    assert saved["F_02_05"]["scope"] == "pure" and saved["F_02_05"]["pure_elements"] == ["TC"]
    assert saved["F_02_05"]["amount"] == "remainder" and saved["F_01_02"]["amount"] == "remainder"


def test_dynamic_normalisation_skips_role_processes():
    sheets = _quiet(data_loader.yaml_to_excel_dataframes, YAML)
    elements = ["material", "WC", "DM", "TC"]
    params = {}
    for name, value in (("TC_E3_02_03", np.full(3, 0.3)), ("TC_E3_02_09", np.full(3, 0.2))):
        params[name] = type("P", (), {"Values": value})()
    sheets["2_2_static_TCs"] = sheets["2_2_static_TCs"].copy()
    extra = sheets["2_2_static_TCs"].iloc[[0]].copy()
    extra.loc[:, "Flow_ID"] = "F_02_09"
    extra.loc[:, "E3_TC_ID"] = "TC_E3_02_09"
    sheets["2_2_static_TCs"] = __import__("pandas").concat([sheets["2_2_static_TCs"], extra])
    out = _quiet(data_loader.normalize_dynamic_tcs_by_process, params, sheets, elements)
    np.testing.assert_array_equal(out["TC_E3_02_03"].Values, np.full(3, 0.3))


def test_excel_import_keeps_the_roles():
    """Workbook sheets -> model_to_yaml -> editor objects: roles survive."""
    from systemdefiner.forms import _parse_tcs_from_yaml
    from systemdefiner.yaml_schema import model_to_yaml

    sheets = _quiet(data_loader.yaml_to_excel_dataframes, YAML)
    # The engine's config sheet uses internal column names; a workbook has
    # Setting_Name / Value, which is what model_to_yaml reads.
    sheets["0_Configuration"] = sheets["0_Configuration"].rename(
        columns={"_key": "Setting_Name", "_val": "Value"}
    )
    imported = _parse_tcs_from_yaml(_quiet(model_to_yaml, sheets)["transfer_coefficients"])
    by_flow = {t.flow_id: t for t in imported}
    assert (by_flow["F_02_05"].scope, by_flow["F_02_05"].pure_elements, by_flow["F_02_05"].amount) == (
        "pure", ["TC"], "remainder"
    )
    assert by_flow["F_02_04"].amount == "remainder" and by_flow["F_02_04"].values == {}
    assert (by_flow["F_01_05"].scope, by_flow["F_01_05"].values) == ("pure", {"WC": 0.8})
    assert (by_flow["F_02_03"].scope, by_flow["F_02_03"].amount) == ("all", "share")
