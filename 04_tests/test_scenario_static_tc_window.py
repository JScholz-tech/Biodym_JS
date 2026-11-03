"""A windowed scenario TC on a static process stops the run.

Found 2026-11-03 in Cascading_R1_261103: "Pathway Stop 2075" rewrote the
Splitter TCs of P3 from 2075, but P3 had ``tc_config: Static``. A static TC is
one value for the whole run, so ``apply_scenario`` wrote the new value for
every year and the scenario differed from the baseline from 2025. The engine
only printed a warning (SystemDefiner R8 reported it, if the health report
was opened). ``apply_scenario`` now raises; on a dynamic TC the window is
honoured as before.
"""
import contextlib
import io
from pathlib import Path

import numpy as np
import pytest

import golden_utils as gu
import system_setup
from engine import solver

CASES = Path(__file__).resolve().parents[1] / "01_data" / "01_input" / "case_studies"

# T02: static Splitter P1 sends 30 % of 100 Mg/yr to P2 (F_01_02), 70 % to P3.
STOP_FROM_2075 = {
    "Stop": [
        {"Parameter_Name": "TC_E1_01_02", "Parameter_Type": "TC",
         "Operation": "replace", "New_Value": 0.0,
         "start_year": 2075, "end_year": 2125},
        {"Parameter_Name": "TC_E1_01_03", "Parameter_Type": "TC",
         "Operation": "replace", "New_Value": 1.0,
         "start_year": 2075, "end_year": 2125},
    ]
}


def _parts():
    with contextlib.redirect_stdout(io.StringIO()):
        return gu.build_case_study_yaml(
            CASES / "T02_Splitting_a_flow" / "config.yaml"
        )


def _solve_scenario(parts):
    with contextlib.redirect_stdout(io.StringIO()):
        mfa, *_ = system_setup.apply_scenario(
            parts["mfa_system"], STOP_FROM_2075, "Stop",
            dsm_params=parts["dsm_params"], fomp_params=parts["fomp_params"],
        )
        solved, _, _ = solver.run_mfa_calculation(
            mfa, parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
            flow_tc_map=parts["flow_tc_map"],
            process_logic_map=parts["process_logic_map"],
        )
    return solved


def test_windowed_tc_on_a_static_process_is_rejected():
    parts = _parts()
    assert not isinstance(
        parts["mfa_system"].ParameterDict["TC_E1_01_02"].Values, np.ndarray
    )
    with pytest.raises(ValueError) as err:
        _solve_scenario(parts)
    msg = str(err.value)
    assert "Scenario 'Stop'" in msg and "2 modification(s)" in msg
    assert "'TC_E1_01_02' is static" in msg and "2075–2125" in msg
    assert "switch the process to dynamic TCs" in msg


def test_windowed_tc_on_a_dynamic_process_applies_from_the_start_year():
    """The workaround from the study: the same TCs as a constant series."""
    parts = _parts()
    params = parts["mfa_system"].ParameterDict
    n_years = len(parts["mfa_system"].IndexTable.Classification["Time"].Items)
    for name in ("TC_E1_01_02", "TC_E1_01_03"):
        params[name].Values = np.full(n_years, float(params[name].Values))

    flow = _solve_scenario(parts).FlowDict["F_01_02"].Values[:, 0]
    years = np.array(parts["mfa_system"].IndexTable.Classification["Time"].Items)
    assert np.allclose(flow[years < 2075], 30.0)
    assert np.allclose(flow[years >= 2075], 0.0)


def test_unwindowed_tc_on_a_static_process_still_applies():
    parts = _parts()
    defs = {"Stop": [dict(m, start_year=None, end_year=None)
                     for m in STOP_FROM_2075["Stop"]]}
    with contextlib.redirect_stdout(io.StringIO()):
        mfa, *_ = system_setup.apply_scenario(
            parts["mfa_system"], defs, "Stop",
            dsm_params=parts["dsm_params"], fomp_params=parts["fomp_params"],
        )
    assert mfa.ParameterDict["TC_E1_01_02"].Values == 0.0
    assert mfa.ParameterDict["TC_E1_01_03"].Values == 1.0
