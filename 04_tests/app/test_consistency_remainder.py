# -*- coding: utf-8 -*-
"""Consistency checks for the remainder logics (Splitter_Remainder, Transformer_Remainder)."""
from __future__ import annotations

from pathlib import Path

import yaml

from systemdefiner.consistency import check_config_consistency
from systemdefiner.models.config_schema import CaseStudyConfig

_CASES = Path(__file__).parent.parent.parent / "01_data" / "01_input" / "case_studies"


def _cfg(study="T34_Splitter_Remainder", edit=None):
    data = yaml.safe_load((_CASES / study / "config.yaml").read_text(encoding="utf-8"))
    if edit:
        edit(data)
    return CaseStudyConfig(**data)


def _messages(cfg):
    return [str(i.get("msg") or i.get("message") or i) for i in check_config_consistency(cfg)]


def test_scenario_on_one_share_is_not_a_sum_error():
    # High recycling sets one share to 0.8: the remainder follows, so the
    # "sum must be 1.0" rule for plain splitters does not apply.
    assert not [m for m in _messages(_cfg()) if "must be 1.0" in m or "must sum to 1" in m]


def test_well_formed_study_has_no_remainder_warning():
    assert not [m for m in _messages(_cfg()) if "remainder" in m]


def test_logic_switched_without_a_remainder_is_flagged():
    def edit(data):
        for t in data["transfer_coefficients"]:
            if t["flow_id"] == "F_01_04":
                t.pop("amount")
                t["values"] = {"material": 0.25}

    msgs = _messages(_cfg(edit=edit))
    assert any("P1 Collection" in m and "exactly one remainder" in m for m in msgs)


def test_remainder_with_a_coefficient_is_flagged():
    def edit(data):
        next(t for t in data["transfer_coefficients"] if t["flow_id"] == "F_01_04")["values"] = {
            "material": 0.25
        }

    assert any("remainder flow F_01_04 also has coefficients" in m for m in _messages(_cfg(edit=edit)))


def test_transformer_remainder_study_is_well_formed():
    assert not [m for m in _messages(_cfg("T33_Transformer_Flow_Roles")) if "exactly one remainder" in m]
