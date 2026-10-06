# -*- coding: utf-8 -*-
"""Every dashboard plot renders and follows the plot rules (plan 261006 §2).

Renders all plots the dashboard draws on six tutorials (DSM, FOMP, LFG, BOM,
Input_Substitution, MC + scenarios), in both themes, and checks each figure:
a unit on every mass axis, no raw IDs, palette colours only, plain year ticks,
legend outside the plot area, "n = …, seed …" on MC figures. The rules live in
``plot_harness.check``; the ``plot-check`` skill runs the same harness and adds
a visual review of the PNGs.
"""
from __future__ import annotations

import pytest

import plot_harness as h


@pytest.fixture(scope="module", params=h.DEFAULT_STUDIES)
def solved(request):
    return h.solve(request.param)


@pytest.fixture(autouse=True)
def restore_theme():
    from plotting import themes

    saved = {k: getattr(themes, k) for k in
             ("_ACTIVE_THEME", "_DATA_UNIT", "_DISPLAY_UNIT", "_ELEMENT_LABELS",
              "_REFERENCE_YEAR", "_X_RANGE")}
    yield
    for k, v in saved.items():
        setattr(themes, k, v)
    themes.set_theme(saved["_ACTIVE_THEME"])


@pytest.mark.parametrize("theme", ["exploratory", "jie"])
def test_every_plot_renders_and_follows_the_rules(solved, theme):
    import plotting

    plotting.apply_plot_settings(solved["config_obj"], theme=theme)
    findings = []
    for r in h.render_study(solved):
        if r.error:
            findings.append(f"{r.kind}: crashed — {r.error}")
        elif not r.figures:
            findings.append(f"{r.kind}: no figure")
        for i, fig in enumerate(r.figures):
            findings += [f"{r.kind}[{i}]: {msg}" for msg in h.check(r.kind, fig, h.study_names(solved))]
    assert not findings, f"{solved['study']} ({theme}):\n  " + "\n  ".join(findings)


def test_the_rules_catch_what_they_promise():
    """Each rule fires on a figure built to break it."""
    import plotly.graph_objects as go

    fig = go.Figure(go.Scatter(x=[2025, 2030], y=[1, 2], name="Landfill (S_3)",
                               line=dict(color="#123456")))
    fig.add_trace(go.Scatter(x=[2025, 2030], y=[2, 1], name="Flow F_00_01"))
    fig.update_layout(yaxis_title="Stock", xaxis=dict(title="Year", tickformat=","),
                      legend=dict(x=0.5, y=0.5))
    msgs = " | ".join(h.check("mc_paths", fig))
    for expected in ("without unit", "raw ID 'S_3'", "raw ID 'F_00_01'", "#123456",
                     "thousands separators", "legend inside", "n = "):
        assert expected in msgs, expected

    twins = go.Figure(go.Scatter(x=[1, 2], y=[1, 2], name="Bark [F_59_62]"))
    twins.update_layout(yaxis_title="Dry matter (Mg)")
    assert h.check("flow_dynamics", twins) == []
