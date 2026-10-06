# -*- coding: utf-8 -*-
"""Export restyles a copy to the JIE spec (plan 261006 D9).

Restyling after the fact is only correct if building a figure in JIE mode and
building it in exploratory mode give the same traces — everything the theme
changes must be layout. The parity test guards that; it fails the day a plot
adds a mode-specific trace or scales its data by theme.
"""
from __future__ import annotations

import json

import pytest

from plotting import themes
from plotting.export_publication import export_figure
from test_plot_units import PLOTS, _render, t13  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def fresh_units(monkeypatch):
    monkeypatch.setattr(themes, "_DATA_UNIT", "Mg")
    monkeypatch.setattr(themes, "_DISPLAY_UNIT", "auto")
    monkeypatch.setattr(themes, "_ACTIVE_THEME", "exploratory")


def _traces(fig):
    """Trace content without the random per-trace uid."""
    return [json.loads(t.to_json()) | {"uid": None} for t in fig.data]


@pytest.mark.parametrize("name", sorted(PLOTS))
def test_restyled_figure_has_the_traces_of_a_jie_build(t13, name, monkeypatch):  # noqa: F811
    mfa_system, parts = t13
    themes.set_theme("jie")
    native = _render(lambda: PLOTS[name](mfa_system, parts), monkeypatch)
    themes.set_theme("exploratory")
    shown = _render(lambda: PLOTS[name](mfa_system, parts), monkeypatch)

    assert native and len(native) == len(shown)
    for fig_native, fig_shown in zip(native, shown):
        restyled = themes.apply_jie_layout(fig_shown)
        assert _traces(restyled) == _traces(fig_native), f"{name}: traces depend on the theme"
        assert restyled.layout.width == themes.THEMES["jie"]["width"]
        assert not restyled.layout.title.text
        assert restyled.layout.legend.orientation == "h"


def test_export_restyles_a_copy_and_leaves_the_screen_figure_alone(tmp_path):
    import plotly.graph_objects as go

    fig = go.Figure(go.Scatter(x=[2025, 2026], y=[1, 2], name="a"))
    fig.update_layout(width=1000, height=800, title_text="On screen")
    (path,) = export_figure(fig, "probe", formats="json", output_dir=str(tmp_path), verbose=False)

    exported = json.loads(open(path, encoding="utf-8").read())["layout"]
    assert exported["width"] == 658
    assert not exported.get("title", {}).get("text")
    assert fig.layout.width == 1000 and fig.layout.title.text == "On screen"


def test_screen_layout_keeps_the_figure_as_shown(tmp_path):
    import plotly.graph_objects as go

    fig = go.Figure(go.Scatter(x=[0, 1], y=[0, 1]))
    fig.update_layout(width=1000, title_text="On screen")
    (path,) = export_figure(fig, "probe", formats="json", output_dir=str(tmp_path),
                            verbose=False, layout="screen")
    exported = json.loads(open(path, encoding="utf-8").read())["layout"]
    assert exported["width"] == 1000 and exported["title"]["text"] == "On screen"


def test_tall_figures_keep_their_aspect_up_to_the_page_height():
    import plotly.graph_objects as go

    tall = go.Figure().update_layout(width=1000, height=2000)
    assert themes.apply_jie_layout(tall).layout.height == themes.JIE_MAX_HEIGHT
    wide = go.Figure().update_layout(width=1400, height=500)
    assert themes.apply_jie_layout(wide).layout.height == themes.THEMES["jie"]["height"]


def test_png_has_the_jie_size_at_600_dpi(tmp_path):
    """kaleido >= 1 ignores layout.width/height (falls back to 700x500 px)."""
    pytest.importorskip("kaleido")
    PIL = pytest.importorskip("PIL.Image")
    import plotly.graph_objects as go

    fig = go.Figure(go.Scatter(x=[2025, 2026], y=[1, 2]))
    fig.update_layout(width=1000, height=800)
    (path,) = export_figure(fig, "probe", formats="png", output_dir=str(tmp_path), verbose=False)
    scale = 600 / 96
    assert PIL.open(path).size == (round(658 * scale), round(440 * scale))
