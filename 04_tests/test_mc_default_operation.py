# -*- coding: utf-8 -*-
"""A row without an operation follows its parameter kind (2026-10-20).

The engine and the Excel input always read a blank flow operation as
``multiply``; the SystemDefiner, the YAML loader and the Excel import read it
as ``set``. An ``F_`` row with N(1, 0.1) then set the flow to about 1 instead
of scaling it by ±10 %. One rule everywhere now: flows multiply, the rest set.
"""
from __future__ import annotations

import os
import sys

import pandas as pd

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import data_loader  # noqa: E402
import mc_validation  # noqa: E402
from systemdefiner.models.config_schema import McParameter  # noqa: E402


def test_default_operation_by_kind():
    assert mc_validation.default_operation("F_00_01") == "multiply"
    assert mc_validation.default_operation("TC_E1_01_02") == "set"
    assert mc_validation.default_operation("P11_DSM_Lifetime_Mean_Cat_1") == "set"
    assert mc_validation.default_operation("P04_decay_k_labile") == "set"


def test_schema_fills_the_kind_default():
    assert McParameter(parameter_id="F_00_01").operation == "multiply"
    assert McParameter(parameter_id="TC_E1_01_02").operation == "set"
    assert McParameter(parameter_id="F_00_01", operation="").operation == "multiply"


def test_schema_keeps_an_explicit_operation():
    assert McParameter(parameter_id="F_00_01", operation="set").operation == "set"
    assert McParameter(parameter_id="F_00_01", operation="add").operation == "add"


def test_saved_row_writes_the_operation_out():
    dumped = McParameter(parameter_id="F_00_01").model_dump(mode="json")
    assert dumped["operation"] == "multiply"


def test_yaml_loader_blank_flow_operation_is_multiply(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "mc_parameters:\n"
        "- parameter_id: F_00_01\n  distribution: normal\n  mean: 1.0\n  std: 0.1\n"
        "- parameter_id: TC_E1_01_02\n  distribution: normal\n  mean: 0.5\n  std: 0.1\n",
        encoding="utf-8",
    )
    defs = data_loader.load_uncertainty_definitions_from_yaml(str(path))
    assert defs["F_00_01"]["operation"] == "multiply"
    assert defs["TC_E1_01_02"]["operation"] == "set"


def test_excel_import_blank_flow_operation_is_multiply():
    from systemdefiner.yaml_schema import model_to_yaml

    sheet = pd.DataFrame({
        "MC_Parameter_ID": ["F_00_01", "TC_E1_01_02", "F_00_02"],
        "MC_Parameter_Selection": ["✓", "✓", "✓"],
        "Distribution_Type": ["normal"] * 3,
        "Mean": [1.0, 0.5, 100.0],
        "StdDev": [0.1, 0.1, 10.0],
        "MC_Operation": [None, None, "set"],
    })
    out = model_to_yaml({"4_1_Uncertainty_Parameters": sheet})
    ops = {r["parameter_id"]: r["operation"] for r in out["mc_parameters"]}
    assert ops == {"F_00_01": "multiply", "TC_E1_01_02": "set", "F_00_02": "set"}
