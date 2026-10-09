# -*- coding: utf-8 -*-
"""DSM_Component: component renewal on top of the product DSM (tutorial T15).

Every product cohort carries its own renewal process: the component arrives
with the product (installed at the end of year c), fails with its own lifetime
distribution, is replaced at once, and replacements stop when the product
leaves. With w(a) the expected replacements in year a of a product's life,

    replacement_j(t) = sum_i sum_c I_i,c,j * w_i,j(t - c),     w(0) = 0

(I_i,c,j = component mass in the inflow of category i in year c). The same mass
leaves as worn parts and enters as spare parts, so the product stock is
unchanged. Exponential component lifetimes (the default) give w(a) = 1/mu for
every year the product is in use - the former stationary rate, now without a
replacement in the installation year.

T15: 100 Mg/yr printers from 2025, Fixed lifetime 10 a, Cartridge = 10 % of the
printer, cartridge lifetime 2 a  ->  S(n) = 100 min(n+1, 10) and
  Exponential: replacement(n) = 5 min(n, 10)          (5 per printer life)
  Fixed:       replacement(n) = 10 #{2,4,6,8 <= n}    (4 per printer life)

Background: ../external_tools/biodym_benchmarks/07_DSMComponent (the former
stationary rate overestimated replacements by 10-70 % in steady state).
"""
import contextlib
import copy
import io
import os

import numpy as np
import pytest
import scipy.integrate
import scipy.stats
import yaml

import dynamic_stock_model as dsm
from engine import dsm_model, solver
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


def _component(**kw):
    def mutate(cfg):
        use = next(p for p in cfg["processes"] if p["id"] == USE)
        use["dsm"]["components"][0].update(kw)
    return mutate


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
    expected_repl = 5.0 * np.minimum(n, 10)  # nothing in the purchase year
    for fid in (SPARE_IN, WORN):
        assert np.allclose(_col(mfa, fid), expected_repl, rtol=1e-12, atol=1e-12), fid
        # a spare part is pure Cartridge (plus its ancestor, material)
        assert np.allclose(_col(mfa, fid, "Cartridge"), expected_repl, rtol=1e-12, atol=1e-12)
        assert np.allclose(_col(mfa, fid, "Housing"), 0.0)
    eol = _col(mfa, EOL)
    assert np.allclose(eol, np.where(n >= 10, 100.0, 0.0), atol=1e-9)
    # discarded printers still carry their original 10 % cartridge share
    assert np.allclose(_col(mfa, EOL, "Cartridge"), 0.1 * eol, atol=1e-9)


def test_fixed_cartridge_is_replaced_four_times(tmp_path):
    """Fixed 2 a in a Fixed 10 a printer: new cartridges at ages 2, 4, 6, 8 -
    the one that wears out as the printer leaves is not replaced."""
    mfa = _run(tmp_path, _component(lifetime_type="Fixed"))
    n = np.arange(mfa.StockDict[f"S_{USE}"].Values.shape[0])
    expected = 10.0 * sum((n >= k).astype(float) for k in (2, 4, 6, 8))
    assert np.allclose(_col(mfa, WORN), expected, atol=1e-12)
    assert _col(mfa, WORN)[-1] == pytest.approx(40.0)


def _renewal_by_convolution_powers(lt, mean, std, n_years, spy=100):
    """Independent reference: m = sum_k g^(*k) (centred pmf), weighted by the
    step-averaged product survival, summed per product age year."""
    n = (n_years - 1) * spy
    cdf = scipy.stats.norm.cdf((np.arange(n + 1) + 0.5) / spy, loc=mean, scale=std)
    g = np.r_[cdf[0], np.diff(cdf)]
    acc, p = np.zeros(n + 1), np.zeros(n + 1)
    p[0] = 1.0
    while p.sum() > 1e-15:
        p = np.convolve(p, g)[: n + 1]
        acc += p
    half = (np.arange(n + 1) + 0.5) / spy
    surv = dsm_model._survival_at(lt, half)
    w = np.zeros(n_years)
    w[1:] = (acc[1:] * 0.5 * (surv[:-1] + surv[1:])).reshape(n_years - 1, spy).sum(axis=1)
    return w


@pytest.mark.parametrize("product", [
    {"Type": "Fixed", "Mean": np.array([10.0])},
    {"Type": "Normal", "Mean": np.array([10.0]), "StdDev": np.array([3.0])},
])
def test_normal_component_matches_independent_renewal(product):
    w = dsm_model._component_renewal_weights(product, "Normal", 2.0, 0.6, 40)
    ref = _renewal_by_convolution_powers(product, 2.0, 0.6, 40)
    assert np.max(np.abs(w - ref)) < 1e-12
    assert w[0] == 0.0


def test_normal_cartridge_in_t15(tmp_path):
    """Normal 2 +- 0.6 a: 4.54 replacements per printer (renewal theory:
    about L/mu - (1 - CV^2)/2 = 5 - 0.455)."""
    mfa = _run(tmp_path, _component(lifetime_type="Normal", lifetime_std=0.6))
    steady = _col(mfa, WORN)[-1]
    assert steady == pytest.approx(0.1 * 100 * 4.5444, rel=2e-4)


def test_exponential_component_is_the_stationary_rate_of_products_in_use():
    """Memoryless: w(a) = (1/mu) * integral of the product survival over year a."""
    product = {"Type": "Normal", "Mean": np.array([10.0]), "StdDev": np.array([3.0])}
    w = dsm_model._component_renewal_weights(product, "Exponential", 4.0, None, 30)
    for a in (1, 5, 10, 15):
        integral, _ = scipy.integrate.quad(
            lambda u: scipy.stats.norm.sf(u, 10.0, 3.0), a - 1, a)
        assert w[a] == pytest.approx(integral / 4.0, rel=1e-5)


@pytest.mark.parametrize("lt", [
    {"Type": "Fixed", "Mean": np.array([7.5])},
    {"Type": "Normal", "Mean": np.array([10.0]), "StdDev": np.array([3.0])},
    {"Type": "FoldedNormal", "Mean": np.array([4.0]), "StdDev": np.array([3.0])},
    {"Type": "LogNormal", "Mean": np.array([10.0]),
     "StdDev": np.array([dsm_model._odym_lognormal_stddev(10.0, 4.0)])},
    {"Type": "Weibull", "Shape": np.array([2.2]), "Scale": np.array([12.0])},
])
def test_survival_at_matches_odym_at_integer_ages(lt):
    t = np.arange(40)
    odym = dsm.DynamicStockModel(t=t, lt=lt).compute_sf()[:, 0]
    assert np.allclose(dsm_model._survival_at(lt, t), odym, rtol=0, atol=1e-14)


def test_t15_spare_flows_do_not_change_the_stock(tmp_path):
    with_comp = _run(tmp_path / "a", _component(lifetime_type="Normal", lifetime_std=0.6))

    def drop_components(cfg):
        use = next(p for p in cfg["processes"] if p["id"] == USE)
        use["logic"], use["dsm"]["components"] = "DSM", []

    without = _run(tmp_path / "b", drop_components)
    a = with_comp.StockDict[f"S_{USE}"].Values
    b = without.StockDict[f"S_{USE}"].Values
    assert np.allclose(a, b, rtol=1e-12)


def test_t15_mass_balance_closes(tmp_path):
    mfa = _run(tmp_path, _component(lifetime_type="Weibull", lifetime_std=0.8))
    with contextlib.redirect_stdout(io.StringIO()):
        bal = mfa.MassBalance()
    assert np.abs(bal).max() <= 1e-9


def test_per_category_component_lifetimes(tmp_path):
    """Two printer categories with their own cartridge lifetime (Exponential):
    replacement(n) = 0.1 * (60 min(n, 10) / 1 + 40 min(n, 6) / 4)."""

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
    expected = 0.1 * (60.0 * np.minimum(n, 10) / 1.0 + 40.0 * np.minimum(n, 6) / 4.0)
    assert np.allclose(_col(mfa, WORN), expected, rtol=1e-12, atol=1e-12)
    assert np.allclose(_col(mfa, SPARE_IN), expected, rtol=1e-12, atol=1e-12)


def test_per_category_mean_keeps_the_coefficient_of_variation():
    comp = {"mean_lifetime": 2.0, "lifetime_type": "Normal", "lifetime_std": 0.6,
            "lifetime_per_category": {"Home": 4.0}}
    assert dsm_model._component_lifetime(comp, "Home") == ("Normal", 4.0, pytest.approx(1.2))
    assert dsm_model._component_lifetime(comp, "Office") == ("Normal", 2.0, pytest.approx(0.6))
    # a distribution that needs a std but has none degrades to Fixed
    assert dsm_model._component_lifetime({"mean_lifetime": 3.0, "lifetime_type": "Normal"})[0] == "Fixed"


def test_unknown_component_lifetime_type_raises(tmp_path):
    with pytest.raises(Exception, match="lifetime_type"):
        _run(tmp_path, _component(lifetime_type="Gamma"))


def test_form_parses_component_distribution():
    from systemdefiner.forms import _parse_dsm_component

    class _Form(dict):
        def getlist(self, key):
            return []

    base = {"dsm_comp_0_element": "Cartridge", "dsm_comp_0_mean_lifetime": "2",
            "dsm_comp_0_sparepart_outflow": WORN, "dsm_comp_0_sparepart_inflow": SPARE_IN}
    comp = _parse_dsm_component(_Form(base, dsm_comp_0_lifetime_type="Normal",
                                      dsm_comp_0_lifetime_std="0.6")).components[0]
    assert (comp.lifetime_type, comp.lifetime_std) == ("Normal", 0.6)
    comp = _parse_dsm_component(_Form(base)).components[0]
    assert (comp.lifetime_type, comp.lifetime_std) == ("Exponential", None)
    # a std on a distribution that does not use it is dropped
    comp = _parse_dsm_component(_Form(base, dsm_comp_0_lifetime_type="Fixed",
                                      dsm_comp_0_lifetime_std="0.6")).components[0]
    assert comp.lifetime_std is None


def test_distribution_survives_yaml_to_engine_params(tmp_path):
    """YAML -> Excel-style frames -> load_dsm_parameters carries type and std."""
    cfg = yaml.safe_load(open(T15, encoding="utf-8"))
    _component(lifetime_type="LogNormal", lifetime_std=0.5)(cfg)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(str(path))
    comp = parts["dsm_params"][USE]["components"][0]
    assert comp["lifetime_type"] == "LogNormal" and comp["lifetime_std"] == 0.5
