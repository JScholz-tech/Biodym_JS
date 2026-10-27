"""Phase 3 of the SystemDefiner UX redesign: read-only tutorials, start page, terms.

See 07_AI_Coding_Assistance/261003_Plan_SystemDefinerUX.md.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from systemdefiner import storage, terms

_ROOT = Path(__file__).resolve().parents[2]
_TUTORIALS = _ROOT / "01_data" / "01_input" / "case_studies"


@pytest.fixture
def tutorial(isolated_case_studies):
    """A read-only copy of T06 (as shipped)."""
    shutil.copytree(_TUTORIALS / "T06_First_Order_Decay",
                    isolated_case_studies / "T06_First_Order_Decay")
    return "T06_First_Order_Decay"


# ── Shipped data ──────────────────────────────────────────────────────────────

def test_every_tracked_tutorial_ships_read_only():
    # Tutorials and fixtures (T##_…) only: a private track also tracks the
    # author's own studies, which must stay editable.
    files = [
        f for f in subprocess.run(
            ["git", "ls-files", "01_data/01_input/case_studies/*/config.yaml"],
            cwd=_ROOT, capture_output=True, text=True, check=True,
        ).stdout.split()
        if storage._TUTORIAL_NAME_RE.match(f.split("/")[3])
    ]
    assert files, "no tracked tutorials found"
    for f in files:
        raw = yaml.safe_load((_ROOT / f).read_text(encoding="utf-8"))
        assert raw.get("readonly") is True, f


# ── The lock ──────────────────────────────────────────────────────────────────

class TestReadOnly:
    def test_saves_are_refused(self, client, tutorial):
        before = (storage.CASE_STUDIES_DIR / tutorial / "config.yaml").read_text(encoding="utf-8")
        r = client.post(f"/{tutorial}/general", data={"start_year": 1999, "end_year": 2000})
        assert r.status_code == 403
        assert "Duplicate" in r.text
        after = (storage.CASE_STUDIES_DIR / tutorial / "config.yaml").read_text(encoding="utf-8")
        assert before == after

    def test_delete_is_refused(self, client, tutorial):
        assert client.post(f"/{tutorial}/delete").status_code == 403
        assert storage.case_study_exists(tutorial)

    def test_pages_show_banner_and_hide_save(self, client, tutorial):
        html = client.get(f"/{tutorial}/processes/1/edit").text
        assert "Tutorial · read-only" in html
        assert 'class="locked"' in html
        assert "Replace config" not in html

    def test_duplicate_gives_an_editable_my_copy(self, client, tutorial):
        r = client.post(f"/{tutorial}/clone", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == f"/My_{tutorial}"
        copy = storage.load_case_study(f"My_{tutorial}")
        assert copy.readonly is False and copy.group == ""
        r = client.post(f"/My_{tutorial}/general", data={"start_year": 2000, "end_year": 2050})
        assert r.status_code == 200          # followed redirect, saved
        assert storage.load_case_study(f"My_{tutorial}").model.start_year == 2000

    def test_maintainer_switch_unlocks(self, client, tutorial, monkeypatch):
        monkeypatch.setenv("BIODYM_EDIT_TUTORIALS", "1")
        r = client.post(f"/{tutorial}/general", data={"start_year": 2001, "end_year": 2100},
                        follow_redirects=False)
        assert r.status_code == 303
        assert "Tutorial · read-only" not in client.get(f"/{tutorial}").text

    def test_tutorial_names_are_reserved(self, client):
        r = client.post("/new", data={"name": "T40_Mine", "start_year": 2020, "end_year": 2030,
                                      "elements": "material"})
        assert r.status_code == 400
        assert not storage.case_study_exists("T40_Mine")

    def test_plain_copies_keep_the_copy_suffix(self, client):
        client.post("/new", data={"name": "Mine", "start_year": 2020, "end_year": 2030,
                                  "elements": "material"})
        r = client.post("/Mine/clone", follow_redirects=False)
        assert r.headers["location"] == "/Mine_copy"


# ── Start page ────────────────────────────────────────────────────────────────

class TestStartPage:
    def test_fresh_clone_welcomes_with_tutorial_cards(self, client, tutorial):
        html = client.get("/").text
        assert "Welcome to the bioDYM SystemDefiner" in html
        assert 'class="tut-card"' in html
        assert "First-order decay" in html           # title parsed from the description
        assert "<details class=\"tutorials\" open" in html

    def test_own_studies_come_first_and_tutorials_collapse(self, client, tutorial):
        client.post("/new", data={"name": "Mine", "start_year": 2020, "end_year": 2030,
                                  "elements": "material"})
        html = client.get("/").text
        assert "Welcome to" not in html
        assert html.index("Your case studies") < html.index('id="tutorials"')
        assert "<details class=\"tutorials\" open" not in html

    def test_fixtures_are_listed_apart(self, client, isolated_case_studies):
        shutil.copytree(_TUTORIALS / "T02c_Splitter_InputSpecific_MultiInflow",
                        isolated_case_studies / "T02c_Splitter_InputSpecific_MultiInflow")
        html = client.get("/").text
        assert "Test fixtures" in html
        assert 'class="tut-card"' not in html


def test_every_shipped_tutorial_has_a_topic():
    import systemdefiner.main  # noqa: F401  (routers of private tracks register their topics)
    from systemdefiner.tutorials import FIXTURES, TOPICS

    placed = {n for _, names in TOPICS for n in names} | set(FIXTURES)
    shipped = {p.parent.name for p in _TUTORIALS.glob("T[0-9][0-9]*_*/config.yaml")
               if storage._TUTORIAL_NAME_RE.match(p.parent.name)}
    tracked = set(subprocess.run(
        ["git", "ls-files", "01_data/01_input/case_studies"],
        cwd=_ROOT, capture_output=True, text=True, check=True,
    ).stdout.replace("\\", "/").split())
    tracked_names = {t.split("/")[3] for t in tracked if t.count("/") >= 4}
    assert (shipped & tracked_names) <= placed


# ── Term catalogue ────────────────────────────────────────────────────────────

class TestTerms:
    def test_every_option_has_an_explanation(self):
        from systemdefiner.models.config_schema import (
            ProcessLogic,
            StockConfig,
            TCConfig,
        )
        from systemdefiner.scenario_params import (
            _MC_DISTRIBUTIONS,
            _MC_OPERATIONS,
            _SCENARIO_OPERATIONS,
        )

        for section, values in [
            ("logic", [v.value for v in ProcessLogic]),
            ("stock", [v.value for v in StockConfig]),
            ("tc_config", [v.value for v in TCConfig]),
            ("mc_distribution", _MC_DISTRIBUTIONS),
            ("mc_operation", _MC_OPERATIONS),
            ("scenario_operation", _SCENARIO_OPERATIONS),
        ]:
            for v in values:
                t = terms.term(section, v)
                assert t.get("short") and t.get("long"), (section, v)

    def test_label_keeps_the_stored_value_first(self):
        assert terms.term_label("logic", "DSM").startswith("DSM: ")
        assert terms.term_label("logic", "Unknown") == "Unknown"

    def test_glossary_is_generated_from_the_catalogue(self, client):
        html = client.get("/glossary").text
        assert "Stock_with_InitialStock_Cohort" in html
        assert "triangular" in html

    def test_process_form_carries_labels_and_help(self, client):
        client.post("/new", data={"name": "S", "start_year": 2020, "end_year": 2030,
                                  "elements": "material"})
        html = client.get("/S/processes").text
        assert 'data-terms="logic"' in html and 'class="term-help"' in html
        assert ">Splitter</option>" in html                       # name only in the menu
        assert "title=\"split by fixed shares, composition unchanged\"" in html
        # Grouped menu (Glossary order), input-specific logics offered too.
        assert '<optgroup label="Flow splitting">' in html
        assert html.index(">Splitter_InputSpecific<") < html.index(">Transformer<")
