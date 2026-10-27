"""Phase 2 of the SystemDefiner UX redesign: overview, §1/§2/§6 pages, process tabs.

See 07_AI_Coding_Assistance/261003_Plan_SystemDefinerUX.md.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from systemdefiner import storage

_TUTORIALS = Path(__file__).resolve().parents[2] / "01_data" / "01_input" / "case_studies"


@pytest.fixture
def t14(isolated_case_studies):
    """An editable copy of the T14 tutorial (DSM, FOMP, initial stock, scenario, MC, refs)."""
    src = _TUTORIALS / "T14_References"
    dst = isolated_case_studies / "T14_References"
    shutil.copytree(src, dst)
    cfg = storage.load_case_study("T14_References")
    cfg.readonly = False          # these tests exercise editing; the lock has its own tests
    storage.save_case_study(cfg)
    return "T14_References"


def _study(client, name="S"):
    client.post("/new", data={"name": name, "start_year": 2020, "end_year": 2030,
                              "elements": "material, DM"})
    return name


# ── Every page of a real tutorial renders ─────────────────────────────────────

def test_all_t14_pages_render(client, t14):
    pages = [
        "", "/general", "/elements", "/calculation", "/processes", "/tcs",
        "/flows", "/compositions", "/flow_data", "/scenarios", "/mc_parameters",
        "/references",
        "/processes/2/edit", "/tcs/1", "/initial_stock/2",
        "/scenarios/More%20to%20soil",
    ]
    for p in pages:
        r = client.get(f"/{t14}{p}")
        assert r.status_code == 200, p


# ── Overview ──────────────────────────────────────────────────────────────────

class TestOverview:
    def test_is_a_read_view_with_one_row_per_section(self, client, t14):
        from systemdefiner import nav

        html = client.get(f"/{t14}").text
        # 6 public sections, plus any section a private track registered.
        assert html.count('class="section-row') == len(nav.SECTIONS)
        assert "<form" not in html.split('<main>')[1]          # no forms on the overview
        assert "Ready to calculate" in html or "error" in html

    def test_status_lines_describe_the_model(self, client, t14):
        html = client.get(f"/{t14}").text
        assert "2025–2125" in html
        assert "6 processes" in html
        assert "TCs complete for" in html
        assert "1 scenario" in html

    def test_description_only_on_overview(self, client, t14):
        assert "Linking references" in client.get(f"/{t14}").text
        assert "Linking references" not in client.get(f"/{t14}/processes").text


# ── §1 General ────────────────────────────────────────────────────────────────

class TestGeneral:
    def test_save_stays_and_persists(self, client):
        name = _study(client)
        r = client.post(f"/{name}/general",
                        data={"description": "Hello", "start_year": 2021, "end_year": 2040,
                              "unit_of_measurement": "kg", "sankey_title": "T"},
                        follow_redirects=False)
        assert r.headers["location"] == f"/{name}/general?saved=1"
        m = storage.load_case_study(name)
        assert (m.description, m.model.start_year, m.model.unit_of_measurement) == ("Hello", 2021, "kg")

    def test_general_save_leaves_calculation_settings_alone(self, client):
        name = _study(client)
        client.post(f"/{name}/calculation", data={"scenario_table": "1", "run_monte_carlo": "on",
                                                 "mc_seed": "7", "lfg_switch_shown": "1"})
        client.post(f"/{name}/general", data={"start_year": 2020, "end_year": 2030})
        m = storage.load_case_study(name).model
        assert m.run_monte_carlo is True and m.mc_seed == "7"


# ── §2 Calculation Settings ───────────────────────────────────────────────────

class TestCalculation:
    def test_lfg_switch_round_trips(self, client):
        name = _study(client)
        client.post(f"/{name}/calculation", data={"scenario_table": "1", "lfg_switch_shown": "1"})
        assert storage.load_case_study(name).model.run_lfg_calculation is False
        client.post(f"/{name}/calculation", data={"scenario_table": "1", "lfg_switch_shown": "1",
                                                 "run_lfg_calculation": "on"})
        assert storage.load_case_study(name).model.run_lfg_calculation is True

    def test_legacy_settings_form_does_not_touch_lfg(self, client):
        name = _study(client)
        cfg = storage.load_case_study(name)
        cfg.model.run_lfg_calculation = False
        storage.save_case_study(cfg)
        client.post(f"/{name}/settings", data={"start_year": 2020, "end_year": 2030})
        assert storage.load_case_study(name).model.run_lfg_calculation is False

    def test_scenario_table_selects_in_list_order(self, client, t14):
        cfg = storage.load_case_study(t14)
        from systemdefiner.models.config_schema import ScenarioDefinition as Scenario
        cfg.scenarios.append(Scenario(name="B"))
        storage.save_case_study(cfg)
        client.post(f"/{t14}/calculation",
                    data={"scenario_table": "1", "run_1": "on", "run_0": "on", "mc_1": "on"})
        cfg = storage.load_case_study(t14)
        assert [s for s in cfg.model.selected_scenarios if s] == ["More to soil", "B"]
        assert [s.run_mc for s in cfg.scenarios] == [False, True]

    def test_too_many_scenarios_rejected_without_saving(self, client, t14):
        from systemdefiner.models.config_schema import MAX_SELECTED_SCENARIOS
        from systemdefiner.models.config_schema import ScenarioDefinition as Scenario
        cfg = storage.load_case_study(t14)
        cfg.scenarios += [Scenario(name=f"S{i}") for i in range(MAX_SELECTED_SCENARIOS)]
        storage.save_case_study(cfg)
        data = {"scenario_table": "1"}
        data.update({f"run_{i}": "on" for i in range(MAX_SELECTED_SCENARIOS + 1)})
        r = client.post(f"/{t14}/calculation", data=data)
        assert r.status_code == 422
        assert f"at most {MAX_SELECTED_SCENARIOS}" in r.text
        assert not any(storage.load_case_study(t14).model.selected_scenarios)

    def test_module_table_lists_users_and_warns_when_off(self, client, t14):
        cfg = storage.load_case_study(t14)
        cfg.model.run_dsm_calculation = False
        storage.save_case_study(cfg)
        html = client.get(f"/{t14}/calculation").text
        assert "P2 In-use stock (DSM)" in html
        assert "Switched off" in html


# ── System KPIs on §2 and §5 framing ──────────────────────────────────────────

def test_indicators_page_and_what_you_get_box(client, t14):
    assert "System KPIs" in client.get(f"/{t14}/calculation").text
    assert client.get(f"/{t14}/indicators").status_code == 404
    html = client.get(f"/{t14}/mc_parameters").text
    assert "Sensitivity" in html and "comparison of outputs" in html


# ── Process tabs ──────────────────────────────────────────────────────────────

class TestProcessTabs:
    def test_dsm_with_initial_stock_shows_its_tabs(self, client, t14):
        html = client.get(f"/{t14}/processes/2/edit").text
        assert 'href="/T14_References/tcs/2"' in html           # DSM has an outflow
        assert 'href="/T14_References/initial_stock/2"' in html
        assert ">BOM<" not in html

    def test_tc_page_marks_its_tab_active(self, client, t14):
        html = client.get(f"/{t14}/tcs/1").text
        assert 'class="tab active" href="/T14_References/tcs/1"' in html
        assert "← All processes" in html

    def test_no_tabs_for_a_process_with_only_parameters(self, client, t14):
        html = client.get(f"/{t14}/processes/3/edit").text       # FOMP: no TCs, no stock page
        assert 'class="process-tabs"' not in html

    def test_in_and_out_flows_in_header(self, client, t14):
        html = client.get(f"/{t14}/processes/1/edit").text
        assert "F_00_01" in html and "F_01_02" in html and "F_01_03" in html


# ── Scenario list / editor ────────────────────────────────────────────────────

def test_scenario_list_columns_match_cells(client, t14):
    client.post(f"/{t14}/calculation", data={"scenario_table": "1", "run_0": "on"})
    html = client.get(f"/{t14}/scenarios").text
    head = html.index("<th>Runs</th>")
    assert head < html.index("Paired MC")
    assert "✓ runs" in html
    assert "Model Settings" not in html


def test_scenario_editor_shows_run_state_not_a_checkbox(client, t14):
    html = client.get(f"/{t14}/scenarios/More%20to%20soil").text
    assert 'name="scenario_run_mc"' not in html
    assert "2 · Calculation Settings" in html
