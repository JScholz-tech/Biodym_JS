# -*- coding: utf-8 -*-
"""Health checks must read lognormal MC parameters in log space.

`utils.sample_parameters` calls ``numpy.random.Generator.lognormal(mean, sigma)``,
so ``mean``/``std`` are mu and sigma of the UNDERLYING normal. For a transfer
coefficient below 1 that mu is negative, and for an absolute flow it is ~ln(x).
Both are valid; the plausibility checks therefore have to compare exp(mu), not mu.
Before this fix the Brandenburg wood study raised 45 false warnings.
"""
from __future__ import annotations

import math

from systemdefiner.health import _model_health
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    Flow,
    FlowDataEntry,
    McParameter,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
    TransferCoefficient,
)


def _study(mc: list[McParameter]) -> CaseStudyConfig:
    cfg = CaseStudyConfig(name="lognormal", model=ModelSettings())
    cfg.processes = [
        Process(id=1, name="In", logic=ProcessLogic.input, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
        Process(id=2, name="Split", logic=ProcessLogic.splitter, stock=StockConfig.no_stock, tc_config=TCConfig.static),
        Process(id=3, name="Out", logic=ProcessLogic.output, stock=StockConfig.stock, tc_config=TCConfig.no_tc),
    ]
    cfg.flows = [
        Flow(id="F_01_02", name="in", from_process=1, to_process=2),
        Flow(id="F_02_03", name="out", from_process=2, to_process=3),
    ]
    cfg.transfer_coefficients = [
        TransferCoefficient(process_id=2, flow_id="F_02_03", values={"material": 1.0}),
    ]
    cfg.flow_data = [
        FlowDataEntry(flow_id="F_01_02", element="material", values={2023: 35_833.0}),
    ]
    cfg.mc_parameters = mc
    return cfg


def _mu_sigma(value: float, cv: float) -> tuple[float, float]:
    """Log-space parameters for expectation `value` and coefficient of variation `cv`."""
    s2 = math.log(1.0 + cv * cv)
    return math.log(value) - s2 / 2.0, math.sqrt(s2)


def _messages(cfg) -> list[str]:
    return [i["message"] for i in _model_health(cfg)]


def test_lognormal_tc_below_one_is_not_reported_as_negative():
    mu, sigma = _mu_sigma(0.30, 0.30)
    assert mu < 0  # the very condition that produced the false warning
    cfg = _study([
        McParameter(parameter_id="TC_E1_02_03", distribution="lognormal", mean=mu, std=sigma,
                    min=0.0, max=1.0, operation="replace"),
    ])
    assert not [m for m in _messages(cfg) if "negative value" in m]


def test_lognormal_flow_magnitude_uses_the_median_not_mu():
    mu, sigma = _mu_sigma(35_833.0, 0.50)
    cfg = _study([
        McParameter(parameter_id="F_01_02", distribution="lognormal", mean=mu, std=sigma,
                    min=0.0, operation="set"),
    ])
    assert not [m for m in _messages(cfg) if "baseline flow" in m]


def test_normal_parameters_keep_their_warnings():
    """The checks must still catch the real errors they were written for."""
    cfg = _study([
        McParameter(parameter_id="TC_E1_02_03", distribution="normal", mean=-0.2, std=0.1,
                    operation="replace"),
        McParameter(parameter_id="F_01_02", distribution="normal", mean=12.0, std=1.0,
                    operation="set"),
    ])
    msgs = _messages(cfg)
    assert [m for m in msgs if "negative value" in m]
    assert [m for m in msgs if "baseline flow" in m]


def test_lognormal_still_flags_an_implausible_median():
    """A lognormal whose median is far off the flow must still be reported."""
    mu, sigma = _mu_sigma(12.0, 0.50)  # median 12 against a flow of 35,833
    cfg = _study([
        McParameter(parameter_id="F_01_02", distribution="lognormal", mean=mu, std=sigma,
                    operation="set"),
    ])
    assert [m for m in _messages(cfg) if "baseline flow" in m]


def test_lognormal_tc_above_one_is_still_flagged():
    """min/max stay in linear space, so a fraction > 1 must still warn."""
    mu, sigma = _mu_sigma(0.30, 0.30)
    cfg = _study([
        McParameter(parameter_id="TC_E1_02_03", distribution="lognormal", mean=mu, std=sigma,
                    min=0.0, max=30.0, operation="replace"),
    ])
    assert [m for m in _messages(cfg) if "> 1" in m]
