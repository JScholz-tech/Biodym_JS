"""Phase 4 of the SystemDefiner UX redesign: model checks grouped by section.

See 07_AI_Coding_Assistance/261003_Plan_SystemDefinerUX.md.
"""
from __future__ import annotations

import pytest
from systemdefiner import nav, storage
from systemdefiner.health import _model_health
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    DsmCategory,
    DsmParams,
    Flow,
    FlowDataEntry,
    McParameter,
    ModelSettings,
    Process,
    ProcessLogic,
    StockConfig,
    TCConfig,
)


def _broken() -> CaseStudyConfig:
    """A study that trips checks in every kind of section."""
    return CaseStudyConfig(
        name="Broken",
        model=ModelSettings(elements=["mass", "DM"], run_dsm_calculation=False,
                            selected_scenarios=["Ghost"]),
        processes=[
            Process(id=0, name="Src", logic=ProcessLogic.input),
            Process(id=1, name="Split", logic=ProcessLogic.splitter, tc_config=TCConfig.static),
            Process(id=2, name="Use", logic=ProcessLogic.dsm,
                    stock=StockConfig.initial_stock_cohort,
                    dsm=DsmParams(categories=[DsmCategory(name="a", inflow_split=0.5)])),
            Process(id=3, name="Lonely", logic=ProcessLogic.output),
        ],
        flows=[
            Flow(id="F_00_01", name="in", from_process=0, to_process=1),
            Flow(id="F_01_02", name="use", from_process=1, to_process=2),
            Flow(id="F_01_09", name="dangling", from_process=1, to_process=9),
        ],
        flow_data=[FlowDataEntry(flow_id="F_01_02", element="material", values={"2025": 1.0})],
        mc_parameters=[McParameter(parameter_id="TC_E1_01_02", distribution="normal",
                                   mean=30.0, std=1.0)],
    )


def test_every_check_names_its_section_and_a_page_in_the_study():
    issues = _model_health(_broken())
    assert issues, "the broken study should trip checks"
    for i in issues:
        assert i["section"] in {s.key for s in nav.SECTIONS}, i
        assert i["url"] and i["url"].startswith("/Broken/"), i


@pytest.mark.parametrize("fragment, section, url_end", [
    ("must be named 'material'", "general", "/elements"),
    ("DSM calculation is switched OFF", "calculation", "/calculation"),
    ("Selected scenario 'Ghost'", "calculation", "/calculation"),
    ("no transfer coefficients defined", "processes", "/tcs/1"),
    ("DSM inflow split sums", "processes", "/processes/2/edit"),
    ("no initial stock quantity", "processes", "/initial_stock/2"),
    ("target process P9 does not exist", "flows", "/flows/F_01_09/edit"),
    ("Flow data on 'F_01_02'", "flows", "/flow_data"),
    ("did you enter a percentage", "scenarios", "/mc_parameters"),
])
def test_checks_land_in_the_right_section(fragment, section, url_end):
    hits = [i for i in _model_health(_broken()) if fragment in i["message"]]
    assert hits, fragment
    assert hits[0]["section"] == section
    assert hits[0]["url"].endswith(url_end)


def test_overview_groups_checks_and_links_fixes(client):
    storage.save_case_study(_broken())
    html = client.get("/Broken").text
    assert 'class="section-card state-err"' in html
    assert html.count('class="issue-fix"') == len(_model_health(_broken()))
    assert "Model checks" not in html            # no separate flat list any more


def test_tab_bar_marks_sections_with_errors(client):
    storage.save_case_study(_broken())
    html = client.get("/Broken/flows").text
    # Errors sit in §1 (element name) and §4 (dangling flow); §3 only warns.
    assert html.count('class="err-dot"') == 2
    assert 'title="General System Configuration — has errors"' in html
    assert 'title="Flow Definition — has errors"' in html


def test_clean_study_has_no_dots_and_reads_ready(client, isolated_case_studies):
    import shutil
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "01_data/01_input/case_studies/T14_References"
    shutil.copytree(src, isolated_case_studies / "T14_References")
    html = client.get("/T14_References").text
    assert 'class="err-dot"' not in html
    assert "Ready to calculate" in html


def test_empty_study_points_to_processes(client):
    client.post("/new", data={"name": "Empty", "start_year": 2020, "end_year": 2030,
                              "elements": "material"})
    issue = next(i for i in _model_health(storage.load_case_study("Empty"))
                 if i["message"] == "No processes defined.")
    assert (issue["section"], issue["url"]) == ("processes", "/Empty/processes")


def test_long_lists_are_collapsed(client):
    cfg = _broken()
    cfg.mc_parameters = [
        McParameter(parameter_id="TC_E1_01_02", distribution="normal", mean=30.0 + k, std=1.0,
                    start_year=2025 + k, end_year=2025 + k)
        for k in range(20)
    ]
    storage.save_case_study(cfg)
    html = client.get("/Broken").text
    assert 'class="issues-more"' in html
