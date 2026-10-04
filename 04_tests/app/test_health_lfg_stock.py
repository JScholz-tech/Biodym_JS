# -*- coding: utf-8 -*-
"""An LFG landfill must hold a stock.

The LFG logic releases only gas carbon and leachate; ash, inert dry matter,
non-degradable carbon and the not-yet-decayed organic carbon stay in the
landfill. With ``stock: No_Stock`` that mass has nowhere to go and drops out of
the mass balance, so the health check flags it.
"""
from __future__ import annotations

from systemdefiner.health import _model_health
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    Flow,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
)


def _study(landfill_stock: StockConfig) -> CaseStudyConfig:
    cfg = CaseStudyConfig(name="lfg_stock", model=ModelSettings())
    cfg.processes = [
        Process(id=0, name="Collection", logic=ProcessLogic.input, stock=StockConfig.stock,
                tc_config=TCConfig.no_tc),
        Process(id=1, name="Landfill", logic=ProcessLogic.lfg, stock=landfill_stock,
                tc_config=TCConfig.no_tc),
        Process(id=2, name="Gas", logic=ProcessLogic.output, stock=StockConfig.stock,
                tc_config=TCConfig.no_tc),
    ]
    cfg.flows = [
        Flow(id="F_00_01", name="waste", from_process=0, to_process=1),
        Flow(id="F_01_02", name="gas", from_process=1, to_process=2),
    ]
    return cfg


def _lfg_stock_issues(cfg):
    return [i for i in _model_health(cfg) if "LFG" in i["message"] and "stock" in i["message"].lower()]


def test_lfg_without_stock_is_flagged():
    issues = _lfg_stock_issues(_study(StockConfig.no_stock))
    assert len(issues) == 1
    assert issues[0]["level"] == "warn"
    assert "P1" in issues[0]["message"]


def test_lfg_with_stock_is_not_flagged():
    assert _lfg_stock_issues(_study(StockConfig.stock)) == []


def test_dsm_component_spare_inflow_needs_no_flow_data():
    """The engine computes a DSM_Component spare-part inflow; no 'no flow data' warning."""
    import os

    import yaml

    path = os.path.join(os.path.dirname(__file__), "..", "..", "01_data", "01_input", "case_studies",
                        "T15_DSM_Components", "config.yaml")
    cfg = CaseStudyConfig(**yaml.safe_load(open(path, encoding="utf-8")))
    msgs = [i["message"] for i in _model_health(cfg)]
    assert not any("F_02_01" in m for m in msgs), msgs
