# -*- coding: utf-8 -*-
"""T19_MC_Scenarios — the tutorial's own claims, asserted.

The tutorial text tells a reader what to look for in workflow section 4.1b.
This file checks the model actually does that, so the teaching material cannot
drift away from the engine's behaviour. Every number below is exact arithmetic
on the tutorial's transfer coefficients, not a recorded observation:

    baseline split 0.30 / 0.70   →   scenario split 0.60 / 0.40

        material use   0.60 / 0.30 − 1 = +100%      exactly
        landfill       0.40 / 0.70 − 1 = −3/7       = −42.857142857…%

Both hold *per iteration*, because the shared collected-volume factor divides
out of a ratio. The levels themselves carry CV ≈ 0.20 the whole time — which is
the point: a comparison reported as two overlapping bands looks untestable while
the effect behind it is exact.
"""
from __future__ import annotations

import os
import sys

import pandas as pd
import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import golden_utils  # noqa: E402
from engine import scenario_engine  # noqa: E402
from reporting.mc_dashboard import compute_paired_scenario_stats  # noqa: E402

YAML = os.path.join(
    _ROOT, "01_data", "01_input", "case_studies", "T19_MC_Scenarios", "config.yaml"
)

A0, A1 = 0.30, 0.60          # split to material use: baseline → scenario
KEEP_EFFECT = 100.0 * (A1 - A0) / A0                      # +100 %
DUMP_EFFECT = 100.0 * ((1 - A1) - (1 - A0)) / (1 - A0)    # −3/7 = −42.857142857…%
INPUT_CV = 0.20

S1, S2 = "S1_Cascading", "S2_Cascading_uncertain_decay"


@pytest.fixture(scope="module")
def paired():
    parts = golden_utils.build_case_study_yaml(YAML)
    return scenario_engine.run_paired_mc_analysis(
        parts["config_obj"], parts["mfa_system"], parts["all_excel_data"],
        parts["dsm_params"], parts["fomp_params"], parts["flow_tc_map"],
        parts["process_logic_map"],
        lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
        scenario_definitions=parts.get("scenario_definitions"),
    )


@pytest.fixture(scope="module")
def stats(paired):
    return compute_paired_scenario_stats(paired)


def _row(stats, scenario, metric):
    sel = stats[(stats["Scenario"] == scenario) & (stats["Metric"] == metric)]
    assert not sel.empty, f"{scenario}/{metric} missing from {sorted(set(stats['Metric']))}"
    return sel.iloc[0]


# ── the study is wired the way the tutorial describes ────────────────────────

def test_the_study_is_clean():
    from systemdefiner import storage
    from systemdefiner.health import _model_health

    cfg = storage.load_case_study("T19_MC_Scenarios")
    assert _model_health(cfg) == [], _model_health(cfg)
    assert [s.name for s in cfg.scenarios] == [S1, S2]
    assert all(s.run_mc for s in cfg.scenarios)
    # exactly one lever, on S2, and it is NOT on a splitter TC (see R2b)
    levers = [(s.name, m.parameter_name)
              for s in cfg.scenarios for m in s.modifications if m.uncertainty]
    assert levers == [(S2, "P03_decay_k1 (Labile pool)")]


def test_all_three_systems_ran_every_iteration(paired):
    assert set(paired) == {"baseline", S1, S2}
    counts = {k: len(v) for k, v in paired.items()}
    assert len(set(counts.values())) == 1, counts
    assert counts["baseline"] == 200


def test_draws_are_shared_across_all_three_systems(paired):
    base = paired["baseline"]["F_00_01_sample"].tolist()
    for name in (S1, S2):
        assert paired[name]["F_00_01_sample"].tolist() == base, name


def test_the_levels_really_are_diffuse(stats):
    """Otherwise the tutorial's point — sharp effect, diffuse levels — is moot."""
    assert _row(stats, S1, "S_2_TC")["Baseline_CV"] == pytest.approx(INPUT_CV, rel=0.1)


# ── the lever is mass-safe (it is not part of a normalised split) ────────────

def test_both_scenarios_conserve_mass(paired):
    """A FOMP decay constant can be drawn freely; a splitter TC cannot — see the
    trap described at the end of the tutorial text, and rule R2b."""
    for name in (S1, S2):
        worst = pd.to_numeric(paired[name]["mass_balance_error_rel"]).max()
        assert worst < 1e-9, f"{name}: mass balance error {worst:.2e}"


# ── S1: the effect is exact, per iteration ───────────────────────────────────

def test_s1_material_use_effect_is_exactly_plus_100_percent(stats):
    row = _row(stats, S1, "S_2_TC")
    assert row["Rel_Mean_Pct"] == pytest.approx(KEEP_EFFECT, rel=1e-9)
    assert row["Rel_Std_Pct"] == pytest.approx(0.0, abs=1e-9)
    assert row["Rel_CI95_Lower_Pct"] == pytest.approx(row["Rel_CI95_Upper_Pct"], abs=1e-9)


def test_s1_landfill_effect_is_exactly_minus_three_sevenths(stats):
    row = _row(stats, S1, "S_3_TC")
    assert row["Rel_Mean_Pct"] == pytest.approx(DUMP_EFFECT, rel=1e-9)
    assert row["Rel_Std_Pct"] == pytest.approx(0.0, abs=1e-9)


def test_s1_direction_is_unanimous(stats):
    for metric in ("S_2_TC", "S_3_TC", "S_4_TC"):
        assert _row(stats, S1, metric)["Share_Same_Sign"] == pytest.approx(1.0)


# ── S2: the lever adds spread, and only where it acts ────────────────────────

def test_s2_leaves_material_use_untouched_by_the_lever(stats):
    """The sharpest teaching point in the tutorial: a lever on the landfill
    decay constant cannot reach the material-use stock, so that effect stays
    exactly +100% with no spread even though the scenario is now stochastic."""
    row = _row(stats, S2, "S_2_TC")
    assert row["Rel_Mean_Pct"] == pytest.approx(KEEP_EFFECT, rel=1e-9)
    assert row["Rel_Std_Pct"] == pytest.approx(0.0, abs=1e-9)


def test_s2_adds_real_spread_where_the_lever_acts(stats):
    """Lever uncertainty does NOT cancel — correctly: it is uncertainty about
    how large the intervention's effect is, and it has no baseline counterpart."""
    for metric in ("S_3_TC", "S_4_TC"):
        s1 = _row(stats, S1, metric)["Rel_Std_Pct"]
        s2 = _row(stats, S2, metric)["Rel_Std_Pct"]
        assert s1 == pytest.approx(0.0, abs=1e-9), metric
        assert s2 > 1.0, f"{metric}: lever produced only {s2:.3f}% spread"


def test_s2_interval_is_wider_than_a_point(stats):
    row = _row(stats, S2, "S_4_TC")
    assert row["Rel_CI95_Upper_Pct"] - row["Rel_CI95_Lower_Pct"] > 5.0


def test_s2_effect_still_keeps_its_direction(stats):
    """Spread, but not enough to put the sign in doubt — the number a reviewer
    asks for."""
    for metric in ("S_2_TC", "S_3_TC", "S_4_TC"):
        assert _row(stats, S2, metric)["Share_Same_Sign"] == pytest.approx(1.0)


# ── the golden pin covers the paired path ────────────────────────────────────

def test_golden_reference_pins_the_paired_arrays():
    """Before this tutorial the golden suite ran scenarios and Monte Carlo
    independently and never exercised run_paired_mc_analysis at all."""
    import numpy as np

    ref = np.load(
        os.path.join(_ROOT, "04_tests", "golden", "T19_MC_Scenarios.npz"),
        allow_pickle=True,
    )
    paired_keys = [k for k in ref.files if k.startswith("paired/")]
    assert paired_keys, "golden reference contains no paired/ arrays"
    for system in ("baseline", S1, S2):
        assert any(k.startswith(f"paired/{system}/") for k in paired_keys), system
