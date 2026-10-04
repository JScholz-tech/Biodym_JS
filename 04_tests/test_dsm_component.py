# -*- coding: utf-8 -*-
"""DSM_Component: component renewal on top of the product DSM (tutorial T15).

The replacement flow of component element j is

    replacement_j(t) = S(t) * phi_j(t) / mu_j                (total-stock mode)
    replacement_j(t) = phi_j(t) * sum_i S_i(t) / mu_ij       (per-category mode)

with S the product stock (material), S_i the stock of product category i,
phi_j the share of element j in the stock and mu the component's mean
lifetime. The same mass leaves as worn parts and enters as spare parts, so the
product stock is unchanged. This is the stationary renewal approximation: exact
at steady state; during build-up new products get replacements from year one.

T15: 100 Mg/yr printers from 2025, Fixed lifetime 10 a, Cartridge = 10 % of the
printer, cartridge lifetime 2 a  ->  S(n) = 100 min(n+1, 10),
replacement(n) = 5 min(n+1, 10) Mg/yr, 50 Mg/yr from 2034.
"""
import contextlib
import copy
import io
import os

import numpy as np
import pytest
import yaml

from engine import solver
from golden_utils import build_case_study_yaml

T15 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "01_data", "01_input", "case_studies", "T15_DSM_Components", "config.yaml")
USE, NEW, SPARE_IN, EOL, WORN = 1, "F_00_01", "F_02_01", "F_01_03", "F_01_04"


def _run(tmp_path, mutate=None):
    cfg = yaml.safe_load(open(T15, encoding="utf-8"))
    if mutate:
        mutate(cfg)
    path = tmp_path / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(str(path))
        mfa, _, info = solver.run_mfa_calculation(
            parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
            flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
            lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
            flow_cap_params=parts["flow_cap_params"], substitution_params=parts["substitution_params"])
    assert info["converged"]
    return mfa


def _col(mfa, fid, element="material"):
    return mfa.FlowDict[fid].Values[:, list(mfa.Elements).index(element)]


def test_t15_uses_dsm_component():
    cfg = yaml.safe_load(open(T15, encoding="utf-8"))
    use = next(p for p in cfg["processes"] if p["id"] == USE)
    assert use["logic"] == "DSM_Component"
    assert [c["element"] for c in use["dsm"]["components"]] == ["Cartridge"]


def test_t15_matches_closed_form(tmp_path):
    mfa = _run(tmp_path)
    n = np.arange(mfa.StockDict[f"S_{USE}"].Values.shape[0])
    stock = mfa.StockDict[f"S_{USE}"].Values[:, 0]
    assert np.allclose(stock, 100.0 * np.minimum(n + 1, 10), rtol=1e-12)
    expected_repl = 5.0 * np.minimum(n + 1, 10)
    for fid in (SPARE_IN, WORN):
        assert np.allclose(_col(mfa, fid), expected_repl, rtol=1e-12), fid
        # a spare part is pure Cartridge (plus its ancestor, material)
        assert np.allclose(_col(mfa, fid, "Cartridge"), expected_repl, rtol=1e-12)
        assert np.allclose(_col(mfa, fid, "Housing"), 0.0)
    eol = _col(mfa, EOL)
    assert np.allclose(eol, np.where(n >= 10, 100.0, 0.0), atol=1e-9)
    # discarded printers still carry their original 10 % cartridge share
    assert np.allclose(_col(mfa, EOL, "Cartridge"), 0.1 * eol, atol=1e-9)


def test_t15_spare_flows_do_not_change_the_stock(tmp_path):
    with_comp = _run(tmp_path / "a")

    def drop_components(cfg):
        use = next(p for p in cfg["processes"] if p["id"] == USE)
        use["logic"], use["dsm"]["components"] = "DSM", []

    without = _run(tmp_path / "b", drop_components)
    a = with_comp.StockDict[f"S_{USE}"].Values
    b = without.StockDict[f"S_{USE}"].Values
    assert np.allclose(a, b, rtol=1e-12)


def test_t15_mass_balance_closes(tmp_path):
    mfa = _run(tmp_path)
    with contextlib.redirect_stdout(io.StringIO()):
        bal = mfa.MassBalance()
    assert np.abs(bal).max() <= 1e-9


def test_per_category_component_lifetimes(tmp_path):
    """Two printer categories with their own cartridge lifetime:
    replacement = 0.1 * (S_office / 1 + S_home / 4)."""

    def two_categories(cfg):
        use = next(p for p in cfg["processes"] if p["id"] == USE)
        base = copy.deepcopy(use["dsm"]["categories"][0])
        office = dict(base, name="Office", inflow_split=0.6, lifetime_mean=10.0,
                      component_lifetimes={"Cartridge": 1.0})
        home = dict(base, name="Home", inflow_split=0.4, lifetime_mean=6.0,
                    component_lifetimes={"Cartridge": 4.0})
        use["dsm"]["categories"] = [office, home]

    mfa = _run(tmp_path, two_categories)
    n = np.arange(mfa.StockDict[f"S_{USE}"].Values.shape[0])
    s_office = 60.0 * np.minimum(n + 1, 10)
    s_home = 40.0 * np.minimum(n + 1, 6)
    assert np.allclose(mfa.StockDict[f"S_{USE}"].Values[:, 0], s_office + s_home, rtol=1e-12)
    expected = 0.1 * (s_office / 1.0 + s_home / 4.0)
    assert np.allclose(_col(mfa, WORN), expected, rtol=1e-12)
    assert np.allclose(_col(mfa, SPARE_IN), expected, rtol=1e-12)
