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

import mc_validation
from systemdefiner import tc_names
from systemdefiner.models.config_schema import (
    FLOW_ROLE_LOGICS,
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


def computed_flows(cfg) -> dict[str, str]:
    """``{flow_id: reason}`` for every flow the solver recomputes.

    A scenario or MC change on such a flow is overwritten in the first solver
    pass. The config-side twin of what the engine resolves from its module
    dicts (``mc_validation.computed_flow_reasons``).
    """
    components = {
        p.id: {"components": [
            {"sparepart_inflow": c.sparepart_inflow, "sparepart_outflow": c.sparepart_outflow}
            for c in p.dsm.components
        ]}
        for p in cfg.processes
        if p.logic == ProcessLogic.dsm_component and p.dsm
    }
    substitution = {
        p.id: {"consumed_flow_id": p.input_substitution.consumed_flow_id,
               "surplus_flow_id": p.input_substitution.surplus_flow_id}
        for p in cfg.processes
        if p.logic == ProcessLogic.input_substitution and p.input_substitution
    }
    return mc_validation.computed_flow_reasons(
        {f.id: f.from_process for f in cfg.flows},
        {p.id: p.logic.value for p in cfg.processes},
        components, substitution,
    )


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
    """Return ``[{level, message, section, url}]`` issues for cross-reference invariants.

    Complements (does not repeat) the checks in ``health._model_health`` —
    the two are merged on the overview page, grouped by ``section``.
    """
    issues: list[dict] = []
    here = {"section": None, "url": None}
    b = f"/{cfg.name}"

    def at(section, url=None):
        here.update(section=section, url=url)

    def err(msg, url=None):
        issues.append({"level": "error", "message": msg,
                       "section": here["section"], "url": url or here["url"]})

    def warn(msg, url=None):
        issues.append({"level": "warn", "message": msg,
                       "section": here["section"], "url": url or here["url"]})

    flow_by_id = {f.id: f for f in cfg.flows}
    flow_ids = set(flow_by_id)
    elements = list(cfg.model.elements)
    element_set = set(elements)

    # ── Duplicate IDs (reachable via Excel/YAML import) ──────────────────────
    at("processes", f"{b}/processes")
    seen: set = set()
    for p in cfg.processes:
        if p.id in seen:
            err(f"Duplicate process ID P{p.id}; downstream data will collide.")
        seen.add(p.id)
    seen = set()
    at("flows", f"{b}/flows")
    for f in cfg.flows:
        if f.id in seen:
            err(f"Duplicate flow ID '{f.id}'; downstream data will collide.")
        seen.add(f.id)
    seen = set()
    at("general", f"{b}/elements")
    for e in elements:
        if e in seen:
            err(f"Duplicate constituent name '{e}'.")
        seen.add(e)

    # ── Flow-ID / endpoint drift + duplicate edges ───────────────────────────
    at("flows", f"{b}/flows")
    for f in cfg.flows:
        m = FLOW_ID_CONVENTION.fullmatch(str(f.id))
        if m and (int(m.group(1)) != f.from_process or int(m.group(2)) != f.to_process):
            warn(
                f"Flow '{f.id}' is wired P{f.from_process}→P{f.to_process} but its "
                f"ID names P{int(m.group(1))}→P{int(m.group(2))} ; the label disguises "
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
                f"Multiple flows between P{fp}→P{tp}: {', '.join(fids)}; "
                f"they share the same derived TC parameter names, so only the "
                f"first TC definition takes effect."
            )

    # ── TC ownership + duplicate derived TC names ────────────────────────────
    at("processes", f"{b}/tcs")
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
                f"which leaves P{fl.from_process}: a stale entry from a rewired "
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
                f"TC_E*_{fp:02d}_{tp:02d}{suffix} parameter names; the engine "
                f"keeps only the first value."
            )

    # ── Remainder structure: exactly one remainder, none with numbers ───────
    # A process switched to a remainder logic keeps its old TC rows (all
    # ordinary shares), so the editor never saw the missing remainder.
    at("processes", f"{b}/tcs")
    for p in cfg.processes:
        if p.logic not in FLOW_ROLE_LOGICS:
            continue
        outflows = [f.id for f in cfg.flows if f.from_process == p.id]
        if not outflows:
            continue
        rows = {
            tc.flow_id: tc for tc in cfg.transfer_coefficients if tc.process_id == p.id
        }
        remainders = [
            fid for fid in outflows
            if fid in rows and rows[fid].scope == "all" and rows[fid].amount == "remainder"
        ]
        if len(remainders) != 1:
            warn(
                f"P{p.id} {p.name}: {p.logic.value} needs exactly one remainder "
                f"outflow (the one that takes what the others leave), found "
                f"{len(remainders)}. Set the role in the TC editor.",
                f"{b}/tcs/{p.id}",
            )
        for fid in remainders:
            if rows[fid].values or rows[fid].time_series:
                warn(
                    f"P{p.id} {p.name}: remainder flow {fid} also has "
                    f"coefficients; the engine rejects this. Delete them.",
                    f"{b}/tcs/{p.id}",
                )

    # ── Static TC sums (config-wide; the editor only validates its own save) ─
    for p in cfg.processes:
        if p.tc_config != TCConfig.static:
            continue
        if p.logic not in SPLITTERISH_LOGICS and p.logic not in (
            ProcessLogic.transformer,
            ProcessLogic.transformer_input_specific,
            ProcessLogic.transformer_remainder,
        ):
            continue
        proc_tcs = [
            tc
            for tc in cfg.transfer_coefficients
            if tc.process_id == p.id and tc.values
        ]
        if not proc_tcs:
            continue  # "no TCs defined" is _model_health's warning
        if any(
            tc.scope != "all" or tc.amount != "share"
            for tc in cfg.transfer_coefficients
            if tc.process_id == p.id
        ):
            # Flow roles: a remainder flow takes what the shares leave, so the
            # shares must stay ≤ 1 per element, not equal it.
            role_elements = (
                elements[:1] if p.logic in SPLITTERISH_LOGICS else elements[1:]
            )
            for elem in role_elements:
                total = sum(tc.values.get(elem, 0.0) for tc in proc_tcs)
                if total > 1.0 + 1e-9:
                    warn(
                        f"P{p.id} {p.name}: share TCs for '{elem}' sum to "
                        f"{total:.4f}, more than the process receives, so its "
                        f"remainder flow would turn negative."
                    )
            continue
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
                        f"{total:.4f} (must be 1.0); the model will not conserve "
                        f"mass."
                    )

    # ── Input-specific processes need a row for every inflow ─────────────────
    at("processes", f"{b}/tcs")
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
                    f"on, so everything arriving through it is lost."
                )

    # ── Element keys must exist in the element list ──────────────────────────
    for label, d in _element_key_sites(cfg):
        stale = [k for k in d if k not in element_set]
        if label.startswith("Flow composition"):
            at("flows", f"{b}/compositions")
        else:
            at("processes", f"{b}/tcs" if "TC" in label else f"{b}/processes")
        if stale:
            err(
                f"{label}: values stored for unknown constituent(s) "
                f"{', '.join(sorted(stale))}; they are silently ignored by the "
                f"engine (constituent renamed or removed without updating the data?)."
            )
    at("flows", f"{b}/flow_data")
    for fd in cfg.flow_data:
        if fd.element and fd.element not in element_set:
            err(
                f"Flow data {fd.flow_id}: constituent '{fd.element}' is not in the "
                f"constituent list."
            )
    at("processes", f"{b}/processes")
    for p in cfg.processes:
        if p.dsm:
            for comp in p.dsm.components:
                if comp.element and comp.element not in element_set:
                    err(
                        f"P{p.id} {p.name}: DSM component constituent '{comp.element}' "
                        f"is not in the constituent list."
                    )

    # ── DSM component spare-part flow pointers ───────────────────────────────
    at("processes", f"{b}/processes")
    for label, obj, attr, _blank in iter_flow_pointers(cfg):
        if "spare-part" not in label:
            continue  # FOMP/LFG/FlowCap/Input_Substitution pointers are checked in _model_health
        fid = getattr(obj, attr)
        if fid and fid not in flow_ids:
            warn(f"{label} '{fid}' is not a defined flow.")

    # ── flow data / compositions stranded on non-input flows ────────────────
    at("flows", f"{b}/flow_data")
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
                f"not an Input process: the values are invisible in the editor "
                f"but still prescribe the flow in the engine."
            )
    here["url"] = f"{b}/compositions"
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
                f"not an Input process: it is invisible in the editor but still "
                f"exported to the engine."
            )

    # ── Scenario / MC parameter names must resolve ───────────────────────────
    at("scenarios", f"{b}/scenarios")
    from systemdefiner.scenario_params import _build_scenario_params

    known_params = {p["name"] for p in _build_scenario_params(cfg)}

    for sc in cfg.scenarios:
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if nm and nm not in known_params:
                err(
                    f"Scenario '{sc.name}' modification {i}: parameter '{nm}' does "
                    f"not match any flow/TC/DSM/FOMP/FlowCap/IS parameter of the "
                    f"current model, so it is silently ignored (renumbered or "
                    f"deleted process/flow?)."
                )
    for mp in cfg.mc_parameters:
        nm = (mp.parameter_id or "").strip()
        if nm and nm not in known_params:
            err(
                f"MC parameter '{nm}' does not match any flow/TC/DSM/FOMP/FlowCap "
                f"parameter of the current model, so it is silently ignored "
                f"(renumbered or deleted process/flow?)."
            )

    # ── R1: overlapping scenario / MC year windows ───────────────────────────
    at("scenarios", f"{b}/scenarios")
    # Both bounds are inclusive (system_setup._get_time_indices_for_year_range),
    # so adjacent windows written as (2035, 2040) and (2040, 2045) BOTH apply in
    # 2040. For `replace`/`add` that is merely order-dependent; for `multiply`
    # the factors compound — 0.8826 × 0.813 = 0.7176, a −28.2% change where
    # −18.7% was intended.
    def _check_window_overlaps(rows, label, zwei_quellen_erlaubt=False):
        """rows: [(display_index, name, operation, window, group, signature)].

        Two overlapping ``multiply`` entries compound. For scenarios that is
        always an error. For Monte Carlo it is a legitimate modelling pattern —
        a per-flow uncertainty times a factor drawn once for a whole group, as
        in a harvest statistic at +/-5 % times the m3 -> Mg conversion. The
        product is then the intended compound uncertainty, not a duplicate row.
        What stays an error there is what cannot be told apart from a forgotten
        copy: the same group twice, or two entries with an identical
        distribution and identical parameters.
        """
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                (i1, nm, op1, w1, g1, s1), (i2, _, op2, w2, g2, s2) = rows[i], rows[j]
                if not _windows_overlap(w1, w2):
                    continue
                shared = _fmt_window(_overlap_years(w1, w2))
                if "multiply" in (op1, op2):
                    dublette = (g1 is not None and g1 == g2) or s1 == s2
                    if zwei_quellen_erlaubt and not dublette:
                        quellen = " and ".join(
                            f"{idx} ({'group ' + repr(g) if g else 'per entry'})"
                            for idx, g in ((i1, g1), (i2, g2))
                        )
                        warn(
                            f"{label} '{nm}': entries {quellen} overlap in "
                            f"{shared} and their factors compound, which reads as two "
                            f"independent uncertainty sources. If that is not "
                            f"intended, drop one entry or give them "
                            f"non-overlapping year ranges."
                        )
                    else:
                        err(
                            f"{label} '{nm}': entries {i1} ({op1}, "
                            f"{_fmt_window(w1)}) and {i2} ({op2}, "
                            f"{_fmt_window(w2)}) overlap in {shared}; year "
                            f"bounds are inclusive, so a 'multiply' applies "
                            f"twice there and the factors compound."
                        )
                else:
                    warn(
                        f"{label} '{nm}': entries {i1} ({op1}, {_fmt_window(w1)}) "
                        f"and {i2} ({op2}, {_fmt_window(w2)}) overlap in {shared}; "
                        f"year bounds are inclusive, and the result depends on the "
                        f"order the entries are applied in."
                    )

    for sc in cfg.scenarios:
        by_param: dict[str, list] = {}
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if not nm:
                continue
            by_param.setdefault(nm, []).append(
                (i, nm, mod.operation or "replace",
                 _window(mod.start_year, mod.end_year), None, None)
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
            (i, nm, mp.operation or "set", _window(mp.start_year, mp.end_year),
             (getattr(mp, "flow_group", "") or "").strip() or None,
             (mp.distribution, mp.mean, mp.std, mp.min, mp.max, mp.mode))
        )
    for nm, rows in _mc_by_param.items():
        if len(rows) > 1:
            _check_window_overlaps(rows, "MC parameter",
                                   zwei_quellen_erlaubt=True)

    # ── R8: year windows the scenario engine cannot honour ───────────────────
    at("scenarios", f"{b}/scenarios")
    # apply_scenario applies a window only to flows and dynamic TCs. DSM/FOMP
    # constants, initial stocks and static TCs would take the change for every
    # year, so apply_scenario refuses such a row (check_scenario_windows) and
    # the editor says so up front.
    _proc_of = {p.id: p for p in cfg.processes}
    for sc in cfg.scenarios:
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if not nm or (mod.start_year is None and mod.end_year is None):
                continue
            static = False
            m = TC_NAME_CONVENTION.match(nm)
            if m and mc_validation.scenario_parameter_type(nm, mod.parameter_type) == "TC":
                proc = _proc_of.get(int(m.group(2)))
                static = proc is not None and proc.tc_config == TCConfig.static
            issue = mc_validation.scenario_window_issue(
                nm, mod.parameter_type, mod.start_year, mod.end_year, static=static
            )
            if issue:
                err(f"Scenario '{sc.name}' modification {i}: {issue}")

    # ── R9: scenario changes on flows the solver recomputes ──────────────────
    # Only boundary flows keep a value written before the run; every other
    # flow is recomputed from its process's inflows. (MC rows: mc_parameter_issues.)
    at("scenarios", f"{b}/scenarios")
    _computed = computed_flows(cfg)
    for sc in cfg.scenarios:
        for i, mod in enumerate(sc.modifications, 1):
            nm = (mod.parameter_name or "").strip()
            if nm in _computed:
                err(f"Scenario '{sc.name}' modification {i}: '{nm}' "
                    f"{mc_validation.computed_flow_rule(_computed[nm])}")

    # ── R7: a parameter driven by both a scenario and Monte Carlo ────────────
    at("scenarios", f"{b}/scenarios")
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
                        "drop one of them: TCs can only be sampled as absolute "
                        "values, so there is no composing MC operation to switch to."
                        if nm.startswith("TC_")
                        else "Use 'multiply' or 'add' on the MC row so it composes "
                        "with the scenario value, or give the two entries "
                        "non-overlapping year ranges."
                    )
                    err(
                        f"Scenario '{sc.name}' modification {i} and MC parameter "
                        f"{j} both drive '{nm}' in {shared}. Scenario changes are "
                        f"applied first, then MC draws, and MC operation 'set' "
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
    at("scenarios", f"{b}/scenarios")
    # The scenario engine does NOT renormalise transfer coefficients — unlike
    # the baseline path, where data_loader.normalize_dynamic_tcs_by_process does.
    # Changing one TC of a splitter without changing its siblings therefore
    # creates or destroys mass, silently.
    # Remainder logics are not renormalised, and need no sum of 1: the remainder
    # flow follows every change of a share (that is what they are for).
    _self_normalising = {
        ProcessLogic.dsm, ProcessLogic.dsm_component, *FLOW_ROLE_LOGICS,
    }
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
                        f"engine does not renormalise transfer coefficients; "
                        f"change the sibling TCs too, or mass will be created or "
                        f"destroyed."
                    )
                    break  # one message per group is enough

    # ── R2b: a stochastic lever on a TC that has to sum to 1 ─────────────────
    at("scenarios", f"{b}/scenarios")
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
                f"created or destroyed. The fixed values summing to 1 is not "
                f"enough. Put the uncertainty on an MC parameter for this TC "
                f"instead: those are renormalised across siblings. Giving the "
                f"siblings a shared group does not help: they would draw the "
                f"same value, not complementary ones."
            )

    # ── R3: DSM outflows with no TCs are split equally ───────────────────────
    at("processes", f"{b}/tcs")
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
                f"coefficients on any of them, so the DSM engine falls back to an "
                f"EQUAL split ({1.0 / len(outflows):.3f} each). Define TCs if "
                f"that is not what you intend."
            )

    # ── R4: a module DISABLED while processes are configured for it ──────────
    at("calculation", f"{b}/calculation")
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
        if getattr(cfg.model, flag, True):
            continue
        configured = [p for p in cfg.processes if p.logic in logic]
        if configured:
            names = ", ".join(f"P{p.id} {p.name}" for p in configured)
            warn(
                f"{label} calculation is switched OFF, but {len(configured)} "
                f"process(es) use {' / '.join(l.value for l in logic)} logic "
                f"({names}). The engine will skip them: stock will not "
                f"accumulate and flows will route as if the module were absent."
            )

    # ── Element hierarchy sanity ─────────────────────────────────────────────
    at("general", f"{b}/elements")
    child_parents: dict[str, list] = {}
    hier_members: set = set()
    for rule in cfg.element_hierarchy:
        hier_members.add(rule.parent)
        for child in rule.children:
            hier_members.add(child)
            child_parents.setdefault(child, []).append(rule.parent)
    for member in sorted(hier_members - element_set):
        err(
            f"Constituent hierarchy references '{member}', which is not in the "
            f"constituent list."
        )
    for child, parents in sorted(child_parents.items()):
        if len(parents) > 1:
            err(
                f"Constituent '{child}' has multiple parents in the hierarchy "
                f"({', '.join(sorted(parents))}); the hierarchy must be a tree."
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
                    f"Constituent hierarchy contains a cycle involving '{start}'; "
                    f"fix the parent/child rows on the Constituents page."
                )
                break

    # ── Silent defects that pass every mass balance ──────────────────────────
    for section, url, found in (
        ("processes", f"{b}/tcs", transformer_ratio_issues(cfg)),
        ("scenarios", f"{b}/mc_parameters", mc_parameter_issues(cfg)),
    ):
        for issue in found:
            issue.setdefault("section", section)
            issue.setdefault("url", url)
            issues.append(issue)

    return issues


# ── Transformer child/parent ratio ───────────────────────────────────────────
#: A child element may carry at most all of its parent (C ≤ DM). Above this
#: fraction an outflow is flagged as "almost pure child"; above 1.0 it carries
#: more child than parent, which is physically impossible.
RATIO_WARN = 0.95
RATIO_ERROR = 1.0
_RATIO_TOL = 1e-9

#: Logics whose outflows inherit the inflow's element composition unchanged
#: (at most mixed across inflows). A Transformer changes it; FOMP/LFG/BOM/
#: Input_Substitution outflows are unknown unless given explicitly.
_COMPOSITION_PRESERVING = SPLITTERISH_LOGICS | {
    ProcessLogic.pass_through,
    ProcessLogic.flowcap,
    ProcessLogic.output,
}
_TRANSFORMERS = (
    ProcessLogic.transformer,
    ProcessLogic.transformer_input_specific,
    ProcessLogic.transformer_remainder,
)


def _tc_ratio_range(tc, child, parent, years):
    """``(min, max, worst_year)`` of TC_child / TC_parent over ``years``.

    Returns ``None`` when either coefficient is missing. A zero parent with a
    non-zero child is an infinite ratio (the child leaves without its parent).
    """
    vals = []
    for y in years:
        c = evaluate_tc_at_year(tc, child, y)
        p = evaluate_tc_at_year(tc, parent, y)
        if c is None or p is None:
            return None
        if p <= 0:
            vals.append((0.0 if c <= 0 else float("inf"), y))
        else:
            vals.append((c / p, y))
    if not vals:
        return None
    lo = min(v for v, _ in vals)
    hi, worst = max(vals, key=lambda t: t[0])
    return lo, hi, worst


def _tc_years(cfg, tc) -> list[int]:
    """Years at which a (piecewise-linear) TC ratio can reach its extremes.

    The ratio of two linear pieces is monotone on each piece, so its extremes
    sit at breakpoints (values are held flat outside them).
    """
    years = {cfg.model.start_year}
    if tc is not None and getattr(tc, "tc_type", "static") == "dynamic":
        years.update(int(pt.year) for pt in tc.time_series)
    return sorted(years)


def transformer_ratio_issues(cfg) -> list[dict]:
    """Implied child/parent ratio on every Transformer outflow.

    Every element column of a Transformer can sum to 1 while an outflow still
    carries more of a child than of its parent: the outflow's ratio is
    ``φ_in^e · TC_e / TC_p(e)`` (``φ`` = parent-relative composition of the
    inflow). ``JIE_Wheat_Straw_AD`` P9 pyrolysis gas sits at C/DM 0.99987 —
    right by luck of its inflow (C/DM 0.45); a feedstock at 0.486 gives 1.08.

    The inflow composition comes from the study itself: a Transformer's
    declared expected inflow composition if it has one, else explicit flow
    compositions, carried unchanged through splitter-like processes and
    transformed through upstream Transformers. With several inflows the
    mixture's ratio lies between theirs, so the check uses the highest (worst
    case); with dynamic TCs it checks every breakpoint year. Pairs whose parent
    is the root element are skipped (material is re-derived from its children).
    Warns above 0.95 when the Transformer concentrates the child (a pure-carbon
    stream passing through unchanged is not a defect), errors above 1.0.
    Outflows whose inflow composition cannot be derived are not checked.
    """
    issues: list[dict] = []
    elements = list(cfg.model.elements)
    if not elements:
        return issues
    root = elements[0]
    parent_of: dict[str, str] = {}
    for rule in cfg.element_hierarchy:
        for child in rule.children:
            parent_of.setdefault(child, rule.parent)
    pairs = [
        (c, p) for c, p in parent_of.items()
        if p != root and c in elements and p in elements
    ]
    if not pairs:
        return issues

    proc_by_id = {p.id: p for p in cfg.processes}
    flow_by_id = {f.id: f for f in cfg.flows}
    inflows: dict[int, list] = {}
    outflows: dict[int, list] = {}
    for f in cfg.flows:
        inflows.setdefault(f.to_process, []).append(f)
        outflows.setdefault(f.from_process, []).append(f)
    tcs_by = {}
    for tc in cfg.transfer_coefficients:
        tcs_by[(tc.process_id, tc.flow_id, tc.inflow_id or "")] = tc

    # Parent-relative composition per flow and child: a (lo, hi) interval.
    comp: dict[str, dict[str, tuple]] = {}
    explicit = set()
    for fc in cfg.flow_compositions:
        if fc.flow_id in flow_by_id:
            comp[fc.flow_id] = {
                c: (float(fc.values[c]),) * 2 for c, _p in pairs if c in fc.values
            }
            explicit.add(fc.flow_id)

    def _inflow_interval(pid, child, only=None):
        # A declared feedstock composition (TC editor, "expected inflow
        # composition") is taken as it is: it is the study's own statement of
        # what enters, where the inflows alone give only a worst-case mix.
        declared = getattr(proc_by_id.get(pid), "expected_inflow_composition", None) or {}
        if child in declared:
            return (float(declared[child]),) * 2
        ivs = []
        for f in inflows.get(pid, []):
            if only is not None and f.id not in only:
                continue
            iv = comp.get(f.id, {}).get(child)
            if iv is None:
                return None  # one unknown inflow makes the mixture unknown
            ivs.append(iv)
        if not ivs:
            return None
        return (min(i[0] for i in ivs), max(i[1] for i in ivs))

    def _row_tc(pid, fid, inflow_id):
        tc = tcs_by.get((pid, fid, inflow_id))
        if tc is None and inflow_id:
            tc = tcs_by.get((pid, fid, ""))  # aggregate fallback
        return tc

    def _rows(proc):
        if proc.logic == ProcessLogic.transformer_input_specific:
            return [f.id for f in inflows.get(proc.id, [])]
        return [""]

    def _transformed(proc, fid, child, parent):
        """Per inflow row: ``(implied_hi, phi_in_hi, worst_year, row, implied_lo,
        phi_in_lo, ratio_hi)`` for one outflow."""
        out = []
        for row in _rows(proc):
            tc = _row_tc(proc.id, fid, row)
            if tc is None:
                return None
            rr = _tc_ratio_range(tc, child, parent, _tc_years(cfg, tc))
            src = _inflow_interval(proc.id, child, {row} if row else None)
            if rr is None or src is None:
                return None
            hi = src[1] * rr[1] if src[1] > 0 else 0.0
            lo = src[0] * rr[0] if src[0] > 0 else 0.0
            out.append((hi, src[1], rr[2], row, lo, src[0], rr[1]))
        return out

    # Propagate downstream. Each sweep resolves at least one more hop of an
    # acyclic chain; a loop simply stays unknown.
    for _ in range(len(cfg.processes) + 1):
        changed = False
        for pid, outs in outflows.items():
            proc = proc_by_id.get(pid)
            if proc is None:
                continue
            for f in outs:
                if f.id in explicit:
                    continue
                new: dict[str, tuple] = {}
                for child, parent in pairs:
                    iv = None
                    if proc.logic in _COMPOSITION_PRESERVING:
                        iv = _inflow_interval(pid, child)
                    elif proc.logic in _TRANSFORMERS:
                        parts = _transformed(proc, f.id, child, parent)
                        if parts and all(p[0] != float("inf") for p in parts):
                            iv = (min(p[4] for p in parts), max(p[0] for p in parts))
                    if iv is not None:
                        new[child] = iv
                if new and comp.get(f.id) != new:
                    comp[f.id] = new
                    changed = True
        if not changed:
            break

    # Check every Transformer outflow.
    for proc in cfg.processes:
        if proc.logic not in _TRANSFORMERS:
            continue
        for f in outflows.get(proc.id, []):
            for child, parent in pairs:
                parts = _transformed(proc, f.id, child, parent)
                if not parts:
                    continue
                implied, phi_in, year, row, _lo, phi_lo, r_hi = max(
                    parts, key=lambda p: p[0]
                )
                # With several inflows the mixture's ratio lies between theirs;
                # `definite` is the outflow ratio at the LEAST child-rich
                # inflow, i.e. what is exceeded whatever the mix.
                definite = phi_lo * r_hi if phi_lo > 0 else 0.0
                tc = _row_tc(proc.id, f.id, row)
                dynamic = getattr(tc, "tc_type", "static") == "dynamic"
                where = f" (inflow {row})" if row else ""
                when = f" in {year}" if dynamic else ""
                shown = "∞" if implied == float("inf") else f"{implied:.5f}"
                mixed = phi_lo < phi_in - _RATIO_TOL
                phi_s = f"{phi_lo:.4f}–{phi_in:.4f}" if mixed else f"{phi_in:.4f}"
                base = (
                    f"P{proc.id} {proc.name}: outflow {f.id}{where} carries "
                    f"{child}/{parent} {'up to ' if mixed else '= '}{shown}{when} "
                    f"(inflow {child}/{parent} {phi_s} × TC_{child}/TC_{parent})"
                )
                if definite > RATIO_ERROR + _RATIO_TOL:
                    issues.append({"level": "error", "message": (
                        f"{base}: more {child} than {parent}, which is physically "
                        f"impossible. Every TC column still sums to 1, so the mass "
                        f"balance does not catch it: fix the {parent} allocation "
                        f"across this process's outflows."
                    )})
                elif implied > RATIO_ERROR + _RATIO_TOL:
                    issues.append({"level": "warn", "message": (
                        f"{base}: above 1.0 (more {child} than {parent}) unless "
                        f"the inflows mix towards the {child}-poorer end. The mix "
                        f"depends on the flow magnitudes, so check the solved "
                        f"flow; better, fix the {parent} allocation across this "
                        f"process's outflows."
                    )})
                elif implied > RATIO_WARN and implied > phi_in + _RATIO_TOL:
                    issues.append({"level": "warn", "message": (
                        f"{base}: the outflow is almost pure {child}. It stays "
                        f"within the bound only because of this inflow's "
                        f"composition; a slightly {child}-richer feedstock would "
                        f"push it above 1.0. Check the {parent} allocation across "
                        f"the outflows."
                    )})
    return issues


# ── Monte Carlo rows (shared rules: mc_validation) ───────────────────────────

_FOMP_FIELDS = {
    "Inflow_fraction_f (Labile pool)": "f_labile",
    "decay_k1 (Labile pool)": "k_labile",
    "decay_k2 (Recalcitrant pool)": "k_recalcitrant",
}
_DSM_FIELDS = {
    "DSM_Lifetime_Mean": "lifetime_mean",
    "DSM_Lifetime_StdDev": "lifetime_std",
    "DSM_Lifetime_Shape": "lifetime_shape",
    "DSM_Lifetime_Scale": "lifetime_scale",
    "DSM_Inflow_Split": "inflow_split",
}
_DSM_NAME = re.compile(r"^P(\d+)_(DSM_\w+?)_Cat_(\d+)$")


def _mc_baseline(cfg, name: str):
    """``(resolvable, value)`` — the config's deterministic value of an MC parameter.

    ``resolvable`` is False when this side cannot tell (flows, DSM output
    splits, unknown names): the rules that need a baseline are then skipped
    rather than guessed. ``value`` is None for a dynamic TC or an empty field.
    Mirrors ``engine.mc_simulation._engine_baseline`` on the config side.
    """
    kind = mc_validation.classify_parameter(name)
    procs = {p.id: p for p in cfg.processes}
    if kind == "tc":
        parsed = tc_names.parse(name)
        if parsed is None or not (1 <= parsed.element_index <= len(cfg.model.elements)):
            return False, None
        elem = cfg.model.elements[parsed.element_index - 1]
        flows = {f.id: f for f in cfg.flows}
        for tc in cfg.transfer_coefficients:
            fl = flows.get(tc.flow_id)
            if tc.process_id != parsed.from_process or fl is None:
                continue
            if fl.to_process != parsed.to_process:
                continue
            inflow = flows.get(tc.inflow_id) if tc.inflow_id else None
            via = inflow.from_process if inflow is not None else None
            if via != parsed.via:
                continue
            if getattr(tc, "tc_type", "static") == "dynamic":
                return True, None
            return True, tc.values.get(elem)
        return False, None
    if kind == "dsm":
        m = _DSM_NAME.match(name)
        if not m or m.group(2) not in _DSM_FIELDS:
            return False, None
        proc = procs.get(int(m.group(1)))
        cat = int(m.group(3)) - 1
        if proc is None or not proc.dsm or not (0 <= cat < len(proc.dsm.categories)):
            return True, None
        return True, getattr(proc.dsm.categories[cat], _DSM_FIELDS[m.group(2)])
    if kind == "fomp":
        try:
            pid = int(name[1:].split("_")[0])
        except ValueError:
            return False, None
        field = _FOMP_FIELDS.get(name.split("_", 1)[1])
        if field is None:
            return False, None
        proc = procs.get(pid)
        if proc is None or not proc.fomp:
            return True, None
        return True, getattr(proc.fomp, field)
    return False, None


def _mc_target_context(cfg) -> dict:
    """What the MC target rules need from the config, resolved once."""
    return {
        "computed": computed_flows(cfg),
        "procs": {p.id: p for p in cfg.processes},
        "flows": {f.id: f for f in cfg.flows},
        "content": {f"{e}_{f.id}" for e in cfg.model.elements for f in cfg.flows},
        "caps": {
            p.flowcap.cap_tc_id or f"TC_Cap_{p.id:02d}"
            for p in cfg.processes
            if p.logic == ProcessLogic.flowcap and p.flowcap
        },
    }


def _mc_target_issue(cfg, ctx, key: str, defn: dict):
    """Engine-side ``_target_issues`` on the config: a row that is never applied."""
    real = mc_validation.base_name(key, defn)
    kind = mc_validation.classify_parameter(real)
    procs = ctx["procs"]
    if kind == "flow":
        reason = ctx["computed"].get(real)
        if reason:
            return mc_validation.MCIssue(
                "error", real, "", None, mc_validation.computed_flow_rule(reason))
        return None
    if kind == "tc":
        parsed = tc_names.parse(real)
        proc = procs.get(parsed.from_process) if parsed else None
        if proc is None:
            return None  # unknown TC: reported by the TC checks
        dynamic = proc.tc_config == TCConfig.dynamic
        elem = (cfg.model.elements[parsed.element_index - 1]
                if 1 <= parsed.element_index <= len(cfg.model.elements) else None)
        values = set()
        for tc in cfg.transfer_coefficients:
            fl = ctx["flows"].get(tc.flow_id)
            if tc.process_id != proc.id or fl is None or fl.to_process != parsed.to_process:
                continue
            inflow = ctx["flows"].get(tc.inflow_id) if tc.inflow_id else None
            if (inflow.from_process if inflow is not None else None) != parsed.via:
                continue
            for pt in tc.time_series or []:
                if elem in (pt.values or {}):
                    values.add(pt.values[elem])
        return mc_validation.tc_time_issue(key, defn, dynamic=dynamic, varies=len(values) > 1)
    if kind == "dsm":
        parsed = mc_validation.parse_dsm_parameter(real)
        proc = procs.get(parsed[0]) if parsed else None
        is_dsm = (proc is not None and proc.dsm is not None
                  and proc.logic in (ProcessLogic.dsm, ProcessLogic.dsm_component))
        cats = proc.dsm.categories if is_dsm else []
        cat = cats[parsed[2] - 1] if is_dsm and 1 <= parsed[2] <= len(cats) else None
        return mc_validation.dsm_target_issue(
            real, is_dsm_process=is_dsm, n_categories=len(cats) or 1,
            lifetime_type=cat.lifetime_type if cat is not None else None,
            has_shape_scale=cat is not None and cat.lifetime_shape is not None
            and cat.lifetime_scale is not None,
        )
    if kind == "fomp":
        try:
            proc = procs.get(int(real[1:].split("_")[0]))
        except ValueError:
            proc = None
        return mc_validation.fomp_target_issue(
            real, is_fomp_process=proc is not None and proc.logic == ProcessLogic.fomp
            and proc.fomp is not None)
    if real in ctx["content"]:
        return mc_validation.content_fraction_issue(real)
    if mc_validation.scenario_parameter_type(real) == "IS":
        return mc_validation.initial_stock_issue(real)
    if real not in ctx["caps"]:
        return mc_validation.unknown_name_issue(real)
    return None


def mc_parameter_issues(cfg) -> list[dict]:
    """The MC row rules of ``mc_validation``, applied to the config.

    The same rules the engine enforces at load time — reversed ranges, bad
    triangular/normal/lognormal parameters, unknown distributions, sampled
    recalcitrant fractions, 'multiply' without a baseline, a ``set`` band that
    excludes the model's own value, partial TC-group coverage — so the user
    sees them here instead of as a failed run. Disabled rows are skipped: the
    engine ignores them.
    """
    rows: dict[str, dict] = {}
    found: list = []
    seen: dict[str, int] = {}
    target_ctx = _mc_target_context(cfg)
    for mp in cfg.mc_parameters:
        pid = (mp.parameter_id or "").strip()
        if not pid or not mp.enabled:
            continue
        defn = {
            "distribution": mp.distribution,
            "mean": mp.mean, "std": mp.std, "min": mp.min, "max": mp.max,
            "mode": mp.mode, "operation": mp.operation,
            "start_year": mp.start_year, "end_year": mp.end_year,
            "flow_group": mp.flow_group,
        }
        defn = {k: v for k, v in defn.items() if v not in (None, "")}
        n = seen.get(pid, 0)
        seen[pid] = n + 1
        key = pid if n == 0 else f"{pid}::{n}"
        defn["tc_id" if pid.startswith("TC_") else "flow_id"] = pid
        rows[key] = defn

        found.extend(mc_validation.row_issues(key, defn))
        iss = _mc_target_issue(cfg, target_ctx, key, defn)
        if iss is not None and (n == 0 or iss.field):  # one per name, per window for TCs
            found.append(iss)
        resolvable, baseline = _mc_baseline(cfg, pid)
        if resolvable:
            iss = mc_validation.multiply_baseline_issue(
                key, defn, baseline is not None and baseline != 0
            )
            if iss is not None:
                found.append(iss)
        iss = mc_validation.baseline_band_issue(key, defn, baseline)
        if iss is not None:
            found.append(iss)

    found.extend(mc_validation.flow_group_issues(rows))
    outflows: dict[int, list] = {}
    for f in cfg.flows:
        outflows.setdefault(f.from_process, []).append((f.id, f.to_process))
    found.extend(mc_validation.tc_coverage_issues(
        [(k, d) for k, d in rows.items() if k.startswith("TC_")],
        outflows,
        skip_processes={
            p.id for p in cfg.processes
            if p.logic in (ProcessLogic.dsm, ProcessLogic.dsm_component)
        } | {  # flow roles: a remainder flow absorbs the drawn shares
            t.process_id for t in cfg.transfer_coefficients
            if t.scope != "all" or t.amount != "share"
        },
        process_names={p.id: p.name for p in cfg.processes},
    ))
    from systemdefiner.sensitivity_groups import sensitivity_issues

    return [{"level": i.level, "message": i.message} for i in found] + sensitivity_issues(cfg)
