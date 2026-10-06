# -*- coding: utf-8 -*-
"""Unit tests for plotting.plot_interactive_mc_flow_intervals.

The figure reads the ``Q_<flow_id>_<element>`` columns that ``mc_record_flows``
writes. Those names are why most of these tests exist: a flow ID contains
underscores (``F_00_01``) and so can an element (``Ash_content``), so the
column can only be split by matching a known element suffix.
"""

from types import SimpleNamespace

import numpy as np
import pandas as pd


def _fake_mc_df(n=40, with_flows=True):
    rng = np.random.default_rng(0)
    data = {
        "iteration": np.arange(1, n + 1),
        "S_1_material": rng.normal(1000, 50, n),
        "S_1_Ash_content": rng.normal(40, 4, n),
        "S_1_material_timeseries": [[1.0, 2.0]] * n,
    }
    if with_flows:
        data.update(
            {
                "Q_F_00_01_material": rng.normal(100, 10, n),
                "Q_F_00_01_Ash_content": rng.normal(5, 1, n),
                "Q_F_01_02_material": rng.normal(60, 6, n),
                "Q_F_01_02_Ash_content": rng.normal(3, 0.5, n),
                # must be ignored by discovery
                "Q_F_00_01_material_timeseries": [[1.0, 2.0]] * n,
            }
        )
    return pd.DataFrame(data)


def _fake_mfa_system():
    flow_a = SimpleNamespace(
        P_Start=0, P_End=1, Values=np.array([[95.0, 4.5]] * 3)
    )
    flow_b = SimpleNamespace(
        P_Start=1, P_End=2, Values=np.array([[58.0, 2.9]] * 3)
    )
    return SimpleNamespace(
        Elements=["material", "Ash_content"],
        ProcessList=[
            SimpleNamespace(ID=0, Name="Environment"),
            SimpleNamespace(ID=1, Name="Sawmill"),
            SimpleNamespace(ID=2, Name="Panel plant"),
        ],
        FlowDict={"F_00_01": flow_a, "F_01_02": flow_b},
        StockDict={},
    )


def _capture(monkeypatch, df, system=None):
    import plotting

    captured = {}
    monkeypatch.setattr(
        plotting.monte_carlo, "display", lambda obj: captured.setdefault("obj", obj)
    )
    plotting.plot_interactive_mc_flow_intervals(df, system)
    return captured.get("obj")


# --------------------------------------------------------------------------
# Column discovery
# --------------------------------------------------------------------------

def test_column_split_uses_the_element_suffix_not_the_separator():
    """'Q_F_00_01_Ash_content' is flow F_00_01 and element Ash_content —
    splitting on '_' would yield neither."""
    from plotting.monte_carlo import _discover_flow_columns

    found = _discover_flow_columns(
        _fake_mc_df(), ["material", "Ash_content"]
    )
    assert found[("F_00_01", "Ash_content")] == "Q_F_00_01_Ash_content"
    assert found[("F_01_02", "material")] == "Q_F_01_02_material"
    assert not [k for k in found if k[1].endswith("timeseries")]


def test_longer_element_name_wins_over_its_own_suffix():
    """With both TC and TOC present, 'Q_F_1_2_TOC' must not be read as
    element 'C' of a flow called 'F_1_2_TO'."""
    from plotting.monte_carlo import _discover_flow_columns

    df = pd.DataFrame({"Q_F_1_2_TOC": [1.0], "Q_F_1_2_TC": [2.0]})
    found = _discover_flow_columns(df, ["TC", "TOC", "C"])
    assert found[("F_1_2", "TOC")] == "Q_F_1_2_TOC"
    assert found[("F_1_2", "TC")] == "Q_F_1_2_TC"


def test_elements_fall_back_to_the_stock_columns_of_the_frame():
    """Without a solved system the element list is recovered from the stock
    columns, which are S_<int>_<element> — 'Ash_content' included."""
    from plotting.monte_carlo import _elements_from_mc_columns

    assert _elements_from_mc_columns(_fake_mc_df()) == [
        "Ash_content",
        "material",
    ]


# --------------------------------------------------------------------------
# The figure
# --------------------------------------------------------------------------

def test_figure_has_one_interval_row_per_flow_plus_the_deterministic_overlay(
    monkeypatch,
):
    vbox = _capture(monkeypatch, _fake_mc_df(), _fake_mfa_system())
    fig = vbox.children[1]

    interval, deterministic = fig.data[0], fig.data[1]
    assert len(interval.y) == 2
    assert len(deterministic.x) == 2
    # Asymmetric band: the 95 % interval around the median, never mirrored
    assert interval.error_x.symmetric is False
    assert all(v > 0 for v in interval.error_x.array)
    assert all(v > 0 for v in interval.error_x.arrayminus)


def test_flows_are_ranked_with_the_largest_on_top(monkeypatch):
    vbox = _capture(monkeypatch, _fake_mc_df(), _fake_mfa_system())
    medians = list(vbox.children[1].data[0].x)
    assert medians == sorted(medians)  # plotly draws the last row topmost


def test_labels_name_the_processes_when_the_system_is_known(monkeypatch):
    vbox = _capture(monkeypatch, _fake_mc_df(), _fake_mfa_system())
    labels = list(vbox.children[1].data[0].y)
    # Named by route; the flow ID appears only to tell same-named flows apart.
    assert any(label.startswith("Sawmill → ") for label in labels)
    assert not any("F_01_02" in label for label in labels)


def test_labels_fall_back_to_the_flow_id_without_a_system(monkeypatch):
    vbox = _capture(monkeypatch, _fake_mc_df())
    fig = vbox.children[1]
    assert set(fig.data[0].y) == {"F_00_01", "F_01_02"}
    # No system means no deterministic value to overlay
    assert len(fig.data) == 1


def test_element_dropdown_offers_only_recorded_elements(monkeypatch):
    vbox = _capture(monkeypatch, _fake_mc_df(), _fake_mfa_system())
    element_dd = vbox.children[0].children[0]
    assert set(element_dd.options) == {"material", "Ash_content"}


def test_switching_element_redraws_against_that_element(monkeypatch):
    vbox = _capture(monkeypatch, _fake_mc_df(), _fake_mfa_system())
    controls, fig = vbox.children[0], vbox.children[1]
    before = list(fig.data[0].x)
    controls.children[0].value = "Ash_content"
    after = list(fig.data[0].x)
    assert before != after
    assert max(after) < max(before)  # ash is a fraction of the material flow


# --------------------------------------------------------------------------
# The two ways there is nothing to draw
# --------------------------------------------------------------------------

def test_a_run_without_recorded_flows_says_how_to_switch_it_on(capsys):
    import plotting

    plotting.plot_interactive_mc_flow_intervals(_fake_mc_df(with_flows=False))
    out = capsys.readouterr().out
    assert "No recorded flows" in out
    assert "mc_record_flows" in out


def test_empty_df_is_graceful(capsys):
    import plotting

    plotting.plot_interactive_mc_flow_intervals(pd.DataFrame())
    assert "No Monte Carlo results" in capsys.readouterr().out
