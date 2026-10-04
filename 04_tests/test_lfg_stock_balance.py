# -*- coding: utf-8 -*-
"""An LFG landfill holds what it does not emit, and the system balance closes.

The LFG logic releases gas carbon (CH4-C, CO2-C) and leachate. Everything else
stays in the landfill: ash, inert dry matter, carbon that never decomposes
(DOC_j * (1 - DOCf) and non-DOC carbon) and the not-yet-decayed organic carbon.
Before v1.5.1 the LFG process never wrote its stock, so that mass dropped out
of ODYM's mass balance (T13: 613 Mg of 1,000 Mg), while bioDYM's own balance
check skipped the process.
"""
import contextlib
import io
import os

import numpy as np

from engine import solver
from golden_utils import build_case_study_yaml

T13 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "01_data", "01_input", "case_studies", "T13_LFG", "config.yaml")
LANDFILL = 1


def _run_t13():
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(T13)
        mfa, _, info = solver.run_mfa_calculation(
            parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
            flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
            lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
            flow_cap_params=parts["flow_cap_params"], substitution_params=parts["substitution_params"])
    assert info["converged"]
    return mfa


def test_lfg_landfill_closes_odym_mass_balance():
    mfa = _run_t13()
    assert f"S_{LANDFILL}" in mfa.StockDict, "T13's landfill must be configured with a stock"
    with contextlib.redirect_stdout(io.StringIO()):
        bal = mfa.MassBalance()
    inflow = sum(f.Values for f in mfa.FlowDict.values() if f.P_End == LANDFILL)
    scale = np.abs(inflow).sum()
    assert np.abs(bal).max() <= 1e-9 * scale, np.abs(bal).sum(axis=0)


def test_lfg_landfill_stock_holds_the_retained_mass():
    mfa = _run_t13()
    E = list(mfa.Elements)
    inflow = sum(f.Values for f in mfa.FlowDict.values() if f.P_End == LANDFILL)
    outflow = sum(f.Values for f in mfa.FlowDict.values() if f.P_Start == LANDFILL)
    stock = mfa.StockDict[f"S_{LANDFILL}"].Values
    expected = np.cumsum(inflow - outflow, axis=0)
    assert np.allclose(stock, expected, rtol=1e-12, atol=1e-12)
    # water leaves completely as leachate; the landfill keeps dry matter only
    assert np.allclose(stock[:, E.index("WC")], 0.0, atol=1e-9)
    # the stock is never negative and is positive once waste has arrived
    assert np.all(stock[:, E.index("material")] >= -1e-9)
    assert stock[-1, E.index("TC")] > 0.0
