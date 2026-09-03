# -*- coding: utf-8 -*-
"""Parity across the three scenario-modification flattening sites.

A scenario modification is flattened into plain records in three places, each
of which used to hardcode its own field list:

1. ``load_scenario_definitions``           — Excel ``5_1_Scenario_Manager``
2. ``load_scenario_definitions_from_yaml`` — YAML read directly
3. ``yaml_to_excel_dataframes``            — YAML rendered into Excel frames

A field added to the schema but missed at one site is dropped **silently**: the
scenario still runs, the new behaviour just never activates, and nothing
raises. That is the failure recorded in ``dashboard_yaml_fomp_key_mismatch_bug``
— and until now nothing in the suite exercised the scenario path at all, which
is why it could recur here.

These tests assert on the *field set*, not only on values, so the next field
added to a scenario modification fails loudly at whichever site forgets it.
"""
from __future__ import annotations

import os
import sys

import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import data_loader  # noqa: E402
from data_loader import (  # noqa: E402
    SCENARIO_EXTRA_COLUMNS,
    SCENARIO_UNCERTAINTY_COLUMNS,
    load_scenario_definitions,
    load_scenario_definitions_from_yaml,
    scenario_run_mc_from_records,
    scenario_uncertainty_from_record,
    yaml_to_excel_dataframes,
)

# Core record keys every site must emit, beyond SCENARIO_EXTRA_COLUMNS.
_CORE = {"Parameter_Name", "Operation", "New_Value", "start_year", "end_year"}


def _study() -> dict:
    """A YAML study whose scenario exercises every new field at once."""
    return {
        "name": "parity",
        "model": {
            "start_year": 2020,
            "end_year": 2050,
            "elements": ["material"],
            "run_scenario_analysis": True,
        },
        "processes": [
            {"id": 0, "name": "Source", "logic": "Input"},
            {"id": 1, "name": "Split", "logic": "Splitter", "tc_config": "Static"},
            {"id": 2, "name": "A", "logic": "Pass-through"},
            {"id": 3, "name": "B", "logic": "Pass-through"},
        ],
        "flows": [
            {"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1},
            {"id": "F_01_02", "name": "a", "from_process": 1, "to_process": 2},
            {"id": "F_01_03", "name": "b", "from_process": 1, "to_process": 3},
        ],
        "transfer_coefficients": [
            {"process_id": 1, "flow_id": "F_01_02", "values": {"material": 0.6}},
            {"process_id": 1, "flow_id": "F_01_03", "values": {"material": 0.4}},
        ],
        "flow_data": [{"flow_id": "F_00_01", "values": {2020: 100.0}}],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {"material": 1.0}}],
        "scenarios": [
            {
                "name": "Lever",
                "run_mc": True,
                "modifications": [
                    {
                        "parameter_name": "TC_E1_01_02",
                        "parameter_type": "TC",
                        "operation": "replace",
                        "new_value": 0.8,
                        "start_year": 2030,
                        "end_year": 2040,
                        "uncertainty": {
                            "distribution": "normal",
                            "mean": 0.8,
                            "std": 0.05,
                            "group": "recovery",
                        },
                    },
                    {
                        "parameter_name": "TC_E1_01_03",
                        "parameter_type": "TC",
                        "operation": "replace",
                        "new_value": 0.2,
                        "start_year": 2030,
                        "end_year": 2040,
                    },
                ],
            }
        ],
        "mc_parameters": [],
    }


def _write(tmp_path, study, name="config.yaml") -> str:
    import yaml

    p = tmp_path / name
    p.write_text(yaml.safe_dump(study), encoding="utf-8")
    return str(p)


def _records_via_yaml(tmp_path, study):
    return load_scenario_definitions_from_yaml(_write(tmp_path, study))


def _records_via_excel(tmp_path, study):
    """Both loaders take a YAML path, so the bridge is exercised end to end."""
    return load_scenario_definitions(yaml_to_excel_dataframes(_write(tmp_path, study)))


# ── the two paths must agree ─────────────────────────────────────────────────

def test_both_paths_emit_the_same_field_set(tmp_path):
    """Field-set equality, so a field added at one site and missed at the other
    fails here instead of silently vanishing at runtime."""
    direct = _records_via_yaml(tmp_path, _study())["Lever"]
    bridged = _records_via_excel(tmp_path, _study())["Lever"]

    required = _CORE | set(SCENARIO_EXTRA_COLUMNS)
    assert required <= set(direct[0]), sorted(required - set(direct[0]))
    assert required <= set(bridged[0]), sorted(required - set(bridged[0]))


def test_both_paths_agree_on_every_shared_value(tmp_path):
    direct = _records_via_yaml(tmp_path, _study())["Lever"]
    bridged = _records_via_excel(tmp_path, _study())["Lever"]
    assert len(direct) == len(bridged) == 2

    for d, b in zip(direct, bridged):
        for key in _CORE | set(SCENARIO_EXTRA_COLUMNS):
            assert d.get(key) == b.get(key), f"{key}: {d.get(key)!r} != {b.get(key)!r}"


# ── the new fields actually survive ──────────────────────────────────────────

@pytest.mark.parametrize("via", ["yaml", "excel"])
def test_run_mc_survives_both_paths(tmp_path, via):
    recs = (
        _records_via_yaml(tmp_path, _study())
        if via == "yaml"
        else _records_via_excel(tmp_path, _study())
    )["Lever"]
    assert scenario_run_mc_from_records("Lever", recs) is True


@pytest.mark.parametrize("via", ["yaml", "excel"])
def test_uncertainty_survives_both_paths(tmp_path, via):
    recs = (
        _records_via_yaml(tmp_path, _study())
        if via == "yaml"
        else _records_via_excel(tmp_path, _study())
    )["Lever"]

    unc = scenario_uncertainty_from_record(recs[0])
    assert unc is not None
    assert unc["distribution"] == "normal"
    assert unc["mean"] == pytest.approx(0.8)
    assert unc["std"] == pytest.approx(0.05)
    assert unc["group"] == "recovery"

    # The second modification is deterministic and must stay that way.
    assert scenario_uncertainty_from_record(recs[1]) is None


@pytest.mark.parametrize("via", ["yaml", "excel"])
def test_run_mc_defaults_to_false(tmp_path, via):
    study = _study()
    study["scenarios"][0].pop("run_mc")
    recs = (
        _records_via_yaml(tmp_path, study)
        if via == "yaml"
        else _records_via_excel(tmp_path, study)
    )["Lever"]
    assert scenario_run_mc_from_records("Lever", recs) is False


def test_run_mc_disagreement_between_rows_is_an_error():
    recs = [{"Run_MC": True}, {"Run_MC": False}]
    with pytest.raises(ValueError, match="Run_MC differs"):
        scenario_run_mc_from_records("Lever", recs)


# ── the year-normalisation bug this work uncovered ───────────────────────────

def test_blank_years_normalise_to_none_not_nan(tmp_path):
    """Regression: the Excel loader normalised a copy of the records and then
    returned a second, un-normalised copy. A blank year cell therefore reached
    apply_scenario as NaN, and since `year >= nan` is always False the
    modification was silently skipped for every year."""
    study = _study()
    for mod in study["scenarios"][0]["modifications"]:
        mod["start_year"] = None
        mod["end_year"] = None

    for rec in _records_via_excel(tmp_path, study)["Lever"]:
        assert rec["start_year"] is None, f"got {rec['start_year']!r}"
        assert rec["end_year"] is None, f"got {rec['end_year']!r}"


def test_years_are_plain_ints_when_present(tmp_path):
    for rec in _records_via_excel(tmp_path, _study())["Lever"]:
        assert isinstance(rec["start_year"], int)
        assert isinstance(rec["end_year"], int)
        assert (rec["start_year"], rec["end_year"]) == (2030, 2040)


def test_parameter_type_reaches_the_key_apply_scenario_reads(tmp_path):
    """apply_scenario reads `Parameter_Type`; the YAML path historically emitted
    only the lowercase `parameter_type`, so its value was ignored and the type
    fell through to name-prefix auto-detection."""
    for recs in (
        _records_via_yaml(tmp_path, _study())["Lever"],
        _records_via_excel(tmp_path, _study())["Lever"],
    ):
        assert recs[0].get("Parameter_Type") == "TC"


# ── missing columns must not crash an older sheet ────────────────────────────

def test_older_sheet_without_the_new_columns_still_loads(tmp_path):
    frames = yaml_to_excel_dataframes(_write(tmp_path, _study()))
    sheet = frames["5_1_Scenario_Manager"].drop(columns=list(SCENARIO_EXTRA_COLUMNS))
    recs = load_scenario_definitions({"5_1_Scenario_Manager": sheet})["Lever"]

    for col in SCENARIO_EXTRA_COLUMNS:
        assert col in recs[0], f"{col} must be present as a key even when absent"
    assert scenario_run_mc_from_records("Lever", recs) is False
    assert scenario_uncertainty_from_record(recs[0]) is None


def test_uncertainty_columns_are_declared_once():
    """The contract the three sites share; if this list grows, all three pick it
    up automatically."""
    assert set(SCENARIO_UNCERTAINTY_COLUMNS) <= set(SCENARIO_EXTRA_COLUMNS)
    assert "Run_MC" in SCENARIO_EXTRA_COLUMNS
    assert data_loader._UNC_FIELD_BY_COLUMN.keys() == set(SCENARIO_UNCERTAINTY_COLUMNS)
