# -*- coding: utf-8 -*-
"""Global sensitivity analysis (analysis.sensitivity) and its plots.

Synthetic frames with a known structure pin the method; one small T11 run
checks that it works on real MC output (flow-group members alias onto one
input there).
"""

import os
import warnings

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from analysis.sensitivity import (
    _prcc,
    compute_sensitivity,
    export_sensitivity_excel,
    pairwise_differences,
    ranking_probability,
    sensitivity_matrix,
)

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
T11_YAML = os.path.join(
    os.path.dirname(_TESTS_DIR), "01_data", "01_input", "case_studies",
    "T11_Monte_Carlo", "config.yaml",
)


def _known_structure(n=400, seed=1):
    """y = exp(2·x1) + 0.3·x2 + noise; x3 irrelevant; one constant input."""
    rng = np.random.default_rng(seed)
    x1, x2, x3 = rng.uniform(0, 1, (3, n))
    y = np.exp(2 * x1) + 0.3 * x2 + rng.normal(0, 0.2, n)
    return pd.DataFrame(
        {
            "iteration": np.arange(1, n + 1),
            "x1_sample": x1,
            "x2_sample": x2,
            "x3_sample": x3,
            "const_sample": np.full(n, 0.5),
            "S_1_material": y,
            "S_2_material": -y,  # perfectly inverse output
            "S_3_material": np.full(n, 7.0),  # constant output — skipped
            "S_1_material_timeseries": [[0.0, 1.0]] * n,
        }
    )


# --------------------------------------------------------------------------
# PRCC core
# --------------------------------------------------------------------------

def test_prcc_matches_the_partial_correlation_matrix_identity():
    """Regression-residual PRCC equals −P_jy / sqrt(P_jj·P_yy) with P the
    inverse correlation matrix of the ranks — an independent route."""
    rng = np.random.default_rng(3)
    x = rng.normal(size=(200, 3))
    y = x[:, 0] ** 3 + 0.5 * x[:, 1] + rng.normal(size=200)
    rx = np.column_stack([stats.rankdata(c) for c in x.T])
    ry = stats.rankdata(y)
    coef, _ = _prcc(rx, ry)
    P = np.linalg.inv(np.corrcoef(np.column_stack([rx, ry]).T))
    expected = [-P[j, 3] / np.sqrt(P[j, j] * P[3, 3]) for j in range(3)]
    np.testing.assert_allclose(coef, expected, atol=1e-10)


def test_known_structure_ranks_x1_over_x2_over_x3():
    table = compute_sensitivity(_known_structure(), verbose=False)
    s1 = table[table["output"] == "S_1_material"].set_index("parameter")
    assert list(s1.sort_values("rank").index) == ["x1", "x2", "x3"]
    assert s1.loc["x1", "prcc"] > 0.95
    assert 0.2 < s1.loc["x2", "prcc"] < s1.loc["x1", "prcc"]
    assert abs(s1.loc["x3", "prcc"]) < 0.15
    assert s1.loc["x3", "prcc_p"] > 0.05
    assert s1.loc["x1", "prcc_p"] < 1e-10
    assert s1.loc["x2", "prcc_p"] < 1e-3
    # Spearman is there as the cross-check and agrees on the top driver; it
    # cannot separate the weak x2 from noise, which is why PRCC conditions on x1.
    assert s1.loc["x1", "spearman"] > 0.9
    assert s1.loc["x1", "spearman"] > max(s1.loc["x2", "spearman"], abs(s1.loc["x3", "spearman"]))
    assert (s1["n"] == 400).all()


def test_signs_flip_for_an_inverse_output():
    table = compute_sensitivity(_known_structure(), verbose=False)
    s1 = table[table["output"] == "S_1_material"].set_index("parameter")
    s2 = table[table["output"] == "S_2_material"].set_index("parameter")
    np.testing.assert_allclose(s2["prcc"], -s1["prcc"], atol=1e-12)


def test_constant_inputs_and_outputs_are_dropped_with_a_note(capsys):
    table = compute_sensitivity(_known_structure())
    assert "const" not in set(table["parameter"])
    assert table.attrs["dropped_constant"] == ["const_sample"]
    assert table.attrs["skipped_outputs"] == ["S_3_material"]
    assert "S_1_material_timeseries" not in set(table["output"])
    out = capsys.readouterr().out
    assert "const_sample" in out and "S_3_material" in out


def test_table_layout_and_ranks():
    table = compute_sensitivity(_known_structure(), verbose=False)
    assert list(table.columns) == [
        "output", "parameter", "aliases", "group", "prcc", "prcc_p",
        "spearman", "spearman_p", "prcc_p_adj", "relevant", "rank", "r2_rank", "n",
    ]
    for _, grp in table.groupby("output"):
        assert sorted(grp["rank"]) == list(range(1, len(grp) + 1))
    m = sensitivity_matrix(table)
    assert set(m.columns) == {"S_1_material", "S_2_material"}
    assert set(m.index) == {"x1", "x2", "x3"}


def test_pearson_and_prcc_disagree_on_a_nonlinear_monotonic_effect():
    """y = exp(20·x1)/e^20 + 0.1·x2: x1 acts only in its top tail, where it
    produces huge values. Pearson is dominated by that tail and calls x1 the
    driver; in rank terms x2 orders most of the runs, and PRCC says so."""
    rng = np.random.default_rng(5)
    n = 500
    x1, x2 = rng.uniform(0, 1, (2, n))
    y = np.exp(20 * x1) / np.exp(20) + 0.1 * x2
    df = pd.DataFrame({"x1_sample": x1, "x2_sample": x2, "y": y})
    table = compute_sensitivity(
        df, outputs=["y"], method=("prcc", "spearman", "pearson"), verbose=False
    ).set_index("parameter")
    assert table.loc["x2", "prcc"] > table.loc["x1", "prcc"] + 0.1
    assert table.loc["x1", "pearson"] > table.loc["x2", "pearson"] + 0.2
    assert table.loc["x2", "rank"] == 1  # rank follows PRCC, not Pearson
    assert table.loc["x2", "spearman"] > table.loc["x1", "spearman"]


def test_identical_draws_collapse_onto_one_input():
    """Flow-group members share one draw; a two-member normalized TC group is
    x_b = 1 − x_a. Either would make the PRCC regression singular."""
    rng = np.random.default_rng(2)
    n = 100
    a, c = rng.uniform(0, 1, (2, n))
    df = pd.DataFrame({
        "F_a_sample": a, "F_b_sample": a,          # flow group
        "TC_1_sample": c, "TC_2_sample": 1 - c,    # 2-member TC group
        "y": 3 * a - c + rng.normal(0, 0.1, n),
    })
    table = compute_sensitivity(df, outputs=["y"], verbose=False).set_index("parameter")
    assert set(table.index) == {"F_a", "TC_1"}
    assert table.loc["F_a", "aliases"] == "F_b"
    assert table.loc["TC_1", "aliases"] == "TC_2"
    assert table.loc["TC_1", "prcc"] < -0.8
    assert np.isfinite(table["prcc"]).all()


def test_too_few_runs_raises_a_clear_error():
    rng = np.random.default_rng(0)
    df = pd.DataFrame(rng.uniform(size=(5, 5)), columns=[f"p{i}_sample" for i in range(5)])
    df["y"] = rng.uniform(size=5)
    with pytest.raises(ValueError, match="more runs than inputs"):
        compute_sensitivity(df, outputs=["y"], verbose=False)
    # Spearman alone has no such constraint
    table = compute_sensitivity(df, outputs=["y"], method="spearman", verbose=False)
    assert len(table) == 5


def test_rejects_unknown_method_and_missing_columns():
    df = _known_structure(50)
    with pytest.raises(ValueError, match="Unknown method"):
        compute_sensitivity(df, method="sobol")
    with pytest.raises(ValueError, match="not in the MC results"):
        compute_sensitivity(df, outputs=["nope"])


def test_output_labels_from_a_dict_and_nan_rows_dropped():
    df = _known_structure(100)
    df.loc[3, "S_1_material"] = np.nan
    table = compute_sensitivity(df, outputs={"Pathway A": "S_1_material"}, verbose=False)
    assert set(table["output"]) == {"Pathway A"}
    assert (table["n"] == 99).all()


# --------------------------------------------------------------------------
# Normalized groups of three or more, reference members
# --------------------------------------------------------------------------

def _straw_group(n=1000, seed=1):
    """A normalized three-member TC group (incorporation, removal, burning).

    Only incorporation feeds the soil stock; burning emits at once and the
    incorporated straw decays, so the CO2 output depends on two members.
    """
    rng = np.random.default_rng(seed)
    u = rng.uniform(0.5, 1.5, (n, 3))
    x = u / u.sum(axis=1, keepdims=True)
    k = rng.uniform(0.02, 0.10, n)
    other = rng.uniform(0, 1, n)
    return pd.DataFrame({
        "TC_inc_sample": x[:, 0],
        "TC_rem_sample": x[:, 1],
        "TC_burn_sample": x[:, 2],
        "k_sample": k,
        "other_sample": other,
        "S_soil": 100 * x[:, 0] * np.exp(-20 * k) + 30 * other,
        "S_co2": 100 * x[:, 2] + 100 * x[:, 0] * (1 - np.exp(-20 * k)) + 30 * other,
    })


def test_three_member_group_is_detected_and_warned():
    df = _straw_group()
    with pytest.warns(UserWarning, match="exact linear relation"):
        table = compute_sensitivity(df, verbose=False)
    groups = table.attrs["dependent_groups"]
    assert len(groups) == 1
    assert set(groups[0]["members"]) == {"TC_inc_sample", "TC_rem_sample", "TC_burn_sample"}
    assert groups[0]["reference"] == []
    soil = table[table["output"] == "S_soil"].set_index("parameter")
    assert soil.loc["TC_inc", "group"] == "G1 (no reference)"
    assert soil.loc["k", "group"] == ""
    # Without a reference the coefficient is biased towards zero.
    assert soil.loc["TC_inc", "prcc"] < 0.4


def test_reference_member_restores_the_coefficient_and_fixes_its_meaning():
    df = _straw_group()
    by_ref = {}
    for ref in ("TC_burn", "TC_rem_sample"):  # with or without the suffix
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # a resolved group must not warn
            table = compute_sensitivity(df, verbose=False, reference_members=[ref])
        assert ref.removesuffix("_sample") not in set(table["parameter"])
        by_ref[ref] = table[table["parameter"] == "TC_inc"].set_index("output")["prcc"]
        assert table.attrs["dependent_groups"][0]["reference"] == [
            ref if ref.endswith("_sample") else f"{ref}_sample"
        ]
    # Soil: neither alternative feeds the soil, so the reference hardly matters.
    assert by_ref["TC_burn"]["S_soil"] > 0.7 and by_ref["TC_rem_sample"]["S_soil"] > 0.7
    # CO2: incorporation instead of burning lowers it, instead of removal raises it.
    assert by_ref["TC_burn"]["S_co2"] < -0.5
    assert by_ref["TC_rem_sample"]["S_co2"] > 0.5


def test_dependent_groups_ignore_independent_inputs_and_two_member_aliases():
    rng = np.random.default_rng(4)
    n = 300
    a, b, c = rng.uniform(0, 1, (3, n))
    df = pd.DataFrame({
        "TC_1_sample": a, "TC_2_sample": 1 - a,   # two-member group: alias
        "b_sample": b, "c_sample": c,
        "y": a + b + rng.normal(0, 0.1, n),
    })
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        table = compute_sensitivity(df, outputs=["y"], verbose=False)
    assert table.attrs["dependent_groups"] == []
    assert (table["group"] == "").all()


def test_two_member_reference_becomes_the_alias():
    rng = np.random.default_rng(2)
    n = 100
    c = rng.uniform(0, 1, n)
    df = pd.DataFrame({"TC_1_sample": c, "TC_2_sample": 1 - c, "y": -c + rng.normal(0, 0.1, n)})
    table = compute_sensitivity(df, outputs=["y"], verbose=False, reference_members=["TC_1"])
    assert list(table["parameter"]) == ["TC_2"]
    assert table["aliases"].iloc[0] == "TC_1"
    assert table["prcc"].iloc[0] > 0.8


def test_unknown_or_stray_reference_member():
    df = _known_structure(100)
    with pytest.raises(ValueError, match="not a sampled input"):
        compute_sensitivity(df, verbose=False, reference_members=["nope"])
    with pytest.warns(UserWarning, match="not part of any normalized group"):
        table = compute_sensitivity(df, verbose=False, reference_members=["x3"])
    assert "x3" in set(table["parameter"])


# --------------------------------------------------------------------------
# Model fit (R² of the rank regression) and relevance
# --------------------------------------------------------------------------

def test_rank_r2_is_high_for_a_monotonic_model():
    table = compute_sensitivity(_known_structure(), verbose=False)
    r2 = table.attrs["r2_rank"]
    assert r2["S_1_material"] > 0.9
    assert r2["S_1_material"] == pytest.approx(r2["S_2_material"])
    s1 = table[table["output"] == "S_1_material"]
    assert (s1["r2_rank"] == r2["S_1_material"]).all()


def test_rank_r2_exposes_a_non_monotonic_driver():
    """A decay optimum at 20 degC: temperature dominates, yet PRCC is about 0
    and the weak, monotonic moisture effect wins the ranking. R2_rank flags it."""
    rng = np.random.default_rng(42)
    n = 500
    temp, moist = rng.uniform(0, 40, n), rng.uniform(0, 1, n)
    df = pd.DataFrame({
        "temp_sample": temp, "moist_sample": moist,
        "y": 1 - 0.8 * np.exp(-((temp - 20) / 8) ** 2) - 0.1 * moist,
    })
    with pytest.warns(UserWarning, match="R²_rank"):
        table = compute_sensitivity(df, outputs=["y"], verbose=False)
    assert table.attrs["r2_rank"]["y"] < 0.2
    t = table.set_index("parameter")
    assert abs(t.loc["temp", "prcc"]) < 0.15
    # A lower threshold silences the warning.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        compute_sensitivity(df, outputs=["y"], verbose=False, r2_threshold=0.0)


def test_bonferroni_counts_every_test_in_the_table():
    table = compute_sensitivity(_known_structure(), verbose=False)
    m = table["prcc_p"].notna().sum()
    assert table.attrs["relevance"]["n_tests"] == m == 6  # 3 inputs x 2 outputs
    np.testing.assert_allclose(
        table["prcc_p_adj"], np.minimum(1.0, table["prcc_p"] * m)
    )


def test_relevance_needs_effect_size_and_corrected_p():
    """With many runs an irrelevant input becomes 'significant': the effect
    size, not the p-value, keeps it out."""
    rng = np.random.default_rng(7)
    n = 20000
    x1, w = rng.uniform(0, 1, (2, n))
    df = pd.DataFrame({
        "x1_sample": x1, "w_sample": w,
        "y": x1 + 0.03 * w + rng.normal(0, 0.1, n),  # w: real but negligible
    })
    t = compute_sensitivity(df, outputs=["y"], verbose=False).set_index("parameter")
    assert t.loc["w", "prcc_p_adj"] < 0.05       # significant ...
    assert abs(t.loc["w", "prcc"]) < 0.2         # ... but negligible
    assert not t.loc["w", "relevant"]
    assert t.loc["x1", "relevant"]
    # The thresholds are parameters.
    t = compute_sensitivity(df, outputs=["y"], verbose=False, min_abs=0.0).set_index("parameter")
    assert t.loc["w", "relevant"]


def test_relevance_falls_back_to_the_first_method_without_prcc():
    table = compute_sensitivity(_known_structure(), method="spearman", verbose=False)
    assert "spearman_p_adj" in table.columns and "prcc_p_adj" not in table.columns
    assert table.attrs["relevance"]["method"] == "spearman"


# --------------------------------------------------------------------------
# Pairwise differences / ranking probability
# --------------------------------------------------------------------------

def _pathways():
    # Constructed: A − B = +1 in 3 of 4 runs; B > C always.
    return pd.DataFrame({
        "S_A": [10.0, 10.0, 10.0, 5.0],
        "S_B": [9.0, 9.0, 9.0, 6.0],
        "S_C": [1.0, 2.0, 3.0, 4.0],
    })


def test_pairwise_differences_known_answer():
    diffs, summary = pairwise_differences(
        _pathways(), {"A": "S_A", "B": "S_B", "C": "S_C"}
    )
    assert list(diffs.columns) == ["A - B", "A - C", "B - C"]
    np.testing.assert_allclose(diffs["A - B"], [1, 1, 1, -1])
    row = summary.set_index("pair").loc["A - B"]
    assert row["mean"] == pytest.approx(0.5)
    assert row["median"] == pytest.approx(1.0)
    assert row["p_positive"] == pytest.approx(0.75)
    assert row["p2_5"] == pytest.approx(np.percentile([1, 1, 1, -1], 2.5))
    assert row["n"] == 4
    assert summary.set_index("pair").loc["B - C", "p_positive"] == 1.0


def test_pairwise_differences_explicit_pairs():
    diffs, summary = pairwise_differences(
        _pathways(), ["S_A", "S_B", "S_C"], pairs=[("S_C", "S_A")]
    )
    assert list(summary["pair"]) == ["S_C - S_A"]
    np.testing.assert_allclose(diffs["S_C - S_A"], [-9, -8, -7, -1])
    with pytest.raises(ValueError):
        pairwise_differences(_pathways(), ["S_A", "S_B"], pairs=[("S_A", "S_X")])


def test_ranking_probability_by_median():
    res = ranking_probability(_pathways(), {"A": "S_A", "B": "S_B", "C": "S_C"})
    assert res["ranking"] == ["A", "B", "C"]
    assert res["probability"] == pytest.approx(0.75)  # last run swaps A and B
    adj = res["adjacent"].set_index("a")
    assert adj.loc["A", "p_a_beats_b"] == pytest.approx(0.75)
    assert adj.loc["B", "p_a_beats_b"] == pytest.approx(1.0)


def test_ranking_probability_with_deterministic_reference_and_explicit_order():
    outs = {"A": "S_A", "B": "S_B", "C": "S_C"}
    res = ranking_probability(_pathways(), outs, reference={"A": 5, "B": 6, "C": 0})
    assert res["ranking"] == ["B", "A", "C"]
    assert res["probability"] == pytest.approx(0.25)
    res = ranking_probability(_pathways(), outs, reference=["C", "B", "A"])
    assert res["probability"] == 0.0
    res = ranking_probability(_pathways(), outs, descending=False)
    assert res["ranking"] == ["C", "B", "A"]
    assert res["probability"] == pytest.approx(0.75)


# --------------------------------------------------------------------------
# Excel export
# --------------------------------------------------------------------------

def test_export_writes_all_sheets(tmp_path):
    table = compute_sensitivity(_known_structure(100), verbose=False)
    _, summary = pairwise_differences(_pathways(), ["S_A", "S_B"])
    ranking = ranking_probability(_pathways(), ["S_A", "S_B", "S_C"])
    path = export_sensitivity_excel(
        table, str(tmp_path / "sub" / "sens.xlsx"),
        pairwise_summary=summary, ranking=ranking,
    )
    sheets = pd.read_excel(path, sheet_name=None)
    assert set(sheets) == {
        "0_Export_Info", "1_Sensitivity", "1b_Rank_R2", "2_PRCC_Matrix",
        "3_Pairwise_Differences", "4_Ranking", "4b_Ranking_Links", "5_Notes",
    }
    assert len(sheets["1_Sensitivity"]) == len(table)
    assert "const_sample" in sheets["0_Export_Info"].to_string()
    assert "Bonferroni" in sheets["0_Export_Info"].to_string()
    assert set(sheets["1b_Rank_R2"]["output"]) == {"S_1_material", "S_2_material"}


# --------------------------------------------------------------------------
# Plots
# --------------------------------------------------------------------------

@pytest.mark.parametrize("method", ["prcc", "spearman", "pearson"])
def test_tornado_runs_with_each_method(monkeypatch, method):
    import plotting

    captured = {}
    monkeypatch.setattr(plotting.monte_carlo, "display", lambda obj: captured.setdefault("obj", obj))
    plotting.plot_interactive_tornado(_known_structure(100), method=method)

    controls, _message, _area = captured["obj"].children
    fig = captured["obj"].figure
    assert controls.children[1].value == method
    bars = [t for t in fig.data if t.type == "bar"]
    assert len(bars) == 1
    assert list(bars[0].y)[-1] == "x1"  # most influential on top
    if method == "prcc":
        assert "R²_rank" in fig.layout.title.text
    assert method.upper() in fig.layout.xaxis.title.text or {
        "spearman": "Spearman", "pearson": "Pearson"}[method] in fig.layout.xaxis.title.text


def test_tornado_redraws_on_every_selection(monkeypatch):
    """Each selection draws a new figure into the plot area (an in-place
    FigureWidget update did not reach the page under Voila)."""
    import plotting

    captured = {}
    monkeypatch.setattr(plotting.monte_carlo, "display", lambda obj: captured.setdefault("obj", obj))
    plotting.plot_interactive_tornado(_known_structure(100))
    box = captured["obj"]
    controls, _message, area = box.children
    first = box.figure
    assert "PRCC" in first.layout.xaxis.title.text
    assert len(area.outputs) == 1
    controls.children[1].value = "pearson"
    assert box.figure is not first
    assert "Pearson" in box.figure.layout.xaxis.title.text
    controls.children[0].value = "S_2_material"
    assert "S_2_material" in box.figure.layout.title.text
    assert len(area.outputs) == 1  # replaced, not appended


def test_tornado_uses_the_study_reference_members(monkeypatch):
    import plotting

    captured = {}
    monkeypatch.setattr(plotting.monte_carlo, "display", lambda obj: captured.setdefault("obj", obj))
    df = _straw_group(300)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # resolved group: no warning
        plotting.plot_interactive_tornado(
            df, outputs=["S_soil", "S_co2"],
            sensitivity_options={"reference_members": ["TC_burn"]},
        )
    labels = list(captured["obj"].figure.data[0].y)
    assert "TC_inc" in labels and not any("TC_burn" in y for y in labels)
    assert not any("⚠" in y for y in labels)


def test_heatmap_marks_aliases_and_unresolved_groups():
    import plotting

    rng = np.random.default_rng(2)
    n = 300
    a, c = rng.uniform(0, 1, (2, n))
    df = _straw_group(n)
    df["F_a_sample"], df["F_b_sample"] = a, a   # one flow-group draw
    df["S_soil"] = df["S_soil"] + 20 * a
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fig = plotting.plot_sensitivity_heatmap(df, outputs=["S_soil"])
    rows = list(fig.data[0].y)
    assert "F_a (+1)" in rows
    assert "TC_inc ⚠" in rows


def test_sensitivity_options_from_config_and_override():
    from analysis.sensitivity import sensitivity_options

    class Cfg:
        Sensitivity_Reference_Members = ["TC_burn", "not_sampled"]
        Sensitivity_Min_Abs = 0.3
        Sensitivity_Alpha = 0.01
        Sensitivity_R2_Threshold = 0.5

    df = _straw_group(50)
    opts = sensitivity_options(Cfg(), df)
    assert opts == {"reference_members": ["TC_burn"], "min_abs": 0.3,
                    "alpha": 0.01, "r2_threshold": 0.5}
    # No config (Excel study, older YAML): the defaults, no references.
    assert sensitivity_options() == {"reference_members": [], "min_abs": 0.2,
                                     "alpha": 0.05, "r2_threshold": 0.7}
    # The workflow override wins.
    assert sensitivity_options(Cfg(), df, reference_members=["TC_rem"])["reference_members"] == ["TC_rem"]


def test_tornado_rejects_unknown_method():
    import plotting

    with pytest.raises(ValueError):
        plotting.plot_interactive_tornado(_known_structure(20), method="sobol")


def test_heatmap_from_results_and_from_table():
    import plotting

    df = _known_structure(100)
    fig = plotting.plot_sensitivity_heatmap(df)
    hm = fig.data[0]
    assert hm.type == "heatmap"
    assert list(hm.x) == ["S_1_material", "S_2_material"]
    assert list(hm.y)[-1] == "x1"
    table = compute_sensitivity(df, method=("spearman",), verbose=False)
    fig2 = plotting.plot_sensitivity_heatmap(table, method="spearman")
    assert fig2.data[0].type == "heatmap"
    with pytest.raises(ValueError):
        plotting.plot_sensitivity_heatmap(table, method="prcc")


# --------------------------------------------------------------------------
# Integration: a real MC run (T11, n = 30)
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def t11_results():
    from engine.mc_simulation import run_mc_simulation
    from golden_utils import build_case_study_yaml

    parts = build_case_study_yaml(T11_YAML)
    cfg = parts["config_obj"]
    cfg.MC_ITERATIONS = 30
    cfg.MC_SEED = 42
    return run_mc_simulation(
        parts["mfa_system"],
        parts["all_excel_data"],
        parts["dsm_params"],
        parts["fomp_params"],
        cfg,
        parts["process_logic_map"],
        parts["flow_tc_map"],
    )


def test_t11_feedstock_group_drives_the_collector_stock(t11_results):
    table = compute_sensitivity(t11_results, verbose=False)
    # Both feedstock flows share one draw (flow group) -> one input, one alias.
    assert set(table["parameter"]) == {"F_00_01"}
    assert set(table["aliases"]) == {"F_00_02"}
    collector = table[table["output"] == "S_1_material"].iloc[0]
    assert collector["n"] == 30
    assert collector["prcc"] == pytest.approx(1.0, abs=1e-9)
    assert collector["rank"] == 1


def test_t11_pairwise_on_elements_of_one_stock(t11_results):
    # WC and DM are both 50 % of the same stock: difference is zero in every run.
    diffs, summary = pairwise_differences(t11_results, {"WC": "S_1_WC", "DM": "S_1_DM"})
    assert np.allclose(diffs["WC - DM"], 0.0, atol=1e-6)
    assert summary.loc[0, "n"] == 30
    res = ranking_probability(t11_results, {"mat": "S_1_material", "TC": "S_1_TC"})
    assert res["ranking"] == ["mat", "TC"]
    assert res["probability"] == 1.0
