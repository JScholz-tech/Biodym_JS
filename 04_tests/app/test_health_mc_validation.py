# -*- coding: utf-8 -*-
"""The health report surfaces the MC input rules and the Transformer ratio check.

The MC rules are the SAME functions the engine enforces at load time
(``mc_validation``); these tests pin that the SystemDefiner shows them before a
run, and that the Transformer child/parent-ratio check fires on the
``JIE_Wheat_Straw_AD`` P9 pattern (synthetic fixture — that study is private).
"""
from __future__ import annotations

import html

import pytest

from systemdefiner import storage
from systemdefiner.consistency import transformer_ratio_issues
from systemdefiner.health import _model_health
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DsmCategory,
    DsmParams,
    ElementHierarchyRule,
    FlowComposition,
    FompParams,
    Flow,
    McParameter,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
    TransferCoefficient,
)


# ── fixtures ─────────────────────────────────────────────────────────────────


def _pyrolysis(gas_tc: float, gas_dm: float, inflow_c_dm: float = 0.45) -> CaseStudyConfig:
    """Input -> Transformer (pyrolysis) -> gas / condensate / char.

    Mirrors JIE_Wheat_Straw_AD P9: the gas takes ``gas_tc`` of the carbon but
    only ``gas_dm`` of the dry matter, so its C/DM is
    ``inflow_c_dm * gas_tc / gas_dm``.
    """
    cfg = CaseStudyConfig(name="ratio", model=ModelSettings(start_year=2025, end_year=2030))
    cfg.element_hierarchy = [
        ElementHierarchyRule(parent="material", children=["WC", "DM"]),
        ElementHierarchyRule(parent="DM", children=["TC"]),
    ]
    cfg.processes = [
        Process(id=1, name="Feed", logic=ProcessLogic.input, stock=StockConfig.no_stock, tc_config=TCConfig.no_tc),
        Process(id=2, name="Split", logic=ProcessLogic.splitter, stock=StockConfig.no_stock, tc_config=TCConfig.static),
        Process(id=3, name="Pyrolysis", logic=ProcessLogic.transformer, stock=StockConfig.no_stock, tc_config=TCConfig.static),
        Process(id=4, name="Sink", logic=ProcessLogic.output, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
    ]
    cfg.flows = [
        Flow(id="F_01_02", name="Feed (to Split)", from_process=1, to_process=2),
        Flow(id="F_02_03", name="Feed (to Pyrolysis)", from_process=2, to_process=3),
        Flow(id="F_03_04", name="Gas (to Sink)", from_process=3, to_process=4),
        Flow(id="F_03_00", name="Char (to Boundary)", from_process=3, to_process=0),
    ]
    cfg.flow_compositions = [
        FlowComposition(flow_id="F_01_02", values={
            "material": 1.0, "WC": 0.14, "DM": 0.86, "TC": inflow_c_dm}),
    ]
    cfg.transfer_coefficients = [
        TransferCoefficient(process_id=2, flow_id="F_02_03", values={"material": 1.0}),
        TransferCoefficient(process_id=3, flow_id="F_03_04", values={
            "WC": 1.0, "DM": gas_dm, "TC": gas_tc}),
        TransferCoefficient(process_id=3, flow_id="F_03_00", values={
            "WC": 0.0, "DM": 1.0 - gas_dm, "TC": 1.0 - gas_tc}),
    ]
    return cfg


def _dsm_study(mc: list[McParameter]) -> CaseStudyConfig:
    cfg = CaseStudyConfig(name="mc", model=ModelSettings(start_year=2025, end_year=2030))
    cfg.processes = [
        Process(id=1, name="In", logic=ProcessLogic.input, stock=StockConfig.no_stock, tc_config=TCConfig.no_tc),
        Process(
            id=2, name="Use", logic=ProcessLogic.dsm, stock=StockConfig.stock,
            tc_config=TCConfig.static,
            dsm=DsmParams(categories=[DsmCategory(
                name="c1", inflow_split=1.0, lifetime_type="Fixed", lifetime_mean=20.0)]),
        ),
        Process(
            id=3, name="Soil", logic=ProcessLogic.fomp, stock=StockConfig.stock,
            tc_config=TCConfig.no_tc,
            fomp=FompParams(f_labile=0.0006, k_labile=30.0, k_recalcitrant=0.0025,
                            outflow_id="F_03_00"),
        ),
        Process(id=4, name="Sort", logic=ProcessLogic.splitter, stock=StockConfig.no_stock, tc_config=TCConfig.static),
        Process(id=5, name="Sink", logic=ProcessLogic.output, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
    ]
    cfg.flows = [
        Flow(id="F_01_02", name="In (to Use)", from_process=1, to_process=2),
        Flow(id="F_02_03", name="Waste (to Soil)", from_process=2, to_process=3),
        Flow(id="F_03_00", name="Decay (to Boundary)", from_process=3, to_process=0),
        Flow(id="F_01_04", name="In (to Sort)", from_process=1, to_process=4),
        Flow(id="F_04_05", name="A (to Sink)", from_process=4, to_process=5),
        Flow(id="F_04_03", name="B (to Soil)", from_process=4, to_process=3),
        Flow(id="F_04_00", name="C (to Boundary)", from_process=4, to_process=0),
    ]
    cfg.transfer_coefficients = [
        TransferCoefficient(process_id=2, flow_id="F_02_03", values={"material": 1.0}),
        TransferCoefficient(process_id=4, flow_id="F_04_05", values={"material": 0.5}),
        TransferCoefficient(process_id=4, flow_id="F_04_03", values={"material": 0.3}),
        TransferCoefficient(process_id=4, flow_id="F_04_00", values={"material": 0.2}),
    ]
    cfg.mc_parameters = mc
    return cfg


def _msgs(cfg, level=None):
    return [
        i["message"] for i in _model_health(cfg)
        if level is None or i["level"] == level
    ]


def _has(cfg, needle, level):
    return any(needle in m for m in _msgs(cfg, level))


# ── Transformer child/parent ratio ───────────────────────────────────────────


def test_pyrolysis_gas_near_pure_carbon_warns():
    """JIE_Wheat_Straw_AD P9: 0.45 x 0.5146 / 0.2316 = 0.99987."""
    cfg = _pyrolysis(gas_tc=0.5146, gas_dm=0.2316)
    issues = transformer_ratio_issues(cfg)
    assert [i["level"] for i in issues] == ["warn"]
    assert "F_03_04" in issues[0]["message"]
    assert "TC/DM = 0.99987" in issues[0]["message"]
    assert _has(cfg, "almost pure TC", "warn")


def test_carbon_richer_feedstock_errors():
    """Same coefficients on a C/DM 0.4861 feedstock -> 1.08 (the Cascading import)."""
    cfg = _pyrolysis(gas_tc=0.5146, gas_dm=0.2316, inflow_c_dm=0.4861)
    issues = transformer_ratio_issues(cfg)
    assert [i["level"] for i in issues] == ["error"]
    assert "TC/DM = 1.08" in issues[0]["message"]
    assert _has(cfg, "more TC than DM", "error")


def test_physical_allocation_is_quiet():
    cfg = _pyrolysis(gas_tc=0.5146, gas_dm=0.5146)  # gas at inflow C/DM
    assert transformer_ratio_issues(cfg) == []


def test_pure_carbon_stream_passing_through_is_not_flagged():
    """C/DM 1.0 in, unchanged ratio out: nothing is concentrated."""
    cfg = _pyrolysis(gas_tc=0.4, gas_dm=0.4, inflow_c_dm=1.0)
    assert transformer_ratio_issues(cfg) == []


def test_declared_feedstock_composition_replaces_the_worst_case_mix():
    """Wheat straw case: water (C/DM 0) and pure carbon (C/DM 1) mix upstream, so
    the derived inflow range reaches 1.0 and a char at 1.4 x the feedstock ratio
    looks like "more TC than DM". The pyrolysis' declared feedstock (C/DM 0.45)
    settles it: 0.45 x 1.4 = 0.63."""
    cfg = _pyrolysis(gas_tc=0.5146, gas_dm=0.2316, inflow_c_dm=1.0)
    assert [i["level"] for i in transformer_ratio_issues(cfg)] == ["error"]
    pyro = next(p for p in cfg.processes if p.id == 3)
    pyro.expected_inflow_composition = {"WC": 0.14, "DM": 0.86, "TC": 0.30}
    assert transformer_ratio_issues(cfg) == []
    pyro.expected_inflow_composition = {"WC": 0.14, "DM": 0.86, "TC": 0.4861}
    assert [i["level"] for i in transformer_ratio_issues(cfg)] == ["error"]


def test_dynamic_tc_checks_every_breakpoint():
    from systemdefiner.models.config_schema import DynamicTCPoint

    cfg = _pyrolysis(gas_tc=0.5, gas_dm=0.5)
    gas, char = cfg.transfer_coefficients[1], cfg.transfer_coefficients[2]
    gas.tc_type = char.tc_type = "dynamic"
    gas.time_series = [
        DynamicTCPoint(year=2025, values={"WC": 1.0, "DM": 0.5, "TC": 0.5}),
        DynamicTCPoint(year=2028, values={"WC": 1.0, "DM": 0.2, "TC": 0.5}),
    ]
    char.time_series = [
        DynamicTCPoint(year=2025, values={"WC": 0.0, "DM": 0.5, "TC": 0.5}),
        DynamicTCPoint(year=2028, values={"WC": 0.0, "DM": 0.8, "TC": 0.5}),
    ]
    issues = transformer_ratio_issues(cfg)
    assert [i["level"] for i in issues] == ["error"]  # 0.45 * 0.5 / 0.2 = 1.125
    assert "in 2028" in issues[0]["message"]


# ── MC rules in the health report ────────────────────────────────────────────


@pytest.mark.parametrize("row, needle", [
    (dict(parameter_id="F_01_02", distribution="uniform", min=5.0, max=2.0,
          operation="multiply"), "uniform range is reversed"),
    (dict(parameter_id="TC_E1_04_05", distribution="triangular", min=0.1, mode=0.9,
          max=0.5), "must lie within"),
    (dict(parameter_id="TC_E1_04_05", distribution="normal", mean=0.5, std=-0.1),
     "standard deviation must be >= 0"),
    (dict(parameter_id="P03_decay_k1 (Labile pool)", distribution="lognormal",
          mean=3.4, std=-1.0), "sigma (log space)"),
    (dict(parameter_id="F_01_02", distribution="beta", mean=1.0, std=0.1,
          operation="multiply"), "unknown distribution"),
    (dict(parameter_id="P03_Inflow_fraction_f (Recalcitrant pool)",
          distribution="uniform", min=0.84, max=0.99), "1 − f_labile"),
    (dict(parameter_id="P02_DSM_Lifetime_Shape_Cat_1", distribution="normal",
          mean=1.0, std=0.05, operation="multiply"), "no (non-zero) baseline"),
    (dict(parameter_id="P02_DSM_Lifetime_Mean_Cat_1", distribution="normal",
          mean=0.0, std=2.0, operation="add"), "'add' is not supported"),
])
def test_health_reports_mc_row_errors(row, needle):
    cfg = _dsm_study([McParameter(**row)])
    assert _has(cfg, needle, "error"), _msgs(cfg)


def test_health_accepts_multiply_on_a_lifetime():
    cfg = _dsm_study([McParameter(
        parameter_id="P02_DSM_Lifetime_Mean_Cat_1", distribution="normal",
        mean=1.0, std=0.1, operation="multiply")])
    assert not any("P02_DSM" in m for m in _msgs(cfg))


def test_health_warns_on_set_baseline_outside_band():
    cfg = _dsm_study([McParameter(
        parameter_id="P03_Inflow_fraction_f (Labile pool)", distribution="uniform",
        min=0.01, max=0.16, operation="set")])
    assert _has(cfg, "baseline=0.0006", "warn")
    assert _has(cfg, "[0.01, 0.16]", "warn")


def test_health_warns_on_partial_tc_group():
    cfg = _dsm_study([
        McParameter(parameter_id="TC_E1_04_05", distribution="normal", mean=0.5, std=0.05),
        McParameter(parameter_id="TC_E1_04_03", distribution="normal", mean=0.3, std=0.05),
    ])
    msg = next(m for m in _msgs(cfg, "warn") if "TC group" in m)
    assert "P4 Sort" in msg
    assert "cover 2 of 3 outflows" in msg
    assert "not covered: F_04_00" in msg


def test_health_skips_disabled_mc_rows():
    cfg = _dsm_study([McParameter(
        parameter_id="F_01_02", enabled=False, distribution="uniform", min=5.0,
        max=2.0, operation="multiply")])
    assert not any("reversed" in m for m in _msgs(cfg))


def test_overview_page_shows_the_new_checks(client):
    cfg = _pyrolysis(gas_tc=0.5146, gas_dm=0.2316, inflow_c_dm=0.4861)
    cfg.mc_parameters = [McParameter(
        parameter_id="F_01_02", distribution="uniform", min=5.0, max=2.0,
        operation="multiply")]
    storage.save_case_study(cfg)
    r = client.get(f"/{cfg.name}")
    assert r.status_code == 200
    page = html.unescape(r.text)
    assert "more TC than DM" in page
    assert "uniform range is reversed" in page
