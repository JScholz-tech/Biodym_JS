"""Phase 1 of the SystemDefiner UX redesign: tab bar, saves, dashboard link, start command.

See 07_AI_Coding_Assistance/261003_Plan_SystemDefinerUX.md.
"""
from __future__ import annotations

import socket

import pytest
from systemdefiner import nav


def _new_study(client, name="Nav"):
    client.post("/new", data={"name": name, "start_year": 2020, "end_year": 2030,
                              "elements": "material, DM"})
    client.post(f"/{name}/processes/new",
                data={"name": "Src", "logic": "Input", "stock": "No_Stock", "tc_config": "No TC"})
    client.post(f"/{name}/processes/new",
                data={"name": "Split", "logic": "Splitter", "stock": "No_Stock", "tc_config": "Static"})
    return name


# ── Navigation model ──────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _public_sections_only(monkeypatch):
    # A private track (e.g. on diss/dissertation) may have registered its own
    # section at import; these tests check the public navigation.
    monkeypatch.setattr(nav, "SECTIONS", [s for s in nav.SECTIONS if s.key in nav.CORE_KEYS])


class TestStudyNav:
    def test_six_numbered_sections(self):
        model = nav.study_nav("S", "/S")
        assert [s["num"] for s in model["sections"]] == [1, 2, 3, 4, 5, 6]
        assert [s["key"] for s in model["sections"]][-1] == "references"
        assert model["overview_active"]

    @pytest.mark.parametrize("path, section, page", [
        ("/S/processes", 3, "processes"),
        ("/S/processes/2/edit", 3, "processes"),
        ("/S/bom/4", 3, "processes"),
        ("/S/initial_stock/4", 3, "processes"),
        ("/S/tcs", 3, "tcs"),
        ("/S/tcs/1", 3, "tcs"),
        ("/S/flows/F_00_01/edit", 4, "flows"),
        ("/S/compositions", 4, "compositions"),
        ("/S/flow_data", 4, "flow_data"),
        ("/S/scenarios/A", 5, "scenarios"),
        ("/S/mc_parameters", 5, "mc"),
        ("/S/elements", 1, "elements"),
        ("/S/references", 6, "references"),
    ])
    def test_active_section_and_page(self, path, section, page):
        model = nav.study_nav("S", path)
        assert model["current"]["num"] == section
        active = [p["key"] for s in model["sections"] for p in s["pages"] if p["active"]]
        assert active == [page]
        assert not model["overview_active"]

    def test_subtabs_only_for_multi_page_sections(self):
        assert [p["key"] for p in nav.study_nav("S", "/S/flows")["subtabs"]] == [
            "flows", "compositions", "flow_data"]
        assert nav.study_nav("S", "/S/references")["subtabs"] == []

    def test_study_name_prefix_is_not_a_page_match(self):
        # A study called "flows" must not light up the Flows tab on its overview.
        model = nav.study_nav("flows", "/flows")
        assert model["overview_active"] and model["current"] is None

    def test_register_subtab_is_idempotent(self, monkeypatch):
        scen = nav.section("scenarios")
        monkeypatch.setattr(scen, "pages", list(scen.pages))
        nav.register_subtab("scenarios", "example", "Example", "/example")
        nav.register_subtab("scenarios", "example", "Example", "/example")
        assert [p.key for p in scen.pages].count("example") == 1
        model = nav.study_nav("S", "/S/example")
        assert model["current"]["key"] == "scenarios"
        assert model["sections"][4]["href"] == "/S/scenarios"   # first page wins
        assert [p["key"] for p in model["subtabs"]][-1] == "example"

    def test_registered_section_goes_before_references_and_renumbers(self, monkeypatch):
        monkeypatch.setattr(nav, "SECTIONS", list(nav.SECTIONS))
        private = nav.Section("frameworks", "Indicator Frameworks", "Indicators",
                              [nav.Page("example", "Example", "/example")])
        nav.register_section(private, before="references")
        nav.register_section(private, before="references")         # idempotent
        model = nav.study_nav("S", "/S/example")
        assert [s["key"] for s in model["sections"]][-2:] == ["frameworks", "references"]
        assert [s["num"] for s in model["sections"]] == [1, 2, 3, 4, 5, 6, 7]
        assert model["current"]["num"] == 6 and nav.section("references").num == 7

    def test_unknown_section_key_names_the_known_ones(self):
        with pytest.raises(KeyError, match="references"):
            nav.register_subtab("no_such_section", "x", "X", "/x")


# ── Rendered pages ────────────────────────────────────────────────────────────

class TestTabBarRendering:
    def test_study_pages_show_tab_bar_and_logo(self, client):
        name = _new_study(client)
        r = client.get(f"/{name}/tcs")
        assert r.status_code == 200
        assert 'class="tabs"' in r.text
        assert 'class="tab active" href="/Nav/tcs"' in r.text
        assert "<svg" in r.text            # inline logo
        assert "/static/favicon.svg" in r.text

    def test_index_has_no_study_tabs(self, client):
        r = client.get("/")
        assert r.status_code == 200
        assert 'class="tabs"' not in r.text

    def test_static_assets_served(self, client):
        for path in ("/static/app.css", "/static/favicon.svg", "/static/biodym-logo.svg"):
            assert client.get(path).status_code == 200


# ── Saves stay on the page ────────────────────────────────────────────────────

class TestStayOnPage:
    def test_process_save_returns_to_editor(self, client):
        name = _new_study(client)
        r = client.post(f"/{name}/processes/1/edit",
                        data={"name": "Split2", "logic": "Splitter", "stock": "No_Stock",
                              "tc_config": "Static"},
                        follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == f"/{name}/processes/1/edit?saved=1"

    def test_flash_rendered_when_saved(self, client):
        name = _new_study(client)
        r = client.get(f"/{name}/processes/1/edit?saved=1")
        assert 'id="flash-saved"' in r.text
        assert 'id="flash-saved"' not in client.get(f"/{name}/processes/1/edit").text

    def test_settings_save_returns_to_overview(self, client):
        name = _new_study(client)
        r = client.post(f"/{name}/settings",
                        data={"start_year": 2020, "end_year": 2030, "mc_iterations": 10},
                        follow_redirects=False)
        assert r.headers["location"] == f"/{name}?saved=1"

    def test_long_editors_have_save_bar(self, client):
        name = _new_study(client)
        assert 'class="btn-row save-bar"' in client.get(f"/{name}/processes/1/edit").text


# ── Open in Dashboard ─────────────────────────────────────────────────────────

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestOpenDashboard:
    def test_offline_dashboard_shows_start_command(self, client, monkeypatch):
        name = _new_study(client)
        monkeypatch.setenv("BIODYM_DASHBOARD_URL", f"http://127.0.0.1:{_free_port()}")
        r = client.get(f"/{name}/open-dashboard", follow_redirects=False)
        assert r.status_code == 503
        assert "uv run biodym" in r.text

    def test_running_dashboard_gets_study_parameter(self, client, monkeypatch):
        name = _new_study(client)
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            monkeypatch.setenv("BIODYM_DASHBOARD_URL", f"http://127.0.0.1:{port}/")
            r = client.get(f"/{name}/open-dashboard", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == f"http://127.0.0.1:{port}/?study={name}"


# ── Start command ─────────────────────────────────────────────────────────────

class TestLaunch:
    def test_free_port_skips_taken_and_bound_ports(self):
        from systemdefiner.launch import free_port

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            busy = s.getsockname()[1]
            assert free_port(busy) != busy
        assert free_port(busy, taken={busy}) != busy

    def test_entry_point_declared(self):
        import tomllib
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        scripts = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
        assert scripts["biodym"] == "systemdefiner.launch:main"
