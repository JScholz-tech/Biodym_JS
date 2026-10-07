# -*- coding: utf-8 -*-
"""Shown figures are remembered per tab and exported in one go (plan 261006 D9)."""
from __future__ import annotations

import os

import plotly.graph_objects as go
import pytest
import yaml
from ipywidgets import Button, HBox, VBox

from plotting import registry, themes


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch):
    import IPython.display

    monkeypatch.setattr(IPython.display, "display", lambda *a, **k: None)
    registry.clear()
    yield
    registry.clear()


def _fig(title="Stock Levels Over Time - Material (2125)"):
    fig = go.FigureWidget(go.Scatter(x=[2025, 2026], y=[1, 2]))
    fig.update_layout(title_text=title, width=1000, height=800)
    return fig


def plot_stock_bar_chart():  # the name registry uses as the plot kind
    fig, btn = _fig(), Button(description="Export PNG/SVG")
    registry.display(VBox([HBox([btn]), fig]))
    return fig, btn


def test_display_remembers_figures_with_tab_and_kind_and_hides_export_buttons():
    with registry.tab("Stocks"):
        fig, btn = plot_stock_bar_chart()
    (entry,) = registry.shown()
    assert (entry.tab, entry.kind, entry.figure) == ("Stocks", "stock_bar_chart", fig)
    assert btn.layout.display == "none"
    assert registry.tabs() == ["Stocks"]


def test_redrawing_a_tab_replaces_its_figures_keep_adds():
    with registry.tab("Stocks"):
        plot_stock_bar_chart()
    with registry.tab("Stocks"):
        plot_stock_bar_chart()
    assert len(registry.shown()) == 1
    with registry.tab("Stocks", keep=True):
        plot_stock_bar_chart()
    assert len(registry.shown()) == 2
    registry.clear("Stocks")
    assert registry.shown() == []


def test_jie_mode_keeps_the_hidden_title_for_the_file_name(monkeypatch):
    monkeypatch.setattr(themes, "_ACTIVE_THEME", "jie")
    fig = _fig()
    themes.finalize_figure(fig)
    assert not fig.layout.title.text
    registry.register(fig, "stock_bar_chart")
    assert registry.figure_name(registry.shown()[0]) == "stock_bar_chart__Stock_Levels_Over_Time_Material_2125"


def test_export_writes_every_figure_and_records_settings(tmp_path):
    with registry.tab("Stocks"):
        plot_stock_bar_chart()
        registry.register(_fig("Other plot"), "stock_bar_chart")
    with registry.tab("Checks"):
        registry.register(_fig("Mass balance"), "total_mass_balance_error")

    files = registry.export_figures("Study", tabs=["Stocks"], formats=("json",),
                                    root=str(tmp_path), verbose=False)
    names = sorted(os.path.basename(f) for f in files)
    assert names == ["stock_bar_chart__Other_plot.json",
                     "stock_bar_chart__Stock_Levels_Over_Time_Material_2125.json"]
    info = yaml.safe_load(open(tmp_path / "Study" / "run_info.yaml", encoding="utf-8"))
    assert info["plots"]["theme"] in ("exploratory", "jie")
    assert info["plots"]["export"].startswith("JIE spec")
    assert len(info["figures"]) == 2 and all(f.startswith("figures/") for f in info["figures"])


def test_a_later_results_export_keeps_the_figure_list(tmp_path):
    from reporting.run_manifest import build_run_manifest, write_run_manifest

    registry.register(_fig(), "stock_bar_chart")
    registry.export_figures("Study", formats=("json",), root=str(tmp_path), verbose=False)
    folder = tmp_path / "Study"
    write_run_manifest(str(folder), build_run_manifest(study="Study", input_file="",
                                                     plots=themes.plot_settings()))
    info = yaml.safe_load(open(folder / "run_info.yaml", encoding="utf-8"))
    assert info["figures"] and info["plots"]
