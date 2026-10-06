# -*- coding: utf-8 -*-
"""Per-study plot settings (plan 261006 D1–D4): editor → YAML → config → plotting."""
from __future__ import annotations

from systemdefiner import storage
from systemdefiner.health import _model_health


def _new(client, name="Plots", elements="material, DM, TC"):
    client.post("/new", data={"name": name, "start_year": 2020, "end_year": 2080,
                              "elements": elements})
    return name


def _general(client, name, **fields):
    base = {"start_year": 2020, "end_year": 2080, "unit_of_measurement": "Mg"}
    return client.post(f"/{name}/general", data={**base, **fields}, follow_redirects=False)


def test_general_page_offers_the_plot_fields(client):
    name = _new(client)
    html = client.get(f"/{name}/general").text
    for field in ("plot_theme", "display_unit", "reference_year", "plot_x_from", "plot_x_to"):
        assert f'name="{field}"' in html


def test_plot_fields_round_trip(client):
    name = _new(client)
    r = _general(client, name, plot_theme="jie", display_unit="Gg",
                 reference_year="2050", plot_x_from="2025", plot_x_to="2070")
    assert r.status_code == 303
    m = storage.load_case_study(name).model
    assert (m.plot_theme, m.display_unit, m.reference_year, m.plot_x_range) == (
        "jie", "Gg", 2050, [2025, 2070])


def test_blank_years_clear_and_one_blank_end_uses_the_study(client):
    name = _new(client)
    _general(client, name, reference_year="2050", plot_x_from="2025", plot_x_to="2070")
    _general(client, name, reference_year="", plot_x_from="", plot_x_to="")
    m = storage.load_case_study(name).model
    assert m.reference_year is None and m.plot_x_range == []
    _general(client, name, plot_x_from="2030", plot_x_to="")
    assert storage.load_case_study(name).model.plot_x_range == [2030, 2080]


def test_bad_input_never_reaches_the_yaml(client):
    name = _new(client)
    _general(client, name, plot_theme="dark", display_unit="tons", reference_year="soon",
             plot_x_from="2070", plot_x_to="2030")
    m = storage.load_case_study(name).model
    assert (m.plot_theme, m.display_unit, m.reference_year, m.plot_x_range) == (
        "exploratory", "auto", None, [])


def test_a_form_without_plot_fields_keeps_them(client):
    name = _new(client)
    _general(client, name, plot_theme="jie", display_unit="kt")
    client.post(f"/{name}/general", data={"description": "only text"})
    m = storage.load_case_study(name).model
    assert (m.plot_theme, m.display_unit) == ("jie", "kt")


def _elements_form(rows):
    data = {}
    for i, (orig, new, label) in enumerate(rows):
        data[f"element_{i}_orig"] = orig
        data[f"element_{i}"] = new
        data[f"element_{i}_label"] = label
    return data


def test_element_labels_follow_renames_and_removals(client):
    name = _new(client)
    client.post(f"/{name}/elements", data=_elements_form(
        [("material", "material", "Wet biomass"), ("DM", "DM", ""), ("TC", "TC", "Carbon")]))
    assert storage.load_case_study(name).model.element_labels == {
        "material": "Wet biomass", "TC": "Carbon"}

    # rename TC → C, drop DM: the label moves with the row, DM's is gone
    client.post(f"/{name}/elements", data=_elements_form(
        [("material", "material", "Wet biomass"), ("TC", "C", "Carbon")]))
    m = storage.load_case_study(name).model
    assert m.elements == ["material", "C"]
    assert m.element_labels == {"material": "Wet biomass", "C": "Carbon"}


def test_element_editor_shows_built_in_names_as_placeholders(client):
    name = _new(client)
    html = client.get(f"/{name}/elements").text
    assert 'placeholder="Dry matter"' in html and 'placeholder="Total carbon"' in html


def test_health_flags_settings_that_cannot_apply(client):
    name = _new(client)
    cfg = storage.load_case_study(name)
    cfg.model.unit_of_measurement = "pieces"
    cfg.model.display_unit = "Gg"
    cfg.model.reference_year = 2100
    cfg.model.plot_x_range = [2090, 2100]
    msgs = " ".join(i["message"] for i in _model_health(cfg))
    assert "is not a mass unit" in msgs
    assert "Reference year 2100 lies outside" in msgs
    assert "does not overlap the study" in msgs


def test_config_object_carries_the_settings_to_plotting(client, monkeypatch):
    import config
    from plotting import themes

    name = _new(client)
    _general(client, name, plot_theme="jie", display_unit="Gg", reference_year="2050",
             plot_x_from="2025", plot_x_to="2070")
    client.post(f"/{name}/elements", data=_elements_form(
        [("material", "material", "Wet biomass"), ("DM", "DM", ""), ("TC", "TC", "")]))

    for attr in ("_DATA_UNIT", "_DISPLAY_UNIT", "_ELEMENT_LABELS", "_ACTIVE_THEME",
                 "_REFERENCE_YEAR", "_X_RANGE"):
        monkeypatch.setattr(themes, attr, getattr(themes, attr))
    cfg = config.load_config_from_yaml(str(storage._config_path(name)))
    themes.apply_plot_settings(cfg)

    assert themes.active_theme_name() == "jie"
    assert themes.get_mass_display() == (1e-3, "Gg")
    assert themes.y_label("MATERIAL") == "Wet biomass (Gg)"
    assert themes.reference_year(list(range(2020, 2081))) == 2050
    layout = themes.apply_theme({"font": {}, "xaxis": {}, "legend": {"font": {}}})
    assert layout["xaxis"]["range"] == [2025, 2070]

    # session overrides beat the study
    themes.apply_plot_settings(cfg, theme="exploratory", display_unit="auto")
    assert themes.active_theme_name() == "exploratory"
    assert themes.get_mass_display() == (1.0, "Mg")
