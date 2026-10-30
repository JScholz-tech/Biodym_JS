# -*- coding: utf-8 -*-
"""Scenario/MC window-safety consistency rules (R1-R4, R7) + TC interpolation.

Each rule here guards a behaviour that produces a plausible-looking WRONG
result rather than an error:

* **R1** — scenario/MC year bounds are inclusive, so adjacent windows sharing a
  boundary year both apply and ``multiply`` compounds there.
* **R2** — the scenario engine never renormalises transfer coefficients, unlike
  the baseline path (``data_loader.normalize_dynamic_tcs_by_process``).
* **R3** — a DSM process whose outflows carry no TCs is split *equally*.
* **R4** — a calculation module enabled with no process using its logic.
* **R7** — a parameter driven by both a scenario and Monte Carlo; MC ``set``
  silently discards the scenario modification.
* **R8** — a scenario year window on a parameter that is one value per run
  (DSM/FOMP constant, initial stock, static TC) is ignored by the engine.

Plus a regression pinning ``evaluate_tc_at_year`` to the loader's *linear
interpolation* of dynamic TCs (they do not step-hold).

Synthetic fixtures only — no case-study data.
"""
from __future__ import annotations

import pytest

from systemdefiner.consistency import check_config_consistency, evaluate_tc_at_year
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DynamicTCPoint,
    Flow,
    McParameter,
    ModelSettings,
    Process,
    ProcessLogic,
    ScenarioDefinition,
    ScenarioModification,
    StockConfig,
    TCConfig,
    TransferCoefficient,
)


# ── helpers ──────────────────────────────────────────────────────────────────

def _errors(cfg) -> list[str]:
    return [i["message"] for i in check_config_consistency(cfg) if i["level"] == "error"]


def _warns(cfg) -> list[str]:
    return [i["message"] for i in check_config_consistency(cfg) if i["level"] == "warn"]


def _matching(msgs, *needles) -> list[str]:
    return [m for m in msgs if all(n in m for n in needles)]


def _splitter_cfg(logic=ProcessLogic.splitter, tc_a=0.6, tc_b=0.4):
    """P0 → P1(logic) → {P2, P3}, with a TC on each of P1's two outflows.

    The minimal shape R2 and R3 care about: one process, two outflows, a split
    that must sum to 1.
    """
    cfg = CaseStudyConfig(
        name="synthetic",
        model=ModelSettings(start_year=2020, end_year=2050, elements=["material", "DM"]),
        processes=[
            Process(id=0, name="Environment", logic=ProcessLogic.input,
                    tc_config=TCConfig.no_tc, stock=StockConfig.no_stock),
            Process(id=1, name="Sorting", logic=logic,
                    tc_config=TCConfig.static, stock=StockConfig.no_stock),
            Process(id=2, name="Recycling", logic=ProcessLogic.pass_through,
                    tc_config=TCConfig.no_tc, stock=StockConfig.no_stock),
            Process(id=3, name="Disposal", logic=ProcessLogic.pass_through,
                    tc_config=TCConfig.no_tc, stock=StockConfig.no_stock),
        ],
        flows=[
            Flow(id="F_00_01", name="Input", from_process=0, to_process=1),
            Flow(id="F_01_02", name="To recycling", from_process=1, to_process=2),
            Flow(id="F_01_03", name="To disposal", from_process=1, to_process=3),
        ],
        transfer_coefficients=[
            TransferCoefficient(process_id=1, flow_id="F_01_02", values={"material": tc_a}),
            TransferCoefficient(process_id=1, flow_id="F_01_03", values={"material": tc_b}),
        ],
    )
    # Leave the module flags at their schema default (True). R4 only fires when
    # a module is switched OFF while processes are configured for it, so the
    # defaults are quiet here whatever `logic` the fixture is built with —
    # including the DSM variants used by the R2 exemption and R3 tests.
    assert cfg.model.run_dsm_calculation and cfg.model.run_fomp_calculation
    return cfg


def _scenario(cfg, name, *mods):
    cfg.scenarios = [ScenarioDefinition(name=name, modifications=list(mods))]
    return cfg


def _mod(param, op, value, start=None, end=None):
    return ScenarioModification(
        parameter_name=param, parameter_type="TC", operation=op,
        new_value=value, start_year=start, end_year=end,
    )


# ══════════════════════════════════════════════════════════════════════════════
# R1 — inclusive bounds mean adjacent windows overlap
# ══════════════════════════════════════════════════════════════════════════════

def test_r1_multiply_overlap_is_an_error_and_names_the_shared_year():
    """(2035, 2040) and (2040, 2045) both cover 2040 — multiply compounds."""
    cfg = _splitter_cfg()
    _scenario(
        cfg, "Compounding",
        _mod("TC_E1_01_02", "multiply", 0.8826, 2035, 2040),
        _mod("TC_E1_01_02", "multiply", 0.813, 2040, 2045),
    )
    hits = _matching(_errors(cfg), "TC_E1_01_02", "2040", "compound")
    assert hits, f"R1 did not fire on a multiply overlap: {_errors(cfg)}"


def test_r1_compounded_factor_is_the_documented_value():
    """The arithmetic the rule exists to prevent: 0.8826 x 0.813 = 0.7176.

    A -28.2% change where -18.7% was intended. Pinned so the reproduction in
    the docstrings cannot drift away from the rule.
    """
    assert round(0.8826 * 0.813, 4) == 0.7176


def test_r1_replace_overlap_warns_but_does_not_error():
    cfg = _splitter_cfg()
    _scenario(
        cfg, "Ordered",
        _mod("TC_E1_01_02", "replace", 0.5, 2035, 2040),
        _mod("TC_E1_01_02", "replace", 0.3, 2040, 2045),
    )
    assert not _matching(_errors(cfg), "TC_E1_01_02", "overlap")
    assert _matching(_warns(cfg), "TC_E1_01_02", "2040", "order")


def test_r1_silent_when_windows_meet_without_sharing_a_year():
    """(2035, 2039) then (2040, 2045) — the correct way to write adjacency."""
    cfg = _splitter_cfg()
    _scenario(
        cfg, "Adjacent",
        _mod("TC_E1_01_02", "multiply", 0.8826, 2035, 2039),
        _mod("TC_E1_01_02", "multiply", 0.813, 2040, 2045),
    )
    issues = _errors(cfg) + _warns(cfg)
    assert not _matching(issues, "TC_E1_01_02", "overlap")


def test_r1_open_ended_window_overlaps_everything_after_its_start():
    cfg = _splitter_cfg()
    _scenario(
        cfg, "OpenEnded",
        _mod("TC_E1_01_02", "multiply", 0.9, 2030, None),
        _mod("TC_E1_01_02", "multiply", 0.8, 2040, 2045),
    )
    assert _matching(_errors(cfg), "TC_E1_01_02", "compound")


def test_r1_also_covers_mc_parameter_windows():
    """MC rows carry their own start/end year and compound the same way."""
    cfg = _splitter_cfg()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.1, operation="multiply", start_year=2035, end_year=2040),
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.1, operation="multiply", start_year=2040, end_year=2045),
    ]
    assert _matching(_errors(cfg), "MC parameter", "TC_E1_01_02", "compound")


def test_r1_two_mc_groups_on_one_flow_compound_on_purpose():
    """A statistic and a unit conversion on the same flow: compounding is wanted.

    `Wood_BB_STAN` draws the harvest statistic (+/-5 %) and the m3 -> Mg
    conversion as two groups over the same 29 flows. Both multiply and both
    span all years, which the rule used to report as 29 errors although the
    product is the intended compound uncertainty.
    """
    cfg = _splitter_cfg()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.05, operation="multiply", flow_group="statistik"),
        McParameter(parameter_id="TC_E1_01_02", distribution="triangular", mean=1.0,
                    std=0.05, operation="multiply", flow_group="umrechnung"),
    ]
    assert not _matching(_errors(cfg), "MC parameter", "TC_E1_01_02")
    assert _matching(_warns(cfg), "MC parameter", "statistik", "umrechnung", "compound")


def test_r1_same_mc_group_twice_stays_an_error():
    """Same group twice is a duplicate row, not a second uncertainty source."""
    cfg = _splitter_cfg()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.05, operation="multiply", flow_group="statistik"),
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.05, operation="multiply", flow_group="statistik"),
    ]
    assert _matching(_errors(cfg), "MC parameter", "TC_E1_01_02", "compound")


def test_r1_per_flow_entry_times_a_group_factor_is_allowed():
    """The pattern of the eight import flows: own spread x shared conversion."""
    cfg = _splitter_cfg()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.10, operation="multiply"),
        McParameter(parameter_id="TC_E1_01_02", distribution="triangular", min=0.89,
                    max=1.03, mode=1.0, operation="multiply",
                    flow_group="umrechnung"),
    ]
    assert not _matching(_errors(cfg), "MC parameter", "TC_E1_01_02")
    assert _matching(_warns(cfg), "MC parameter", "compound")


def test_r1_identical_mc_rows_stay_an_error():
    """Same distribution, same parameters, no group — a forgotten copy."""
    cfg = _splitter_cfg()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.05, operation="multiply"),
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=1.0,
                    std=0.05, operation="multiply"),
    ]
    assert _matching(_errors(cfg), "MC parameter", "TC_E1_01_02", "compound")


def test_r1_ignores_disabled_mc_rows():
    cfg = _splitter_cfg()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", operation="multiply", mean=1.0,
                    std=0.1, start_year=2035, end_year=2040, enabled=True),
        McParameter(parameter_id="TC_E1_01_02", operation="multiply", mean=1.0,
                    std=0.1, start_year=2040, end_year=2045, enabled=False),
    ]
    assert not _matching(_errors(cfg), "MC parameter", "compound")


# ══════════════════════════════════════════════════════════════════════════════
# R2 — the scenario engine does not renormalise TCs
# ══════════════════════════════════════════════════════════════════════════════

def test_r2_fires_when_one_tc_of_a_splitter_pair_changes():
    """0.6/0.4 with only the first replaced by 0.8 sums to 1.2 — 20% invented."""
    cfg = _splitter_cfg(tc_a=0.6, tc_b=0.4)
    _scenario(cfg, "More to recycling", _mod("TC_E1_01_02", "replace", 0.8))
    hits = _matching(_errors(cfg), "P1 Sorting", "material", "1.2")
    assert hits, f"R2 did not fire: {_errors(cfg)}"


def test_r2_silent_when_both_siblings_are_changed_consistently():
    cfg = _splitter_cfg(tc_a=0.6, tc_b=0.4)
    _scenario(
        cfg, "Consistent",
        _mod("TC_E1_01_02", "replace", 0.8),
        _mod("TC_E1_01_03", "replace", 0.2),
    )
    assert not _matching(_errors(cfg), "P1 Sorting", "sum to")


def test_r2_exempts_dsm_which_renormalises_its_own_outflows():
    """dsm_model.py normalises tc_array / tc_sums, so a non-unit sum is not a
    mass error there. The same modification that errors on a Splitter must be
    silent on a DSM process."""
    cfg = _splitter_cfg(logic=ProcessLogic.dsm, tc_a=0.6, tc_b=0.4)
    _scenario(cfg, "More to recycling", _mod("TC_E1_01_02", "replace", 0.8))
    assert not _matching(_errors(cfg), "P1 Sorting", "sum to")


def test_r2_catches_drift_between_dynamic_breakpoints():
    """The untouched sibling RAMPS between breakpoints (Behaviour 1).

    The sibling is 0.4 in 2030 and 0.2 in 2040, so a scenario pinning the other
    branch to 0.6 balances at 2030 but not at 2040 — and the check must look at
    the breakpoint years, not only the modification bounds.
    """
    cfg = _splitter_cfg(tc_a=0.6, tc_b=0.4)
    cfg.processes[1].tc_config = TCConfig.dynamic
    cfg.transfer_coefficients = [
        TransferCoefficient(
            process_id=1, flow_id="F_01_02", tc_type="dynamic",
            time_series=[DynamicTCPoint(year=2030, values={"material": 0.6}),
                         DynamicTCPoint(year=2040, values={"material": 0.8})],
        ),
        TransferCoefficient(
            process_id=1, flow_id="F_01_03", tc_type="dynamic",
            time_series=[DynamicTCPoint(year=2030, values={"material": 0.4}),
                         DynamicTCPoint(year=2040, values={"material": 0.2})],
        ),
    ]
    _scenario(cfg, "Pin one branch", _mod("TC_E1_01_02", "replace", 0.6))
    assert _matching(_errors(cfg), "P1 Sorting", "2040")


def test_r2_silent_on_a_single_outflow():
    """One outflow carries everything; there is no split to conserve."""
    cfg = _splitter_cfg()
    cfg.flows = [f for f in cfg.flows if f.id != "F_01_03"]
    cfg.transfer_coefficients = [
        TransferCoefficient(process_id=1, flow_id="F_01_02", values={"material": 1.0})
    ]
    _scenario(cfg, "Halve it", _mod("TC_E1_01_02", "multiply", 0.5))
    assert not _matching(_errors(cfg), "P1 Sorting", "sum to")


def test_r2_handles_multiply_and_add_operations():
    cfg = _splitter_cfg(tc_a=0.6, tc_b=0.4)
    _scenario(cfg, "Scale one", _mod("TC_E1_01_02", "multiply", 0.5))
    assert _matching(_errors(cfg), "P1 Sorting", "0.7")


# ══════════════════════════════════════════════════════════════════════════════
# R3 — DSM outflows with no TCs are split equally
# ══════════════════════════════════════════════════════════════════════════════

def test_r3_fires_on_a_dsm_process_whose_outflows_carry_no_tcs():
    cfg = _splitter_cfg(logic=ProcessLogic.dsm)
    cfg.transfer_coefficients = []
    cfg.processes[1].tc_config = TCConfig.no_tc
    assert _matching(_warns(cfg), "P1 Sorting", "EQUAL split", "0.500")


def test_r3_silent_once_one_tc_is_defined():
    cfg = _splitter_cfg(logic=ProcessLogic.dsm)
    cfg.transfer_coefficients = [
        TransferCoefficient(process_id=1, flow_id="F_01_02", values={"material": 0.7})
    ]
    assert not _matching(_warns(cfg), "P1 Sorting", "EQUAL split")


def test_r3_silent_on_a_single_dsm_outflow():
    cfg = _splitter_cfg(logic=ProcessLogic.dsm)
    cfg.transfer_coefficients = []
    cfg.flows = [f for f in cfg.flows if f.id != "F_01_03"]
    assert not _matching(_warns(cfg), "EQUAL split")


def test_r3_does_not_fire_on_a_plain_splitter():
    """A Splitter with no TCs is _model_health's business, not R3's — the
    equal-split fallback is DSM-specific."""
    cfg = _splitter_cfg(logic=ProcessLogic.splitter)
    cfg.transfer_coefficients = []
    assert not _matching(_warns(cfg), "EQUAL split")


# ══════════════════════════════════════════════════════════════════════════════
# R4 — module enabled, nothing configured
# ══════════════════════════════════════════════════════════════════════════════

def test_r4_fires_when_dsm_is_off_but_dsm_processes_exist():
    """The dangerous direction: the engine skips processes the user built."""
    cfg = _splitter_cfg(logic=ProcessLogic.dsm)
    cfg.model.run_dsm_calculation = False
    hits = _matching(_warns(cfg), "DSM calculation is switched OFF", "P1 Sorting")
    assert hits, f"R4 did not fire: {_warns(cfg)}"


def test_r4_silent_when_the_module_is_on():
    cfg = _splitter_cfg(logic=ProcessLogic.dsm)
    cfg.model.run_dsm_calculation = True
    assert not _matching(_warns(cfg), "DSM calculation is switched OFF")


def test_r4_silent_when_off_and_nothing_is_configured():
    """Switching a module off you never used is not a finding."""
    cfg = _splitter_cfg(logic=ProcessLogic.splitter)
    cfg.model.run_dsm_calculation = False
    cfg.model.run_fomp_calculation = False
    assert not _matching(_warns(cfg), "switched OFF")


def test_r4_does_not_fire_on_the_schema_defaults():
    """Both run_*_calculation flags default to True, so 'enabled with nothing
    configured' would fire on almost every model — including clean tutorials —
    and an explicit True is indistinguishable from the default after a save.
    R4 is deliberately the inverse check; this pins that it stays quiet on a
    default-configured study."""
    cfg = CaseStudyConfig(
        name="defaults",
        model=ModelSettings(elements=["material"]),
        processes=[Process(id=0, name="Source", logic=ProcessLogic.input)],
    )
    assert cfg.model.run_dsm_calculation is True
    assert cfg.model.run_fomp_calculation is True
    assert not _matching(_warns(cfg), "DSM calculation")
    assert not _matching(_warns(cfg), "FOMP calculation")


def test_r4_lfg_flag_defaults_on_and_warns_when_off():
    """run_lfg_calculation defaults to on (the engine default); switching it
    off with LFG processes present is the dangerous direction R4 reports."""
    cfg = _splitter_cfg(logic=ProcessLogic.lfg)
    assert cfg.model.run_lfg_calculation is True
    assert not _matching(_warns(cfg), "LFG calculation is switched OFF")
    cfg.model.run_lfg_calculation = False
    assert _matching(_warns(cfg), "LFG calculation is switched OFF")


# ══════════════════════════════════════════════════════════════════════════════
# R7 — a parameter driven by both a scenario and Monte Carlo
# ══════════════════════════════════════════════════════════════════════════════

def test_r7_errors_when_mc_set_overlaps_a_scenario_modification():
    """MC draws land on top of scenario changes, so 'set' discards them."""
    cfg = _splitter_cfg()
    _scenario(cfg, "Policy", _mod("TC_E1_01_02", "replace", 0.8, 2030, 2040))
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", operation="set", distribution="normal",
                    mean=0.6, std=0.05, start_year=2035, end_year=2045)
    ]
    assert _matching(_errors(cfg), "TC_E1_01_02", "discarded", "2035")


def test_r7_silent_when_the_windows_are_disjoint():
    cfg = _splitter_cfg()
    _scenario(cfg, "Policy", _mod("TC_E1_01_02", "replace", 0.8, 2030, 2039))
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", operation="set", distribution="normal",
                    mean=0.6, std=0.05, start_year=2040, end_year=2045)
    ]
    assert not _matching(_errors(cfg), "TC_E1_01_02", "discarded")


def test_r7_warns_on_a_composing_operation():
    cfg = _splitter_cfg()
    _scenario(cfg, "Policy", _mod("TC_E1_01_02", "replace", 0.8, 2030, 2040))
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", operation="multiply", distribution="normal",
                    mean=1.0, std=0.05, start_year=2030, end_year=2040)
    ]
    assert not _matching(_errors(cfg), "TC_E1_01_02", "discarded")
    assert _matching(_warns(cfg), "TC_E1_01_02", "composes on top")


def test_r7_ignores_a_disabled_mc_row():
    cfg = _splitter_cfg()
    _scenario(cfg, "Policy", _mod("TC_E1_01_02", "replace", 0.8))
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", operation="set", mean=0.6, std=0.05,
                    enabled=False)
    ]
    assert not _matching(_errors(cfg), "TC_E1_01_02", "discarded")


# ══════════════════════════════════════════════════════════════════════════════
# Behaviour 1 — dynamic TCs interpolate, they do not step-hold
# ══════════════════════════════════════════════════════════════════════════════

def test_evaluate_tc_at_year_interpolates_linearly_between_breakpoints():
    """The verified reproduction: 2030 -> 0.3752, 2035 -> 0.3678 gives 0.37076
    at 2033 — NOT the step-held 0.37520 everyone assumes.

    Pinned against the loader, which reindexes onto the full time vector and
    calls interpolate(method="linear", limit_direction="both").
    """
    tc = TransferCoefficient(
        process_id=1, flow_id="F_01_02", tc_type="dynamic",
        time_series=[DynamicTCPoint(year=2030, values={"material": 0.3752}),
                     DynamicTCPoint(year=2035, values={"material": 0.3678})],
    )
    assert evaluate_tc_at_year(tc, "material", 2033) == pytest.approx(0.37076)
    assert evaluate_tc_at_year(tc, "material", 2033) != pytest.approx(0.3752)


def test_evaluate_tc_at_year_matches_pandas_interpolation_across_the_range():
    """Equivalence with the loader over every year, not just the sampled one."""
    pd = pytest.importorskip("pandas")
    years, vals = [2030, 2035, 2045], [0.3752, 0.3678, 0.5]
    tc = TransferCoefficient(
        process_id=1, flow_id="F_01_02", tc_type="dynamic",
        time_series=[DynamicTCPoint(year=y, values={"material": v})
                     for y, v in zip(years, vals)],
    )
    time_vector = list(range(2020, 2051))
    expected = (
        pd.Series(vals, index=years)
        .reindex(time_vector)
        .interpolate(method="linear", limit_direction="both")
    )
    for y in time_vector:
        assert evaluate_tc_at_year(tc, "material", y) == pytest.approx(expected[y]), y


def test_evaluate_tc_at_year_holds_flat_outside_the_breakpoints():
    tc = TransferCoefficient(
        process_id=1, flow_id="F_01_02", tc_type="dynamic",
        time_series=[DynamicTCPoint(year=2030, values={"material": 0.3752}),
                     DynamicTCPoint(year=2035, values={"material": 0.3678})],
    )
    assert evaluate_tc_at_year(tc, "material", 2020) == pytest.approx(0.3752)
    assert evaluate_tc_at_year(tc, "material", 2050) == pytest.approx(0.3678)


def test_evaluate_tc_at_year_returns_static_values_unchanged():
    tc = TransferCoefficient(process_id=1, flow_id="F_01_02", values={"material": 0.42})
    assert evaluate_tc_at_year(tc, "material", 2033) == 0.42
    assert evaluate_tc_at_year(tc, "DM", 2033) is None


# ══════════════════════════════════════════════════════════════════════════════
# The clean case must stay clean
# ══════════════════════════════════════════════════════════════════════════════

def test_a_correct_scenario_produces_no_new_findings():
    cfg = _splitter_cfg(tc_a=0.6, tc_b=0.4)
    # A year window needs dynamic TCs (R8).
    cfg.processes[1].tc_config = TCConfig.dynamic
    cfg.transfer_coefficients = [
        TransferCoefficient(
            process_id=1, flow_id=fid, tc_type="dynamic",
            time_series=[DynamicTCPoint(year=2020, values={"material": v})],
        )
        for fid, v in (("F_01_02", 0.6), ("F_01_03", 0.4))
    ]
    _scenario(
        cfg, "Balanced",
        _mod("TC_E1_01_02", "replace", 0.8, 2030, 2039),
        _mod("TC_E1_01_03", "replace", 0.2, 2030, 2039),
    )
    cfg.mc_parameters = [
        McParameter(parameter_id="F_00_01", distribution="normal", mean=1.0,
                    std=0.1, operation="multiply")
    ]
    assert _errors(cfg) == []


# ══════════════════════════════════════════════════════════════════════════════
# R2b — a stochastic lever on a TC that must sum to 1
# ══════════════════════════════════════════════════════════════════════════════

def test_r2b_fires_on_a_lever_attached_to_a_splitter_tc():
    """The fixed values summing to 1 is not enough.

    Measured on a two-way splitter with a 0.7 ± 0.05 lever: mass balance error
    reaches 10.5% of throughput while the solver still prints "balance
    validation passed", because each iteration draws a new value for one side
    while the sibling stays fixed.
    """
    from systemdefiner.models.config_schema import McDistribution

    cfg = _splitter_cfg(tc_a=0.3, tc_b=0.7)
    mod_a = _mod("TC_E1_01_02", "replace", 0.7)
    mod_a.uncertainty = McDistribution(distribution="normal", mean=0.7, std=0.05)
    _scenario(cfg, "High recycling", mod_a, _mod("TC_E1_01_03", "replace", 0.3))

    hits = _matching(_errors(cfg), "TC_E1_01_02", "sum to 1", "renormalised")
    assert hits, f"R2b did not fire: {_errors(cfg)}"


def test_r2b_silent_without_a_lever():
    """The same scenario, deterministic, is mass-safe and must stay quiet."""
    cfg = _splitter_cfg(tc_a=0.3, tc_b=0.7)
    _scenario(cfg, "High recycling",
              _mod("TC_E1_01_02", "replace", 0.7),
              _mod("TC_E1_01_03", "replace", 0.3))
    assert not _matching(_errors(cfg), "carries an uncertainty")


def test_r2b_silent_on_a_lever_over_a_single_outflow():
    """One outflow carries everything; there is no split to conserve."""
    from systemdefiner.models.config_schema import McDistribution

    cfg = _splitter_cfg()
    cfg.flows = [f for f in cfg.flows if f.id != "F_01_03"]
    cfg.transfer_coefficients = [
        TransferCoefficient(process_id=1, flow_id="F_01_02", values={"material": 1.0})
    ]
    mod = _mod("TC_E1_01_02", "multiply", 0.9)
    mod.uncertainty = McDistribution(distribution="normal", mean=0.9, std=0.05)
    _scenario(cfg, "Scale", mod)
    assert not _matching(_errors(cfg), "carries an uncertainty")


def test_r2b_exempts_dsm_which_renormalises_its_own_outflows():
    from systemdefiner.models.config_schema import McDistribution

    cfg = _splitter_cfg(logic=ProcessLogic.dsm, tc_a=0.3, tc_b=0.7)
    mod = _mod("TC_E1_01_02", "replace", 0.7)
    mod.uncertainty = McDistribution(distribution="normal", mean=0.7, std=0.05)
    _scenario(cfg, "S", mod)
    assert not _matching(_errors(cfg), "carries an uncertainty")


def test_r2b_silent_on_a_lever_over_a_flow():
    """Flows are not part of a normalised split — a lever there is mass-safe."""
    from systemdefiner.models.config_schema import McDistribution

    cfg = _splitter_cfg()
    mod = _mod("F_00_01", "multiply", 1.1)
    mod.parameter_type = "Flow"
    mod.uncertainty = McDistribution(distribution="normal", mean=1.1, std=0.05)
    _scenario(cfg, "MoreInput", mod)
    assert not _matching(_errors(cfg), "carries an uncertainty")

# ══════════════════════════════════════════════════════════════════════════════
# R8 — year windows the scenario engine cannot honour
# ══════════════════════════════════════════════════════════════════════════════

def _windowed(param, ptype=""):
    return ScenarioModification(parameter_name=param, parameter_type=ptype,
                                operation="multiply", new_value=1.2,
                                start_year=2030, end_year=2040)


@pytest.mark.parametrize("param, kind", [
    ("P01_DSM_Lifetime_Mean_Cat_1", "DSM"),
    ("P01_decay_k1 (Labile pool)", "FOMP"),
])
def test_r8_window_on_a_dsm_or_fomp_constant_is_an_error(param, kind):
    cfg = _scenario(_splitter_cfg(), "Windowed", _windowed(param))
    hits = _matching(_errors(cfg), param, kind, "2030–2040", "ignored")
    assert hits, _errors(cfg)


def test_r8_window_on_an_initial_stock_is_an_error():
    cfg = _scenario(_splitter_cfg(), "Windowed", _windowed("P01_IS_material_quantity"))
    assert _matching(_errors(cfg), "P01_IS_material_quantity", "initial stock", "no meaning")


def test_r8_window_on_a_static_tc_is_an_error():
    cfg = _scenario(_splitter_cfg(), "Windowed", _windowed("TC_E1_01_02", "TC"))
    assert _matching(_errors(cfg), "TC_E1_01_02", "static", "dynamic TCs")


def test_r8_silent_on_a_dynamic_tc_a_flow_and_without_window():
    cfg = _splitter_cfg()
    cfg.processes[1].tc_config = TCConfig.dynamic
    _scenario(cfg, "Fine",
              _windowed("TC_E1_01_02", "TC"),
              _windowed("F_00_01"),
              ScenarioModification(parameter_name="P01_decay_k1 (Labile pool)",
                                   operation="multiply", new_value=1.2))
    assert not _matching(_errors(cfg) + _warns(cfg), "year window")
