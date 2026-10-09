# -*- coding: utf-8 -*-
"""TC editor and flow roles: shown, saved, validated, and never lost on save."""
from __future__ import annotations

from pathlib import Path

import yaml

_T33 = (
    Path(__file__).parent.parent.parent
    / "01_data" / "01_input" / "case_studies" / "T33_Transformer_Flow_Roles" / "config.yaml"
)
NAME = "Roles_copy"


def _install(case_dir, mutate=None):
    data = yaml.safe_load(_T33.read_text(encoding="utf-8"))
    data.update(name=NAME, readonly=False, group="")
    if mutate:
        mutate(data)
    target = case_dir / NAME / "config.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return target


def _stored(target):
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    return {t["flow_id"]: t for t in data["transfer_coefficients"]}


def _post(client, path, data):
    return client.post(path, data=data, follow_redirects=False)


def _pyrolysis_form(**overrides):
    form = {
        "role_F_02_03": "normal", "pure_F_02_03": "",
        "tc_F_02_03_WC": "0", "tc_F_02_03_DM": "0.336", "tc_F_02_03_TC": "0.4854",
        "role_F_02_05": "pure_remainder", "pure_F_02_05": "TC",
        "role_F_02_04": "remainder", "pure_F_02_04": "",
    }
    form.update(overrides)
    return form


def test_editor_shows_the_stored_roles(client, isolated_case_studies):
    _install(isolated_case_studies)
    html = client.get(f"/{NAME}/tcs/2").text
    assert 'name="role_F_02_05"' in html
    assert '<option value="pure_remainder" selected>' in html
    assert '<option value="remainder" selected>' in html
    assert 'value="TC"' in html  # pure elements of the gas flow


def test_role_free_process_editor_has_no_role_column_on_splitters(client, isolated_case_studies):
    def splitter(data):
        data["transfer_coefficients"] = [
            t for t in data["transfer_coefficients"] if t["process_id"] != 2
        ]
        next(p for p in data["processes"] if p["id"] == 2)["logic"] = "Splitter"
    _install(isolated_case_studies, splitter)
    assert 'name="role_' not in client.get(f"/{NAME}/tcs/2").text


def test_regular_transformer_editor_has_no_role_column(client, isolated_case_studies):
    def regular(data):
        for t in data["transfer_coefficients"]:
            if t["process_id"] == 2:
                t.pop("scope", None); t.pop("pure_elements", None); t.pop("amount", None)
        next(p for p in data["processes"] if p["id"] == 2)["logic"] = "Transformer"
    _install(isolated_case_studies, regular)
    html = client.get(f"/{NAME}/tcs/2").text
    assert 'name="role_' not in html
    assert "Transformer_InflowCompositionBased</em> instead" in html  # the pointer


def test_save_stores_roles_and_drops_numbers_of_derived_flows(client, isolated_case_studies):
    target = _install(isolated_case_studies)
    # Numbers typed into a remainder row are ignored, not stored.
    r = _post(client, f"/{NAME}/tcs/2", data=_pyrolysis_form(tc_F_02_04_DM="0.5"))
    assert r.status_code == 303
    tcs = _stored(target)
    assert tcs["F_02_05"]["scope"] == "pure" and tcs["F_02_05"]["amount"] == "remainder"
    assert tcs["F_02_05"]["pure_elements"] == ["TC"] and tcs["F_02_05"]["values"] == {}
    assert tcs["F_02_04"]["amount"] == "remainder" and tcs["F_02_04"]["values"] == {}
    assert tcs["F_02_03"]["values"]["TC"] == 0.4854
    assert "scope" not in tcs["F_02_03"]  # ordinary row stays role-free


def test_pure_share_row_keeps_only_its_pure_elements(client, isolated_case_studies):
    target = _install(isolated_case_studies)
    r = _post(
        client,
        f"/{NAME}/tcs/1",
        data={
            "role_F_01_05": "pure_share", "pure_F_01_05": "WC",
            "tc_F_01_05_WC": "0.8", "tc_F_01_05_DM": "0.3",
            "role_F_01_02": "remainder", "pure_F_01_02": "",
        },
    )
    assert r.status_code == 303
    assert _stored(target)["F_01_05"]["values"] == {"WC": 0.8}


def test_shares_above_the_inflow_are_rejected(client, isolated_case_studies):
    _install(isolated_case_studies)
    r = _post(client, f"/{NAME}/tcs/2", data=_pyrolysis_form(tc_F_02_03_DM="1.2"))
    assert r.status_code == 422
    assert "more than the" in r.text


def test_invalid_declaration_is_rejected_with_the_engine_message(client, isolated_case_studies):
    _install(isolated_case_studies)
    r = _post(client, f"/{NAME}/tcs/2", data=_pyrolysis_form(role_F_02_04="normal",
                                                          tc_F_02_04_WC="1", tc_F_02_04_DM="0.1"))
    assert r.status_code == 422
    assert "exactly one remainder" in r.text


def test_shares_below_one_are_fine_with_roles(client, isolated_case_studies):
    # Without roles 0.336 would fail "must be 1.0"; with a remainder it is valid.
    _install(isolated_case_studies)
    assert _post(client, f"/{NAME}/tcs/2", data=_pyrolysis_form()).status_code == 303


def test_dynamic_save_keeps_the_roles(client, isolated_case_studies):
    def dynamic(data):
        next(p for p in data["processes"] if p["id"] == 2)["tc_config"] = "Dynamic"
        for t in data["transfer_coefficients"]:
            if t["flow_id"] == "F_02_03":
                t["tc_type"] = "dynamic"
                t["time_series"] = [
                    {"year": 2025, "values": t["values"]},
                    {"year": 2125, "values": {"WC": 0.0, "DM": 0.30, "TC": 0.45}},
                ]
                t["values"] = {}
    target = _install(isolated_case_studies, dynamic)
    form = {
        "tc_F_02_03_year_0": "2025", "tc_F_02_03_idx_0_DM": "0.336",
        "tc_F_02_03_idx_0_TC": "0.4854", "tc_F_02_03_idx_0_WC": "0",
        "tc_F_02_03_year_1": "2125", "tc_F_02_03_idx_1_DM": "0.30",
        "tc_F_02_03_idx_1_TC": "0.45", "tc_F_02_03_idx_1_WC": "0",
    }
    r = _post(client, f"/{NAME}/tcs/2", data=form)
    assert r.status_code == 303, r.text[:500]
    tcs = _stored(target)
    assert tcs["F_02_05"]["scope"] == "pure" and tcs["F_02_05"]["amount"] == "remainder"
    assert tcs["F_02_04"]["amount"] == "remainder"
