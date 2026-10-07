# -*- coding: utf-8 -*-
"""Monte Carlo inside scenarios, end to end.

The strongest test here is ``test_null_scenario_difference_is_machine_zero``: a
scenario whose modifications cancel out must produce a paired difference
distribution that is exactly zero. If pairing is ever broken — by a shared RNG
stream, a misaligned iteration index, an extra draw somewhere — that test fails
loudly instead of the difference quietly acquiring a spread that looks like a
real (but meaningless) uncertainty band.
"""
from __future__ import annotations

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


def _study(scenarios, mc_params=None, iterations=12, seed="42"):
    """A splitter with a stock, so scenario changes move a solved stock value."""
    return {
        "name": "mcscen",
        "model": {
            "start_year": 2020,
            "end_year": 2035,
            "elements": ["material"],
            "unit_of_measurement": "Mg",
            "run_scenario_analysis": True,
            "run_monte_carlo": False,
            "run_dsm_calculation": False,
            "run_fomp_calculation": False,
            "mc_iterations": iterations,
            "mc_seed": seed,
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
            {"process_id": 1, "flow_id": "F_01_02", "values": {"material": 0.6}},
            {"process_id": 1, "flow_id": "F_01_03", "values": {"material": 0.4}},
        ],
        "flow_data": [
            {"flow_id": "F_00_01", "values": {2020: 100.0, 2035: 100.0}}
        ],
        "flow_compositions": [{"flow_id": "F_00_01", "values": {"material": 1.0}}],
        "scenarios": scenarios,
        "mc_parameters": mc_params or [],
    }


def _mod(param, op="replace", value=0.0, unc=None, start=None, end=None):
    m = {
        "parameter_name": param,
        "parameter_type": "TC",
        "operation": op,
        "new_value": value,
        "start_year": start,
        "end_year": end,
    }
    if unc:
        m["uncertainty"] = unc
    return m


def _background_mc():
    """Uncertainty on the input flow — shared by baseline and every scenario,
    so it is the part that must cancel in the difference."""
    return [
        {
            "parameter_id": "F_00_01",
            "enabled": True,
            "distribution": "normal",
            "mean": 1.0,
            "std": 0.15,
            "operation": "multiply",
        }
    ]


def _run(tmp_path, study):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(study), encoding="utf-8")
    parts = golden_utils.build_case_study_yaml(str(path))
    return scenario_engine.run_paired_mc_analysis(
        parts["config_obj"],
        parts["mfa_system"],
        parts["all_excel_data"],
        parts["dsm_params"],
        parts["fomp_params"],
        parts["flow_tc_map"],
        parts["process_logic_map"],
        initial_stock_configs=parts.get("initial_stock_configs"),
        lfg_params=parts["lfg_params"],
        bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
        scenario_definitions=parts.get("scenario_definitions"),
    )


# ── the flag gates everything ────────────────────────────────────────────────

def test_no_scenario_with_run_mc_is_a_no_op(tmp_path):
    """The default. Every existing study must be unaffected."""
    study = _study(
        [{"name": "S1", "run_mc": False, "modifications": [_mod("TC_E1_01_02", value=0.8)]}],
        mc_params=_background_mc(),
    )
    assert _run(tmp_path, study) == {}


# ── the strongest test ───────────────────────────────────────────────────────

def test_null_scenario_difference_is_machine_zero(tmp_path):
    """A scenario that changes nothing must difference to exactly zero.

    `multiply 1.0` is a real modification that the engine applies; it just
    happens to be the identity. If baseline and scenario were drawing
    independently, the input-flow uncertainty (CV 0.15) would show up here as a
    large spurious spread.
    """
    study = _study(
        [{
            "name": "Null",
            "run_mc": True,
            "modifications": [
                _mod("TC_E1_01_02", op="multiply", value=1.0),
                _mod("TC_E1_01_03", op="multiply", value=1.0),
            ],
        }],
        mc_params=_background_mc(),
    )
    results = _run(tmp_path, study)
    assert set(results) == {"baseline", "Null"}
    assert len(results["baseline"]) > 0

    stats = compute_paired_scenario_stats(results)
    assert not stats.empty, "no comparable metrics found"

    for _, row in stats.iterrows():
        assert row["Diff_Mean"] == pytest.approx(0.0, abs=1e-9), row["Metric"]
        assert row["Diff_Std"] == pytest.approx(0.0, abs=1e-9), row["Metric"]

    # And the baseline genuinely varied — otherwise the test above is vacuous.
    assert stats["Baseline_CV"].max() > 0.01, (
        "baseline did not vary, so a zero difference proves nothing"
    )


def test_a_real_scenario_produces_a_nonzero_paired_effect(tmp_path):
    study = _study(
        [{
            "name": "MoreKeep",
            "run_mc": True,
            "modifications": [
                _mod("TC_E1_01_02", value=0.8),
                _mod("TC_E1_01_03", value=0.2),
            ],
        }],
        mc_params=_background_mc(),
    )
    stats = compute_paired_scenario_stats(_run(tmp_path, study))
    assert not stats.empty
    keep = stats[stats["Metric"].str.contains("S_2")]
    assert not keep.empty, sorted(stats["Metric"])
    row = keep.iloc[0]
    assert row["Diff_Mean"] > 0
    # Shared input uncertainty cancels, so the direction should be unanimous
    # even though the level CV is large.
    assert row["Share_Same_Sign"] == pytest.approx(1.0)


def test_absolute_difference_does_not_shrink_under_proportional_uncertainty(tmp_path):
    """The honest statement, and a correction to an earlier version of this test.

    With a MULTIPLICATIVE shared input the effect scales with the input, so the
    absolute difference has exactly the same coefficient of variation as the
    baseline — nothing cancels in relative terms. An earlier version asserted
    ``Diff_CV < Baseline_CV`` and passed only on floating-point noise: the two
    values differed by 3e-16, and on the sibling metric the same comparison came
    out False.

    What DOES cancel is the relative effect; see the next test.
    """
    study = _study(
        [{
            "name": "MoreKeep",
            "run_mc": True,
            "modifications": [
                _mod("TC_E1_01_02", value=0.8),
                _mod("TC_E1_01_03", value=0.2),
            ],
        }],
        mc_params=_background_mc(),
    )
    stats = compute_paired_scenario_stats(_run(tmp_path, study))
    row = stats[stats["Metric"].str.contains("S_2")].iloc[0]
    assert row["Baseline_CV"] > 0.05
    assert row["Diff_CV"] == pytest.approx(row["Baseline_CV"], rel=1e-9)


def test_relative_effect_is_sharply_determined(tmp_path):
    """The cancellation that is real, and the claim the engine exists to support.

    Per iteration the shared input factor divides out of
    (scenario − baseline)/baseline, so a pure TC scenario has a relative effect
    with essentially zero spread even though both levels have CV ≈ 0.15.
    Here 0.6 → 0.8 on the keep branch is exactly +1/3.
    """
    study = _study(
        [{
            "name": "MoreKeep",
            "run_mc": True,
            "modifications": [
                _mod("TC_E1_01_02", value=0.8),
                _mod("TC_E1_01_03", value=0.2),
            ],
        }],
        mc_params=_background_mc(),
    )
    stats = compute_paired_scenario_stats(_run(tmp_path, study))
    row = stats[stats["Metric"].str.contains("S_2")].iloc[0]

    assert row["Rel_Mean_Pct"] == pytest.approx(100.0 * (0.8 - 0.6) / 0.6, rel=1e-6)
    assert row["Rel_Std_Pct"] == pytest.approx(0.0, abs=1e-9)
    # …while the levels themselves are anything but sharp.
    assert row["Baseline_CV"] > 0.05


# ── seed handling ────────────────────────────────────────────────────────────

def test_unresolvable_seed_is_refused(tmp_path):
    """Unseeded draws cannot pair, so a meaningless difference must not be
    reported as if it were one."""
    study = _study(
        [{"name": "S1", "run_mc": True,
          "modifications": [_mod("TC_E1_01_02", op="multiply", value=1.0)]}],
        mc_params=_background_mc(),
        seed="random",
    )
    with pytest.raises(ValueError, match="requires a fixed seed"):
        _run(tmp_path, study)


def test_reruns_are_reproducible(tmp_path):
    study = _study(
        [{"name": "S1", "run_mc": True,
          "modifications": [_mod("TC_E1_01_02", value=0.8),
                            _mod("TC_E1_01_03", value=0.2)]}],
        mc_params=_background_mc(),
    )
    a = compute_paired_scenario_stats(_run(tmp_path, study))
    b = compute_paired_scenario_stats(_run(tmp_path, study))
    assert a["Diff_Mean"].tolist() == b["Diff_Mean"].tolist()


# ── scenario levers ──────────────────────────────────────────────────────────

def test_a_lever_adds_spread_to_the_difference(tmp_path):
    """Lever uncertainty is uncertainty about the intervention, so unlike
    background uncertainty it does NOT cancel — that is correct, and it is what
    a reader wants to know about."""
    fixed = _study(
        [{"name": "S1", "run_mc": True,
          "modifications": [_mod("TC_E1_01_02", value=0.8),
                            _mod("TC_E1_01_03", value=0.2)]}],
        mc_params=_background_mc(),
    )
    levered = _study(
        [{"name": "S1", "run_mc": True,
          "modifications": [
              _mod("TC_E1_01_02", value=0.8,
                   unc={"distribution": "normal", "mean": 0.8, "std": 0.05}),
              _mod("TC_E1_01_03", value=0.2),
          ]}],
        mc_params=_background_mc(),
    )
    fixed_std = compute_paired_scenario_stats(_run(tmp_path, fixed))["Diff_Std"].max()
    lever_std = compute_paired_scenario_stats(_run(tmp_path, levered))["Diff_Std"].max()
    assert lever_std > fixed_std


def test_adding_a_lever_to_one_scenario_leaves_another_untouched(tmp_path):
    """The property identity-keyed substreams buy, at the level a user sees."""
    def build(second_has_lever):
        return _study(
            [
                {"name": "A", "run_mc": True,
                 "modifications": [_mod("TC_E1_01_02", value=0.8),
                                   _mod("TC_E1_01_03", value=0.2)]},
                {"name": "B", "run_mc": True,
                 "modifications": [
                     _mod("TC_E1_01_02", value=0.7,
                          unc=({"distribution": "normal", "mean": 0.7, "std": 0.05}
                               if second_has_lever else None)),
                     _mod("TC_E1_01_03", value=0.3),
                 ]},
            ],
            mc_params=_background_mc(),
        )

    without = compute_paired_scenario_stats(_run(tmp_path, build(False)))
    with_lever = compute_paired_scenario_stats(_run(tmp_path, build(True)))

    a_without = without[without["Scenario"] == "A"]["Diff_Mean"].tolist()
    a_with = with_lever[with_lever["Scenario"] == "A"]["Diff_Mean"].tolist()
    assert a_without == a_with, "scenario A's draws moved when B gained a lever"


# ── background suppression ───────────────────────────────────────────────────

def test_scenario_modification_supersedes_an_overlapping_background_param(tmp_path):
    """MC draws land on top of scenario changes, so a background 'set' on the
    same parameter would overwrite the scenario outright. The scenario's own
    declaration wins instead — which is what makes "hold this at the scenario's
    value" expressible without a separate override list."""
    mc = _background_mc() + [
        {
            "parameter_id": "TC_E1_01_02",
            "enabled": True,
            "distribution": "normal",
            "mean": 0.6,
            "std": 0.05,
            "operation": "set",
        }
    ]
    study = _study(
        [{"name": "Pin", "run_mc": True,
          "modifications": [_mod("TC_E1_01_02", value=0.8),
                            _mod("TC_E1_01_03", value=0.2)]}],
        mc_params=mc,
    )
    results = _run(tmp_path, study)
    stats = compute_paired_scenario_stats(results)
    row = stats[stats["Metric"].str.contains("S_2")].iloc[0]
    # Had the background 'set' still applied, the scenario's 0.8 would have been
    # overwritten by draws centred on 0.6 and the effect would average out.
    assert row["Diff_Mean"] > 0
    assert row["Share_Same_Sign"] == pytest.approx(1.0)


# ── initial-stock modifications ──────────────────────────────────────────────

def test_initial_stock_modification_reaches_the_paired_scenario(tmp_path):
    """An 'IS' modification must change the scenario's opening stock.

    The paired runner used to compute the scenario's initial-stock configs and
    then drop them, so the scenario solved with the baseline opening stock and
    the paired difference on S_2 was exactly zero.
    """
    study = _study(
        [{
            "name": "BiggerStock",
            "run_mc": True,
            "modifications": [{
                "parameter_name": "P02_IS_material_quantity",
                "parameter_type": "IS",
                "operation": "replace",
                "new_value": 500.0,
            }],
        }],
        mc_params=_background_mc(),
    )
    study["initial_stocks"] = [
        {"process_id": 2, "material_quantity": 100.0,
         "composition": {"material": 1.0}},
    ]
    stats = compute_paired_scenario_stats(_run(tmp_path, study))
    keep = stats[stats["Metric"].str.contains("S_2")]
    assert not keep.empty, sorted(stats["Metric"])
    # Opening stock 100 -> 500; the shared inflow uncertainty cancels, so the
    # difference is the 400 Mg offset in every iteration.
    assert keep.iloc[0]["Diff_Mean"] == pytest.approx(400.0, rel=1e-6)
    assert keep.iloc[0]["Diff_Std"] == pytest.approx(0.0, abs=1e-6)


# ── iteration alignment ──────────────────────────────────────────────────────

def test_every_system_reports_the_same_iterations(tmp_path):
    study = _study(
        [{"name": "A", "run_mc": True,
          "modifications": [_mod("TC_E1_01_02", value=0.8),
                            _mod("TC_E1_01_03", value=0.2)]},
         {"name": "B", "run_mc": True,
          "modifications": [_mod("TC_E1_01_02", value=0.5),
                            _mod("TC_E1_01_03", value=0.5)]}],
        mc_params=_background_mc(),
    )
    results = _run(tmp_path, study)
    iters = [sorted(df["_iteration"]) for df in results.values()]
    assert all(x == iters[0] for x in iters), "systems disagree on iteration set"


def test_stats_are_empty_without_scenarios():
    assert compute_paired_scenario_stats({}).empty
    assert compute_paired_scenario_stats({"baseline": None} if False else {}).empty
