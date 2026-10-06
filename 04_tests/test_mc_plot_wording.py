# -*- coding: utf-8 -*-
"""MC plots name their interval and their run the same way everywhere.

* intervals are "95 % interval" / "50 % interval", never "confidence";
* the Time Paths year axis shows 2030, not 2,030;
* every MC figure carries "n = … iterations, seed …".
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from plotly.basedatatypes import BaseFigure

import plotting
from plotting.themes import INTERVAL_50, INTERVAL_95, mc_run_note

YEARS = [2025, 2026, 2027, 2028, 2029]


def _mc_df(n=40, seed=7):
    rng = np.random.default_rng(0)
    df = pd.DataFrame(
        {
            "iteration": np.arange(1, n + 1),
            "converged": True,
            "S_1_material": rng.normal(1000, 50, n),
            "S_2_material": rng.normal(500, 30, n),
            "S_1_material_timeseries": [list(rng.normal(1000, 50, len(YEARS))) for _ in range(n)],
        }
    )
    df.attrs["mc_summary"] = {"n_iterations": n, "n_success": n, "seed": seed}
    return df


def _mfa_system():
    stock = SimpleNamespace(Values=np.full((len(YEARS), 1), 950.0))
    return SimpleNamespace(
        Elements=["material"],
        ProcessList=[SimpleNamespace(ID=1, Name="Pedosphere"), SimpleNamespace(ID=2, Name="Landfill")],
        StockDict={"S_1": stock, "S_2": stock},
        IndexTable=SimpleNamespace(Classification={"Time": SimpleNamespace(Items=YEARS)}),
    )


def _figures(obj, out):
    if isinstance(obj, BaseFigure):
        out.append(obj)
    for child in getattr(obj, "children", ()) or ():
        _figures(child, out)
    return out


@pytest.fixture
def captured(monkeypatch):
    shown = []
    monkeypatch.setattr(plotting.monte_carlo, "display", lambda *objs, **k: shown.extend(objs))
    return shown


def _notes(fig):
    return [a.text for a in fig.layout.annotations if a.text and a.text.startswith("n = ")]


def test_run_note_reads_the_mc_summary():
    assert mc_run_note(_mc_df(n=1200, seed=42)) == "n = 1,200 iterations, seed 42"
    unseeded = _mc_df()
    unseeded.attrs["mc_summary"]["seed"] = None
    assert mc_run_note(unseeded).endswith("unseeded")
    assert mc_run_note({"base": _mc_df(n=10)}).startswith("n = 10 ")


def test_run_note_stays_silent_on_a_non_mc_table():
    assert mc_run_note(pd.DataFrame({"output": ["a"], "parameter": ["p"]})) == ""


def test_time_paths_wording_year_axis_and_note(captured):
    plotting.plot_interactive_mc_paths(_mc_df(), _mfa_system())
    (fig,) = [f for obj in captured for f in _figures(obj, [])]

    legend = [t.name for t in fig.data if t.showlegend]
    assert INTERVAL_95 in legend and INTERVAL_50 in legend
    assert not any("onfidence" in (t.name or "") for t in fig.data)
    assert fig.layout.xaxis.tickformat != ","
    assert _notes(fig) == ["n = 40 iterations, seed 7"]


@pytest.mark.parametrize("plot", ["plot_interactive_mc_histogram", "plot_interactive_mc_boxplot"])
def test_single_year_mc_plots_carry_the_note(captured, plot):
    getattr(plotting, plot)(_mc_df(), _mfa_system())
    figs = [f for obj in captured for f in _figures(obj, [])]
    assert figs and all(_notes(f) == ["n = 40 iterations, seed 7"] for f in figs)


def test_summary_table_headers_say_interval_not_ci():
    from reporting.mc_dashboard import style_summary_stats

    df = pd.DataFrame({"Stock": ["S_1"], "Median": [1.0], "CI95_Lower": [0.5], "CI95_Upper": [2.0]})
    html = style_summary_stats(df, 10).to_html()
    assert "95 % interval low" in html and "95 % interval high" in html
    assert "CI95" not in html
    assert list(df.columns) == ["Stock", "Median", "CI95_Lower", "CI95_Upper"]  # data untouched


def test_default_year_is_the_reference_year_and_cuts_the_frame(monkeypatch):
    from plotting import monte_carlo, themes

    monkeypatch.setattr(themes, "_REFERENCE_YEAR", 2027)
    df = _mc_df()
    frame, ix = monte_carlo._at_reference_year(df, None, _mfa_system())
    assert ix == YEARS.index(2027)
    expected = [series[ix] for series in df["S_1_material_timeseries"]]
    assert list(frame["S_1_material"]) == expected
    assert frame.attrs["mc_summary"]["seed"] == 7  # n/seed note survives the cut

    # an explicit index is the caller's (the dashboard cuts the frame itself)
    same, ix = monte_carlo._at_reference_year(df, -1, _mfa_system())
    assert same is df and ix == -1
