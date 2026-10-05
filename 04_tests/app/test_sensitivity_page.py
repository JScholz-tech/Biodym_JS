# -*- coding: utf-8 -*-
"""The Sensitivity page (5 · Scenarios & Uncertainty): normalized groups found
from the config, one reference member per group, the relevance rule, and the
path of both into the analysis (config.load_config_from_yaml →
analysis.sensitivity.sensitivity_options).
"""
from __future__ import annotations

import pytest

from systemdefiner import storage
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DsmCategory,
    DsmParams,
    Flow,
    McParameter,
    ModelSettings,
    Process,
    ProcessLogic,
)
from systemdefiner.sensitivity_groups import normalized_groups, sensitivity_issues

DM_GROUP = ["TC_E3_09_00", "TC_E3_09_01", "TC_E3_09_07"]
SPLITS = [f"P11_DSM_Inflow_Split_[%]_Cat_{c}" for c in (1, 2, 3)]


def _uniform(pid, lo=0.2, hi=0.4, **kw):
    return McParameter(parameter_id=pid, distribution="uniform", min=lo, max=hi, **kw)


def _study(name="Sens", mc=None) -> CaseStudyConfig:
    """Straw → pyrolysis (3 outflows) and a 3-category use phase."""
    return CaseStudyConfig(
        name=name,
        model=ModelSettings(elements=["material", "WC", "DM", "TC"]),
        processes=[
            Process(id=0, name="Atmosphere", logic=ProcessLogic.input),
            Process(id=1, name="Water", logic=ProcessLogic.input),
            Process(id=7, name="SOC Biochar", logic=ProcessLogic.splitter),
            Process(id=9, name="Pyrolysis", logic=ProcessLogic.transformer),
            Process(id=11, name="Use-Phase", logic=ProcessLogic.dsm, dsm=DsmParams(categories=[
                DsmCategory(name="short", inflow_split=0.3),
                DsmCategory(name="mid", inflow_split=0.3),
                DsmCategory(name="long", inflow_split=0.4),
            ])),
        ],
        flows=[
            Flow(id="F_09_00", name="gas", from_process=9, to_process=0),
            Flow(id="F_09_01", name="liquid", from_process=9, to_process=1),
            Flow(id="F_09_07", name="char", from_process=9, to_process=7),
        ],
        mc_parameters=mc if mc is not None else (
            [_uniform(p) for p in DM_GROUP] + [_uniform(p) for p in SPLITS]
        ),
    )


# ── group detection ──────────────────────────────────────────────────────────


def test_groups_are_found_from_the_config():
    groups = {g.kind: g for g in normalized_groups(_study())}
    assert groups["tc"].members == DM_GROUP
    assert "Pyrolysis (P9)" in groups["tc"].title and "DM" in groups["tc"].title
    assert groups["tc"].labels["TC_E3_09_07"] == "→ SOC Biochar (P7)"
    assert groups["dsm_inflow"].members == SPLITS
    assert groups["dsm_inflow"].labels[SPLITS[2]] == "Cat 3 (long)"
    assert all(g.needs_reference and not g.references for g in groups.values())


def test_partial_and_fixed_members_do_not_form_a_group():
    # Two of three outflows sampled: the engine does not normalize.
    assert normalized_groups(_study(mc=[_uniform(p) for p in DM_GROUP[:2]])) == []
    # A zero-width member is a constant: what is left is a two-member alias.
    mc = [_uniform("TC_E3_09_00"), _uniform("TC_E3_09_01", 0.0, 0.0), _uniform("TC_E3_09_07")]
    (g,) = normalized_groups(_study(mc=mc))
    assert g.members == ["TC_E3_09_00", "TC_E3_09_07"] and not g.needs_reference
    assert "+1 fixed" in g.title
    # Disabled rows are not sampled.
    mc = [_uniform(p) for p in DM_GROUP]
    mc[0].enabled = False
    assert normalized_groups(_study(mc=mc)) == []
    # Two of three DSM categories sampled: recorded columns do not sum to one.
    assert normalized_groups(_study(mc=[_uniform(p) for p in SPLITS[:2]])) == []


def test_year_windows_form_separate_groups():
    mc = [_uniform(p, start_year=2030, end_year=2040) for p in DM_GROUP] + [
        _uniform(p, start_year=2041, end_year=2050) for p in DM_GROUP
    ]
    groups = normalized_groups(_study(mc=mc))
    assert len(groups) == 2
    assert {g.key for g in groups} == {"tc:3:9:-:2030:2040", "tc:3:9:-:2041:2050"}


def test_issues_for_missing_double_and_stray_marks():
    cfg = _study()
    messages = [i["message"] for i in sensitivity_issues(cfg)]
    assert len(messages) == 2 and all("without a reference member" in m for m in messages)

    cfg.mc_parameters[0].sensitivity_reference = True
    cfg.mc_parameters[1].sensitivity_reference = True
    issues = sensitivity_issues(cfg)
    assert any(i["level"] == "error" and "2 reference members" in i["message"] for i in issues)

    cfg = _study(mc=[_uniform(p) for p in DM_GROUP] + [_uniform("F_00_02", sensitivity_reference=True)])
    assert any("not part of a normalized group" in i["message"] for i in sensitivity_issues(cfg))


# ── page round trip ──────────────────────────────────────────────────────────


def test_page_shows_groups_and_saves_one_reference_per_group(client):
    storage.save_case_study(_study())
    page = client.get("/Sens/sensitivity")
    assert page.status_code == 200
    assert "Pyrolysis (P9) · DM · 3 outflows" in page.text
    assert "without a reference member" in page.text
    assert "MC Parameters" in page.text  # read-only list links back

    r = client.post("/Sens/sensitivity", data={
        "ref__tc:3:9:-:-:-": "TC_E3_09_00",
        "ref__dsm:11": SPLITS[0],
        "min_abs": "0.3", "alpha": "0.01", "r2_threshold": "0.6",
    }, follow_redirects=False)
    assert r.status_code == 303
    cfg = storage.load_case_study("Sens")
    assert [m.parameter_id for m in cfg.mc_parameters if m.sensitivity_reference] == [
        "TC_E3_09_00", SPLITS[0]
    ]
    assert (cfg.sensitivity.min_abs, cfg.sensitivity.alpha, cfg.sensitivity.r2_threshold) == (0.3, 0.01, 0.6)
    assert "without a reference member" not in client.get("/Sens/sensitivity").text

    # "none" clears the mark; out-of-range thresholds keep the stored value.
    client.post("/Sens/sensitivity", data={"ref__tc:3:9:-:-:-": "", "min_abs": "7"})
    cfg = storage.load_case_study("Sens")
    assert not cfg.mc_parameters[0].sensitivity_reference
    assert cfg.sensitivity.min_abs == 0.3


def test_saving_the_mc_page_keeps_the_reference_mark(client):
    cfg = _study()
    cfg.mc_parameters[0].sensitivity_reference = True
    storage.save_case_study(cfg)
    form = {}
    for i, m in enumerate(cfg.mc_parameters):
        form[f"mc_{i}_parameter_id"] = m.parameter_id
        form[f"mc_{i}_enabled"] = "on"
        form[f"mc_{i}_distribution"] = m.distribution
        form[f"mc_{i}_min"] = str(m.min)
        form[f"mc_{i}_max"] = str(m.max)
    client.post("/Sens/mc_parameters", data=form)
    cfg = storage.load_case_study("Sens")
    assert [m.parameter_id for m in cfg.mc_parameters if m.sensitivity_reference] == ["TC_E3_09_00"]


def test_page_is_in_the_navigation(client):
    storage.save_case_study(_study())
    assert 'href="/Sens/sensitivity"' in client.get("/Sens/mc_parameters").text


# ── into the analysis ────────────────────────────────────────────────────────


def test_choice_reaches_the_analysis_options(tmp_path):
    import config as config_module
    from analysis.sensitivity import sensitivity_options

    cfg = _study()
    cfg.mc_parameters[2].sensitivity_reference = True
    cfg.sensitivity.min_abs = 0.25
    storage.save_case_study(cfg)
    loaded = config_module.load_config_from_yaml(str(storage._config_path("Sens")))
    assert loaded.Sensitivity_Reference_Members == ["TC_E3_09_07"]
    opts = sensitivity_options(loaded)
    assert opts["reference_members"] == ["TC_E3_09_07"]
    assert opts["min_abs"] == pytest.approx(0.25)
    assert opts["alpha"] == pytest.approx(0.05)
