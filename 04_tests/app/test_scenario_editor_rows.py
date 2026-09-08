# -*- coding: utf-8 -*-
"""Scenario editor row identity: stable uids, explicit order, two tables.

The editor renders a modification and its uncertainty in two separate tables,
and the second holds rows for only *some* modifications. A shared positional
index cannot address both — modification 3 may be uncertainty row 1 — so rows
carry a stable 8-hex ``uid`` and the form submits an explicit ``mod_order``.

That also removes the client-side renumbering pass entirely, which is the
mechanism behind the row-dropping bug class this project has hit before: with
uids, deleting a row renumbers nothing and cannot disturb any other row.

The load-bearing test here is ``test_deleting_the_middle_row_keeps_the_others``
— the case positional indices get wrong.
"""
from __future__ import annotations

import pytest

from systemdefiner import storage
from systemdefiner.models.config_schema import (
    CaseStudyConfig,
    Flow,
    MAX_SELECTED_SCENARIOS,
    McDistribution,
    ModelSettings,
    Process,
    ProcessLogic,
    ScenarioDefinition,
    ScenarioModification,
    TCConfig,
    TransferCoefficient,
)

STUDY = "rows"


@pytest.fixture
def study():
    cfg = CaseStudyConfig(
        name=STUDY,
        model=ModelSettings(start_year=2020, end_year=2050, elements=["material"]),
        processes=[
            Process(id=0, name="Source", logic=ProcessLogic.input),
            Process(id=1, name="Split", logic=ProcessLogic.splitter,
                    tc_config=TCConfig.static),
            Process(id=2, name="A", logic=ProcessLogic.pass_through),
            Process(id=3, name="B", logic=ProcessLogic.pass_through),
        ],
        flows=[
            Flow(id="F_00_01", name="in", from_process=0, to_process=1),
            Flow(id="F_01_02", name="a", from_process=1, to_process=2),
            Flow(id="F_01_03", name="b", from_process=1, to_process=3),
        ],
        transfer_coefficients=[
            TransferCoefficient(process_id=1, flow_id="F_01_02",
                                values={"material": 0.6}),
            TransferCoefficient(process_id=1, flow_id="F_01_03",
                                values={"material": 0.4}),
        ],
        scenarios=[ScenarioDefinition(name="S1")],
    )
    storage.save_case_study(cfg)
    return cfg


def _mod_fields(uid, param, op="replace", value=0.5, **extra):
    data = {
        f"mod_{uid}_parameter_name": param,
        f"mod_{uid}_parameter_type": "TC",
        f"mod_{uid}_operation": op,
        f"mod_{uid}_new_value": str(value),
    }
    data.update({f"mod_{uid}_{k}": str(v) for k, v in extra.items()})
    return data


def _save(client, data):
    return client.post(f"/{STUDY}/scenarios/S1", data=data)


def _mods(name=STUDY):
    return storage.load_case_study(name).scenarios[0].modifications


# ── uid backfill ─────────────────────────────────────────────────────────────

def test_uids_are_assigned_on_load(study):
    cfg = storage.load_case_study(STUDY)
    cfg.scenarios[0].modifications = [
        ScenarioModification(parameter_name="TC_E1_01_02"),
        ScenarioModification(parameter_name="TC_E1_01_03"),
    ]
    storage.save_case_study(cfg)
    mods = _mods()
    assert all(len(m.uid) == 8 for m in mods)
    assert mods[0].uid != mods[1].uid


def test_duplicate_uids_are_reassigned():
    """A uid addressing two rows would let one silently overwrite the other."""
    s = ScenarioDefinition(
        name="S",
        modifications=[
            ScenarioModification(parameter_name="A", uid="deadbeef"),
            ScenarioModification(parameter_name="B", uid="deadbeef"),
        ],
    )
    assert s.modifications[0].uid != s.modifications[1].uid


def test_existing_uids_survive_a_round_trip(study):
    cfg = storage.load_case_study(STUDY)
    cfg.scenarios[0].modifications = [
        ScenarioModification(parameter_name="TC_E1_01_02", uid="0123abcd")
    ]
    storage.save_case_study(cfg)
    assert _mods()[0].uid == "0123abcd"


# ── ordering ─────────────────────────────────────────────────────────────────

def test_mod_order_determines_application_order(study, client):
    data = {"mod_order": "bbbbbbbb,aaaaaaaa"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_03"))
    _save(client, data)
    assert [m.parameter_name for m in _mods()] == ["TC_E1_01_03", "TC_E1_01_02"]


def test_reordering_preserves_uids(study, client):
    data = {"mod_order": "aaaaaaaa,bbbbbbbb"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_03"))
    _save(client, data)

    data["mod_order"] = "bbbbbbbb,aaaaaaaa"
    _save(client, data)
    assert {m.uid for m in _mods()} == {"aaaaaaaa", "bbbbbbbb"}


def test_deleting_the_middle_row_keeps_the_others(study, client):
    """The case positional indices get wrong."""
    data = {"mod_order": "aaaaaaaa,bbbbbbbb,cccccccc"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_03"))
    data.update(_mod_fields("cccccccc", "F_00_01"))
    _save(client, data)
    assert len(_mods()) == 3

    # Drop the middle row exactly as the client does: omit its fields and its
    # entry in mod_order. Nothing else is renumbered.
    kept = {"mod_order": "aaaaaaaa,cccccccc"}
    kept.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    kept.update(_mod_fields("cccccccc", "F_00_01"))
    _save(client, kept)

    mods = _mods()
    assert [m.uid for m in mods] == ["aaaaaaaa", "cccccccc"]
    assert [m.parameter_name for m in mods] == ["TC_E1_01_02", "F_00_01"]


# ── malformed submissions are refused, not silently dropped ──────────────────

def test_legacy_positional_names_are_refused(study, client):
    """Old-style mod_0_… would match no uid and silently wipe every row."""
    r = _save(client, {"mod_0_parameter_name": "TC_E1_01_02"})
    assert r.status_code == 400


def test_missing_mod_order_is_refused(study, client):
    r = _save(client, _mod_fields("aaaaaaaa", "TC_E1_01_02"))
    assert r.status_code == 400


def test_duplicate_ids_in_mod_order_are_refused(study, client):
    data = {"mod_order": "aaaaaaaa,aaaaaaaa"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    assert _save(client, data).status_code == 400


def test_unknown_id_in_mod_order_is_refused(study, client):
    data = {"mod_order": "aaaaaaaa,99999999"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    assert _save(client, data).status_code == 400


def test_submitted_row_missing_from_mod_order_is_refused(study, client):
    """Otherwise the row is dropped without anyone noticing."""
    data = {"mod_order": "aaaaaaaa"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_03"))
    assert _save(client, data).status_code == 400


# ── uncertainty rows ─────────────────────────────────────────────────────────

def test_uncertainty_is_saved_against_its_modification(study, client):
    data = {"mod_order": "aaaaaaaa,bbbbbbbb"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_03"))
    data.update({
        "unc_aaaaaaaa_distribution": "normal",
        "unc_aaaaaaaa_mean": "0.8",
        "unc_aaaaaaaa_std": "0.05",
        "unc_aaaaaaaa_group": "recovery",
    })
    _save(client, data)

    mods = {m.uid: m for m in _mods()}
    u = mods["aaaaaaaa"].uncertainty
    assert u is not None
    assert (u.distribution, u.mean, u.std, u.group) == ("normal", 0.8, 0.05, "recovery")
    assert mods["bbbbbbbb"].uncertainty is None


def test_fields_outside_the_distribution_are_nulled(study, client):
    """`uniform` uses min/max only; a stale mean must not be persisted — this is
    the drift that a second copy of _DIST_FIELDS used to cause."""
    data = {"mod_order": "aaaaaaaa"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update({
        "unc_aaaaaaaa_distribution": "uniform",
        "unc_aaaaaaaa_mean": "0.8",
        "unc_aaaaaaaa_min": "0.1",
        "unc_aaaaaaaa_max": "0.9",
    })
    _save(client, data)
    u = _mods()[0].uncertainty
    assert u.mean is None
    assert (u.min, u.max) == (0.1, 0.9)


def test_blank_distribution_leaves_the_row_deterministic(study, client):
    data = {"mod_order": "aaaaaaaa"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data["unc_aaaaaaaa_distribution"] = ""
    _save(client, data)
    assert _mods()[0].uncertainty is None


def test_removing_a_modification_removes_its_uncertainty(study, client):
    data = {"mod_order": "aaaaaaaa,bbbbbbbb"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_03"))
    data.update({"unc_bbbbbbbb_distribution": "normal", "unc_bbbbbbbb_mean": "0.4",
                 "unc_bbbbbbbb_std": "0.02"})
    _save(client, data)
    assert _mods()[1].uncertainty is not None

    kept = {"mod_order": "aaaaaaaa"}
    kept.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    _save(client, kept)
    assert len(_mods()) == 1
    assert _mods()[0].uncertainty is None


# ── per-scenario MC flag ─────────────────────────────────────────────────────

def test_run_mc_round_trips(study, client):
    data = {"mod_order": "aaaaaaaa", "scenario_run_mc": "on"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02"))
    _save(client, data)
    assert storage.load_case_study(STUDY).scenarios[0].run_mc is True

    del data["scenario_run_mc"]
    _save(client, data)
    assert storage.load_case_study(STUDY).scenarios[0].run_mc is False


# ── the pages still render ───────────────────────────────────────────────────

def test_editor_renders_both_tables(study, client):
    body = client.get(f"/{STUDY}/scenarios/S1").text
    assert 'id="mod-table"' in body
    assert 'id="unc-table"' in body
    assert 'name="mod_order"' in body
    assert "reindexRows" not in body, "positional renumbering should be gone"


def test_scenario_list_shows_the_mc_column(study, client):
    assert "Monte Carlo" in client.get(f"/{STUDY}/scenarios").text


def test_editor_shows_consistency_findings(study, client):
    """A compounding window is created on this page and must be visible on it."""
    data = {"mod_order": "aaaaaaaa,bbbbbbbb"}
    data.update(_mod_fields("aaaaaaaa", "TC_E1_01_02", op="multiply",
                            value=0.88, start_year=2030, end_year=2040))
    data.update(_mod_fields("bbbbbbbb", "TC_E1_01_02", op="multiply",
                            value=0.81, start_year=2040, end_year=2045))
    _save(client, data)
    body = client.get(f"/{STUDY}/scenarios/S1").text
    assert "Consistency" in body
    assert "compound" in body


# ── delete cascade ───────────────────────────────────────────────────────────

def test_deleting_a_scenario_clears_it_from_selected_scenarios(study, client):
    """Otherwise the deleted name stays selected and the overview reports
    "not found in scenario list" — a consequence of the delete itself."""
    cfg = storage.load_case_study(STUDY)
    cfg.model.selected_scenarios = ["S1", "", "", ""]
    storage.save_case_study(cfg)

    client.post(f"/{STUDY}/scenarios/S1/delete")

    cfg = storage.load_case_study(STUDY)
    assert cfg.scenarios == []
    assert cfg.model.selected_scenarios == [""] * MAX_SELECTED_SCENARIOS


def test_delete_blanks_in_place_and_keeps_the_slot_count(study, client):
    """selected_scenarios is positional and padded — removing the entry would
    shift every later slot into the wrong position."""
    cfg = storage.load_case_study(STUDY)
    cfg.scenarios.append(ScenarioDefinition(name="S2"))
    cfg.model.selected_scenarios = ["S1", "S2", "", ""]
    storage.save_case_study(cfg)

    client.post(f"/{STUDY}/scenarios/S1/delete")

    cfg = storage.load_case_study(STUDY)
    assert cfg.model.selected_scenarios == ["", "S2"] + [""] * (
        MAX_SELECTED_SCENARIOS - 2
    )
    assert len(cfg.model.selected_scenarios) == MAX_SELECTED_SCENARIOS
