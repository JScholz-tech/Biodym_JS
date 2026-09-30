# -*- coding: utf-8 -*-
"""Cascade behaviour for input-specific transfer coefficients.

Deleting a process, renaming a flow or compacting the ID space has to reach the
new ``inflow_id`` field and the new ``_via{pid}`` name suffix. When it does not,
nothing raises: the row simply survives pointing at an ID that now belongs to a
different process, and the model still solves -- with material routed somewhere
nobody chose.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "02_src"))

from systemdefiner import storage, tc_names  # noqa: E402
from systemdefiner.cascades import (  # noqa: E402
    _compact_process_ids,
    _delete_process_cascade,
    _param_name_references_process,
    _purge_flow_references,
    _remap_embedded_ids,
    _rename_flow_id,
)
from systemdefiner.consistency import check_config_consistency  # noqa: E402
from systemdefiner.models.config_schema import (  # noqa: E402
    McParameter,
    ScenarioDefinition,
    ScenarioModification,
)


@pytest.fixture
def cfg():
    return storage.load_case_study("T02e_Splitter_InputSpecific_Routing")


def _tc_keys(cfg, pid=1):
    return sorted(
        (tc.inflow_id, tc.flow_id)
        for tc in cfg.transfer_coefficients
        if tc.process_id == pid
    )


# ── The regression the rewrite could have introduced ─────────────────────────


@pytest.mark.parametrize(
    "name,pid,expected",
    [
        # Aggregate names must keep working. Reading the last two regex groups
        # of a pattern that grew an optional fourth would yield (to, None) here
        # and raise TypeError on int(None) -- for every existing name, on every
        # process deletion, whether or not the model uses the new logics.
        ("TC_E1_09_27", 9, True),
        ("TC_E1_09_27", 27, True),
        ("TC_E1_09_27", 10, False),
        # Endpoints of an input-specific name.
        ("TC_E1_09_27_via10", 9, True),
        ("TC_E1_09_27_via10", 27, True),
        # ...and the via itself: a process only routed *through* still owns rows.
        ("TC_E1_09_27_via10", 10, True),
        ("TC_E1_09_27_via10", 11, False),
        # Other families are untouched.
        ("TC_Cap_08", 8, True),
        ("P03_DSM_Lifetime_Mean_Cat_1", 3, True),
        ("TC_05_06", 5, True),
    ],
)
def test_param_name_references_process(name, pid, expected):
    assert _param_name_references_process(name, pid) is expected


def test_remap_leaves_a_name_alone_unless_every_id_maps():
    """A partial rewrite is worse than none.

    Renumbering the endpoints but not the via would leave a name that still
    parses, still looks valid, and routes one inflow's material by whichever
    process inherited the old ID.
    """
    assert _remap_embedded_ids("TC_E1_09_27_via10", {9: 1, 27: 2, 10: 3}) == (
        "TC_E1_01_02_via03"
    )
    # via has no mapping -> unchanged, and the consistency checker reports it
    assert _remap_embedded_ids("TC_E1_09_27_via10", {9: 1, 27: 2}) == (
        "TC_E1_09_27_via10"
    )
    # aggregate names still remap exactly as before
    assert _remap_embedded_ids("TC_E1_09_27", {9: 1, 27: 2}) == "TC_E1_01_02"


# ── inflow_id is a flow pointer ──────────────────────────────────────────────


def test_renaming_a_flow_follows_inflow_id(cfg):
    # _rename_flow_id cascades the *references*; the flows route renames the
    # flow object itself, so a faithful test does both.
    for fl in cfg.flows:
        if fl.id == "F_04_01":
            fl.id = "F_04_01_renamed"
    _rename_flow_id(cfg, "F_04_01", "F_04_01_renamed")
    assert _tc_keys(cfg) == [
        ("F_00_01", "F_01_02"),
        ("F_00_01", "F_01_03"),
        ("F_04_01_renamed", "F_01_02"),
        ("F_04_01_renamed", "F_01_03"),
    ]
    assert check_config_consistency(cfg) == []


def test_purging_an_inflow_removes_the_rows_that_route_it(cfg):
    """A TC whose inflow is gone describes a stream that no longer arrives."""
    _purge_flow_references(cfg, {"F_04_01"})
    assert _tc_keys(cfg) == [("F_00_01", "F_01_02"), ("F_00_01", "F_01_03")]


def test_deleting_a_via_only_process_purges_its_rows(cfg):
    """P4 is not an endpoint of P1's outflows -- only their via."""
    _delete_process_cascade(cfg, 4)

    assert _tc_keys(cfg) == [("F_00_01", "F_01_02"), ("F_00_01", "F_01_03")]
    assert not [f for f in cfg.flows if f.id == "F_04_01"]
    assert check_config_consistency(cfg) == []


def test_deleting_a_via_only_process_drops_its_scenario_and_mc_rows(cfg):
    """Otherwise the row retargets whoever next reuses the freed ID."""
    name = tc_names.build(1, 1, 2, 4)  # TC_E1_01_02_via04
    cfg.scenarios.append(
        ScenarioDefinition(
            name="S1",
            modifications=[
                ScenarioModification(parameter_name=name, operation="replace", value=0.5)
            ],
        )
    )
    cfg.mc_parameters.append(
        McParameter(parameter_id=name, distribution="uniform", min=0.1, max=0.9)
    )

    _delete_process_cascade(cfg, 4)

    assert cfg.scenarios[0].modifications == []
    assert cfg.mc_parameters == []


def test_compaction_renumbers_the_via_too(cfg):
    """Deleting P0 leaves a gap; compaction must move every embedded ID.

    P0 is chosen because it is an inflow *source*: P1 keeps both outflows, so
    P4's row still sums to 1 and the model stays consistent. Deleting an outflow
    target instead would break the sum-to-1 invariant for real, and a failure
    there would say nothing about the cascade.
    """
    name = tc_names.build(1, 1, 2, 4)  # P1 -> P2, via P4
    cfg.scenarios.append(
        ScenarioDefinition(
            name="S1",
            modifications=[
                ScenarioModification(parameter_name=name, operation="replace", value=0.5)
            ],
        )
    )

    _delete_process_cascade(cfg, 0)  # ids become 1,2,3,4 -> compact to 0,1,2,3
    id_map = _compact_process_ids(cfg)

    assert id_map == {1: 0, 2: 1, 3: 2, 4: 3}
    renamed = cfg.scenarios[0].modifications[0].parameter_name
    parsed = tc_names.parse(renamed)
    assert parsed is not None
    assert (parsed.from_process, parsed.to_process, parsed.via) == (0, 1, 3)

    # The scenario row itself is still reported, deliberately: perturbing an
    # input-specific TC is refused until the MC grouping learns about inflows.
    # Drop it and the compacted model is clean.
    cfg.scenarios = []
    assert check_config_consistency(cfg) == []


def test_compaction_keeps_the_tc_matrix_pointing_at_the_right_inflows(cfg):
    """The rows carry flow IDs, and compaction rewrites flow IDs.

    Missing inflow_id here left a row pointing at a flow that no longer exists.
    Nothing raises: the model solves, that inflow simply stops being routed.
    """
    _delete_process_cascade(cfg, 0)
    _compact_process_ids(cfg)

    # P1 became P0, so the splitter's rows are now on process 0.
    rows = _tc_keys(cfg, pid=0)
    assert rows, "the surviving inflow should still have its rows"
    inflow_ids = {fl.id for fl in cfg.flows if fl.to_process == 0}
    assert {inflow for inflow, _ in rows} <= inflow_ids, (rows, inflow_ids)
    assert check_config_consistency(cfg) == []
