# -*- coding: utf-8 -*-
"""
Unit tests for engine.flow_roles — Transformer outflows derived from the
element hierarchy (scope all/pure × amount share/remainder).

The numbers follow the wheat-straw pyrolysis that motivated the feature:
char keeps 33.6 % of the dry matter and 48.54 % of the carbon, the gas takes
the carbon that is left (and nothing else), the remainder takes the rest.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from engine.element_utils import find_children_exceeding_parent
from engine.flow_roles import (
    FlowRole,
    FlowRoleError,
    derive_role_outflows,
    has_roles,
    validate_process_roles,
)

# material
# +-- WC
# +-- DM
#     +-- TC
#     |   +-- TOC
#     |   +-- TIC
#     +-- Ash
ELEMENTS = ["material", "WC", "DM", "TC", "TOC", "TIC", "Ash"]
HIERARCHY = {
    1: {"name": "material", "parent": None},
    2: {"name": "WC", "parent": "material"},
    3: {"name": "DM", "parent": "material"},
    4: {"name": "TC", "parent": "DM"},
    5: {"name": "TOC", "parent": "TC"},
    6: {"name": "TIC", "parent": "TC"},
    7: {"name": "Ash", "parent": "DM"},
}
IDX = {e: i for i, e in enumerate(ELEMENTS)}

PURE_TC = FlowRole(scope="pure", pure_elements=("TC",), amount="remainder")
REST = FlowRole(scope="all", amount="remainder")
NORMAL = FlowRole()


def _vec(years=1, **amounts):
    """Row vector(s) in ELEMENTS order; WC/DM/TC... given, material derived."""
    row = np.zeros(len(ELEMENTS))
    for name, value in amounts.items():
        row[IDX[name]] = value
    row[IDX["material"]] = row[IDX["WC"]] + row[IDX["DM"]]
    return np.tile(row, (years, 1))


def _straw(years=1, wc=0.2, dm=1.0, toc=0.43, tic=0.02, ash=0.04):
    return _vec(years, WC=wc, DM=dm, TC=toc + tic, TOC=toc, TIC=tic, Ash=ash)


def _char(inflow, dm_yield=0.336, c_retention=0.4854):
    """The normal share flow as the Transformer kernel computes it."""
    out = np.zeros_like(inflow)
    for name in ("DM", "Ash"):
        out[:, IDX[name]] = dm_yield * inflow[:, IDX[name]]
    for name in ("TC", "TOC", "TIC"):
        out[:, IDX[name]] = c_retention * inflow[:, IDX[name]]
    out[:, IDX["material"]] = out[:, IDX["WC"]] + out[:, IDX["DM"]]
    return out


def _pyrolysis(inflow, char=None):
    char = _char(inflow) if char is None else char
    roles = {"char": NORMAL, "gas": PURE_TC, "rest": REST}
    derived = derive_role_outflows(10, inflow, {"char": char}, roles, ELEMENTS, HIERARCHY)
    return char, derived["gas"], derived["rest"]


def _system(flows, years):
    index_table = SimpleNamespace(Classification={"Time": SimpleNamespace(Items=list(years))})
    return SimpleNamespace(
        Elements=ELEMENTS,
        FlowDict={k: SimpleNamespace(Values=v) for k, v in flows.items()},
        IndexTable=index_table,
        _element_hierarchy=HIERARCHY,
        _flow_descriptions={},
    )


# ─── The rule ────────────────────────────────────────────────────────────────


def test_pure_tc_gas_takes_the_carbon_the_char_leaves_and_nothing_else():
    inflow = _straw()
    char, gas, rest = _pyrolysis(inflow)
    c_in = inflow[0, IDX["TC"]]
    assert gas[0, IDX["TC"]] == pytest.approx(c_in - 0.4854 * c_in, abs=1e-15)
    assert gas[0, IDX["DM"]] == pytest.approx(gas[0, IDX["TC"]], abs=1e-15)
    assert gas[0, IDX["material"]] == pytest.approx(gas[0, IDX["TC"]], abs=1e-15)
    assert gas[0, IDX["WC"]] == 0.0 and gas[0, IDX["Ash"]] == 0.0


def test_remainder_takes_water_and_non_carbon_dry_matter_but_no_carbon():
    inflow = _straw()
    char, gas, rest = _pyrolysis(inflow)
    for name in ("TC", "TOC", "TIC"):
        assert abs(rest[0, IDX[name]]) < 1e-15
    assert rest[0, IDX["WC"]] == pytest.approx(inflow[0, IDX["WC"]])
    assert rest[0, IDX["DM"]] == pytest.approx(1.0 - 0.336 - gas[0, IDX["DM"]], abs=1e-15)
    assert rest[0, IDX["Ash"]] == pytest.approx(0.04 * (1 - 0.336), abs=1e-15)


def test_balance_closes_exactly_for_every_element():
    inflow = _straw(years=3)
    char, gas, rest = _pyrolysis(inflow)
    np.testing.assert_allclose(char + gas + rest, inflow, rtol=0, atol=1e-15)


def test_children_follow_their_pure_parent():
    # TOC and TIC are retained differently in the char; the gas still takes
    # exactly what is left of each, and the remainder gets none of either.
    inflow = _straw()
    char = _char(inflow)
    char[:, IDX["TOC"]] = 0.40 * inflow[:, IDX["TOC"]]
    char[:, IDX["TIC"]] = 0.90 * inflow[:, IDX["TIC"]]
    char[:, IDX["TC"]] = char[:, IDX["TOC"]] + char[:, IDX["TIC"]]
    _, gas, rest = _pyrolysis(inflow, char)
    assert gas[0, IDX["TOC"]] == pytest.approx(0.43 * 0.60)
    assert gas[0, IDX["TIC"]] == pytest.approx(0.02 * 0.10)
    assert gas[0, IDX["TOC"]] + gas[0, IDX["TIC"]] == pytest.approx(gas[0, IDX["TC"]])
    assert abs(rest[0, IDX["TOC"]]) < 1e-15 and abs(rest[0, IDX["TIC"]]) < 1e-15


def test_no_derived_flow_has_children_exceeding_their_parent():
    inflow = _straw(years=2)
    char, gas, rest = _pyrolysis(inflow)
    system = _system({"char": char, "gas": gas, "rest": rest}, years=(2025, 2026))
    assert find_children_exceeding_parent(system) == {}


def test_gas_follows_a_changing_inflow_composition():
    # C/DM rises 0.45 -> 0.50: gas C/DM stays exactly 1 every year. Hand-fitted
    # TCs (gas DM share fixed at the 0.45 value) would put more C than DM.
    years = 6
    c_share = np.linspace(0.45, 0.50, years)
    inflow = np.zeros((years, len(ELEMENTS)))
    inflow[:, IDX["DM"]] = 1.0
    inflow[:, IDX["TC"]] = inflow[:, IDX["TOC"]] = c_share
    inflow[:, IDX["WC"]] = 0.2
    inflow[:, IDX["material"]] = 1.2
    _, gas, _ = _pyrolysis(inflow)
    np.testing.assert_allclose(gas[:, IDX["DM"]], gas[:, IDX["TC"]], rtol=0, atol=1e-15)

    hand_gas_dm = 0.5146 * 0.45 * inflow[:, IDX["DM"]]  # the old fixed coefficient
    assert np.all(gas[1:, IDX["TC"]] > hand_gas_dm[1:])  # counter-example


def test_dynamic_share_coefficients_are_applied_per_year():
    years = 4
    inflow = _straw(years=years)
    retention = np.linspace(0.40, 0.52, years)
    char = _char(inflow)
    for name in ("TC", "TOC", "TIC"):
        char[:, IDX[name]] = retention * inflow[:, IDX[name]]
    _, gas, _ = _pyrolysis(inflow, char)
    np.testing.assert_allclose(gas[:, IDX["TC"]], (1 - retention) * 0.45, atol=1e-15)


def test_pure_share_flow_dries_partially():
    inflow = _straw(wc=0.5)
    roles = {
        "vapour": FlowRole(scope="pure", pure_elements=("WC",), amount="share"),
        "dried": REST,
    }
    derived = derive_role_outflows(
        3, inflow, {}, roles, ELEMENTS, HIERARCHY, pure_share_tcs={"vapour": {"WC": 0.8}}
    )
    vapour, dried = derived["vapour"], derived["dried"]
    assert vapour[0, IDX["WC"]] == pytest.approx(0.4)
    assert vapour[0, IDX["material"]] == pytest.approx(0.4)
    assert vapour[0, IDX["DM"]] == 0.0
    assert dried[0, IDX["WC"]] == pytest.approx(0.1)
    assert dried[0, IDX["DM"]] == pytest.approx(1.0)
    np.testing.assert_allclose(vapour + dried, inflow, atol=1e-15)


def test_pure_share_coefficient_is_inherited_by_the_closure():
    inflow = _straw()
    roles = {
        "gas": FlowRole(scope="pure", pure_elements=("TC",), amount="share"),
        "ash": REST,
    }
    gas = derive_role_outflows(
        16, inflow, {}, roles, ELEMENTS, HIERARCHY, pure_share_tcs={"gas": {"TC": 0.9749}}
    )["gas"]
    for name in ("TC", "TOC", "TIC"):
        assert gas[0, IDX[name]] == pytest.approx(0.9749 * inflow[0, IDX[name]])
    assert gas[0, IDX["DM"]] == pytest.approx(gas[0, IDX["TC"]])


def test_pure_set_of_two_siblings_and_unrelated_branches():
    inflow = _straw()
    roles = {
        "slag": FlowRole(scope="pure", pure_elements=("WC", "Ash"), amount="remainder"),
        "gas": PURE_TC,
        "rest": REST,
    }
    derived = derive_role_outflows(5, inflow, {}, roles, ELEMENTS, HIERARCHY)
    slag = derived["slag"]
    assert slag[0, IDX["WC"]] == pytest.approx(0.2)
    assert slag[0, IDX["Ash"]] == pytest.approx(0.04)
    assert slag[0, IDX["DM"]] == pytest.approx(0.04)  # ancestor of Ash only
    assert slag[0, IDX["material"]] == pytest.approx(0.24)
    assert slag[0, IDX["TC"]] == 0.0


def test_several_normal_share_flows_are_all_subtracted():
    inflow = _straw()
    char_a = _char(inflow, 0.2, 0.3)
    char_b = _char(inflow, 0.1, 0.15)
    roles = {"a": NORMAL, "b": NORMAL, "gas": PURE_TC, "rest": REST}
    derived = derive_role_outflows(
        10, inflow, {"a": char_a, "b": char_b}, roles, ELEMENTS, HIERARCHY
    )
    assert derived["gas"][0, IDX["TC"]] == pytest.approx(0.45 * (1 - 0.3 - 0.15))
    np.testing.assert_allclose(
        char_a + char_b + derived["gas"] + derived["rest"], inflow, atol=1e-15
    )


def test_role_spec_from_dict_and_comma_string():
    role = FlowRole.from_spec({"scope": "Pure", "pure_elements": "WC, Ash", "amount": "share"})
    assert role == FlowRole(scope="pure", pure_elements=("WC", "Ash"), amount="share")
    assert FlowRole.from_spec(None).is_normal
    assert not has_roles({"a": {}, "b": None})
    assert has_roles({"a": {}, "b": {"amount": "remainder"}})


# ─── Errors ──────────────────────────────────────────────────────────────────


def _check(roles):
    validate_process_roles(7, roles, ELEMENTS, HIERARCHY)


def test_overlapping_closures_on_two_flows_are_rejected():
    roles = {
        "a": FlowRole(scope="pure", pure_elements=("DM",), amount="remainder"),
        "b": PURE_TC,
        "rest": REST,
    }
    with pytest.raises(FlowRoleError, match="must not overlap"):
        _check(roles)


def test_disjoint_sibling_sets_on_two_flows_pass():
    _check(
        {
            "a": FlowRole(scope="pure", pure_elements=("Ash",), amount="remainder"),
            "b": PURE_TC,
            "rest": REST,
        }
    )


def test_nested_pure_set_is_rejected():
    with pytest.raises(FlowRoleError, match="nested"):
        _check({"a": FlowRole(scope="pure", pure_elements=("DM", "TC")), "rest": REST})


def test_roles_need_exactly_one_all_scope_remainder():
    with pytest.raises(FlowRoleError, match="exactly one remainder"):
        _check({"char": NORMAL, "gas": PURE_TC})
    with pytest.raises(FlowRoleError, match="exactly one remainder"):
        _check({"gas": PURE_TC, "r1": REST, "r2": REST})


def test_material_and_unknown_elements_cannot_be_pure():
    with pytest.raises(FlowRoleError, match="'material' cannot"):
        _check({"a": FlowRole(scope="pure", pure_elements=("material",)), "rest": REST})
    with pytest.raises(FlowRoleError, match="not tracked"):
        _check({"a": FlowRole(scope="pure", pure_elements=("N",)), "rest": REST})


def test_bad_scope_amount_and_empty_pure_set():
    with pytest.raises(FlowRoleError, match="unknown scope"):
        _check({"a": FlowRole(scope="some"), "rest": REST})
    with pytest.raises(FlowRoleError, match="unknown amount"):
        _check({"a": FlowRole(amount="half"), "rest": REST})
    with pytest.raises(FlowRoleError, match="at least one element"):
        _check({"a": FlowRole(scope="pure"), "rest": REST})
    with pytest.raises(FlowRoleError, match="scope is 'all'"):
        _check({"a": FlowRole(pure_elements=("WC",)), "rest": REST})


def test_shares_exceeding_the_inflow_name_process_element_and_year():
    inflow = _straw(years=3)
    char = _char(inflow)
    char[2, IDX["TC"]] = 1.1 * inflow[2, IDX["TC"]]  # year 2027 only
    with pytest.raises(FlowRoleError, match=r"Process 10, flow gas, element 'TC', year 2027"):
        derive_role_outflows(
            10,
            inflow,
            {"char": char},
            {"char": NORMAL, "gas": PURE_TC, "rest": REST},
            ELEMENTS,
            HIERARCHY,
            years=[2025, 2026, 2027],
        )


def test_pure_share_flow_without_coefficient_is_rejected():
    roles = {"vapour": FlowRole(scope="pure", pure_elements=("WC",)), "rest": REST}
    with pytest.raises(FlowRoleError, match="no coefficient for 'WC'"):
        derive_role_outflows(3, _straw(), {}, roles, ELEMENTS, HIERARCHY)


def test_process_without_roles_is_not_validated_further():
    _check({"a": NORMAL, "b": NORMAL})  # no remainder needed, nothing raised
