"""Config-consistency invariants for the SystemDefiner.

Two things live here:

1. ``iter_flow_pointers(cfg)`` — the single authoritative enumeration of every
   *scalar* flow-ID pointer field in the config schema (FOMP/LFG/FlowCap
   outflows, Input_Substitution's consumed/surplus flows, and the
   DSM_Component sparepart flows). The cascade helpers in ``cascades.py``
   iterate this registry, so a new pointer field added to
   ``config_schema.py`` only needs to be registered once and every rename /
   purge / renumber picks it up. Row-level references (TCs, compositions,
   flow data, BOM flows, scenario/MC names) are handled by the cascades
   directly because their purge semantics is *remove the row*, not *blank the
   field*. ``Input_Substitution.supply_flow_ids`` is a *list*-valued pointer
   (like ``bom_assembly.flows``), so it is handled by explicit loops in
   ``cascades.py`` instead of this scalar-only registry.

2. ``check_config_consistency(cfg)`` — a pure function returning
   ``[{level, message}]`` issues for every invariant a mutation could break
   without producing invalid YAML: dangling or retargeted scenario/MC
   parameter names, stale element keys, TC ownership mismatches, duplicate
   IDs, flow-ID/endpoint drift, orphaned flow data, and hierarchy defects.
   ``health._model_health`` merges these into the overview page, and the test
   suite asserts a clean report after every mutation route.
"""
from __future__ import annotations

import re
from typing import Iterator

from systemdefiner import tc_names
from systemdefiner.models.config_schema import (
    INPUT_SPECIFIC_LOGICS,
    SPLITTERISH_LOGICS,
    ProcessLogic,
    TCConfig,
)

# Flow-ID convention: F_<from>_<to> with an optional _N duplicate-edge suffix.
FLOW_ID_CONVENTION = re.compile(r"F_(\d+)_(\d+)(?:_(\d+))?")

# The TC parameter-name convention lives in tc_names. Re-exported under the old
# name so existing importers keep working, but note it now also matches the
# input-specific form TC_E{n}_{from}_{to}_via{pid} -- the previous pattern was
# anchored without the optional suffix, so every rule built on it went silently
# quiet for those names rather than reporting them.
TC_NAME_CONVENTION = tc_names.TC_NAME

# Scenario/MC year windows are INCLUSIVE at both bounds, and ``None`` means
# open-ended. See system_setup._get_time_indices_for_year_range.
_OPEN_START = -(10**9)
_OPEN_END = 10**9


def _window(start, end) -> tuple[int, int]:
    """Normalise an inclusive ``(start_year, end_year)`` pair for comparison."""
    return (
        _OPEN_START if start is None else int(start),
        _OPEN_END if end is None else int(end),
    )


def _windows_overlap(a, b) -> bool:
    """True when two inclusive year windows share at least one year."""
    return a[0] <= b[1] and b[0] <= a[1]


def _overlap_years(a, b) -> tuple[int, int]:
    """The shared span of two overlapping inclusive windows."""
    return (max(a[0], b[0]), min(a[1], b[1]))


def _fmt_window(w) -> str:
    lo, hi = w
    if lo == _OPEN_START and hi == _OPEN_END:
        return "all years"
    if lo == _OPEN_START:
        return f"…–{hi}"
    if hi == _OPEN_END:
        return f"{lo}–…"
    return f"{lo}" if lo == hi else f"{lo}–{hi}"


def evaluate_tc_at_year(tc, element: str, year: int):
    """The value a transfer coefficient actually takes in ``year``.

    Static TCs are constant. **Dynamic TCs are linearly interpolated between
    their breakpoints** — they do *not* step-hold — and held flat outside the
    first and last breakpoint. This mirrors the loader exactly, which reindexes
    onto the full time vector and calls
    ``Series.interpolate(method="linear", limit_direction="both")``
    (``data_loader.py`` ~line 902).

    Reading a breakpoint value straight out of the config and assuming it holds
    until the next breakpoint is therefore wrong in every intermediate year:
    breakpoints 2030 → 0.3752 and 2035 → 0.3678 realise **0.37076** at 2033,
    not 0.37520.

    Returns ``None`` when the TC carries no value for ``element``.
    """
    if getattr(tc, "tc_type", "static") != "dynamic" or not tc.time_series:
        return tc.values.get(element) if tc.values else None

    pts = sorted(
        (p.year, p.values[element])
        for p in tc.time_series
        if p.values and element in p.values
    )
    if not pts:
        return None
    if year <= pts[0][0]:
        return pts[0][1]  # flat extrapolation (limit_direction="both")
    if year >= pts[-1][0]:
        return pts[-1][1]
    for (y0, v0), (y1, v1) in zip(pts, pts[1:]):
        if y0 <= year <= y1:
            if y1 == y0:
                return v1
            return v0 + (v1 - v0) * (year - y0) / (y1 - y0)
    return pts[-1][1]


def iter_flow_pointers(cfg) -> Iterator[tuple[str, object, str, object]]:
    """Yield ``(label, owner_object, attribute_name, blank_value)`` for every
    scalar flow-ID pointer in the config.

    ``blank_value`` is what a purge writes when the referenced flow vanishes
    (matches the schema defaults: ``""`` except FOMP's optional second outflow,
    which is ``None``).
    """
    for p in cfg.processes:
        if p.fomp:
            yield (f"P{p.id} {p.name}: FOMP outflow", p.fomp, "outflow_id", "")
            yield (
                f"P{p.id} {p.name}: FOMP secondary outflow",
                p.fomp,
                "outflow_id_2",
                None,
            )
        if p.lfg:
            yield (f"P{p.id} {p.name}: LFG CH4 outflow", p.lfg, "outflow_ch4_id", "")
            yield (f"P{p.id} {p.name}: LFG CO2 outflow", p.lfg, "outflow_co2_id", "")
            yield (
                f"P{p.id} {p.name}: LFG leachate outflow",
                p.lfg,
                "outflow_leachate_id",
                "",
            )
        if p.flowcap:
            yield (
                f"P{p.id} {p.name}: FlowCap capped flow",
                p.flowcap,
                "capped_flow_id",
                "",
            )
            yield (
                f"P{p.id} {p.name}: FlowCap overflow flow",
                p.flowcap,
                "overflow_flow_id",
                "",
            )
        if p.input_substitution:
            yield (
                f"P{p.id} {p.name}: Input_Substitution Substitution flow",
                p.input_substitution,
                "consumed_flow_id",
                "",
            )
            yield (
                f"P{p.id} {p.name}: Input_Substitution Overflow",
                p.input_substitution,
                "surplus_flow_id",
                "",
            )
            yield (
                f"P{p.id} {p.name}: Input_Substitution System input",
                p.input_substitution,
                "residual_flow_id",
                "",
            )
        if p.dsm:
            for comp in p.dsm.components:
                yield (
                    f"P{p.id} {p.name}: DSM component '{comp.element}' spare-part outflow",
                    comp,
                    "sparepart_outflow",
                    "",
                )
                yield (
                    f"P{p.id} {p.name}: DSM component '{comp.element}' spare-part inflow",
                    comp,
                    "sparepart_inflow",
                    "",
                )


def input_substitution_residual_flow(cfg, process):
    """The Input_Substitution process's "virgin material still needed" outflow.

    Named via ``residual_flow_id`` when set. Falls back to discovery — the
    sole flow with ``from_process == process.id`` that isn't
    ``consumed_flow_id``/``surplus_flow_id`` — for configs saved before that
    field existed. This is the flow whose ``flow_data`` entry supplies the
    demand target — same mechanism as a plain Input process. Returns
    ``None`` when there isn't exactly one candidate (dangling config;
    ``health.py`` reports it) or when the process has no
    ``consumed_flow_id`` configured yet.
    """
    is_ = getattr(process, "input_substitution", None)
    if not is_ or not is_.consumed_flow_id:
        return None
    if is_.residual_flow_id:
        return next((f for f in cfg.flows if f.id == is_.residual_flow_id), None)
    claimed = {is_.consumed_flow_id, is_.surplus_flow_id}
    candidates = [
        f for f in cfg.flows if f.from_process == process.id and f.id not in claimed
    ]
    return candidates[0] if len(candidates) == 1 else None


def _element_key_sites(cfg) -> Iterator[tuple[str, dict]]:
    """Yield ``(label, element_keyed_dict)`` for every dict whose keys must be
    element names from ``cfg.model.elements``."""
    for tc in cfg.transfer_coefficients:
        if tc.values:
            yield (f"TC (P{tc.process_id}, {tc.flow_id})", tc.values)
        for pt in tc.time_series:
            if pt.values:
                yield (f"Dynamic TC (P{tc.process_id}, {tc.flow_id}, {pt.year})", pt.values)
    for fc in cfg.flow_compositions:
        if fc.values:
            yield (f"Flow composition {fc.flow_id}", fc.values)
    for entry in cfg.bom_assembly:
        for bf in entry.flows:
            if bf.fractions:
                yield (f"BOM P{entry.process_id} flow {bf.flow_id}", bf.fractions)
    for s in cfg.initial_stocks:
        if s.composition:
            yield (f"Initial stock P{s.process_id}", s.composition)
    for p in cfg.processes:
        if p.expected_inflow_composition:
            yield (
                f"P{p.id} {p.name}: expected inflow composition",
                p.expected_inflow_composition,
            )
        if p.dsm:
            for cat in p.dsm.categories:
                if cat.component_lifetimes:
                    yield (
                        f"P{p.id} {p.name}: DSM category '{cat.name}' component lifetimes",
                        cat.component_lifetimes,
                    )


def check_config_consistency(cfg) -> list[dict]:
    """Return ``[{level, message}]`` issues for cross-reference invariants.

    Complements (does not repeat) the checks in ``health._model_health`` —
    the two are merged on the overview page.
    """
    issues: list[dict] = []

    def err(msg):
        issues.append({"level": "error", "message": msg})

    def warn(msg):
        issues.append({"level": "warn", "message": msg})

    flow_by_id = {f.id: f for f in cfg.flows}
    flow_ids = set(flow_by_id)
    elements = list(cfg.model.elements)
    element_set = set(elements)

    # ── Duplicate IDs (reachable via Excel/YAML import) ──────────────────────
    seen: set = set()
    for p in cfg.processes:
        if p.id in seen:
            err(f"Duplicate process ID P{p.id} — downstream data will collide.")
        seen.add(p.id)
    seen = set()
    for f in cfg.flows:
        if f.id in seen:
            err(f"Duplicate flow ID '{f.id}' — downstream data will collide.")
        seen.add(f.id)
    seen = set()
    for e in elements:
        if e in seen:
            err(f"Duplicate element name '{e}'.")
        seen.add(e)

    # ── Flow-ID / endpoint drift + duplicate edges ───────────────────────────
    for f in cfg.flows:
        m = FLOW_ID_CONVENTION.fullmatch(str(f.id))
        if m and (int(m.group(1)) != f.from_process or int(m.group(2)) != f.to_process):
            warn(
                f"Flow '{f.id}' is wired P{f.from_process}→P{f.to_process} but its "
                f"ID names P{int(m.group(1))}→P{int(m.group(2))} — the label disguises "
                f"the real topology (rename the flow or fix the endpoints)."
            )
    # An Input_Substitution process necessarily emits its residual and its
    # consumed flow to the same destination — that parallel edge is the
    # required topology, not a mistake, and neither flow is TC-driven (the
    # module writes both directly), so the derived-TC-name collision below
    # cannot bite them.
    substitution_claimed: set = set()
    for p in cfg.processes:
        sub = getattr(p, "input_substitution", None)
        if sub is None:
            continue
        for attr in ("consumed_flow_id", "surplus_flow_id"):
            fid = getattr(sub, attr, None)
            if fid:
                substitution_claimed.add(str(fid))
    pair_counts: dict[tuple, list] = {}
    for f in cfg.flows:
        if f.id in substitution_claimed:
            continue
        pair_counts.setdefault((f.from_process, f.to_process), []).append(f.id)
    for (fp, tp), fids in pair_counts.items():
        if len(fids) > 1:
            warn(
                f"Multiple flows between P{fp}→P{tp}: {', '.join(fids)} — "
                f"they share the same derived TC parameter names, so only the "
                f"first TC definition takes effect."
            )

    # ── TC ownership + duplicate derived TC names ────────────────────────────
    tc_keys: set = set()
    tc_pairs: dict[tuple, list] = {}
    for tc in cfg.transfer_coefficients:
        fl = flow_by_id.get(tc.flow_id)
        if fl is None:
            err(
                f"TC for P{tc.process_id} references flow '{tc.flow_id}', which "
                f"does not exist."
            )
            continue
        if fl.from_process != tc.process_id:
            err(
                f"TC owned by P{tc.process_id} points at flow '{tc.flow_id}', "
                f"which leaves P{fl.from_process} — a stale entry from a rewired "
                f"flow; it exports under P{fl.from_process}→P{fl.to_process} TC "
                f"names and silently overrides that process's own TCs."
            )
        # An input-specific process carries one row per (inflow, outflow) pair,
        # so the identity of a row includes the inflow it applies to.
        key = (tc.process_id, tc.flow_id, tc.inflow_id)
        if key in tc_keys:
            label = f"P{tc.process_id}, {tc.flow_id}"
            if tc.inflow_id:
                label += f", inflow {tc.inflow_id}"
            err(f"Duplicate TC entry for ({label}).")
        tc_keys.add(key)
        if tc.values or tc.time_series:
            # The exported parameter name carries the inflow's *source process*,
            # so that is what decides whether two rows collide on a name.
            inflow = flow_by_id.get(tc.inflow_id) if tc.inflow_id else None
            via = inflow.from_process if inflow is not None else None
            tc_pairs.setdefault(
                (fl.from_process, fl.to_process, via), []
            ).append(tc.flow_id)
    for (fp, tp, via), fids in tc_pairs.items():
        if len(fids) > 1:
            suffix = f"_via{via:02d}" if via is not None else ""
            via_note = f" for the inflow from P{via}" if via is not None else ""
            err(
                f"TCs on {len(fids)} flows sharing the pair P{fp}→P{tp}"
                f"{via_note} ({', '.join(fids)}) export identical "
                f"TC_E*_{fp:02d}_{tp:02d}{suffix} parameter names — the engine "
                f"keeps only the first value."
            )

    # ── Static TC sums (config-wide; the editor only validates its own save) ─
    for p in cfg.processes:
        if p.tc_config != TCConfig.static:
            continue
        if p.logic not in SPLITTERISH_LOGICS and p.logic not in (
            ProcessLogic.transformer,
            ProcessLogic.transformer_input_specific,
        ):
            continue
        proc_tcs = [
            tc
            for tc in cfg.transfer_coefficients
            if tc.process_id == p.id and tc.values
        ]
        if not proc_tcs:
            continue  # "no TCs defined" is _model_health's warning
        validate_elements = (
            elements[:1] if p.logic in SPLITTERISH_LOGICS else elements[1:]
        )
        # For an input-specific process the invariant holds per inflow row, not
        # across the process: each inflow's coefficients must route all of that
        # inflow. Summing the whole matrix would report ~n_inflows and, worse,
        # a genuinely broken row could hide inside a matrix that happens to
        # total 1.
        rows: dict[str, list] = {}
        for tc in proc_tcs:
            rows.setdefault(tc.inflow_id, []).append(tc)
        for inflow_id, row_tcs in sorted(rows.items()):
            where = f" (inflow {inflow_id})" if inflow_id else ""
            for elem in validate_elements:
                total = sum(tc.values.get(elem, 0.0) for tc in row_tcs)
                if abs(total - 1.0) > 1e-6:
                    warn(
                        f"P{p.id} {p.name}{where}: static TCs for '{elem}' sum to "
                        f"{total:.4f} (must be 1.0) — the model will not conserve "
                        f"mass."
                    )

    # ── Input-specific processes need a row for every inflow ─────────────────
    for p in cfg.processes:
        if p.logic not in INPUT_SPECIFIC_LOGICS:
            continue
        covered = {
            tc.inflow_id
            for tc in cfg.transfer_coefficients
            if tc.process_id == p.id and tc.inflow_id
        }
        has_aggregate = any(
            tc.process_id == p.id and not tc.inflow_id
            for tc in cfg.transfer_coefficients
        )
        for fl in cfg.flows:
            if fl.to_process != p.id or fl.id in covered:
                continue
            if has_aggregate:
                warn(
                    f"P{p.id} {p.name}: inflow '{fl.id}' has no transfer "
                    f"coefficients of its own, so it falls back to this "
                    f"process's aggregate TCs."
                )
            else:
                err(
                    f"P{p.id} {p.name}: inflow '{fl.id}' has no transfer "
                    f"coefficients and there is no aggregate TC to fall back "
                    f"on — everything arriving through it is lost."
                )

    # ── Element keys must exist in the element list ──────────────────────────
    for label, d in _element_key_sites(cfg):
        stale = [k for k in d if k not in element_set]
        if stale:
            err(
                f"{label}: values stored for unknown element(s) "
                f"{', '.join(sorted(stale))} — they are silently ignored by the "
                f"engine (element renamed/removed without updating the data?)."
            )
    for fd in cfg.flow_data:
        if fd.element and fd.element not in element_set:
            err(
                f"Flow data {fd.flow_id}: element '{fd.element}' is not in the "
                f"element list."
            )
    for p in cfg.processes:
        if p.dsm:
            for comp in p.dsm.components:
                if comp.element and comp.element not in element_set:
                    err(
                        f"P{p.id} {p.name}: DSM component element '{comp.element}' "
                        f"is not in the element list."
                    )

    # ── DSM component spare-part flow pointers ───────────────────────────────
    for label, obj, attr, _blank in iter_flow_pointers(cfg):
        if "spare-part" not in label:
            continue  # FOMP/LFG/FlowCap/Input_Substitution pointers are checked in _model_health
        fid = getattr(obj, attr)
        if fid and fid not in flow_ids:
            warn(f"{label} '{fid}' is not a defined flow.")

    # ── flow data / compositions stranded on non-input flows ────────────────
    # Input_Substitution is a drop-in variant of Input: its demand target is a
    # normal flow_data series on its own residual outflow, and its residual /
    # consumed / surplus flows all carry compositions. Treating it as "not an
    # input" would flag every correctly-configured substitution study.
    input_pids = {
        p.id
        for p in cfg.processes
        if p.logic in (ProcessLogic.input, ProcessLogic.input_substitution)
    } | {0}
    for fd in cfg.flow_data:
        fl = flow_by_id.get(fd.flow_id)
        if fl is None:
            err(f"Flow data references flow '{fd.flow_id}', which does not exist.")
        elif fl.from_process not in input_pids:
            warn(
                f"Flow data on '{fd.flow_id}' whose source P{fl.from_process} is "
                f"not an Input process — the values are invisible in the editor "
                f"but still prescribe the flow in the engine."
            )
    for fc in cfg.flow_compositions:
        fl = flow_by_id.get(fc.flow_id)
        if fl is None:
            err(
                f"Flow composition references flow '{fc.flow_id}', which does "
                f"not exist."
            )
        elif fl.from_process not in input_pids:
            warn(
                f"Composition on '{fc.flow_id}' whose source P{fl.from_process} is "
                f"not an Input process — it is invisible in the editor but still "
                f"exported to the engine."
            )

    # ── Scenario / MC parameter names must resolve ───────────────────────────
    from systemdefiner.scenario_params import _build_scenario_params

    known_params = {p["name"] for p in _build_scenario_params(cfg)}

    def _unresolvable(nm):
        """True when a parameter name matches nothing the engine will accept.

        Input-specific TC names (``..._via{pid}``) are not yet emitted by
        _build_scenario_params, so they would all be reported as dangling. They
        are not silently ignored either — the solver refuses them outright (see
        engine/solver._reject_input_specific_tc_updates) — so a separate,
        accurate error covers them below.
        """
        return nm not in known_params and "_via" not in nm

    def _input_specific_tc(nm):
        return nm.startswith("TC_") and "_via" in nm

    for sc in cfg.scenarios:
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if not nm:
                continue
            if _input_specific_tc(nm):
                err(
                    f"Scenario '{sc.name}' modification {i}: '{nm}' is an "
                    f"input-specific transfer coefficient. Perturbing these is "
                    f"not supported yet — the solver will refuse to run rather "
                    f"than renormalise the inflow matrix incorrectly."
                )
            elif _unresolvable(nm):
                err(
                    f"Scenario '{sc.name}' modification {i}: parameter '{nm}' does "
                    f"not match any flow/TC/DSM/FOMP/FlowCap/IS parameter of the "
                    f"current model — it is silently ignored (renumbered or "
                    f"deleted process/flow?)."
                )
    for mp in cfg.mc_parameters:
        nm = (mp.parameter_id or "").strip()
        if not nm:
            continue
        if _input_specific_tc(nm):
            err(
                f"MC parameter '{nm}' is an input-specific transfer coefficient. "
                f"Sampling these is not supported yet — the solver will refuse to "
                f"run rather than renormalise the inflow matrix incorrectly."
            )
        elif _unresolvable(nm):
            err(
                f"MC parameter '{nm}' does not match any flow/TC/DSM/FOMP/FlowCap "
                f"parameter of the current model — it is silently ignored "
                f"(renumbered or deleted process/flow?)."
            )

    # ── R1: overlapping scenario / MC year windows ───────────────────────────
    # Both bounds are inclusive (system_setup._get_time_indices_for_year_range),
    # so adjacent windows written as (2035, 2040) and (2040, 2045) BOTH apply in
    # 2040. For `replace`/`add` that is merely order-dependent; for `multiply`
    # the factors compound — 0.8826 × 0.813 = 0.7176, a −28.2% change where
    # −18.7% was intended.
    def _check_window_overlaps(rows, label):
        """rows: [(display_index, name, operation, window)] for ONE parameter."""
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                (i1, nm, op1, w1), (i2, _, op2, w2) = rows[i], rows[j]
                if not _windows_overlap(w1, w2):
                    continue
                shared = _fmt_window(_overlap_years(w1, w2))
                if "multiply" in (op1, op2):
                    err(
                        f"{label} '{nm}': entries {i1} ({op1}, {_fmt_window(w1)}) "
                        f"and {i2} ({op2}, {_fmt_window(w2)}) overlap in {shared} "
                        f"— year bounds are inclusive, so a 'multiply' applies "
                        f"twice there and the factors compound."
                    )
                else:
                    warn(
                        f"{label} '{nm}': entries {i1} ({op1}, {_fmt_window(w1)}) "
                        f"and {i2} ({op2}, {_fmt_window(w2)}) overlap in {shared} "
                        f"— year bounds are inclusive; the result depends on the "
                        f"order the entries are applied in."
                    )

    for sc in cfg.scenarios:
        by_param: dict[str, list] = {}
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if not nm:
                continue
            by_param.setdefault(nm, []).append(
                (i, nm, mod.operation or "replace", _window(mod.start_year, mod.end_year))
            )
        for nm, rows in by_param.items():
            if len(rows) > 1:
                _check_window_overlaps(rows, f"Scenario '{sc.name}' parameter")

    _mc_by_param: dict[str, list] = {}
    for i, mp in enumerate(cfg.mc_parameters, 1):
        nm = (mp.parameter_id or "").strip()
        if not nm or not mp.enabled:
            continue
        _mc_by_param.setdefault(nm, []).append(
            (i, nm, mp.operation or "set", _window(mp.start_year, mp.end_year))
        )
    for nm, rows in _mc_by_param.items():
        if len(rows) > 1:
            _check_window_overlaps(rows, "MC parameter")

    # ── R7: a parameter driven by both a scenario and Monte Carlo ────────────
    # Composition order is: scenario modifications are baked into the system at
    # setup, then MC draws are applied on top per iteration. So an MC 'set'
    # overwrites the scenario's value outright; 'multiply'/'add' compose with it.
    for sc in cfg.scenarios:
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if not nm:
                continue
            mw = _window(mod.start_year, mod.end_year)
            for j, mp in enumerate(cfg.mc_parameters, 1):
                if not mp.enabled or (mp.parameter_id or "").strip() != nm:
                    continue
                pw = _window(mp.start_year, mp.end_year)
                if not _windows_overlap(mw, pw):
                    continue
                shared = _fmt_window(_overlap_years(mw, pw))
                mc_op = mp.operation or "set"
                if mc_op == "set":
                    # TCs can ONLY be sampled as absolute values — the engine
                    # rejects multiply/add for them, and the MC editor locks the
                    # operation to 'set'. So "use multiply instead" is not
                    # available advice for a TC row; separating the year ranges
                    # (or not sampling a TC the scenario also rewrites) is.
                    remedy = (
                        "Give the two entries non-overlapping year ranges, or "
                        "drop one of them — TCs can only be sampled as absolute "
                        "values, so there is no composing MC operation to switch to."
                        if nm.startswith("TC_")
                        else "Use 'multiply' or 'add' on the MC row so it composes "
                        "with the scenario value, or give the two entries "
                        "non-overlapping year ranges."
                    )
                    err(
                        f"Scenario '{sc.name}' modification {i} and MC parameter "
                        f"{j} both drive '{nm}' in {shared}. Scenario changes are "
                        f"applied first, then MC draws — and MC operation 'set' "
                        f"overwrites, so the scenario modification is silently "
                        f"discarded. {remedy}"
                    )
                else:
                    warn(
                        f"Scenario '{sc.name}' modification {i} and MC parameter "
                        f"{j} both drive '{nm}' in {shared}. Scenario changes are "
                        f"applied first, then the MC '{mc_op}' composes on top of "
                        f"the scenario value (not the baseline value)."
                    )

    # ── R2: scenario TC sets that no longer sum to 1 ─────────────────────────
    # The scenario engine does NOT renormalise transfer coefficients — unlike
    # the baseline path, where data_loader.normalize_dynamic_tcs_by_process does.
    # Changing one TC of a splitter without changing its siblings therefore
    # creates or destroys mass, silently.
    _self_normalising = {ProcessLogic.dsm, ProcessLogic.dsm_component}
    _proc_by_id = {p.id: p for p in cfg.processes}
    _tc_by_proc_flow = {(t.process_id, t.flow_id): t for t in cfg.transfer_coefficients}
    _model_lo, _model_hi = cfg.model.start_year, cfg.model.end_year

    for sc in cfg.scenarios:
        # Group this scenario's TC modifications by the (process, element) set
        # they perturb — that set is what has to keep summing to 1.
        groups: dict[tuple, list] = {}
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            m = TC_NAME_CONVENTION.match(nm)
            if not m:
                continue
            n_elem, from_p = int(m.group(1)), int(m.group(2))
            # `via` joins the key: for an input-specific process the set that
            # must sum to 1 is one inflow's row, not the whole matrix.
            via = m.group(4)
            groups.setdefault((from_p, n_elem, via), []).append((i, nm, mod))

        for (from_p, n_elem, via), mods in groups.items():
            proc = _proc_by_id.get(from_p)
            if proc is None:
                continue
            if proc.logic in _self_normalising:
                # DSM normalises its own outflow TCs (engine/dsm_model.py
                # ~line 548: tc_array / tc_sums), so a set that does not sum to
                # 1 there is not a mass error.
                continue
            if n_elem < 1 or n_elem > len(cfg.model.elements):
                continue
            elem = cfg.model.elements[n_elem - 1]

            siblings = []  # (tc_param_name, tc_entry_or_None)
            for fl in cfg.flows:
                if fl.from_process != from_p:
                    continue
                sib_name = f"TC_E{n_elem}_{fl.from_process:02d}_{fl.to_process:02d}"
                siblings.append((sib_name, _tc_by_proc_flow.get((from_p, fl.id))))
            if len(siblings) < 2:
                continue  # a single outflow carries everything; nothing to split

            # Candidate years: every modification boundary in this group, plus
            # every dynamic breakpoint of the sibling TCs (Behaviour 1 — the
            # untouched siblings ramp between breakpoints, so the sum can drift
            # in between even when it is right at each end).
            years: set = {_model_lo, _model_hi}
            for _i, _nm, mod in mods:
                for y in (mod.start_year, mod.end_year):
                    if y is not None:
                        years.add(int(y))
            for _sib_name, tc in siblings:
                if tc is not None:
                    for pt in tc.time_series:
                        years.add(int(pt.year))
            years = sorted(y for y in years if _model_lo <= y <= _model_hi)

            for year in years:
                total, contributing = 0.0, 0
                for sib_name, tc in siblings:
                    base = evaluate_tc_at_year(tc, elem, year) if tc is not None else None
                    val = base
                    for _i, _nm, mod in mods:
                        if _nm != sib_name:
                            continue
                        lo, hi = _window(mod.start_year, mod.end_year)
                        if not (lo <= year <= hi):
                            continue
                        op = mod.operation or "replace"
                        if op == "replace":
                            val = float(mod.new_value)
                        elif op == "multiply":
                            val = (0.0 if val is None else val) * float(mod.new_value)
                        elif op == "add":
                            val = (0.0 if val is None else val) + float(mod.new_value)
                    if val is not None:
                        total += val
                        contributing += 1
                if contributing < 2:
                    continue
                if abs(total - 1.0) > 1e-6:
                    err(
                        f"Scenario '{sc.name}': P{from_p} "
                        f"{_proc_by_id[from_p].name} outflow TCs for '{elem}' sum "
                        f"to {total:.6f} in {year} (must be 1.0). The scenario "
                        f"engine does not renormalise transfer coefficients — "
                        f"change the sibling TCs too, or mass will be created or "
                        f"destroyed."
                    )
                    break  # one message per group is enough

    # ── R2b: a stochastic lever on a TC that has to sum to 1 ─────────────────
    # R2 above checks the modification's fixed `new_value`, so a scenario that
    # sets 0.7 and 0.3 on a splitter passes — but if either row carries an
    # `uncertainty`, the value actually applied is a fresh draw each iteration
    # and the pair sums to 1 only when the draw happens to land on its mean.
    # Measured on a two-way splitter with a 0.7 +- 0.05 lever: mass balance error
    # reaches 10.5% of throughput, and the solver's own "balance validation
    # passed" line still prints.
    #
    # There is no mass-safe way to express this with lever rows: giving both
    # siblings the same `group` makes them draw the SAME value, which sums to
    # twice it, not to 1. Sampling a split is what background MC parameters are
    # for — `normalize_tc_updates` renormalises those across siblings and
    # propagates a splitter draw to them. Scenario levers get no such treatment,
    # by design (the engine must not silently renormalise author intent).
    for sc in cfg.scenarios:
        for i, mod in enumerate(sc.modifications, 1):
            if getattr(mod, "uncertainty", None) is None:
                continue
            nm = (mod.parameter_name or "").strip()
            m = TC_NAME_CONVENTION.match(nm)
            if not m:
                continue
            from_p = int(m.group(2))
            proc = _proc_by_id.get(from_p)
            if proc is None or proc.logic in _self_normalising:
                continue
            if sum(1 for f in cfg.flows if f.from_process == from_p) < 2:
                continue  # single outflow: nothing to keep summing to 1
            err(
                f"Scenario '{sc.name}' modification {i}: '{nm}' carries an "
                f"uncertainty distribution, but it is one of P{from_p} "
                f"{proc.name}'s outflow TCs, which must sum to 1. Each Monte "
                f"Carlo iteration draws a different value while the sibling TCs "
                f"stay fixed, so the split stops summing to 1 and mass is "
                f"created or destroyed — the fixed values summing to 1 is not "
                f"enough. Put the uncertainty on an MC parameter for this TC "
                f"instead: those are renormalised across siblings. Giving the "
                f"siblings a shared group does not help — they would draw the "
                f"same value, not complementary ones."
            )

    # ── R3: DSM outflows with no TCs are split equally ───────────────────────
    for p in cfg.processes:
        if p.logic not in (ProcessLogic.dsm, ProcessLogic.dsm_component):
            continue
        outflows = [f for f in cfg.flows if f.from_process == p.id]
        if len(outflows) < 2:
            continue
        has_any_tc = any(
            (tc.values or tc.time_series)
            for tc in cfg.transfer_coefficients
            if tc.process_id == p.id
        )
        if not has_any_tc:
            warn(
                f"P{p.id} {p.name}: {len(outflows)} outflows and no transfer "
                f"coefficients on any of them — the DSM engine falls back to an "
                f"EQUAL split ({1.0 / len(outflows):.3f} each). Define TCs if "
                f"that is not what you intend."
            )

    # ── R4: a module DISABLED while processes are configured for it ──────────
    # Deliberately the inverse of "enabled with nothing configured". That
    # direction is unusable as a rule: run_dsm_calculation and
    # run_fomp_calculation both default to True (config_schema.ModelSettings),
    # and after a save round-trip an explicit True is indistinguishable from the
    # default — so "flag on" carries no user intent and the check fires on most
    # models, including clean tutorials.
    #
    # This direction is both quiet and the genuinely dangerous one: the user
    # built DSM/FOMP/LFG processes and the engine skips them, so stock never
    # accumulates and flows route differently — a wrong result, not a no-op.
    for flag, logic, label in (
        ("run_dsm_calculation", (ProcessLogic.dsm, ProcessLogic.dsm_component), "DSM"),
        ("run_fomp_calculation", (ProcessLogic.fomp,), "FOMP"),
        ("run_lfg_calculation", (ProcessLogic.lfg,), "LFG"),
    ):
        # LFG has no ModelSettings field yet; absent means "left at the engine
        # default (on)", so only an explicit False counts as disabled.
        if getattr(cfg.model, flag, True):
            continue
        configured = [p for p in cfg.processes if p.logic in logic]
        if configured:
            names = ", ".join(f"P{p.id} {p.name}" for p in configured)
            warn(
                f"{label} calculation is switched OFF, but {len(configured)} "
                f"process(es) use {' / '.join(l.value for l in logic)} logic "
                f"({names}). The engine will skip them — stock will not "
                f"accumulate and flows will route as if the module were absent."
            )

    # ── Element hierarchy sanity ─────────────────────────────────────────────
    child_parents: dict[str, list] = {}
    hier_members: set = set()
    for rule in cfg.element_hierarchy:
        hier_members.add(rule.parent)
        for child in rule.children:
            hier_members.add(child)
            child_parents.setdefault(child, []).append(rule.parent)
    for member in sorted(hier_members - element_set):
        err(
            f"Element hierarchy references '{member}', which is not in the "
            f"element list."
        )
    for child, parents in sorted(child_parents.items()):
        if len(parents) > 1:
            err(
                f"Element '{child}' has multiple parents in the hierarchy "
                f"({', '.join(sorted(parents))}) — the hierarchy must be a tree."
            )
    # Cycle detection over the child→parent chain
    parent_of = {c: ps[0] for c, ps in child_parents.items()}
    for start in parent_of:
        cur, hops = start, 0
        while cur in parent_of:
            cur = parent_of[cur]
            hops += 1
            if cur == start or hops > len(parent_of):
                err(
                    f"Element hierarchy contains a cycle involving '{start}' — "
                    f"fix the parent/child rows on the Elements page."
                )
                break

    return issues
