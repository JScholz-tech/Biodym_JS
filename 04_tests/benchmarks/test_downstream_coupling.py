# -*- coding: utf-8 -*-
"""
Solver coupling of the special-process handlers (DSM, FOMP, LFG).

The TC pass runs before the special handlers in every solver pass, so a
process downstream of a DSM/FOMP/LFG outflow is first evaluated from zeros.
The solver only re-iterates when the handler reports that one of its outflows
changed -- these tests put a Splitter behind such an outflow and require it to
carry the same mass as the outflow it receives (they would stay at 0 if the
handler under-reported the change). The FOMP case lives in
``test_b_fomp.py`` (``test_finding_fomp_outflow_reaches_downstream_splitter``).

A second group pins the inflow guard: one all-zero inflow must not switch a
handler off for its other, non-zero inflows.
"""

import numpy as np

import analytical as an
from _tutorials import T04, flow_composition

RTOL = 1e-10
T13 = "T13_LFG"


def _insert_splitter(cfg, upstream_flow, sink):
    """Re-route ``upstream_flow`` into a new pass-through Splitter (next free
    process ID; ODYM needs contiguous IDs) that sends everything on to
    ``sink``."""
    pid = max(p["id"] for p in cfg["processes"]) + 1
    cfg["processes"].append(
        {
            "id": pid,
            "name": "Downstream splitter",
            "logic": "Splitter",
            "stock": "No_Stock",
            "tc_config": "Static",
            "fomp": None,
            "dsm": None,
            "lfg": None,
            "flowcap": None,
            "expected_inflow_composition": None,
        }
    )
    for f in cfg["flows"]:
        if f["id"] == upstream_flow:
            f["to_process"] = pid
    out_id = f"F_{pid:02d}_{sink:02d}"
    cfg["flows"].append(
        {"id": out_id, "name": "x", "from_process": pid, "to_process": sink}
    )
    elements = cfg["model"]["elements"]
    cfg["transfer_coefficients"].append(
        {
            "ref": "",
            "refs": [],
            "process_id": pid,
            "flow_id": out_id,
            "tc_type": "static",
            "values": {e: 1.0 for e in elements},
            "time_series": [],
        }
    )
    return out_id


def _add_zero_inflow(cfg, template_flow, target):
    """A second boundary inflow into ``target`` whose data is all zero."""
    fid = f"{template_flow}b"
    cfg["flows"].append(
        {"id": fid, "name": "second input", "from_process": 0, "to_process": target}
    )
    cfg["flow_data"].append(
        {
            "ref": "",
            "refs": [],
            "flow_id": fid,
            "element": "material",
            "values": {str(cfg["model"]["start_year"]): 0.0},
        }
    )
    cfg["flow_compositions"].append(
        {
            "ref": "",
            "refs": [],
            "flow_id": fid,
            "values": dict(flow_composition(cfg, template_flow)),
        }
    )


# ---------------------------------------------------------------------------
# Downstream of a special-process outflow
# ---------------------------------------------------------------------------
def test_dsm_outflow_reaches_downstream_splitter(run_variant):
    out = {}

    def mutate(cfg):
        out["id"] = _insert_splitter(cfg, "F_01_03", 3)

    res = run_variant(T04, mutate_yaml=mutate)
    assert res.flow("F_01_03").sum() > 0
    assert an.max_rel_error(res.flow(out["id"]), res.flow("F_01_03")) <= RTOL


def test_dsm_change_detected_when_first_outflow_carries_nothing(run_variant):
    """Change detection must cover every DSM outflow, not only the first one:
    with the first outflow's TC at 0 the second carries the whole outflow."""
    out = {}

    def mutate(cfg):
        for tc in cfg["transfer_coefficients"]:
            if tc["process_id"] == 1:
                share = 0.0 if tc["flow_id"] == "F_01_02" else 1.0
                tc["values"] = {k: share for k in tc["values"]}
        out["id"] = _insert_splitter(cfg, "F_01_03", 3)

    res = run_variant(T04, mutate_yaml=mutate)
    assert np.all(res.flow("F_01_02") == 0.0)
    assert res.flow("F_01_03").sum() > 0
    assert an.max_rel_error(res.flow(out["id"]), res.flow("F_01_03")) <= RTOL


def test_lfg_outflow_reaches_downstream_splitter(run_variant):
    out = {}

    def mutate(cfg):
        out["id"] = _insert_splitter(cfg, "F_01_04", 4)

    res = run_variant(T13, mutate_yaml=mutate)
    assert res.flow("F_01_04").sum() > 0
    assert an.max_rel_error(res.flow(out["id"]), res.flow("F_01_04")) <= RTOL


# ---------------------------------------------------------------------------
# One all-zero inflow must not switch the handler off
# ---------------------------------------------------------------------------
def test_lfg_runs_with_an_all_zero_second_inflow(run_variant):
    baseline = run_variant(T13)
    res = run_variant(T13, mutate_yaml=lambda c: _add_zero_inflow(c, "F_00_01", 1))
    for fid in ("F_01_02", "F_01_03", "F_01_04"):
        assert baseline.flow(fid).sum() > 0
        assert an.max_rel_error(res.flow(fid), baseline.flow(fid)) <= RTOL


def test_dsm_runs_with_an_all_zero_second_inflow(run_variant):
    baseline = run_variant(T04)
    res = run_variant(T04, mutate_yaml=lambda c: _add_zero_inflow(c, "F_00_01", 1))
    assert an.max_rel_error(res.stock(1), baseline.stock(1)) <= RTOL
    assert an.max_rel_error(res.flow("F_01_03"), baseline.flow("F_01_03")) <= RTOL
