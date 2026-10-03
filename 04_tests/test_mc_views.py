"""Shared MC view logic: year transform, element order, filters, labels, sentences."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from reporting import mc_views as mv

ELEMENTS = ["material", "DM", "Ash_content"]


def _system():
    """Minimal stand-in for a solved ODYM system: 3 years, 3 processes, 1 flow."""
    years = [2025, 2026, 2027]
    stock = lambda pid, k: SimpleNamespace(  # noqa: E731
        Name=f"S_{pid}", Values=np.array([[k * (t + 1), k * (t + 1) / 2, 0.1] for t in range(3)]))
    return SimpleNamespace(
        Elements=ELEMENTS,
        IndexTable=SimpleNamespace(Classification={"Time": SimpleNamespace(Items=years)}),
        ProcessList=[SimpleNamespace(ID=0, Name="Boundary"), SimpleNamespace(ID=1, Name="Sorting"),
                     SimpleNamespace(ID=2, Name="In-use stock")],
        FlowDict={"F_01_02": SimpleNamespace(Name="To stock", Values=np.ones((3, 3)))},
        StockDict={"S_0": stock(0, 100.0), "S_2": stock(2, 10.0)},
    )


def _mc(n=200, seed=1):
    rng = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        k = rng.normal(10, 1)
        series = [k * 1, k * 2, k * 3]
        rows.append({
            "S_2_material": series[-1], "S_2_material_timeseries": series,
            "S_2_DM": series[-1] / 2, "S_2_DM_timeseries": [v / 2 for v in series],
            "S_0_material": 300.0, "S_0_material_timeseries": [100.0, 200.0, 300.0],
            "Q_F_01_02_material": 1.0, "Q_F_01_02_material_timeseries": [1.0, 1.0, 1.0],
            "TC_E1_01_02_sample": rng.uniform(0.4, 0.6),
        })
    return pd.DataFrame(rows)


def test_mc_at_year_reads_the_stored_series():
    df = _mc()
    first = mv.mc_at_year(df, 0)
    assert np.allclose(first["S_2_material"], df["S_2_material"] / 3)
    assert mv.mc_at_year(df, -1) is df                       # final year: nothing to do
    assert (first["TC_E1_01_02_sample"] == df["TC_E1_01_02_sample"]).all()


def test_material_always_comes_first():
    assert mv.ordered_elements(["DM", "TC", "material"], ["material", "DM", "TC"])[0] == "material"
    assert mv.ordered_elements(["DM", "material"])[0] == "material"   # no model order known


def test_element_of_prefers_the_longest_match():
    assert mv.element_of("S_3_Ash_content", ELEMENTS) == "Ash_content"
    assert mv.element_of("Q_F_01_02_DM_timeseries", ELEMENTS) == "DM"


def test_stock_columns_drop_boundary_totals_unless_asked():
    df = _mc()
    boundary = mv.boundary_ids({0: "Input", 1: "Splitter", 2: "DSM"})
    assert mv.stock_columns(df, "material", ELEMENTS, boundary) == ["S_2_material"]
    assert set(mv.stock_columns(df, "material", ELEMENTS, boundary, include_boundary=True)) == {
        "S_2_material", "S_0_material"}


def test_labels_read_like_the_model():
    lab = mv.Labels(_system())
    assert lab.output("S_2_material") == "P2 In-use stock"
    assert lab.output_with_element("S_2_DM") == "P2 In-use stock (DM)"
    assert lab.output("Q_F_01_02_material") == "F_01_02 To stock"
    assert lab.input("TC_E1_01_02_sample") == "TC Sorting → In-use stock (material)"
    assert lab.input("F_00_01") == "Flow F_00_01"
    assert lab.input("P02_DSM_lifetime_mean_sample").startswith("P2 In-use stock: DSM")
    assert lab.input("something_else") == "something_else"


def test_summary_flags_a_deterministic_value_outside_the_band():
    df = _mc()
    det = mv.deterministic_values(_system(), -1)
    det["S_2_material"] = 999.0                               # far outside 30 ± 6
    table = mv.summary_table(df, ["S_2_material", "S_2_DM"], det, mv.Labels(_system()))
    row = table.set_index("column").loc["S_2_material"]
    assert bool(row["Outside 95 %"]) is True
    assert row["P2.5"] < row["Median"] < row["P97.5"]
    assert table["CV"].is_monotonic_decreasing


def test_deterministic_values_follow_the_year():
    det0 = mv.deterministic_values(_system(), 0)
    assert det0["S_2_material"] == pytest.approx(10.0)
    assert mv.deterministic_values(_system(), -1)["S_2_material"] == pytest.approx(30.0)
    assert det0["Q_F_01_02_material"] == 1.0


def test_comparison_sentence_states_the_result():
    lab = mv.Labels(_system())
    ranking = {"n": 1000, "ranking": ["S_2_material", "S_0_material"], "probability": 0.97,
               "adjacent": pd.DataFrame({"a": ["S_2_material"], "b": ["S_0_material"],
                                         "p_a_beats_b": [0.974]})}
    s = mv.comparison_sentence(pd.DataFrame(), ranking, lab)
    assert s == "In 1000 runs: P2 In-use stock > P0 Boundary in 97.4% of runs."


def test_effect_sentence_picks_the_largest_relative_effect():
    stats = pd.DataFrame([
        {"Scenario": "More to soil", "Metric": "S_2_material", "Diff_Mean": 1.0,
         "Rel_Mean_Pct": 5.0, "Rel_CI95_Lower_Pct": 4.0, "Rel_CI95_Upper_Pct": 6.0, "Share_Same_Sign": 1.0},
        {"Scenario": "More to soil", "Metric": "S_2_DM", "Diff_Mean": 0.5,
         "Rel_Mean_Pct": -38.0, "Rel_CI95_Lower_Pct": -41.0, "Rel_CI95_Upper_Pct": -35.0, "Share_Same_Sign": 0.99},
    ])
    [s] = mv.effect_sentences(stats, mv.Labels(_system()))
    assert s == "More to soil: P2 In-use stock -38.0 % (95 %: -41.0 to -35.0 %), same direction in 99% of runs"


# ── Plot options added for the dashboard (phase 5b) ───────────────────────────

@pytest.fixture
def quiet_display(monkeypatch):
    import plotting.monte_carlo as m

    shown = []
    monkeypatch.setattr(m, "display", lambda *a, **k: shown.append(a[0] if a else None))
    monkeypatch.setattr(m.go.Figure, "show", lambda self, *a, **k: None)
    return shown


def test_mc_views_open_on_material(quiet_display):
    import plotting.monte_carlo as m

    m.plot_interactive_mc_paths(_mc(), _system())
    controls = quiet_display[-1].children[0]
    element_dd = controls.children[1]
    assert element_dd.value == "material"


def test_time_paths_mark_the_year_and_show_the_deterministic_path(quiet_display):
    """Regression: add_vline inside FigureWidget.batch_update() raised in plotly."""
    import plotting.monte_carlo as m

    m.plot_interactive_mc_paths(_mc(), _system(), year_index=1)
    fig = quiet_display[-1].children[1]
    names = [t.name for t in fig.data]
    assert "Median" in names and "Deterministic" in names
    assert any(s.type == "line" and s.x0 == 2026 for s in fig.layout.shapes)


def test_time_paths_bands_use_every_iteration(quiet_display):
    """Bands used to come from the 100 drawn paths only."""
    import plotting.monte_carlo as m

    df = _mc(n=1000)
    m.plot_interactive_mc_paths(df, _system())
    fig = quiet_display[-1].children[1]
    median = next(t for t in fig.data if t.name == "Median")
    expected = np.median(np.array(df["S_0_material_timeseries"].tolist()), axis=0)
    assert np.allclose(median.y, expected)


@pytest.mark.parametrize("fn", ["plot_interactive_mc_stock_comparison",
                                "plot_interactive_mc_multiple_histograms",
                                "plot_interactive_mc_boxplot"])
def test_distribution_views_accept_a_year(quiet_display, fn):
    import plotting.monte_carlo as m

    getattr(m, fn)(mv.mc_at_year(_mc(), 0), _system(), year_index=0)


def test_tornado_can_hide_pearson_and_label_inputs(quiet_display):
    import plotting.monte_carlo as m

    df = _mc()
    df["S_2_material"] = df["S_2_material"] + 50 * df["TC_E1_01_02_sample"]
    lab = mv.Labels(_system())
    m.plot_interactive_tornado(df, outputs={"P2 In-use stock": "S_2_material"},
                               methods=("prcc", "spearman"), top_n=15, p_threshold=0.05,
                               input_label=lab.input)
    box = quiet_display[-1]
    method_dd = box.children[0].children[1]
    assert [v for _, v in method_dd.options] == ["prcc", "spearman"]
    bars = box.children[2].data[0]
    assert any("Sorting → In-use stock" in y for y in bars.y)


def test_one_row_charts_keep_a_plot_area():
    """A one-bar tornado / one-row heatmap had no plot area (invisible bar, plotly axis error)."""
    import plotting.monte_carlo as m

    df = _mc()
    df["S_2_material"] = df["S_2_material"] + 50 * df["TC_E1_01_02_sample"]
    table = m._sensitivity_table(df, "S_2_material", "prcc")
    fig = m._tornado_figure(table, "S_2_material", "prcc")
    margin = fig.layout.margin
    assert fig.layout.height - margin.t - margin.b >= 160
    heat = m.plot_sensitivity_heatmap(df, outputs=["S_2_material"], method="prcc", show=False)
    assert heat.layout.height - heat.layout.margin.t - heat.layout.margin.b >= 160


def test_multi_window_parameters_keep_their_window():
    """T05b samples one TC in two windows; both rows read the same without the window."""
    lab = mv.Labels(_system())
    assert lab.input("TC_E1_01_02_sample") == "TC Sorting → In-use stock (material)"
    assert lab.input("TC_E1_01_02::1_sample") == "TC Sorting → In-use stock (material) [window 2]"
    assert lab.input("F_00_01::2030::2040") == "Flow F_00_01 [2030–2040]"


def test_windows_from_the_mc_definitions_name_their_years():
    lab = mv.Labels(_system(), windows={
        "TC_E1_01_02": {"start_year": 2030, "end_year": 2050},
        "TC_E1_01_02::1": {"start_year": 2070, "end_year": 2090},
        "F_00_01": {"start_year": None},
    })
    assert lab.input("TC_E1_01_02_sample").endswith("[2030–2050]")
    assert lab.input("TC_E1_01_02::1_sample").endswith("[2070–2090]")
    assert lab.input("F_00_01") == "Flow F_00_01"
