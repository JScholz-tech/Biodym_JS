# -*- coding: utf-8 -*-
"""TC editor for Splitter_Remainder: share / remainder roles, material only."""
from __future__ import annotations

from pathlib import Path

import yaml

_T34 = (
    Path(__file__).parent.parent.parent
    / "01_data" / "01_input" / "case_studies" / "T34_Splitter_Remainder" / "config.yaml"
)
NAME = "Remainder_copy"


def _install(case_dir):
    data = yaml.safe_load(_T34.read_text(encoding="utf-8"))
    data.update(name=NAME, readonly=False, group="")
    target = case_dir / NAME / "config.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return target


def _stored(target):
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    return {t["flow_id"]: t for t in data["transfer_coefficients"]}


def _form(**overrides):
    form = {
        "role_F_01_02": "normal", "tc_F_01_02_material": "0.6",
        "role_F_01_03": "normal", "tc_F_01_03_material": "0.15",
        "role_F_01_04": "remainder",
    }
    form.update(overrides)
    return form


def _post(client, data):
    return client.post(f"/{NAME}/tcs/1", data=data, follow_redirects=False)


def test_editor_offers_only_share_and_remainder(client, isolated_case_studies):
    _install(isolated_case_studies)
    html = client.get(f"/{NAME}/tcs/1").text
    assert 'name="role_F_01_04"' in html
    assert '<option value="remainder" selected>' in html
    assert 'value="pure_share"' not in html and 'value="pure_remainder"' not in html
    assert "Splitter with a remainder" in html


def test_save_stores_shares_and_a_numberless_remainder(client, isolated_case_studies):
    target = _install(isolated_case_studies)
    r = _post(client, _form(tc_F_01_04_material="0.25", tc_F_01_02_DM="0.9"))
    assert r.status_code == 303
    tcs = _stored(target)
    assert tcs["F_01_02"]["values"] == {"material": 0.6}  # non-material cell dropped
    assert "amount" not in tcs["F_01_02"]
    assert tcs["F_01_04"]["amount"] == "remainder" and tcs["F_01_04"]["values"] == {}


def test_shares_above_one_are_rejected(client, isolated_case_studies):
    _install(isolated_case_studies)
    r = _post(client, _form(tc_F_01_02_material="0.95"))
    assert r.status_code == 422 and "more than the" in r.text


def test_shares_below_one_are_fine(client, isolated_case_studies):
    _install(isolated_case_studies)
    assert _post(client, _form(tc_F_01_02_material="0.1")).status_code == 303


def test_two_remainders_are_rejected(client, isolated_case_studies):
    _install(isolated_case_studies)
    r = _post(client, _form(role_F_01_03="remainder"))
    assert r.status_code == 422 and "exactly one remainder" in r.text


def test_pure_role_is_not_accepted(client, isolated_case_studies):
    target = _install(isolated_case_studies)
    r = _post(client, _form(role_F_01_03="pure_share", pure_F_01_03="TC"))
    assert r.status_code == 303  # falls back to a plain share
    assert "scope" not in _stored(target)["F_01_03"]


# --- Dynamic editor: the role is per flow, not per year ----------------------


def _install_dynamic(case_dir):
    def dyn(data):
        next(p for p in data["processes"] if p["id"] == 1)["tc_config"] = "Dynamic"
        for t in data["transfer_coefficients"]:
            t["tc_type"] = "dynamic"
            if t["flow_id"] != "F_01_04":
                t["time_series"] = [
                    {"year": 2025, "values": t["values"]},
                    {"year": 2075, "values": t["values"]},
                ]
                t["values"] = {}

    data = yaml.safe_load(_T34.read_text(encoding="utf-8"))
    data.update(name=NAME, readonly=False, group="")
    dyn(data)
    target = case_dir / NAME / "config.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return target


def _dyn_form(**overrides):
    form = {
        "role_F_01_02": "normal", "tc_F_01_02_year_0": "2025", "tc_F_01_02_idx_0_material": "0.5",
        "tc_F_01_02_year_1": "2075", "tc_F_01_02_idx_1_material": "0.7",
        "role_F_01_03": "normal", "tc_F_01_03_year_0": "2025", "tc_F_01_03_idx_0_material": "0.15",
        "role_F_01_04": "remainder",
    }
    form.update(overrides)
    return form


def test_dynamic_editor_shows_the_roles_and_hides_the_remainder_numbers(client, isolated_case_studies):
    _install_dynamic(isolated_case_studies)
    html = client.get(f"/{NAME}/tcs/1").text
    assert 'name="role_F_01_04"' in html
    assert '<option value="remainder" selected>' in html
    assert "Splitter with a remainder" in html
    assert 'value="pure_share"' not in html


def test_dynamic_save_stores_shares_over_time_and_a_numberless_remainder(client, isolated_case_studies):
    target = _install_dynamic(isolated_case_studies)
    r = _post(client, _dyn_form(tc_F_01_04_year_0="2025", tc_F_01_04_idx_0_material="0.4"))
    assert r.status_code == 303, r.text[:500]
    tcs = _stored(target)
    assert [(p["year"], p["values"]) for p in tcs["F_01_02"]["time_series"]] == [
        (2025, {"material": 0.5}), (2075, {"material": 0.7}),
    ]
    assert tcs["F_01_04"]["amount"] == "remainder" and not tcs["F_01_04"].get("time_series")


def test_dynamic_shares_above_one_in_a_year_are_rejected(client, isolated_case_studies):
    _install_dynamic(isolated_case_studies)
    # 0.95 + 0.15 in 2025, the only year both flows define
    r = _post(client, _dyn_form(tc_F_01_02_idx_0_material="0.95"))
    assert r.status_code == 422 and "more than the process receives" in r.text


def test_dynamic_two_remainders_are_rejected(client, isolated_case_studies):
    _install_dynamic(isolated_case_studies)
    assert "exactly one remainder" in _post(client, _dyn_form(role_F_01_03="remainder")).text


def test_dynamic_form_without_role_fields_keeps_the_stored_roles(client, isolated_case_studies):
    target = _install_dynamic(isolated_case_studies)
    form = {k: v for k, v in _dyn_form().items() if not k.startswith("role_")}
    assert _post(client, form).status_code == 303
    assert _stored(target)["F_01_04"]["amount"] == "remainder"
