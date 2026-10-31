# -*- coding: utf-8 -*-
"""Audit module 1 (261031): two inputs that used to be dropped without a message.

M1-1  an unknown DSM lifetime type removed the category's survival (-20 % stock
      on T04); the engine now raises and the health check reports an error.
M1-2  TCs on a Splitter with ``tc_config: No TC`` were ignored; the health check
      now warns (a single-outflow process is exempt, it passes everything on).
"""
from __future__ import annotations

import pytest

from engine import dsm_model
from systemdefiner.health import _model_health
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DsmCategory,
    DsmParams,
    Flow,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
    TransferCoefficient,
)


def _study(tc_config=TCConfig.static, n_out=2, lifetime_type="Normal"):
    cfg = CaseStudyConfig(name="audit_m1", model=ModelSettings())
    cfg.processes = [
        Process(id=0, name="In", logic=ProcessLogic.input, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
        Process(id=1, name="Split", logic=ProcessLogic.splitter, stock=StockConfig.no_stock, tc_config=tc_config),
        Process(id=2, name="Out A", logic=ProcessLogic.output, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
        Process(id=3, name="Out B", logic=ProcessLogic.output, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
        Process(id=4, name="Use", logic=ProcessLogic.dsm, stock=StockConfig.stock, tc_config=TCConfig.no_tc,
                dsm=DsmParams(categories=[DsmCategory(name="c", lifetime_type=lifetime_type,
                                                      lifetime_mean=10.0, lifetime_std=2.0)])),
    ]
    cfg.flows = [Flow(id="F_00_01", name="a", from_process=0, to_process=1),
                 Flow(id="F_01_02", name="b", from_process=1, to_process=2)]
    cfg.transfer_coefficients = [TransferCoefficient(process_id=1, flow_id="F_01_02", values={"material": 1.0})]
    if n_out == 2:
        cfg.flows.append(Flow(id="F_01_03", name="c", from_process=1, to_process=3))
        cfg.transfer_coefficients.append(TransferCoefficient(process_id=1, flow_id="F_01_03", values={"material": 0.0}))
    return cfg


def _msgs(cfg, needle):
    return [i for i in _model_health(cfg) if needle in i["message"]]


def test_no_tc_with_tcs_and_two_outflows_warns():
    hits = _msgs(_study(TCConfig.no_tc), "TC Configuration is 'No TC'")
    assert len(hits) == 1 and hits[0]["level"] == "warn"


def test_static_tc_config_does_not_warn():
    assert not _msgs(_study(TCConfig.static), "TC Configuration is 'No TC'")


def test_no_tc_single_outflow_is_exempt():
    assert not _msgs(_study(TCConfig.no_tc, n_out=1), "TC Configuration is 'No TC'")


def test_unknown_lifetime_type_is_a_health_error():
    hits = _msgs(_study(lifetime_type="Normall"), "unknown lifetime type")
    assert len(hits) == 1 and hits[0]["level"] == "error"


@pytest.mark.parametrize("name", ["Fixed", "normal", "FoldedNormal", "LOGNORMAL", "Weibull"])
def test_known_lifetime_types_pass(name):
    assert not _msgs(_study(lifetime_type=name), "unknown lifetime type")


def test_engine_rejects_unknown_lifetime_type():
    with pytest.raises(ValueError, match="Unknown DSM lifetime type"):
        dsm_model._canon_lifetime_type("Gaussian")
    assert dsm_model._canon_lifetime_type("lognormal") == "LogNormal"
    assert dsm_model._canon_lifetime_type("") == "Normal"
