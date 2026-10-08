# -*- coding: utf-8 -*-
"""Regression tests for the engine bugs reported on 2026-10-09.

Each test builds a minimal YAML study, solves it through the same path as the
golden suite and checks a conservation property the bug violated. The tests
are deliberately small: one process logic per study, three to five years.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pytest
import yaml

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import golden_utils  # noqa: E402
from engine import initial_stock_engine  # noqa: E402


def _model(elements, **flags):
    model = {
        "start_year": 2025,
        "end_year": 2029,
        "elements": elements,
        "unit_of_measurement": "Mg",
        "run_dsm_calculation": False,
        "run_fomp_calculation": False,
        "run_monte_carlo": False,
        "run_scenario_analysis": False,
    }
    model.update(flags)
    return model


def _solve(tmp_path, study):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(study, sort_keys=False), encoding="utf-8")
    mfa_system, _dsm, _info = golden_utils.run_case_study_yaml(str(path))
    return mfa_system


def _balance_residual(mfa_system, pid):
    """Per-element (inflow - outflow - dS) of process ``pid``, all years."""
    flows = mfa_system.FlowDict.values()
    shape = next(iter(mfa_system.FlowDict.values())).Values.shape
    inflow = sum((f.Values for f in flows if f.P_End == pid), np.zeros(shape))
    outflow = sum((f.Values for f in flows if f.P_Start == pid), np.zeros(shape))
    stock = mfa_system.StockDict.get(f"S_{pid}")
    if stock is None:
        return inflow - outflow
    opening = initial_stock_engine.opening_stock(mfa_system, pid)
    s = stock.Values
    ds = np.vstack([s[:1] - opening, np.diff(s, axis=0)])
    return inflow - outflow - ds


# ── FOMP: inert Ash_content / TIC counted once ───────────────────────────────

_FOMP_ELEMENTS = ["material", "WC", "DM", "TC", "TOC", "TIC", "Ash_content"]
_FOMP_HIERARCHY = [
    {"parent": "material", "children": ["WC", "DM"]},
    {"parent": "DM", "children": ["TC", "Ash_content"]},
    {"parent": "TC", "children": ["TOC", "TIC"]},
]


def _fomp_study(elements=_FOMP_ELEMENTS, hierarchy=_FOMP_HIERARCHY, composition=None):
    return {
        "name": "fomp_inert",
        "model": _model(elements, run_fomp_calculation=True),
        "processes": [
            {"id": 0, "name": "Env", "logic": "Input"},
            {
                "id": 1, "name": "Soil", "logic": "FOMP", "stock": "Stock",
                "fomp": {
                    "f_labile": 0.5, "k_labile": 1.0, "k_recalcitrant": 0.05,
                    "outflow_id": "F_01_00", "outflow_id_2": "F_01_00_2",
                },
            },
        ],
        "flows": [
            {"id": "F_00_01", "name": "straw", "from_process": 0, "to_process": 1},
            {"id": "F_01_00", "name": "co2", "from_process": 1, "to_process": 0},
            {"id": "F_01_00_2", "name": "env", "from_process": 1, "to_process": 0},
        ],
        "element_hierarchy": hierarchy,
        "flow_compositions": [{
            "flow_id": "F_00_01",
            "values": composition or {
                "material": 1.0, "WC": 0.2, "DM": 0.8,
                "TC": 0.5, "Ash_content": 0.5, "TOC": 0.9, "TIC": 0.1,
            },
        }],
        "flow_data": [{"flow_id": "F_00_01", "values": {2025: 100.0, 2029: 100.0}}],
    }


def test_fomp_counts_ash_and_tic_once(tmp_path):
    """Ash_content and TIC are inert: they stay in the stock and never decay
    into an outflow. The FOMP process must balance for every element."""
    mfa = _solve(tmp_path, _fomp_study())
    residual = _balance_residual(mfa, 1)
    for e, name in enumerate(mfa.Elements):
        assert np.allclose(residual[:, e], 0.0, atol=1e-9), (name, residual[:, e])

    out = mfa.FlowDict["F_01_00"].Values + mfa.FlowDict["F_01_00_2"].Values
    for inert in ("Ash_content", "TIC"):
        assert np.allclose(out[:, mfa.Elements.index(inert)], 0.0), inert


def test_fomp_runs_without_water_element(tmp_path):
    """The solver's pre-check requires only DM and TC; FOMP must not crash
    on a study without WC."""
    study = _fomp_study(
        elements=["material", "DM", "TC"],
        hierarchy=[
            {"parent": "material", "children": ["DM"]},
            {"parent": "DM", "children": ["TC"]},
        ],
        composition={"material": 1.0, "DM": 1.0, "TC": 0.45},
    )
    mfa = _solve(tmp_path, study)
    residual = _balance_residual(mfa, 1)
    assert np.allclose(residual, 0.0, atol=1e-9)
