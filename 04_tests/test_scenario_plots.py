# -*- coding: utf-8 -*-
"""Scenario encoding (plan 261006 D6): colour = object, line style = scenario;
more than three scenarios → one panel per object, colour = scenario."""
from types import SimpleNamespace

import numpy as np
import pytest
from plotly.basedatatypes import BaseFigure

import plotting
from plotting import scenario

YEARS = [2025, 2026, 2027]


def _system(k=1.0):
    stock = lambda v: SimpleNamespace(Values=np.full((3, 1), v * k))  # noqa: E731
    flow = lambda v: SimpleNamespace(Values=np.full((3, 1), v * k), P_Start=1, P_End=2)  # noqa: E731
    return SimpleNamespace(
        Elements=["material"],
        IndexTable=SimpleNamespace(Classification={"Time": SimpleNamespace(Items=YEARS)}),
        ProcessList=[SimpleNamespace(ID=1, Name="Field"), SimpleNamespace(ID=2, Name="Mill"),
                     SimpleNamespace(ID=3, Name="Store")],
        StockDict={"S_2": stock(10.0), "S_3": stock(20.0)},
        FlowDict={"F_01_02": flow(5.0), "F_02_03": flow(3.0)},
        _flow_descriptions={"F_01_02": "Straw (to mill)", "F_02_03": "Chips (to store)"},
    )


def _render(fn, n_scenarios, monkeypatch):
    shown = []
    monkeypatch.setattr(scenario, "display", lambda *o, **k: shown.extend(o), raising=False)
    results = {f"S{i}": _system(1 + i / 10) for i in range(1, n_scenarios + 1)}
    fn(_system(), results, {})
    figs = []

    def walk(o):
        if isinstance(o, BaseFigure):
            figs.append(o)
        for c in getattr(o, "children", ()) or ():
            walk(c)
    for o in shown:
        walk(o)
    assert figs
    return figs[0]


@pytest.mark.parametrize("fn", [plotting.plot_scenario_flow_dynamics, plotting.plot_scenario_stock_dynamics])
def test_up_to_three_scenarios_share_one_panel(fn, monkeypatch):
    fig = _render(fn, 3, monkeypatch)
    drawn = [t for t in fig.data if t.x is not None and t.x[0] is not None]
    assert {t.line.dash for t in drawn} == {"solid", "dash", "dot", "dashdot"}
    assert len({t.line.color for t in drawn}) == 2           # one colour per object
    legend = [t.name for t in fig.data if t.showlegend]
    assert len(legend) == len(set(legend))                    # no duplicate names
    assert legend[-4:] == ["Baseline", "S1", "S2", "S3"]      # second legend part: styles
    assert "yaxis2" not in fig.layout.to_plotly_json()


@pytest.mark.parametrize("fn", [plotting.plot_scenario_flow_dynamics, plotting.plot_scenario_stock_dynamics])
def test_more_scenarios_get_one_panel_per_object(fn, monkeypatch):
    fig = _render(fn, 4, monkeypatch)
    axes = {t.yaxis for t in fig.data}
    assert axes == {"y", "y2"}                                # two objects, two panels
    panel = [t for t in fig.data if t.yaxis == "y"]
    assert len({t.line.color for t in panel}) == 5            # colour = scenario (+ baseline)
    assert {t.line.dash for t in panel} <= {None, "solid"}
    assert [t.name for t in fig.data if t.showlegend] == ["Baseline", "S1", "S2", "S3", "S4"]
    titles = [a.text for a in fig.layout.annotations]
    assert any("Straw" in t or "Mill" in t for t in titles)
