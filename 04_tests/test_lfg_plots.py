# -*- coding: utf-8 -*-
"""Smoke test: every LFG plot renders on the T13_LFG tutorial.

Two of them used to load ``engine/lfg_model.py`` by file path, which broke the
module's own ``element_utils`` import (``No module named 'element_utils'``).
The plots only run after a solve, so ``engine`` is already importable — a plain
package import is enough. This file makes sure each plot builds a figure.
"""
from __future__ import annotations

import os
import sys

import plotly.graph_objects as go
from plotly.basedatatypes import BaseFigure
import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import golden_utils  # noqa: E402
from plotting import dynamics  # noqa: E402

YAML = os.path.join(_ROOT, "01_data", "01_input", "case_studies", "T13_LFG", "config.yaml")

LFG_PLOTS = [
    "plot_lfg_gas_production",
    "plot_lfg_stock_details",
    "plot_lfg_ipcc_vs_mfa_comparison",
    "plot_lfg_fraction_breakdown",
]


@pytest.fixture(scope="module")
def solved():
    parts = golden_utils.build_case_study_yaml(YAML)
    mfa_system, _, _ = golden_utils.run_case_study_yaml(YAML)
    assert parts["lfg_params"], "T13_LFG must define LFG processes"
    return mfa_system, parts["lfg_params"]


def _collect(obj, out):
    """Gather every plotly figure inside a displayed object (widgets nest them)."""
    if isinstance(obj, BaseFigure):
        out.append(obj)
    for child in getattr(obj, "children", ()) or ():
        _collect(child, out)


@pytest.mark.parametrize("name", LFG_PLOTS)
def test_lfg_plot_builds_a_figure(solved, name, monkeypatch):
    import IPython.display

    figures = []
    monkeypatch.setattr(go.Figure, "show", lambda self, *a, **k: figures.append(self))

    def _display(*objs, **kwargs):
        for o in objs:
            _collect(o, figures)

    monkeypatch.setattr(IPython.display, "display", _display)
    monkeypatch.setattr(dynamics, "display", _display, raising=False)

    # conftest puts 02_src/engine on sys.path, which hides the bug; the
    # dashboard and workflow only have 02_src on it.
    engine_dir = os.path.join(_ROOT, "02_src", "engine")
    monkeypatch.setattr(sys, "path", [p for p in sys.path if os.path.abspath(p) != engine_dir])
    monkeypatch.delitem(sys.modules, "element_utils", raising=False)

    mfa_system, lfg_params = solved
    result = getattr(dynamics, name)(mfa_system, lfg_params)
    _collect(result, figures)

    # Widgets are filled by their update callbacks, so check after the call returns.
    assert figures, f"{name} produced no figure"
    assert all(len(f.data) > 0 for f in figures), f"{name} produced an empty figure"
