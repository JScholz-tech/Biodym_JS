# -*- coding: utf-8 -*-
"""Pins the two independent spellings of the TC parameter-name convention.

``systemdefiner`` must not import from the engine tree, so ``tc_names.build``
and ``data_loader._tc_param_name`` are deliberately separate implementations of
one convention. That is a drift hazard by construction: the name is *derived*
and rebuilt on every export, so if the two disagree the SystemDefiner writes a
name the engine never looks up, and the coefficient silently falls back to its
default instead of raising.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "02_src"))

import data_loader  # noqa: E402
from systemdefiner import tc_names  # noqa: E402

CASES = [
    (1, 0, 1, None),
    (1, 9, 27, None),
    (2, 1, 2, 0),  # via P0 — the boundary process is a real via
    (1, 9, 27, 10),
    (4, 12, 3, 7),
    (1, 99, 98, 99),
]


@pytest.mark.parametrize("n,from_p,to_p,via", CASES)
def test_engine_and_app_build_the_same_name(n, from_p, to_p, via):
    assert data_loader._tc_param_name(n, from_p, to_p, via) == tc_names.build(
        n, from_p, to_p, via
    )


@pytest.mark.parametrize("n,from_p,to_p,via", CASES)
def test_names_round_trip_through_the_parser(n, from_p, to_p, via):
    parsed = tc_names.parse(data_loader._tc_param_name(n, from_p, to_p, via))
    assert parsed is not None
    assert (parsed.element_index, parsed.from_process, parsed.to_process, parsed.via) == (
        n,
        from_p,
        to_p,
        via,
    )
    assert parsed.is_input_specific == (via is not None)


def test_zero_padding_is_two_digits():
    """P0 must not collapse to `via0` — the engine compares parsed ints, but the
    names are also read by humans and diffed in git."""
    assert tc_names.build(1, 1, 2, 0) == "TC_E1_01_02_via00"
    assert tc_names.build(1, 1, 2) == "TC_E1_01_02"
    assert tc_names.build(1, 9, 27, 10) == "TC_E1_09_27_via10"


@pytest.mark.parametrize(
    "name",
    [
        "TC_Cap_08",  # FlowCap series, not a transfer coefficient
        "TC_05_06",  # legacy pair form
        "P03_DSM_Lifetime_Mean_Cat_1",
        "F_01_02",
        "TC_E1_09_27_via",  # truncated suffix
        "TC_E1_09_27_viaX",
        "xTC_E1_09_27",  # must be anchored at the start
        "TC_E1_09_27x",  # ...and at the end
        "",
    ],
)
def test_non_tc_names_are_rejected(name):
    assert tc_names.parse(name) is None
