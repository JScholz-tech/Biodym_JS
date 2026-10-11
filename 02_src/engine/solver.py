# -*- coding: utf-8 -*-
"""
Solver Module for the BioDYM MFA Model's Engine.

This file contains the core iterative solver that orchestrates the
calculation of the entire MFA system. It calls the specific model
functions (DSM, FOMP) in the correct sequence until the system converges.

Mathematical notation (see bioDYM_mathematical_formulas.md §2.2-2.3, §3.1, §4.1):
    Paper symbol      Code variable
    F_f^e(t)      ←→  mfa_system.FlowDict[f].Values
    S_p^e(t)      ←→  mfa_system.StockDict["S_p"].Values
    TC_{f,e}      ←→  ParameterDict[tc_id].Values (Splitter/Transformer split)
    mat index 0   ←→  mat_idx (resolved via element_utils, not hardcoded)
"""

import collections
import copy
import warnings

import numpy as np


# system_setup owns flow_tc_map's shape, so its accessors live there rather than
# being re-spelled here. Safe: system_setup imports only ODYM_Classes and
# data_loader, neither of which reaches back into the engine (scenario_engine
# already imports both this module and system_setup).
import system_setup as _system_setup

# Import other engine components
from . import dsm_model
from . import element_utils as _element_utils
from . import flow_roles as _flow_roles
from . import fomp_model
from . import initial_stock_engine as _initial_stock_engine
from . import lfg_model
from . import bom_assembler as _bom_assembler
from . import flow_cap as _flow_cap
from . import input_substitution as _input_substitution
from .convergence import DEFAULT_ATOL, DEFAULT_RTOL, changed as _changed
from .convergence import (
    DEFAULT_MAX_ITERATIONS,
    STAGNATION_WINDOW,
    flow_snapshot as _flow_snapshot,
    pass_residual as _pass_residual,
)
from .convergence import resolve_tolerances as _resolve_tolerances


def _topological_sort_flows(mfa_system):
    """Sort FlowDict keys in topological dependency order (upstream processes first).

    Uses Kahn's BFS algorithm on the process graph derived from flow P_Start/P_End
    attributes. Flows originating from upstream (low-rank) processes are sorted
    before those from downstream processes.

    When flows are processed in this order inside the iterative solver, all
    resolvable flows in a chain can be calculated in a single pass, reducing
    the number of solver iterations from O(chain_depth) to O(1).

    Cycles (if present) are detected and placed last — they do not affect
    the correctness of acyclic parts of the graph.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system whose FlowDict will be sorted.

    Returns
    -------
    list of str
        Flow names sorted in topological order by their source process rank.
    """
    all_pids = {p.ID for p in mfa_system.ProcessList}
    adj = {pid: [] for pid in all_pids}
    in_degree = {pid: 0 for pid in all_pids}

    for flow in mfa_system.FlowDict.values():
        if flow.P_Start in all_pids and flow.P_End in all_pids:
            adj[flow.P_Start].append(flow.P_End)
            in_degree[flow.P_End] += 1

    # Kahn's BFS — start from source processes (no incoming flows)
    queue = collections.deque(pid for pid in all_pids if in_degree[pid] == 0)
    topo_rank = {}
    rank = 0
    while queue:
        pid = queue.popleft()
        topo_rank[pid] = rank
        rank += 1
        for downstream in adj[pid]:
            in_degree[downstream] -= 1
            if in_degree[downstream] == 0:
                queue.append(downstream)

    # Cyclic nodes (if any) get a rank beyond all acyclic nodes
    for pid in all_pids:
        if pid not in topo_rank:
            topo_rank[pid] = rank

    return sorted(
        mfa_system.FlowDict.keys(),
        key=lambda name: topo_rank.get(mfa_system.FlowDict[name].P_Start, rank),
    )


def calculate_final_balances(mfa_system, dsm_processes=None, fomp_processes=None):
    """Calculates the final stock changes (dS) and absolute stocks (S).

    This is the final accounting step of the calculation, performed after the
    iterative solver has converged. It correctly respects any initial stocks
    set during the system setup.

    NOTE: DSM and FOMP processes already have their stocks fully calculated by their
    respective models, so they are skipped to avoid double-counting. Without this skip,
    the solver would treat the FOMP-written year-1 stock as an "initial stock offset"
    and add it again via cumsum(dS), causing a phantom doubling in year 1 and a
    persistent offset in all subsequent years.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system object with all flows calculated.
    dsm_processes : set, optional
        Set of process IDs that are DSM processes (already have stocks calculated).
    fomp_processes : set, optional
        Set of process IDs that are FOMP processes (already have stocks calculated).

    Returns
    -------
    odym.MFAsystem
        The MFA system object with final stock values updated.
    """
    if dsm_processes is None:
        dsm_processes = set()
    if fomp_processes is None:
        fomp_processes = set()

    # Skip DSM and FOMP processes — both models write correct stock values directly
    special_processes = dsm_processes | fomp_processes

    print("--> Calculating final stock balances for non-DSM processes...")
    print(f"    special_processes (skip list): {sorted(special_processes)}")

    for pid in {p.ID for p in mfa_system.ProcessList}:
        if f"S_{pid}" in mfa_system.StockDict:
            stock_s, stock_ds = (
                mfa_system.StockDict[f"S_{pid}"],
                mfa_system.StockDict[f"dS_{pid}"],
            )

            inflows = [f.Values for f in mfa_system.FlowDict.values() if f.P_End == pid]
            outflows = [
                f.Values for f in mfa_system.FlowDict.values() if f.P_Start == pid
            ]
            total_inflows = sum(inflows) if inflows else np.zeros_like(stock_s.Values)
            total_outflows = (
                sum(outflows) if outflows else np.zeros_like(stock_s.Values)
            )
            # The initial stock is the stock at the end of the year before the
            # first simulation year (ODYM convention), so S[-1] = opening and
            # inflow - outflow = S[t] - S[t-1] holds in every year, the first
            # one included.
            opening = _initial_stock_engine.opening_stock(mfa_system, pid)

            # DSM/FOMP processes write their own absolute stock values; dS is
            # their derivative, the first year measured against the opening.
            if pid in special_processes:
                dS_values = np.zeros_like(stock_s.Values)
                dS_values[1:, :] = stock_s.Values[1:, :] - stock_s.Values[:-1, :]
                dS_values[0, :] = stock_s.Values[0, :] - opening
                stock_ds.Values = dS_values
                print(f"  -> Skipping stock recalculation for Process {pid} (DSM/FOMP)")
                continue

            dS_values = total_inflows - total_outflows
            stock_ds.Values = dS_values

            # S[t] = opening + cumulative_sum(dS[0:t+1]). Read from the opening
            # register, never from S[0]: that holds last solve's year-0 stock.
            new_s_values = opening + np.cumsum(dS_values, axis=0)
            stock_s.Values = new_s_values

    print("--> Stock balance calculation finished.")

    try:
        mfa_system.Consistency_Check()
        print("✅ Balance validation passed")
    except Exception as e:
        print(f"⚠️ Balance validation warning: {e}")

    return mfa_system


#: Everything a TC kernel needs that is constant across the whole pass.
#:
#: Previously recomputed per flow per solver iteration; the element list and the
#: hierarchy cannot change mid-solve, so it is built once.
_TCContext = collections.namedtuple(
    "_TCContext",
    "mat_idx other_elements elem_indices params element_hierarchy exhaustive",
)


def _build_tc_context(mfa_system, config):
    """Assemble the invariant part of the TC calculation."""
    elements = mfa_system.Elements
    mat_idx = _element_utils.get_element_index(elements, "material", default=0)
    element_hierarchy = getattr(config, "Element_Hierarchy", {}) if config else {}
    if not element_hierarchy:
        element_hierarchy = getattr(mfa_system, "_element_hierarchy", {})
    return _TCContext(
        mat_idx=mat_idx,
        # All elements but material (WC, DM, CC or Fe, Cu, Al, ...)
        other_elements=[e for i, e in enumerate(elements) if i != mat_idx],
        elem_indices={elem: idx for idx, elem in enumerate(elements)},
        params=mfa_system.ParameterDict,
        element_hierarchy=element_hierarchy,
        exhaustive=getattr(mfa_system, "_exhaustive_elements", None) or set(),
    )


def _splitter_kernel(inflow_vector, tc_ids, ctx):
    """Route material by one coefficient, carrying the inflow's composition.

    The element values are derived as ``outflow_material * (element/material)``
    of *this* inflow — deliberately not the algebraically equal
    ``element * tc``. The two differ in the last bits, and the round trip
    through the division is what makes an input-specific process with a single
    inflow bit-identical to the aggregate Splitter it replaces.
    """
    outflow_vector = np.zeros_like(inflow_vector)
    param_name = tc_ids.get("material")
    if param_name and param_name in ctx.params:
        tc_value = ctx.params[param_name].Values
        outflow_vector[:, ctx.mat_idx] = inflow_vector[:, ctx.mat_idx] * tc_value

        # Preserve composition for all elements
        inflow_material = inflow_vector[:, ctx.mat_idx]
        for element in ctx.other_elements:
            elem_idx = ctx.elem_indices[element]

            # Calculate fraction: element / material (avoid division by zero)
            element_fraction = np.divide(
                inflow_vector[:, elem_idx],
                inflow_material,
                out=np.zeros_like(inflow_material),
                where=inflow_material != 0,
            )

            # Apply fraction to outflow material
            outflow_vector[:, elem_idx] = (
                outflow_vector[:, ctx.mat_idx] * element_fraction
            )
    return outflow_vector


def _passthrough_kernel(inflow_vector, tc_ids, ctx):
    """Copy the inflow straight through — no transformation."""
    return inflow_vector.copy()


def _transformer_kernel(inflow_vector, tc_ids, ctx):
    """Apply a coefficient per element, changing composition.

    Material and the exhaustive parents are *not* set here — they are derived
    from the children afterwards by ``_derive_hierarchy_inplace``.
    """
    outflow_vector = np.zeros_like(inflow_vector)
    for element in ctx.other_elements:
        elem_idx = ctx.elem_indices[element]

        # Look for element-specific TC, fallback to material TC
        param_name = tc_ids.get(element, tc_ids.get("material"))

        if param_name and param_name in ctx.params:
            tc_value = ctx.params[param_name].Values
            outflow_vector[:, elem_idx] = inflow_vector[:, elem_idx] * tc_value
        else:
            # No TC found, assume passthrough (no change)
            outflow_vector[:, elem_idx] = inflow_vector[:, elem_idx]
    return outflow_vector


def _role_process_outflows(
    mfa_system, process_id, roles, flow_tc_map, dsm_processes, ctx, splitter=False
):
    """All outflows of a process with flow roles, for one solver pass.

    ``splitter=True`` (``Splitter_Remainder``): the share flows take ONE material
    coefficient each and inherit the inflow composition; the remainder flow is
    inflow − Σ shares for every element.

    Normal (all-scope share) flows go through the ordinary Transformer kernel
    and hierarchy pass, so they are bit-identical to a process without roles.
    Pure and remainder flows are derived from them and the summed inflow by
    ``flow_roles.derive_role_outflows``. Returns None for a process without
    inflows (same rule as the per-flow path); an all-zero inflow is computed
    and gives zero outflows, so no stale values survive.
    """
    input_flows = [
        f for f in mfa_system.FlowDict.values() if f.P_End == process_id
    ]
    if not input_flows:
        return None
    inflow = sum(f.Values for f in input_flows)

    share, pure_share_tcs = {}, {}
    for flow_id, role in roles.items():
        tc_ids = flow_tc_map.get(flow_id) or {}
        if role.is_normal:
            if not tc_ids:
                raise _flow_roles.FlowRoleError(
                    f"Process {process_id}, flow {flow_id}: a normal (share) flow "
                    "of a process with flow roles needs transfer coefficients."
                )
            if splitter:
                vector = _splitter_kernel(inflow, tc_ids, ctx)
            else:
                vector = _transformer_kernel(inflow, tc_ids, ctx)
                _derive_hierarchy_inplace(vector, ctx)
            share[flow_id] = vector
        elif role.scope == "pure" and role.amount == "share":
            pure_share_tcs[flow_id] = {
                member: ctx.params[tc_ids[member]].Values
                for member in role.pure_elements
                if member in tc_ids and tc_ids[member] in ctx.params
            }

    derived = _flow_roles.derive_role_outflows(
        process_id,
        inflow,
        share,
        roles,
        list(mfa_system.Elements),
        ctx.element_hierarchy,
        pure_share_tcs=pure_share_tcs,
        years=list(mfa_system.IndexTable.Classification["Time"].Items),
    )
    return {**share, **derived}


def _derive_hierarchy_inplace(outflow_vector, ctx):
    """Derive exhaustive parents from their children, then material from the top.

    Runs **once per outflow, after the per-inflow contributions are summed**.
    That is exact, not an approximation: this pass is a fixed sequence of
    assignments ``out^p <- sum of out^children``, deepest-first, followed by
    ``out^material <- sum of top-level elements``. It reads only the outflow
    vector and the model-global hierarchy, never the inflows or which inflow is
    being processed, so it is a single linear operator L and
    ``L(sum_i x_i) == sum_i L(x_i)``.
    """
    element_hierarchy = ctx.element_hierarchy
    elem_indices = ctx.elem_indices

    # Derive EXHAUSTIVE parents from their children rather than from
    # their own TC. A Transformer applies each element's TC
    # independently, so a hand-fitted aggregate (parent-level) TC is
    # free to drift from the components it is supposed to total —
    # silently, and badly under scenario edits. For a node whose
    # tracked children are its complete decomposition (declared via
    # the composition fractions, see system_setup), the parent is
    # not a free parameter: it MUST equal the sum of its children.
    # Deepest-first so a parent is summed only after its own
    # children are final. "material" is handled by the top-level
    # sum below (it is the depth-0 exhaustive node).
    if element_hierarchy and ctx.exhaustive:
        parent_of = {
            info["name"]: (info.get("parent") or "material")
            for info in element_hierarchy.values()
            if info.get("name")
        }
        children_of = {}
        for child, parent in parent_of.items():
            children_of.setdefault(parent, []).append(child)

        def _depth(name):
            d, cur = 0, name
            while True:
                parent = parent_of.get(cur)
                if not parent or parent == "material":
                    return d
                d, cur = d + 1, parent

        for parent in sorted(
            (p for p in ctx.exhaustive if p != "material" and p in elem_indices),
            key=_depth,
            reverse=True,
        ):
            child_idx = [
                elem_indices[c]
                for c in children_of.get(parent, [])
                if c in elem_indices
            ]
            if child_idx:
                outflow_vector[:, elem_indices[parent]] = outflow_vector[
                    :, child_idx
                ].sum(axis=1)

    # Recalculate total material as sum of TOP-LEVEL elements only
    # (excludes hierarchical elements like CC which is % of DM, not material)
    if element_hierarchy:
        # Only sum elements with parent='material' or no parent
        top_level_sum = np.zeros(len(outflow_vector))
        for elem in ctx.other_elements:
            # Find element info in hierarchy
            elem_info = None
            for eid, info in element_hierarchy.items():
                if info["name"] == elem:
                    elem_info = info
                    break

            # Sum only if it's a top-level element
            parent = elem_info.get("parent") if elem_info else None
            if not parent or parent == "material":
                top_level_sum += outflow_vector[:, elem_indices[elem]]

        outflow_vector[:, ctx.mat_idx] = top_level_sum
    else:
        # Fallback: sum all elements (backward compatibility)
        outflow_vector[:, ctx.mat_idx] = np.sum(outflow_vector[:, 1:], axis=1)


#: Process logics whose outflows this module computes, mapped to the kernel that
#: computes one contribution and whether transfer coefficients are given per
#: (inflow, outflow) pair rather than per outflow.
_TC_LOGIC_KIND = {
    "Splitter": (_splitter_kernel, False),
    "Transformer": (_transformer_kernel, False),
    "Pass-through": (_passthrough_kernel, False),
    "Splitter_InputSpecific": (_splitter_kernel, True),
    "Transformer_InputSpecific": (_transformer_kernel, True),
    # Always carries flow roles (enforced at setup); routed through
    # _role_process_outflows before the kernel is reached.
    "Transformer_InflowCompositionBased": (_transformer_kernel, False),
    _flow_roles.SPLITTER_REMAINDER_LOGIC: (_splitter_kernel, False),
}


def _fill_elements_from_composition(mfa_system, flow_name, rows):
    """Derive the element columns of ``rows`` from the flow's material value.

    Used when an MC 'add'/'set' gives material to a year that had none, so
    there is no existing composition to scale. Preferred source: the flow's
    parent-relative content-fraction parameters ``{element}_{flow}``, applied
    parents-first (same cascade as system_setup.apply_scenario). Fallback: the
    flow's own mean composition over years that carry material. Without
    either, the elements stay 0 and a warning says so.
    """
    flow = mfa_system.FlowDict[flow_name]
    values = flow.Values
    elements = mfa_system.Elements
    hierarchy = getattr(mfa_system, "_element_hierarchy", {}) or {}
    parent_of = {
        info.get("name"): info.get("parent")
        for info in hierarchy.values()
        if info.get("name") and info.get("parent")
    }

    def _depth(name):
        depth, parent = 0, parent_of.get(name)
        while parent is not None and parent != "material" and depth <= len(elements):
            depth, parent = depth + 1, parent_of.get(parent)
        return depth

    params = mfa_system.ParameterDict
    if any(f"{e}_{flow_name}" in params for e in elements[1:]):
        index = {e: i for i, e in enumerate(elements)}
        for name in sorted(elements[1:], key=_depth):
            param = params.get(f"{name}_{flow_name}")
            if param is None:
                continue
            fraction = np.broadcast_to(
                np.asarray(param.Values, dtype=float), (values.shape[0],)
            )[rows]
            parent = parent_of.get(name)
            base_idx = index[parent] if parent and parent != "material" and parent in index else 0
            values[rows, index[name]] = values[rows, base_idx] * fraction
        return

    carrying = values[:, 0] > 0
    carrying[rows] = False
    if carrying.any():
        mean_fraction = values[carrying, 1:].sum(axis=0) / values[carrying, 0].sum()
        values[np.ix_(rows, np.arange(1, values.shape[1]))] = (
            values[rows, :1] * mean_fraction
        )
        return
    print(
        f"  WARNING: MC flow update on '{flow_name}' added material to years "
        f"without any composition; its element columns stay 0."
    )


def _warn_missing_via_row(mfa_system, process_id, via, flow_name):
    """Report an inflow with no transfer coefficients, once per system.

    Without a row (and with no aggregate row to fall back on) that inflow
    contributes nothing, so mass entering the process leaves it unaccounted.
    The solver runs the loop up to 30 times, so the warning is deduplicated
    rather than repeated per iteration.
    """
    seen = getattr(mfa_system, "_missing_via_warned", None)
    if seen is None:
        seen = set()
        mfa_system._missing_via_warned = seen
    key = (process_id, via, flow_name)
    if key in seen:
        return
    seen.add(key)
    warnings.warn(
        f"P{process_id} has an input-specific logic but no transfer "
        f"coefficients for the inflow from P{via} on outflow '{flow_name}' — "
        f"that inflow contributes nothing to this outflow, so mass is lost. "
        f"Add a TC row with inflow_id set, or an aggregate row as a fallback.",
        UserWarning,
        stacklevel=2,
    )


def _calculate_tc_driven_flows(
    mfa_system,
    special_processes,
    process_logic_map,
    flow_tc_map,
    dsm_processes,
    config=None,
    sorted_flow_names=None,
    *,
    rtol=DEFAULT_RTOL,
    atol=DEFAULT_ATOL,
):
    """Calculates all flows that are driven by transfer coefficients (TCs).

    This function iterates through all flows in the system, identifies those
    governed by simple TC-based processes (Splitter, Transformer), and calculates
    their output values based on the total inflow and the defined TCs.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system object, which will be modified in place.
    special_processes : set
        A set of process IDs that are handled by special models (DSM, FOMP).
    process_logic_map : dict
        Maps process IDs to their logic string (e.g., 'Splitter').
    flow_tc_map : dict
        Maps flow names to their corresponding TC parameter names.
    dsm_processes : set
        A set of DSM process IDs, used for input validation.
    sorted_flow_names : list of str, optional
        Flow names in topological order. If provided, flows are processed
        upstream-first so dependency chains resolve in a single pass.

    Returns
    -------
    bool
        True if any flow values were changed during the calculation, False otherwise.
    """
    something_changed = False
    ctx = _build_tc_context(mfa_system, config)
    all_via_rows = _system_setup.via_index(flow_tc_map)
    flow_roles = getattr(mfa_system, "_flow_roles", None) or {}
    role_outflows = {}  # process_id -> {flow_id: values}, once per pass

    # A Pass-through copies its whole inflow onto its outflow; with two or more
    # outflows every one of them would carry the full inflow and mass would be
    # duplicated. There is no split to infer, so refuse instead of guessing.
    outflow_count = collections.Counter(f.P_Start for f in mfa_system.FlowDict.values())
    multi_out = sorted(
        pid for pid, logic in process_logic_map.items()
        if logic == "Pass-through" and outflow_count.get(pid, 0) > 1
    )
    if multi_out:
        raise ValueError(
            f"Pass-through process(es) {multi_out} have more than one outflow. "
            f"A Pass-through forwards its full inflow and cannot split it — "
            f"use a Splitter (with transfer coefficients) instead."
        )
    flow_iter = (
        (
            (name, mfa_system.FlowDict[name])
            for name in sorted_flow_names
            if name in mfa_system.FlowDict
        )
        if sorted_flow_names is not None
        else ((flow.Name, flow) for flow in mfa_system.FlowDict.values())
    )
    for _name, flow in flow_iter:
        if (flow.P_Start in special_processes
                or hasattr(flow, "_fomp_protected")
                or hasattr(flow, "_spare_protected")):
            continue

        process_logic = process_logic_map.get(flow.P_Start)
        kind = _TC_LOGIC_KIND.get(process_logic)
        if kind is None:
            continue
        kernel, input_specific = kind

        # A Transformer with flow roles is computed as a whole: its remainder
        # flows need every sibling, and its derived flows have no coefficients
        # the per-flow kernel could use (it would pass missing elements through).
        process_roles = flow_roles.get(flow.P_Start)
        if process_roles:
            if flow.P_Start not in role_outflows:
                role_outflows[flow.P_Start] = _role_process_outflows(
                    mfa_system, flow.P_Start, process_roles, flow_tc_map,
                    dsm_processes, ctx,
                    splitter=process_logic == _flow_roles.SPLITTER_REMAINDER_LOGIC,
                )
            outflows = role_outflows[flow.P_Start]
            if outflows is None:
                continue
            old_values = flow.Values.copy()
            flow.Values = outflows[flow.Name].copy()
            if _changed(old_values, flow.Values, rtol, atol):
                something_changed = True
            continue

        tc_ids = flow_tc_map.get(flow.Name)
        via_rows = all_via_rows.get(flow.Name, {}) if input_specific else {}

        # Pass-through processes don't need TCs, so allow them even without
        # tc_ids. An input-specific process legitimately has no aggregate row
        # either — only per-inflow ones — so it must not be skipped here.
        if not tc_ids and not via_rows and process_logic != "Pass-through":
            continue

        input_flows = [
            f for f in mfa_system.FlowDict.values() if f.P_End == flow.P_Start
        ]
        # An all-zero inflow is still computed (every kernel maps it to a zero
        # outflow). Skipping it left the outflows of the previous iteration in
        # place — stale mass once an upstream flow dropped to zero.
        if not input_flows:
            continue

        old_values = flow.Values.copy()

        if input_specific:
            # outflow_o = SUM over inflows i of ( inflow_i * TC[i][o] )
            contributions = []
            for inflow in input_flows:
                row = via_rows.get(inflow.P_Start) or tc_ids
                if not row:
                    _warn_missing_via_row(
                        mfa_system, flow.P_Start, inflow.P_Start, flow.Name
                    )
                    continue
                contributions.append(kernel(inflow.Values, row, ctx))
            if not contributions:
                continue
            # Seeded from the first contribution rather than accumulated onto a
            # zero array: with a single inflow the expression is then identical
            # to the aggregate path, which is what makes the equivalence test
            # bit-exact.
            outflow_vector = contributions[0]
            for contribution in contributions[1:]:
                outflow_vector += contribution
        else:
            outflow_vector = kernel(
                sum(f.Values for f in input_flows), tc_ids, ctx
            )

        if kernel is _transformer_kernel:
            _derive_hierarchy_inplace(outflow_vector, ctx)

        flow.Values = outflow_vector
        if _changed(old_values, flow.Values, rtol, atol):
            something_changed = True
    return something_changed


def _calculate_dsm_flows(
    mfa_system, dsm_processes, dsm_params, iteration, flow_tc_map=None,
    process_logic_map=None, *, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL,
):
    """Calculates all stocks and flows for Dynamic Stock Model (DSM) processes.

    For each DSM process with valid inputs, this function calls the core DSM
    engine to calculate stock evolution and outflows for the current iteration.
    Processes with logic "DSM_Component" are routed to
    dsm_model.calculate_dynamic_stock_component(), which additionally computes
    element-level replacement flows via the stationary renewal approximation.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system object, which will be modified in place.
    dsm_processes : set
        A set of all process IDs that are defined as DSM processes.
    dsm_params : dict
        The configuration parameters for all DSM processes.
    iteration : int
        The current solver iteration number, used for debug printing.
    flow_tc_map : dict, optional
        Map from flow names to TC parameter names.
    process_logic_map : dict, optional
        Map from process ID to logic string.  Used to dispatch DSM_Component.

    Returns
    -------
    tuple
        A tuple containing:
        - something_changed (bool): True if any flow values were changed.
        - dsm_details (dict): Detailed results from the DSM calculation.
    """
    if flow_tc_map is None:
        flow_tc_map = {}
    if process_logic_map is None:
        process_logic_map = {}
    something_changed = False
    dsm_details = {}
    for process_id in dsm_processes:
        inflows_to_dsm = [
            f for f in mfa_system.FlowDict.values() if f.P_End == process_id
        ]
        total_inflow_sum = sum(np.sum(f.Values) for f in inflows_to_dsm)

        # Also run when initial stock exists, even if no new inflows yet
        _stock_cfg = dsm_params.get(process_id, {}).get("stock_configuration", "Stock")
        if _stock_cfg in (
            "Stock_with_InitialStock_Cohort",
            "Stock_with_InitialStock_Decay",
        ):
            _has_initial = bool(
                np.any(_initial_stock_engine.opening_stock(mfa_system, process_id) > 0)
            )
        else:
            _has_initial = False

        is_ready = total_inflow_sum > 0 or _has_initial
        if not is_ready:
            continue

        outflow_names = [
            f.Name for f in mfa_system.FlowDict.values() if f.P_Start == process_id
        ]
        if not outflow_names:
            continue

        is_component_dsm = process_logic_map.get(process_id) == "DSM_Component"
        component_params = dsm_params[process_id].get("components", [])

        # Change detection covers every flow the DSM writes: all outflows (not
        # just the first -- its TC may be 0) plus DSM_Component spare-part
        # flows, whose inflow side starts at another process.
        watched = set(outflow_names)
        if is_component_dsm:
            for comp in component_params:
                for key in ("sparepart_outflow", "sparepart_inflow"):
                    fid = comp.get(key)
                    if fid and fid in mfa_system.FlowDict:
                        watched.add(fid)
        old_out_values = {
            fid: mfa_system.FlowDict[fid].Values.copy() for fid in watched
        }

        if is_component_dsm and component_params:
            mfa_system, dsm_details_single_run = dsm_model.calculate_dynamic_stock_component(
                mfa_system,
                {process_id: dsm_params[process_id]},
                component_params,
                flow_tc_map=flow_tc_map,
            )
        else:
            mfa_system, dsm_details_single_run = dsm_model.calculate_dynamic_stock(
                mfa_system, {process_id: dsm_params[process_id]}, flow_tc_map=flow_tc_map
            )
        dsm_details.update(dsm_details_single_run)

        if any(
            _changed(old, mfa_system.FlowDict[fid].Values, rtol, atol)
            for fid, old in old_out_values.items()
        ):
            something_changed = True
    return something_changed, dsm_details


def _mean_positive(values):
    """Mean of the positive entries (nan when there are none) -- for log lines
    only; avoids numpy's "Mean of empty slice" RuntimeWarning."""
    positive = values[values > 0]
    return float(np.mean(positive)) if positive.size else float("nan")


def _calculate_fomp_flows(
    mfa_system, fomp_processes, fomp_params, *, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL
):
    """Calculates all stocks and flows for First-Order Mass Pool (FOMP) processes.

    For each FOMP process, this function dynamically calculates the input flow
    composition and then calls the core FOMP engine to calculate stock decay
    and outflows.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system object, which will be modified in place.
    fomp_processes : set
        A set of all process IDs that are defined as FOMP processes.
    fomp_params : dict
        The configuration parameters for all FOMP processes.

    Returns
    -------
    tuple (bool, dict)
        (something_changed, fomp_details) where fomp_details is keyed by
        process_id and contains per-pool time-series arrays:
        'stock_labile', 'stock_recalcitrant', 'stock_tc_labile',
        'stock_tc_recalcitrant'.
    """
    # Check if required elements exist for FOMP
    # Accept "TC" (new hierarchy with TC/TOC/TIC) or "CC" (legacy naming)
    _tc_name = _element_utils.get_carbon_element_name(mfa_system.Elements)
    missing_elements = ["DM"] if "DM" not in mfa_system.Elements else []
    if _tc_name is None:
        missing_elements.append("TC or CC")

    if missing_elements:
        print(
            f"⚠️  FOMP calculation skipped: Missing required elements {missing_elements}"
        )
        print(
            "   FOMP requires 'DM' (dry matter) and 'TC' or 'CC' (carbon content) for organic decomposition"
        )
        print(f"   Available elements: {mfa_system.Elements}")
        print(
            "   Tip: For non-organic systems (e.g., metals), disable FOMP in configuration"
        )
        return False, {}  # No changes made

    something_changed = False
    fomp_details = {}
    for process_id in fomp_processes:
        inflows_to_fomp = [
            f for f in mfa_system.FlowDict.values() if f.P_End == process_id
        ]
        # Run whenever the process has inflows: one all-zero inflow (placeholder,
        # scenario/MC setting it to 0) must not switch off the decay of the
        # others. A process whose inflows are all zero yields zero outflows and
        # stock (FOMP pools always start empty) -- running it also clears
        # values left from an earlier pass in which the inflow was non-zero.
        if not inflows_to_fomp:
            continue

        # Every outflow of the FOMP process is written by the FOMP model
        # (carbon + environmental outflow). Compare all of them: a process
        # downstream of a FOMP outflow is evaluated in the TC pass *before*
        # FOMP runs, so the solver must re-iterate whenever FOMP moves one.
        fomp_outflows = [
            f for f in mfa_system.FlowDict.values() if f.P_Start == process_id
        ]
        old_fomp_out_values = {f.Name: f.Values.copy() for f in fomp_outflows}

        total_inflow_values = sum(f.Values for f in inflows_to_fomp)

        # Element indices (already validated above)
        material_idx = mfa_system.Elements.index("material")
        dm_idx = mfa_system.Elements.index("DM")
        cc_idx = mfa_system.Elements.index(_tc_name)  # "TC" or "CC"
        wc_idx = (
            mfa_system.Elements.index("WC") if "WC" in mfa_system.Elements else None
        )

        dm_fraction = np.divide(
            total_inflow_values[:, dm_idx],
            total_inflow_values[:, material_idx],
            out=np.zeros_like(total_inflow_values[:, dm_idx]),
            where=total_inflow_values[:, material_idx] != 0,
        )
        cc_fraction = np.divide(
            total_inflow_values[:, cc_idx],
            total_inflow_values[:, material_idx],
            out=np.zeros_like(total_inflow_values[:, cc_idx]),
            where=total_inflow_values[:, material_idx] != 0,
        )

        has_inflow = bool(np.any(total_inflow_values[:, material_idx] != 0))
        if has_inflow:
            print(f"   FOMP Process {process_id} - Input Flow Composition:")
            print(
                f"     DM fraction: {_mean_positive(dm_fraction):.3f} (range: {np.min(dm_fraction):.3f} - {np.max(dm_fraction):.3f})"
            )
            print(
                f"     {_tc_name} fraction: {_mean_positive(cc_fraction):.3f} (range: {np.min(cc_fraction):.3f} - {np.max(cc_fraction):.3f})"
            )
        else:
            print(f"   FOMP Process {process_id}: all inflows are zero -> zero outflows.")

        # Build composition dictionary — use the actual element name ("TC" or "CC")
        # so callers can look up carbon content by element name consistently.
        composition = {"DM": dm_fraction, _tc_name: cc_fraction}

        # Add WC if available
        if wc_idx is not None:
            wc_fraction = np.divide(
                total_inflow_values[:, wc_idx],
                total_inflow_values[:, material_idx],
                out=np.zeros_like(total_inflow_values[:, wc_idx]),
                where=total_inflow_values[:, material_idx] != 0,
            )
            composition["WC"] = wc_fraction
            if has_inflow:
                print(
                    f"     WC fraction: {_mean_positive(wc_fraction):.3f} (range: {np.min(wc_fraction):.3f} - {np.max(wc_fraction):.3f})"
                )

        mfa_system, proc_pool_data = fomp_model.calculate_fomp(
            mfa_system, {process_id: fomp_params[process_id]}, composition
        )
        fomp_details[process_id] = {
            "stock_labile": proc_pool_data["stock_labile"],
            "stock_recalcitrant": proc_pool_data["stock_recalcitrant"],
            "stock_tc_labile": proc_pool_data["stock_tc_labile"],
            "stock_tc_recalcitrant": proc_pool_data["stock_tc_recalcitrant"],
            "decay_tc_labile": proc_pool_data["decay_tc_labile"],
            "decay_tc_recalcitrant": proc_pool_data["decay_tc_recalcitrant"],
        }

        if any(
            _changed(old_fomp_out_values[f.Name], f.Values, rtol, atol)
            for f in fomp_outflows
        ):
            something_changed = True
    return something_changed, fomp_details


def _calculate_lfg_flows(
    mfa_system, lfg_processes, lfg_params, *, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL
):
    """Calculates all output flows for Landfill Gas (LFG) processes.

    For each LFG process, reads waste inflows from the MFA system and calls
    the LFG engine to calculate CH4, CO2, and leachate output flows.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system object, modified in place.
    lfg_processes : set
        Set of process IDs that are defined as LFG processes.
    lfg_params : dict
        Configuration parameters for all LFG processes.

    Returns
    -------
    bool
        True if any flow values changed, False otherwise.
    """
    if not lfg_processes:
        return False

    something_changed = False
    for process_id in lfg_processes:
        if process_id not in lfg_params:
            continue

        inflows_to_lfg = [
            f for f in mfa_system.FlowDict.values() if f.P_End == process_id
        ]
        # Run whenever the process has inflows (same rule as FOMP): one all-zero
        # inflow must not switch off gas generation from the others. All-zero
        # inflows yield zero outputs (no initial stocks are passed to LFG).
        if not inflows_to_lfg:
            continue

        # Capture current outflow values for change detection
        lfg_outflow_ids = [
            lfg_params[process_id].get("outflow_ch4_id"),
            lfg_params[process_id].get("outflow_co2_id"),
            lfg_params[process_id].get("outflow_leachate_id"),
        ]
        old_values = {
            fid: mfa_system.FlowDict[fid].Values.copy()
            for fid in lfg_outflow_ids
            if fid and fid in mfa_system.FlowDict
        }

        print(f"   LFG Process {process_id}:")
        mfa_system = lfg_model.calculate_lfg(
            mfa_system, {process_id: lfg_params[process_id]}
        )

        # Mark LFG outputs as protected so TC solver skips them
        for fid in lfg_outflow_ids:
            if fid and fid in mfa_system.FlowDict:
                mfa_system.FlowDict[fid]._lfg_protected = True

        # Detect change
        for fid, old_val in old_values.items():
            if fid in mfa_system.FlowDict and _changed(
                old_val, mfa_system.FlowDict[fid].Values, rtol, atol
            ):
                something_changed = True
                break

    return something_changed


def _validate_process_params(mfa_system_setup, config, **param_dicts):
    """Check that process-ID-keyed parameter dicts reference real processes.

    A typo'd process ID would otherwise silently no-op (the process is never
    calculated). Warns by default; raises ValueError when config.SOLVER_STRICT
    is set.
    """
    known_ids = {p.ID for p in mfa_system_setup.ProcessList}
    if not known_ids:
        return

    unknown = []
    for dict_name, params in param_dicts.items():
        if not params:
            continue
        if not isinstance(params, dict):
            raise TypeError(
                f"{dict_name} must be a dict keyed by process ID, "
                f"got {type(params).__name__}"
            )
        for process_id in params:
            if process_id not in known_ids:
                unknown.append(f"{dict_name}[{process_id!r}]")

    if unknown:
        message = (
            f"Parameter entries reference unknown process IDs and will be "
            f"IGNORED: {', '.join(unknown)}. Known process IDs: "
            f"{sorted(known_ids)}."
        )
        if getattr(config, "SOLVER_STRICT", False):
            raise ValueError(message)
        warnings.warn(message, UserWarning, stacklevel=3)


def run_mfa_calculation(
    mfa_system_setup,
    dsm_params,
    fomp_params,
    config,
    flow_tc_map=None,
    process_logic_map=None,
    tc_updates=None,
    flow_updates=None,
    lfg_params=None,
    bom_params=None,
    flow_cap_params=None,
    substitution_params=None,
    *,
    strict_hierarchy=None,
):
    """This function is the iterative solver for the MFA system.



    It repeatedly cycles through all process types (TC-driven, DSM, FOMP)

    in a single integrated loop, allowing dependencies between different

    model types to resolve. The system is considered converged when a full

    pass over all calculations results in no changes to any flow values.



    Parameters

    ----------

    mfa_system_setup : odym.MFAsystem

        A fully configured but unsolved MFA system.

    dsm_params : dict

        Configuration dictionary for DSM processes.

    fomp_params : dict

        Configuration dictionary for FOMP processes.

    config : object

        The configuration object with global settings (e.g., RUN_DSM_CALCULATION).

    flow_tc_map : dict

        A dictionary mapping Flow_IDs to their TC_ID names.

    process_logic_map : dict

        A dictionary mapping Process_IDs to their logic ('Splitter' or 'Transformer').

    tc_updates : dict, optional

        Sampled TC values for a Monte Carlo run. Values may be scalars (applied
        to the full time axis) or dicts with keys ``value``, ``start_year``,
        ``end_year`` for year-windowed dynamic-TC perturbations. Default None.

    flow_updates : dict, optional

        Flow modifications for a Monte Carlo run. Keys are Flow_IDs (e.g.
        ``"F_0_2"``). Each value is a dict with keys:
        ``value`` (float), ``operation`` (``"multiply"``/``"add"``/``"set"``),
        and optional ``start_year``/``end_year`` (int). Only the material
        column (index 0) is modified; element propagation runs as normal.
        Default None.

    strict_hierarchy : bool or None, optional

        Whether children exceeding their parent element on any flow raises
        (True) or only warns (False). None follows ``config.SOLVER_STRICT``.
        The Monte Carlo loop passes False: a raising iteration would be
        dropped from the results, biasing them silently; it records the count
        from ``solver_info["hierarchy_over_flow_years"]`` instead.



    Returns

    -------

    tuple

        A tuple containing:

        - mfa_system (odym.MFAsystem): The solved MFA system with all values calculated.

        - dsm_details (dict): Detailed results from the DSM calculations.

    """
    _validate_process_params(
        mfa_system_setup,
        config,
        dsm_params=dsm_params,
        fomp_params=fomp_params,
        lfg_params=lfg_params,
        bom_params=bom_params,
        flow_cap_params=flow_cap_params,
        substitution_params=substitution_params,
    )

    mfa_system = copy.deepcopy(mfa_system_setup)

    if tc_updates:
        time_items_tc = mfa_system.IndexTable.Classification["Time"].Items
        time_arr_tc = np.array(time_items_tc)
        for param_name, new_value in tc_updates.items():
            if isinstance(new_value, dict):
                # Year-windowed dynamic-TC update. The dict key may carry a ::N
                # suffix so several windows of the same TC can coexist, so the
                # real parameter name comes from tc_id. Multiple ::N entries
                # write into different year masks of the *same* Values array;
                # on overlap, later insertion-order entries win (documented).
                target = new_value.get("tc_id", param_name)
                if target not in mfa_system.ParameterDict:
                    continue
                param_values = mfa_system.ParameterDict[target].Values
                if not isinstance(param_values, np.ndarray):
                    # A window only makes sense on a dynamic (time-series) TC;
                    # a scalar/static TC has no years to mask, so skip it.
                    continue
                val = new_value["value"]
                start_y = new_value.get("start_year")
                end_y = new_value.get("end_year")
                mask = np.ones(len(time_arr_tc), dtype=bool)
                if start_y is not None:
                    mask &= time_arr_tc >= start_y
                if end_y is not None:
                    mask &= time_arr_tc <= end_y
                param_values[mask] = val
            else:
                if param_name not in mfa_system.ParameterDict:
                    continue
                mfa_system.ParameterDict[param_name].Values = new_value

    if flow_updates:
        time_items_f = mfa_system.IndexTable.Classification["Time"].Items
        time_arr_f = np.array(time_items_f)
        for flow_name, upd in flow_updates:
            if flow_name not in mfa_system.FlowDict:
                continue  # pre-flight check in run_mc_simulation() already reported this
            val = upd["value"]
            op = upd.get("operation", "multiply")
            start_y = upd.get("start_year")
            end_y = upd.get("end_year")
            mask = np.ones(len(time_arr_f), dtype=bool)
            if start_y is not None:
                mask &= time_arr_f >= start_y
            if end_y is not None:
                mask &= time_arr_f <= end_y
            flow_vals = mfa_system.FlowDict[flow_name].Values
            n_elem = flow_vals.shape[1]
            if op == "multiply":
                flow_vals[mask, :] *= val
            elif op in ("add", "set"):
                old_mat = flow_vals[mask, 0].copy()
                if op == "add":
                    flow_vals[mask, 0] += val
                else:
                    flow_vals[mask, 0] = val
                if n_elem > 1:
                    ratio = np.where(old_mat > 0, flow_vals[mask, 0] / old_mat, 1.0)
                    for e in range(1, n_elem):
                        flow_vals[mask, e] *= ratio
                    # Years with no material before have no composition to
                    # scale: the elements stayed 0 while material became > 0.
                    rows = np.flatnonzero(mask)[old_mat <= 0]
                    if rows.size:
                        _fill_elements_from_composition(mfa_system, flow_name, rows)

    if lfg_params is None:
        lfg_params = {}
    if bom_params is None:
        bom_params = {}
    if flow_cap_params is None:
        flow_cap_params = {}
    if substitution_params is None:
        substitution_params = {}

    dsm_details = {}
    fomp_details = {}
    dsm_processes = set(dsm_params.keys())
    fomp_processes = set(fomp_params.keys())
    lfg_processes = set(lfg_params.keys())
    bom_processes = set(bom_params.keys())
    flow_cap_processes = set(flow_cap_params.keys())
    substitution_processes = set(substitution_params.keys())

    # Cross-check against process_logic_map so that the Excel Process_Logic
    # column acts as the authoritative switch.  DSM is already filtered at
    # load time (load_dsm_parameters filters by Process_Logic == "DSM");
    # FOMP, LFG, BOM_Assembler, and FlowCap are loaded from their dedicated
    # sheets without that filter, so we apply it here.
    if process_logic_map:
        fomp_processes = {
            pid for pid in fomp_processes if process_logic_map.get(pid) == "FOMP"
        }
        lfg_processes = {
            pid for pid in lfg_processes if process_logic_map.get(pid) == "LFG"
        }
        bom_processes = {
            pid
            for pid in bom_processes
            if process_logic_map.get(pid) == "BOM_Assembler"
        }
        flow_cap_processes = {
            pid for pid in flow_cap_processes if process_logic_map.get(pid) == "FlowCap"
        }
        substitution_processes = {
            pid
            for pid in substitution_processes
            if process_logic_map.get(pid) == "Input_Substitution"
        }

    special_processes = (
        dsm_processes.union(fomp_processes)
        .union(lfg_processes)
        .union(bom_processes)
        .union(flow_cap_processes)
        .union(substitution_processes)
    )

    # Pre-sort flows in topological order so upstream flows are calculated
    # before downstream flows within each pass. This reduces the number of
    # iterations needed for convergence from O(chain_depth) to O(1).
    sorted_flow_names = _topological_sort_flows(mfa_system)
    print(
        f"--> Flow dependency graph sorted ({len(sorted_flow_names)} flows in topological order)."
    )

    # Safeguard against infinite loops. A pass costs ~0.002-0.3 s, and every
    # converging study stops long before the cap, so the cap only matters for
    # strong loops: at rtol 1e-5 the solver needs ~110 passes for a loop gain of
    # 0.95 and ~285 for 0.98 (random-network benchmark). YAML
    # model.solver_max_iterations / Configuration-sheet row "Solver_Max_Iterations".
    max_iterations = int(getattr(config, "SOLVER_MAX_ITERATIONS", DEFAULT_MAX_ITERATIONS))
    # Convergence tolerance (numpy.allclose semantics; defaults are numpy's).
    # YAML model.solver_rtol / solver_atol, Configuration-sheet rows
    # "Solver_Rtol" / "Solver_Atol".
    rtol, atol = _resolve_tolerances(config)
    tol = {"rtol": rtol, "atol": atol}
    convergence_log = []
    converged = False
    stagnated = False
    residual_log = []  # largest change per pass / tolerance (allclose ratio)
    change_log = []  # largest absolute change per pass
    previous_values = _flow_snapshot(mfa_system)

    for i in range(max_iterations):
        pass_changes = []

        # --- 1. TC-driven, DSM, and FOMP flows ---
        tc_changed = _calculate_tc_driven_flows(
            mfa_system,
            special_processes,
            process_logic_map,
            flow_tc_map,
            dsm_processes,
            config,
            sorted_flow_names=sorted_flow_names,
            **tol,
        )
        pass_changes.append(tc_changed)

        dsm_changed = False
        if config.RUN_DSM_CALCULATION:
            dsm_changed, dsm_run_details = _calculate_dsm_flows(
                mfa_system, dsm_processes, dsm_params, i, flow_tc_map,
                process_logic_map=process_logic_map, **tol,
            )
            dsm_details.update(dsm_run_details)
            pass_changes.append(dsm_changed)

        fomp_changed = False
        if config.RUN_FOMP_CALCULATION:
            fomp_changed, fomp_run_details = _calculate_fomp_flows(
                mfa_system, fomp_processes, fomp_params, **tol
            )
            fomp_details.update(fomp_run_details)
            pass_changes.append(fomp_changed)

        lfg_changed = False
        if getattr(config, "RUN_LFG_CALCULATION", True) and lfg_processes:
            lfg_changed = _calculate_lfg_flows(
                mfa_system, lfg_processes, lfg_params, **tol
            )
            pass_changes.append(lfg_changed)

        # --- 2.5. BOM Assembler processes ---
        bom_changed = False
        if bom_processes:
            element_hierarchy = getattr(mfa_system, "_element_hierarchy", None)
            bom_changed = _bom_assembler.calculate_bom_assembly(
                mfa_system, bom_processes, bom_params, element_hierarchy, **tol
            )
            pass_changes.append(bom_changed)

        # --- 2.6. FlowCap processes ---
        flow_cap_changed = False
        if flow_cap_processes:
            flow_cap_changed = _flow_cap.calculate_flow_cap(
                mfa_system, flow_cap_processes, flow_cap_params, **tol
            )
            pass_changes.append(flow_cap_changed)

        # --- 2.7. Input_Substitution processes ---
        substitution_changed = False
        if substitution_processes:
            element_hierarchy = getattr(mfa_system, "_element_hierarchy", None)
            substitution_changed = _input_substitution.calculate_input_substitution(
                mfa_system, substitution_processes, substitution_params, element_hierarchy,
                **tol,
            )
            pass_changes.append(substitution_changed)

        # Record per-iteration diagnostics
        convergence_log.append(
            {
                "iteration": i + 1,
                "tc_changed": bool(tc_changed),
                "dsm_changed": bool(dsm_changed),
                "fomp_changed": bool(fomp_changed),
                "lfg_changed": bool(lfg_changed),
                "bom_changed": bool(bom_changed),
                "flow_cap_changed": bool(flow_cap_changed),
                "substitution_changed": bool(substitution_changed),
                "any_changed": any(pass_changes),
            }
        )

        # Size of this pass's largest change (relative ratio for diagnostics,
        # absolute value for the stagnation test). It does not decide
        # convergence (the per-module flags above do).
        current_values = _flow_snapshot(mfa_system)
        ratio, absolute = _pass_residual(previous_values, current_values, rtol, atol)
        residual_log.append(ratio)
        change_log.append(absolute)
        previous_values = current_values

        # --- Convergence Check ---
        if not any(pass_changes):
            converged = True
            print(f"--> System converged after {i + 1} iterations.")
            break

        # --- Early stop: no progress over STAGNATION_WINDOW passes ---
        # (divergent loops, loop gain >= 1, or an oscillating non-linear logic)
        if (
            i + 1 > STAGNATION_WINDOW
            and change_log[-1] >= change_log[-1 - STAGNATION_WINDOW]
        ):
            stagnated = True
            break

    if not converged:
        if stagnated:
            message = (
                f"System did not converge: the largest change per pass did not "
                f"shrink over {STAGNATION_WINDOW} passes (stopped after {i + 1}). "
                f"A loop without enough outflow (loop gain >= 1) or an oscillating "
                f"FlowCap/BOM/Input_Substitution process is likely. Results are unreliable."
            )
        else:
            message = (
                f"System did not converge after {max_iterations} iterations "
                f"(solver_max_iterations). Strong recycling loops need more passes: "
                f"raise solver_max_iterations. Results are unreliable."
            )
        if getattr(config, "SOLVER_STRICT", False):
            raise RuntimeError(message)
        warnings.warn(message, RuntimeWarning, stacklevel=2)

    solver_info = {
        "iterations": i + 1,
        "converged": converged,
        "max_iterations": max_iterations,
        "max_iterations_hit": not converged and not stagnated,
        "stagnated": stagnated,
        "residual_log": residual_log,
        "change_log": change_log,
        "rtol": rtol,
        "atol": atol,
        "convergence_log": convergence_log,
        "method": "Fixed-point iteration",
        "fomp_details": fomp_details,
    }

    # --- Final balance calculation ---
    mfa_system = calculate_final_balances(
        mfa_system,
        dsm_processes,
        fomp_processes.union(lfg_processes)
        .union(bom_processes)
        .union(flow_cap_processes)
        .union(substitution_processes),
    )

    # ODYM validation after complete calculation
    try:
        mfa_system.Consistency_Check()
        print("✅ Final MFA system validation passed")
    except Exception as e:
        print(f"⚠️ Final validation warning: {e}")

    # Element-hierarchy validation. Consistency_Check() above verifies the mass
    # balance only, and "material" is itself derived as the sum of top-level
    # elements — so it agrees with the model by construction and cannot reveal
    # an intermediate parent that has stopped equalling its own children. That
    # happens when a hand-fitted aggregate (parent-level) TC on a Transformer
    # goes stale against the composition actually reaching the process: every
    # other check still reports success while the parent-level tonnages quietly
    # diverge from the component-level ones.
    try:
        hierarchy_violations = _element_utils.validate_exhaustive_hierarchy(mfa_system)
    except Exception as e:
        hierarchy_violations = {}
        print(f"⚠️ Element-hierarchy validation skipped: {e}")

    if hierarchy_violations:
        detail_lines = []
        for node, deviating in hierarchy_violations.items():
            worst = max(deviating, key=lambda s: abs(s[2] - 100.0))
            detail_lines.append(
                f"  - '{node}': {len(deviating)} flow-year(s) inconsistent; worst "
                f"'{worst[0]}' ({worst[1]}) children = {worst[2]:.2f}% of parent"
            )
        message = (
            "Element-hierarchy inconsistency — a parent element does not equal the sum "
            "of its children on some flows, while matching exactly on others:\n"
            + "\n".join(detail_lines)
            + "\n  Likely cause: an aggregate (parent-level) transfer coefficient fitted "
            "to an inflow composition that has since changed. Recompute it from the "
            "solved composition."
        )
        if getattr(config, "SOLVER_STRICT", False):
            raise RuntimeError(message)
        print(f"⚠️ {message}")
    else:
        print("✅ Element-hierarchy validation passed")

    # Children exceeding their parent, checked on EVERY node. The check above
    # skips partially tracked nodes (DM → {TC}) because "children < parent" is
    # legitimate there — but "children > parent" never is, and it is exactly
    # what independently sampled DM and TC coefficients on one Transformer
    # outflow produce (more carbon than dry matter on a gas flow). Every element
    # still balances on its own, so nothing else catches it.
    try:
        over = _element_utils.find_children_exceeding_parent(mfa_system)
    except Exception as e:
        over = {}
        print(f"⚠️ Children-exceed-parent check skipped: {e}")
    solver_info["hierarchy_over_flow_years"] = sum(len(v) for v in over.values())
    solver_info["hierarchy_over"] = over
    if over:
        detail_lines = []
        for node, rows in over.items():
            worst = max(rows, key=lambda r: r[2] - r[3])
            detail_lines.append(
                f"  - '{node}': {len(rows)} flow-year(s) where its children exceed it; "
                f"worst '{worst[0]}' ({worst[1]}): children {worst[2]:.6g} > {node} "
                f"{worst[3]:.6g}"
            )
        message = (
            "Element-hierarchy violation — child elements carry more mass than their "
            "parent on some flows:\n"
            + "\n".join(detail_lines)
            + "\n  Likely cause: transfer coefficients of one Transformer outflow set or "
            "sampled independently per element (e.g. TC and DM), so the coupling "
            "between them is lost."
        )
        if strict_hierarchy is None:
            strict_hierarchy = bool(getattr(config, "SOLVER_STRICT", False))
        if strict_hierarchy:
            raise RuntimeError(message)
        print(f"⚠️ {message}")

    return mfa_system, dsm_details, solver_info
