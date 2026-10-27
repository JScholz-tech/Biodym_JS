# -*- coding: utf-8 -*-
"""Display units and axis labels (plan 261006 D2/D3).

The data unit is the study's ``unit_of_measurement``; the display unit is what
the axes show. Neither depends on the theme. Labels name the element and put
tracer symbols into the unit: "Dry matter (Mg)", "Total carbon (Mg C yr⁻¹)".

The scaling test renders real plots twice (display Mg, then kg) and checks that
every trace drawn against a mass axis grows by exactly 1000 — a plot that labels
the axis in kg but forgot to scale its data fails here.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import plotly.graph_objects as go
import pytest
from plotly.basedatatypes import BaseFigure
from types import SimpleNamespace

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

import golden_utils  # noqa: E402
from plotting import themes  # noqa: E402

YR = "yr⁻¹"


@pytest.fixture(autouse=True)
def fresh_units(monkeypatch):
    monkeypatch.setattr(themes, "_DATA_UNIT", "Mg")
    monkeypatch.setattr(themes, "_DISPLAY_UNIT", "auto")
    monkeypatch.setattr(themes, "_ELEMENT_LABELS", {})
    monkeypatch.setattr(themes, "_ACTIVE_THEME", "exploratory")


def _data_unit(unit):
    themes.set_mass_unit_from_config(SimpleNamespace(Unit=unit))


# ── units ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("unit, parsed", [
    ("Mg", ("Mg", None)), ("kt", ("kt", None)), ("Mg C", ("Mg", "C")),
    ("pieces", (None, None)), ("", (None, None)), ("Mg C extra", (None, None)),
])
def test_parse_unit(unit, parsed):
    assert themes.parse_unit(unit) == parsed


def test_auto_shows_the_data_unit_in_both_themes():
    _data_unit("Mt")
    for theme in ("exploratory", "jie"):
        themes.set_theme(theme)
        assert themes.get_mass_display() == (1.0, "Mt")


def test_display_unit_converts_from_the_data_unit():
    _data_unit("Mg")
    themes.set_display_unit("Gg")
    assert themes.get_mass_display() == pytest.approx((1e-3, "Gg"))
    _data_unit("kg")
    assert themes.get_mass_display() == pytest.approx((1e-6, "Gg"))


def test_theme_and_unit_calls_commute():
    """set_theme('jie') used to wipe the config unit — call order mattered."""
    _data_unit("kt")
    themes.set_theme("jie")
    themes.set_display_unit("Mt")
    first = themes.get_mass_display()
    themes.set_theme("exploratory")
    themes.set_theme("jie")
    assert themes.get_mass_display() == first == pytest.approx((1e-3, "Mt"))


def test_unknown_data_unit_is_never_converted(capsys):
    _data_unit("pieces")
    themes.set_display_unit("Gg")
    assert themes.get_mass_display() == (1.0, "pieces")
    assert "not a mass unit" in capsys.readouterr().out


def test_unknown_display_unit_falls_back_to_auto(capsys):
    themes.set_display_unit("tons")
    assert themes.get_mass_display() == (1.0, "Mg")
    assert "unknown display unit" in capsys.readouterr().out


def test_a_study_without_a_unit_does_not_inherit_the_previous_one():
    _data_unit("kt")
    themes.set_mass_unit_from_config(SimpleNamespace())
    assert themes.get_data_unit() == "Mg"


# ── labels ───────────────────────────────────────────────────────────────

def test_bulk_fractions_and_tracers():
    assert themes.y_label("DM") == "Dry matter (Mg)"
    assert themes.y_label("MATERIAL", rate=True) == f"Material (Mg {YR})"
    assert themes.y_label("TC") == "Total carbon (Mg C)"
    assert themes.y_label("cc", rate=True) == f"Total carbon (Mg C {YR})"
    _data_unit("kt")
    assert themes.y_label("Fe") == "Fe (kt Fe)"


def test_a_data_unit_with_an_element_is_not_doubled():
    _data_unit("Mg C")
    assert themes.y_label("TC") == "Total carbon (Mg C)"
    assert themes.y_label("material") == "Material (Mg C)"


def test_per_study_labels_win():
    themes.set_element_labels({"material": "Wet biomass"})
    assert themes.y_label("MATERIAL") == "Wet biomass (Mg)"
    assert themes.element_label("DM") == "Dry matter"


def test_species_units_follow_the_display_unit():
    themes.set_display_unit("Gg")
    assert themes.species_unit("CH₄", rate=True) == f"Gg CH₄ {YR}"


# ── every mass trace is scaled ───────────────────────────────────────────

T13 = os.path.join(_ROOT, "01_data", "01_input", "case_studies", "T13_LFG", "config.yaml")


@pytest.fixture(scope="module")
def t13():
    parts = golden_utils.build_case_study_yaml(T13)
    mfa_system, _, _ = golden_utils.run_case_study_yaml(T13)
    return mfa_system, parts


def _collect(obj, out):
    if isinstance(obj, BaseFigure):
        out.append(obj)
    for child in getattr(obj, "children", ()) or ():
        _collect(child, out)


def _render(call, monkeypatch):
    import IPython.display
    from plotting import dynamics, monte_carlo, validation, scenario

    figures = []

    def _display(*objs, **kwargs):
        for o in objs:
            _collect(o, figures)

    monkeypatch.setattr(go.Figure, "show", lambda self, *a, **k: figures.append(self))
    monkeypatch.setattr(IPython.display, "display", _display)
    for mod in (dynamics, monte_carlo, validation, scenario):
        monkeypatch.setattr(mod, "display", _display, raising=False)
    result = call()
    _collect(result, figures)
    return [go.Figure(f) for f in figures]  # snapshot: widgets keep changing


def _axis_title(fig, trace, axis="y"):
    ref = getattr(trace, f"{axis}axis", None) or axis
    layout_key = f"{axis}axis" + ref[1:]
    ax = getattr(fig.layout, layout_key, None)
    title = getattr(getattr(ax, "title", None), "text", None) if ax is not None else None
    return title or ""


PLOTS = {
    "stock_overview": lambda m, p: __import__("plotting").plot_stock_overview(m),
    "flow_dynamics": lambda m, p: __import__("plotting").plot_flow_dynamics(m),
    "stock_bar_chart": lambda m, p: __import__("plotting").plot_stock_bar_chart(m),
    "system_stock_composition": lambda m, p: __import__("plotting").plot_system_stock_composition(m),
    "lfg_gas_production": lambda m, p: __import__("plotting").plot_lfg_gas_production(m, p["lfg_params"]),
    "lfg_stock_details": lambda m, p: __import__("plotting").plot_lfg_stock_details(m, p["lfg_params"]),
    "lfg_ipcc_vs_mfa": lambda m, p: __import__("plotting").plot_lfg_ipcc_vs_mfa_comparison(m, p["lfg_params"]),
    "lfg_fraction_breakdown": lambda m, p: __import__("plotting").plot_lfg_fraction_breakdown(m, p["lfg_params"]),
}


@pytest.mark.parametrize("name", sorted(PLOTS))
def test_every_mass_trace_scales_with_the_display_unit(t13, name, monkeypatch):
    mfa_system, parts = t13
    renders = {}
    for unit in ("Mg", "kg"):
        themes.set_display_unit(unit)
        renders[unit] = _render(lambda: PLOTS[name](mfa_system, parts), monkeypatch)

    mg, kg = renders["Mg"], renders["kg"]
    assert mg and len(mg) == len(kg), f"{name}: no figure or differing figure count"
    checked = 0
    for fig_mg, fig_kg in zip(mg, kg):
        for t_mg, t_kg in zip(fig_mg.data, fig_kg.data):
            title = _axis_title(fig_kg, t_kg)
            if "kg" not in title.split("(")[-1]:
                continue  # not a mass axis (%, counts, ratios)
            y_mg = np.asarray(t_mg.y if t_mg.y is not None else [], dtype=float)
            y_kg = np.asarray(t_kg.y if t_kg.y is not None else [], dtype=float)
            if y_mg.size == 0:
                continue
            np.testing.assert_allclose(
                y_kg, y_mg * 1000.0, rtol=1e-9, atol=1e-9,
                err_msg=f"{name}: trace '{t_kg.name}' on axis '{title}' is not scaled",
            )
            checked += 1
    assert checked, f"{name}: no trace on a mass axis — the axis title lacks the unit"


def test_chemical_element_labels_keep_their_case():
    """Callers pass element.upper(); a study's own elements (Fe, Cu) come back as written, not 'CU'."""
    saved = themes._STUDY_ELEMENTS
    try:
        themes.set_study_elements(["material", "Fe", "Cu", "Mn"])
        assert themes.element_label("CU") == "Cu"
        assert themes.y_label("CU", rate=True).startswith("Cu (")
        assert "CU" not in themes.y_label("CU", rate=True)
        assert themes.element_label("TC") == themes.element_label("tc")  # defaults unchanged
        themes.set_study_elements("material, Fe, Cu, Mn")  # as config.ELEMENTS holds it
        assert themes.element_label("MN") == "Mn"
    finally:
        themes.set_study_elements(saved)
