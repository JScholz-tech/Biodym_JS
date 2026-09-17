# -*- coding: utf-8 -*-
"""Opt-in Monte Carlo flow recording (``mc_record_flows``).

Without the flag, an MC run records parameter samples, stocks and the mass
balance — never a flow. Every key figure built from *internal* flows (cascade
factor, resource efficiency, material quotas) therefore had no uncertainty
band at all: stocks cannot carry them, not even boundary stocks.

The flag is off by default, so the golden references must stay byte-identical;
``test_golden_regression`` asserts set equality over all result keys and would
fail on a single stray ``Q_`` column.
"""

import os

import numpy as np
import pandas as pd
import pytest

import config
from engine import scenario_engine
from engine.mc_simulation import (
    _record_flow_results,
    _resolve_mc_record_flows,
    run_mc_simulation,
)
from golden_utils import build_case_study_yaml, run_case_study_yaml

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TESTS_DIR)
CASE_STUDIES_DIR = os.path.join(_PROJECT_ROOT, "01_data", "01_input", "case_studies")

# T11 is the smallest study that actually samples anything. T01 has no
# uncertainty parameters, so run_mc_simulation() returns None there.
T11_YAML = os.path.join(CASE_STUDIES_DIR, "T11_Monte_Carlo", "config.yaml")
T30_YAML = os.path.join(CASE_STUDIES_DIR, "T30_MC_Scenarios", "config.yaml")


# --------------------------------------------------------------------------
# Flag resolution
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value",
    [True, 1, "true", "TRUE", "True", "yes", "on", "1", 1.0],
)
def test_record_flows_flag_accepts_truthy_spellings(value):
    cfg = type("C", (), {"MC_RECORD_FLOWS": value})()
    assert _resolve_mc_record_flows(cfg) is True


@pytest.mark.parametrize(
    "value",
    [False, 0, "false", "FALSE", "no", "off", "0", "", "   ", None, float("nan")],
)
def test_record_flows_flag_rejects_falsy_spellings(value):
    """An Excel configuration sheet hands over strings: bool("FALSE") is True,
    which would silently switch recording on for every Excel study."""
    cfg = type("C", (), {"MC_RECORD_FLOWS": value})()
    assert _resolve_mc_record_flows(cfg) is False


def test_record_flows_flag_defaults_to_off_when_attribute_is_absent():
    assert _resolve_mc_record_flows(type("C", (), {})()) is False


def test_record_flows_flag_survives_garbage():
    cfg = type("C", (), {"MC_RECORD_FLOWS": "vielleicht"})()
    assert _resolve_mc_record_flows(cfg) is False


# --------------------------------------------------------------------------
# The recording helper itself — deterministic, no sampling involved
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def solved_t11():
    mfa_system, _, _ = run_case_study_yaml(T11_YAML)
    return mfa_system


@pytest.fixture(scope="module")
def recorded_t11(solved_t11):
    row = {}
    _record_flow_results(row, solved_t11)
    return row


def test_helper_records_one_column_pair_per_flow_and_element(solved_t11, recorded_t11):
    expected = {
        f"Q_{flow_id}_{element}"
        for flow_id in solved_t11.FlowDict
        for element in solved_t11.Elements
    }
    assert {c for c in recorded_t11 if not c.endswith("_timeseries")} == expected
    assert {c for c in recorded_t11 if c.endswith("_timeseries")} == {
        f"{c}_timeseries" for c in expected
    }


def test_helper_records_the_final_year_value(solved_t11, recorded_t11):
    for flow_id, flow in solved_t11.FlowDict.items():
        for i_elem, element in enumerate(solved_t11.Elements):
            assert recorded_t11[f"Q_{flow_id}_{element}"] == pytest.approx(
                flow.Values[-1, i_elem]
            )


def test_helper_records_the_full_series(solved_t11, recorded_t11):
    n_years = len(solved_t11.IndexTable.Classification["Time"].Items)
    for flow_id, flow in solved_t11.FlowDict.items():
        for i_elem, element in enumerate(solved_t11.Elements):
            series = recorded_t11[f"Q_{flow_id}_{element}_timeseries"]
            assert isinstance(series, list)
            assert len(series) == n_years
            assert series == pytest.approx(list(flow.Values[:, i_elem]))


def test_helper_skips_a_flow_without_values(solved_t11):
    """Not every flow object carries an array; an unsolved one must be skipped
    rather than crash the iteration that was supposed to record it."""
    class _Empty:
        Values = None

    system = type(
        "S",
        (),
        {
            "FlowDict": dict(solved_t11.FlowDict, F_empty=_Empty()),
            "Elements": solved_t11.Elements,
        },
    )()
    row = {}
    _record_flow_results(row, system)
    assert not any(c.startswith("Q_F_empty") for c in row)
    assert any(c.startswith("Q_F_") for c in row)


def test_recorded_boundary_inflow_matches_the_mass_balance_input(solved_t11):
    """``mb_input_<e>`` is the all-years sum of every outflow leaving a boundary
    process. Summing the recorded series of those flows must reproduce it —
    the cross-check that the recorded numbers are the same ones the mass
    balance is computed from."""
    parts = build_case_study_yaml(T11_YAML)
    config_obj = parts["config_obj"]
    config_obj.MC_ITERATIONS = 1
    config_obj.MC_RECORD_FLOWS = True

    results = run_mc_simulation(
        parts["mfa_system"],
        parts["all_excel_data"],
        parts["dsm_params"],
        parts["fomp_params"],
        config_obj,
        parts["process_logic_map"],
        parts["flow_tc_map"],
    )

    from engine.mc_simulation import BOUNDARY_PROCESS_LOGICS

    boundary = {
        pid
        for pid, logic in parts["process_logic_map"].items()
        if logic in BOUNDARY_PROCESS_LOGICS
    }
    boundary_flows = [
        flow_id
        for flow_id, flow in parts["mfa_system"].FlowDict.items()
        if flow.P_Start in boundary
    ]
    assert boundary_flows, "fixture carries no boundary outflow to check against"

    row = results.iloc[0]
    for element in parts["mfa_system"].Elements:
        recorded = sum(
            float(np.sum(row[f"Q_{flow_id}_{element}_timeseries"]))
            for flow_id in boundary_flows
        )
        assert recorded == pytest.approx(row[f"mb_input_{element}"], rel=1e-9)


# --------------------------------------------------------------------------
# Wiring into the batch runner
# --------------------------------------------------------------------------

def _run_t11(record_flows, iterations=3):
    parts = build_case_study_yaml(T11_YAML)
    config_obj = parts["config_obj"]
    config_obj.MC_ITERATIONS = iterations
    config_obj.MC_SEED = 42
    if record_flows is not None:
        config_obj.MC_RECORD_FLOWS = record_flows
    return run_mc_simulation(
        parts["mfa_system"],
        parts["all_excel_data"],
        parts["dsm_params"],
        parts["fomp_params"],
        config_obj,
        parts["process_logic_map"],
        parts["flow_tc_map"],
    )


@pytest.fixture(scope="module")
def t11_off():
    return _run_t11(None)


@pytest.fixture(scope="module")
def t11_on():
    return _run_t11(True)


def test_flag_off_records_no_flow_column(t11_off):
    assert not [c for c in t11_off.columns if c.startswith("Q_")]
    assert t11_off.attrs["mc_summary"]["flows_recorded"] is False


def test_flag_on_records_flow_columns(t11_on):
    assert [c for c in t11_on.columns if c.startswith("Q_")]
    assert t11_on.attrs["mc_summary"]["flows_recorded"] is True


def test_recording_does_not_disturb_the_random_stream(t11_off, t11_on):
    """Recording reads the solved system and draws nothing. If it ever consumed
    a random number, every sample downstream would shift and the flag would
    quietly change the results it was meant to observe."""
    shared = [c for c in t11_off.columns if c in t11_on.columns]
    assert [c for c in shared if c.endswith("_sample")], "no draw was recorded"
    for col in shared:
        if col.endswith("_timeseries"):
            continue
        pd.testing.assert_series_equal(
            t11_off[col], t11_on[col], check_names=False, obj=col
        )


def test_recorded_value_matches_the_stock_style_column_layout(t11_on):
    """Same shape as the stock columns (scalar + list), so a band plot can reuse
    the stock code path."""
    scalar_cols = [
        c for c in t11_on.columns if c.startswith("Q_") and not c.endswith("_timeseries")
    ]
    for col in scalar_cols:
        assert f"{col}_timeseries" in t11_on.columns
        assert np.isscalar(t11_on[col].iloc[0])
        assert isinstance(t11_on[f"{col}_timeseries"].iloc[0], list)


# --------------------------------------------------------------------------
# Paired scenario x MC path
# --------------------------------------------------------------------------

def test_paired_runner_records_flows_for_every_system():
    """The paired runner calls _run_single_mc_iteration directly, so it inherits
    recording. Column sets may differ per system (a scenario may add a flow),
    hence presence per system rather than equality."""
    parts = build_case_study_yaml(T30_YAML)
    config_obj = parts["config_obj"]
    config_obj.MC_ITERATIONS = 2
    config_obj.MC_RECORD_FLOWS = True

    paired = scenario_engine.run_paired_mc_analysis(
        config_obj,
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
        scenario_definitions=parts.get("scenario_definitions"),
    )

    assert paired, "T30 is expected to carry scenarios with run_mc"
    for system, df in paired.items():
        assert [c for c in df.columns if c.startswith("Q_")], system
        assert df.attrs["mc_summary"]["flows_recorded"] is True


# --------------------------------------------------------------------------
# The setting travels from the study config into the engine
# --------------------------------------------------------------------------

def _write_yaml(tmp_path, model_extra=None):
    lines = [
        "schema_version: '1.0'",
        "name: record_flows_test",
        "model:",
        "  start_year: 2025",
        "  end_year: 2030",
        "  elements: [material, WC, DM, TC]",
        "  unit_of_measurement: Mg",
        "  run_monte_carlo: true",
        "  mc_iterations: 50",
    ]
    for key, value in (model_extra or {}).items():
        lines.append(f"  {key}: {value}")
    lines += ["processes: []", "flows: []", ""]
    path = tmp_path / "config.yaml"
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


def test_yaml_without_the_key_keeps_recording_off(tmp_path):
    cfg = config.load_config_from_yaml(_write_yaml(tmp_path))
    assert _resolve_mc_record_flows(cfg) is False


def test_yaml_flag_reaches_the_engine(tmp_path):
    cfg = config.load_config_from_yaml(_write_yaml(tmp_path, {"mc_record_flows": "true"}))
    assert _resolve_mc_record_flows(cfg) is True


def test_excel_style_string_value_is_parsed_not_cast(tmp_path):
    """load_configuration() builds the config object from the sheet alone, so
    the value arrives as whatever Excel stored — "FALSE" included."""
    cfg = config.create_config_object({"MC_Record_Flows": "FALSE"})
    assert _resolve_mc_record_flows(cfg) is False
    cfg = config.create_config_object({"MC_Record_Flows": "TRUE"})
    assert _resolve_mc_record_flows(cfg) is True


def test_default_config_carries_the_switch():
    assert config.get_default_config()["MC_Record_Flows"] is False
