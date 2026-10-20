# -*- coding: utf-8 -*-
"""Paired MC checked against a model with a closed-form answer.

Every other test of this engine asserts a *relation* — a sign, an ordering, a
machine-zero. None of them checks the numbers against a value derived
independently, so a systematic bias would pass all of them. This file fixes
that with a model simple enough to solve by hand.

**The model.** Constant inflow ``I`` into a splitter with transfer coefficient
``a`` to a pass-through stock, over ``T`` years::

    S_keep = a · I · T

and the input flow is multiplied per iteration by ``m ~ N(1, s)``. Then, with
``a₀`` the baseline coefficient and ``a₁`` the scenario's::

    Baseline_Mean = a₀·I·T          Scenario_Mean = a₁·I·T
    Diff_Mean     = (a₁−a₀)·I·T
    Baseline_CV   = Diff_CV = s     ← equal; see below
    Rel effect    = (a₁−a₀)/a₀      exactly, with ZERO spread

The last two lines are the point. The absolute difference scales with the
shared input, so its coefficient of variation does **not** shrink — an earlier
test asserting ``Diff_CV < Baseline_CV`` passed only on a 3e-16 floating-point
gap. The relative effect is what cancels: the common factor ``m`` divides out
iteration by iteration, leaving a ratio claim ("+8.8%") sharply determined even
though both levels are diffuse.
"""
from __future__ import annotations

import math
import os
import sys

import pytest
import yaml

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import golden_utils  # noqa: E402
from engine import scenario_engine  # noqa: E402
from reporting.mc_dashboard import compute_paired_scenario_stats  # noqa: E402

A0, A1 = 0.6, 0.8          # baseline / scenario transfer coefficient
INFLOW = 100.0
START, END = 2020, 2035
YEARS = END - START + 1
SIGMA = 0.15               # CV of the shared input multiplier
N = 600

# Monte Carlo standard error of a mean over N draws of a CV-σ variable. Three
# of these is the tolerance: tighter would fail on sampling noise, looser would
# not detect a real bias.
SE = SIGMA / math.sqrt(N)
TOL = 3 * SE


def _study(scenarios, mc_params, iterations=N, seed="42"):
    return {
        "name": "analytic",
        "model": {
            "start_year": START, "end_year": END, "elements": ["material"],
            "run_scenario_analysis": True, "run_monte_carlo": False,
            "run_dsm_calculation": False, "run_fomp_calculation": False,
            "mc_iterations": iterations, "mc_seed": seed,
            "selected_scenarios": [s["name"] for s in scenarios][:4] + [""] * 4,
        },
        "processes": [
            {"id": 0, "name": "Source", "logic": "Input"},
            {"id": 1, "name": "Split", "logic": "Splitter", "tc_config": "Static"},
            {"id": 2, "name": "Keep", "logic": "Pass-through", "stock": "Stock"},
            {"id": 3, "name": "Lose", "logic": "Pass-through", "stock": "Stock"},
        ],
        "flows": [
            {"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1},
            {"id": "F_01_02", "name": "keep", "from_process": 1, "to_process": 2},
            {"id": "F_01_03", "name": "lose", "from_process": 1, "to_process": 3},
        ],
        "transfer_coefficients": [
            {"process_id": 1, "flow_id": "F_01_02", "values": {"material": A0}},
            {"process_id": 1, "flow_id": "F_01_03", "values": {"material": 1 - A0}},
        ],
        "flow_data": [{"flow_id": "F_00_01", "values": {START: INFLOW, END: INFLOW}}],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {"material": 1.0}}],
        "scenarios": scenarios,
        "mc_parameters": mc_params,
    }


def _input_uncertainty(std=SIGMA):
    return [{
        "parameter_id": "F_00_01", "enabled": True, "distribution": "normal",
        "mean": 1.0, "std": std, "operation": "multiply",
    }]


def _shift_tc(name="MoreKeep", a=A1, unc=None):
    keep = {"parameter_name": "TC_E1_01_02", "parameter_type": "TC",
            "operation": "replace", "new_value": a}
    if unc:
        keep["uncertainty"] = unc
    return {
        "name": name, "run_mc": True,
        "modifications": [
            keep,
            {"parameter_name": "TC_E1_01_03", "parameter_type": "TC",
             "operation": "replace", "new_value": 1 - a},
        ],
    }


def _run(tmp_path, study):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(study), encoding="utf-8")
    parts = golden_utils.build_case_study_yaml(str(path))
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
def keep_row(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("analytic")
    results = _run(tmp, _study([_shift_tc()], _input_uncertainty()))
    stats = compute_paired_scenario_stats(results)
    row = stats[stats["Metric"] == "S_2_material"].iloc[0]
    return results, row


# ── levels and difference match closed form ──────────────────────────────────

def test_baseline_mean_matches_closed_form(keep_row):
    _, row = keep_row
    assert row["Baseline_Mean"] == pytest.approx(A0 * INFLOW * YEARS, rel=TOL)


def test_scenario_mean_matches_closed_form(keep_row):
    _, row = keep_row
    assert row["Scenario_Mean"] == pytest.approx(A1 * INFLOW * YEARS, rel=TOL)


def test_difference_mean_matches_closed_form(keep_row):
    _, row = keep_row
    assert row["Diff_Mean"] == pytest.approx((A1 - A0) * INFLOW * YEARS, rel=TOL)


def test_level_cv_matches_the_input_cv(keep_row):
    _, row = keep_row
    assert row["Baseline_CV"] == pytest.approx(SIGMA, rel=0.1)


# ── the two claims that are easy to get backwards ────────────────────────────

def test_absolute_difference_cv_equals_the_level_cv(keep_row):
    """Multiplicative shared uncertainty does NOT shrink the absolute spread."""
    _, row = keep_row
    assert row["Diff_CV"] == pytest.approx(row["Baseline_CV"], rel=1e-9)


def test_relative_effect_is_exact_and_has_no_spread(keep_row):
    """What actually cancels, and the form most claims take."""
    _, row = keep_row
    assert row["Rel_Mean_Pct"] == pytest.approx(100 * (A1 - A0) / A0, rel=1e-9)
    assert row["Rel_Std_Pct"] == pytest.approx(0.0, abs=1e-9)
    assert row["Rel_CI95_Lower_Pct"] == pytest.approx(row["Rel_CI95_Upper_Pct"], rel=1e-9)


def test_direction_is_unanimous(keep_row):
    _, row = keep_row
    assert row["Share_Same_Sign"] == pytest.approx(1.0)
    assert row["N_Paired"] == N


# ── pairing is visible in the output, not just in the logs ───────────────────

def test_shared_draws_are_identical_across_systems(keep_row):
    """The verification the plan asked for, now possible: flow samples used to
    be omitted from the results, so the family that carries most shared
    uncertainty was the one nobody could audit."""
    results, _ = keep_row
    base, scen = results["baseline"], results["MoreKeep"]
    assert "F_00_01_sample" in base.columns, sorted(base.columns)
    assert base["F_00_01_sample"].tolist() == scen["F_00_01_sample"].tolist()


def test_sampled_input_reproduces_the_declared_distribution(keep_row):
    results, _ = keep_row
    draws = results["baseline"]["F_00_01_sample"]
    assert draws.mean() == pytest.approx(1.0, abs=TOL)
    assert draws.std(ddof=1) == pytest.approx(SIGMA, rel=0.1)


# ── a lever adds spread to the relative effect, in the right amount ──────────

def test_lever_spread_propagates_to_the_relative_effect(tmp_path):
    """With the input factor divided out, the relative effect is
    (a₁−a₀)/a₀ with a₁ ~ N(A1, σ_a) — so its standard deviation is σ_a/a₀,
    independent of the input uncertainty entirely.
    """
    sigma_a = 0.04
    study = _study(
        [_shift_tc(unc={"distribution": "normal", "mean": A1, "std": sigma_a})],
        _input_uncertainty(),
    )
    row = compute_paired_scenario_stats(_run(tmp_path, study))
    row = row[row["Metric"] == "S_2_material"].iloc[0]

    assert row["Rel_Std_Pct"] == pytest.approx(100 * sigma_a / A0, rel=3 * TOL)
    assert row["Rel_Mean_Pct"] == pytest.approx(100 * (A1 - A0) / A0, rel=10 * TOL)


# ── an effect smaller than the level uncertainty is still detectable ─────────

def test_a_small_effect_survives_large_shared_uncertainty(tmp_path):
    """The situation that motivated the whole feature: a +1.7% effect against a
    30% level CV. Reported as two level distributions it looks untestable;
    per-iteration it is unanimous and sharp."""
    a1 = 0.61  # +1.67% relative
    study = _study([_shift_tc(a=a1)], _input_uncertainty(std=0.30))
    row = compute_paired_scenario_stats(_run(tmp_path, study))
    row = row[row["Metric"] == "S_2_material"].iloc[0]

    assert row["Baseline_CV"] > 0.25            # levels overlap heavily
    assert row["Share_Same_Sign"] == pytest.approx(1.0)
    assert row["Rel_Mean_Pct"] == pytest.approx(100 * (a1 - A0) / A0, rel=1e-9)
    assert row["Rel_Std_Pct"] == pytest.approx(0.0, abs=1e-9)


# ── non-normal levers are sampled, not silently ignored ──────────────────────

@pytest.mark.parametrize(
    "unc",
    [
        {"distribution": "uniform", "min": 0.75, "max": 0.85},
        {"distribution": "triangular", "min": 0.75, "mode": 0.80, "max": 0.85},
        {"distribution": "lognormal", "mean": 0.8, "std": 0.03},
    ],
    ids=["uniform", "triangular", "lognormal"],
)
def test_every_lever_distribution_produces_spread(tmp_path, unc):
    study = _study([_shift_tc(unc=unc)], _input_uncertainty(), iterations=120)
    row = compute_paired_scenario_stats(_run(tmp_path, study))
    row = row[row["Metric"] == "S_2_material"].iloc[0]
    assert row["Rel_Std_Pct"] > 0.5, f"{unc['distribution']} lever produced no spread"


# ── the real desync trigger, not a synthetic one ─────────────────────────────

def test_pairing_survives_the_tc_normalisation_retry_path(tmp_path):
    """The mechanism the substream design exists for, exercised for real.

    ``normalize_tc_updates`` rejection-resamples when a normalised TC falls
    outside its declared bounds, and it normalises against *this system's* TC
    values — so a scenario that moves a sibling TC changes how often the retry
    loop fires. On a single shared generator that difference desynchronises
    every later draw in the iteration; the elsewhere-tested version of this
    perturbs the stream by hand, which proves the principle but not the wiring.

    Here the scenario moves ``TC_E1_01_02`` while Monte Carlo samples the
    *sibling* ``TC_E1_01_03`` under tight bounds, so the background TC entry is
    not suppressed and the two systems genuinely normalise differently. The
    shared input-flow draw must still be identical, iteration for iteration.
    """
    study = _study(
        [{
            "name": "ShiftOne", "run_mc": True,
            # Only one side is moved, deliberately: touching both would suppress
            # the background TC entry and the retry paths would coincide again.
            "modifications": [
                {"parameter_name": "TC_E1_01_02", "parameter_type": "TC",
                 "operation": "replace", "new_value": 0.75},
            ],
        }],
        _input_uncertainty()
        + [{
            "parameter_id": "TC_E1_01_03", "enabled": True,
            "distribution": "normal", "mean": 0.4, "std": 0.12,
            # Bounds are what make normalisation reject and resample.
            "min": 0.30, "max": 0.50, "operation": "set",
        }],
        iterations=200,
    )
    results = _run(tmp_path, study)
    base, scen = results["baseline"], results["ShiftOne"]

    assert len(base) == len(scen) == 200
    assert base["F_00_01_sample"].tolist() == scen["F_00_01_sample"].tolist(), (
        "the shared input draw diverged between baseline and scenario — the "
        "TC normalisation retry loop leaked into a shared stream"
    )


# ── a bounded TC group that no scenario touches must realise identically ─────

#: Three shares of one splitter: one tight range, two wide ones. The wide
#: members move the raw sum, so the tight member's normalised value leaves its
#: range in about a third of the iterations and the rejection retry fires.
_GROUP = {
    "TC_E1_02_03": (0.45, 0.50, 0.55),
    "TC_E1_02_04": (0.10, 0.30, 0.50),
    "TC_E1_02_05": (0.05, 0.20, 0.35),
}


def _two_stage_study(iterations):
    """P1 splits the input into P2 and a loss; P2 splits into three stocks.

    Monte Carlo samples the P2 group under bounds; the scenario moves only
    P1's split, so P2's group is untouched by the scenario.
    """
    trimode = [
        {"parameter_id": tc, "enabled": True, "distribution": "triangular",
         "min": lo, "mode": mode, "max": hi, "operation": "set"}
        for tc, (lo, mode, hi) in _GROUP.items()
    ]
    stock = {"logic": "Pass-through", "stock": "Stock"}
    return {
        "name": "two_stage",
        "model": {
            "start_year": START, "end_year": END, "elements": ["material"],
            "run_scenario_analysis": True, "run_monte_carlo": False,
            "run_dsm_calculation": False, "run_fomp_calculation": False,
            "mc_iterations": iterations, "mc_seed": "42",
            "selected_scenarios": ["MoveP1"] + [""] * 7,
        },
        "processes": [
            {"id": 0, "name": "Source", "logic": "Input"},
            {"id": 1, "name": "First split", "logic": "Splitter", "tc_config": "Static"},
            {"id": 2, "name": "Second split", "logic": "Splitter", "tc_config": "Static"},
            {"id": 3, "name": "A", **stock},
            {"id": 4, "name": "B", **stock},
            {"id": 5, "name": "C", **stock},
            {"id": 6, "name": "Loss", **stock},
        ],
        "flows": [
            {"id": "F_00_01", "name": "in", "from_process": 0, "to_process": 1},
            {"id": "F_01_02", "name": "on", "from_process": 1, "to_process": 2},
            {"id": "F_01_06", "name": "loss", "from_process": 1, "to_process": 6},
            {"id": "F_02_03", "name": "a", "from_process": 2, "to_process": 3},
            {"id": "F_02_04", "name": "b", "from_process": 2, "to_process": 4},
            {"id": "F_02_05", "name": "c", "from_process": 2, "to_process": 5},
        ],
        "transfer_coefficients": [
            {"process_id": 1, "flow_id": "F_01_02", "values": {"material": 0.9}},
            {"process_id": 1, "flow_id": "F_01_06", "values": {"material": 0.1}},
            {"process_id": 2, "flow_id": "F_02_03", "values": {"material": 0.5}},
            {"process_id": 2, "flow_id": "F_02_04", "values": {"material": 0.3}},
            {"process_id": 2, "flow_id": "F_02_05", "values": {"material": 0.2}},
        ],
        "flow_data": [{"flow_id": "F_00_01", "values": {START: INFLOW, END: INFLOW}}],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {"material": 1.0}}],
        "scenarios": [{
            "name": "MoveP1", "run_mc": True,
            "modifications": [
                {"parameter_name": "TC_E1_01_02", "parameter_type": "TC",
                 "operation": "replace", "new_value": 0.7},
                {"parameter_name": "TC_E1_01_06", "parameter_type": "TC",
                 "operation": "replace", "new_value": 0.3},
            ],
        }],
        "mc_parameters": _input_uncertainty() + trimode,
    }


def _attempt_zero_rejected(seed, iteration):
    """True when the first normalisation of this iteration's draw leaves a range."""
    from engine.mc_simulation import _sample_parameters_paired

    defs = {
        tc: {"distribution": "triangular", "min": lo, "mode": mode, "max": hi}
        for tc, (lo, mode, hi) in _GROUP.items()
    }
    raw = _sample_parameters_paired(defs, seed, iteration)
    total = sum(raw.values())
    return any(
        not (_GROUP[tc][0] <= raw[tc] / total <= _GROUP[tc][2]) for tc in _GROUP
    )


def test_untouched_bounded_tc_group_is_identical_in_every_system(tmp_path):
    """The 2026-10-13 desync (JIE R1: 86 of 2,000 iterations), reproduced.

    The rejection retry of a bounded TC group used to draw from a stream keyed
    per *system*, so in every iteration where the first normalised draw left a
    range, baseline and scenario retried with different numbers — although the
    scenario never touches this group. Keyed per group, the group realises
    identically in every system.
    """
    n = 120
    results = _run(tmp_path, _two_stage_study(n))
    base, scen = results["baseline"], results["MoveP1"]
    assert len(base) == len(scen) == n

    retried = [it for it in range(1, n + 1) if _attempt_zero_rejected(42, it)]
    assert len(retried) >= 10, "the test must exercise the retry path"

    for tc in _GROUP:
        col = f"{tc}_sample"
        assert base[col].tolist() == scen[col].tolist(), (
            f"{col} differs between baseline and scenario — the normalisation "
            "retry stream is not keyed per group"
        )
    # The scenario does move what it touches.
    assert (scen["S_6_material"] > base["S_6_material"]).all()


def test_fallback_counters_are_in_the_summary_and_absent_when_zero(tmp_path):
    results = _run(tmp_path, _two_stage_study(30))
    for frame in results.values():
        summary = frame.attrs["mc_summary"]
        assert summary["n_tc_rejection_fallbacks"] == 0
        assert summary["n_physical_bound_clamps"] == 0
        # A healthy run keeps its result shape: zero counters are not columns.
        assert "tc_rejection_fallbacks" not in frame.columns
        assert "physical_bound_clamps" not in frame.columns


def test_rejection_fallback_is_counted():
    """Impossible ranges: the retry gives up, and the fallback is counted."""
    from types import SimpleNamespace

    import numpy as np

    from engine.mc_simulation import normalize_tc_updates

    system = SimpleNamespace(FlowDict={
        "F_01_02": SimpleNamespace(P_Start=1), "F_01_03": SimpleNamespace(P_Start=1),
    })
    defs = {  # both shares must exceed 0.6 — never true after normalising
        "TC_E1_01_02": {"distribution": "uniform", "min": 0.6, "max": 0.9},
        "TC_E1_01_03": {"distribution": "uniform", "min": 0.6, "max": 0.9},
    }
    stats = {}
    normalize_tc_updates(
        {"TC_E1_01_02": 0.7, "TC_E1_01_03": 0.8}, system, uncertainty_params=defs,
        rng=np.random.default_rng(1), max_retries=5, stats=stats,
    )
    assert stats["tc_rejection_fallbacks"] == {1: 1}
