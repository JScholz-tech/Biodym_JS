"""Transfer-coefficient editor routes.

Moved verbatim from ``main.py``.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from systemdefiner import storage
from systemdefiner.deps import _ctx, templates
from systemdefiner.models.config_schema import (
    FLOW_ROLE_LOGICS,
    INPUT_SPECIFIC_LOGICS,
    SPLITTER_ROLE_LOGICS,
    SPLITTERISH_LOGICS,
    TC_ELIGIBLE_LOGICS,
    DynamicTCPoint,
    ProcessLogic,
    TCConfig,
    TransferCoefficient,
)
from systemdefiner.routers.elements import _rules_to_paths

router = APIRouter()


#: Processes this editor can actually edit.
#:
#: The input-specific logics use TCs, but as an inflow x outflow matrix that this
#: editor cannot render — it lays out one column per outflow and nothing else. It
#: therefore excludes them deliberately: showing the page would let a save
#: collapse the matrix to a single aggregate row and destroy the per-inflow data.
#: They are authored in config.yaml until the matrix editor exists, at which
#: point this becomes plain TC_ELIGIBLE_LOGICS.
#: The Transformer family: a coefficient per element, rather than one for
#: material with the composition carried along.
_TRANSFORMER_LOGICS = frozenset(
    {
        ProcessLogic.transformer,
        ProcessLogic.transformer_input_specific,
        ProcessLogic.transformer_remainder,
    }
)


def _tc_field(flow_id: str, via_pid, elem: str) -> str:
    """Form field name for one cell of the TC table.

    ``via_pid`` is None for an ordinary process, whose names stay exactly as
    they were. The double underscore around a purely numeric ``via`` keeps a
    flow ID that itself ends in ``_via3`` from aliasing another cell.

    These names are only ever *generated* here and read back with an exact
    ``form.get`` against the same server-known flow IDs -- never parsed. That
    is what keeps the editor immune to the row-index bug class (see
    memory/systemdefiner_index_gap_bug.md).
    """
    if via_pid is None:
        return f"tc_{flow_id}_{elem}"
    return f"tc_{flow_id}__via{via_pid}__{elem}"


def _tc_refs_field(flow_id: str, via_pid) -> str:
    """Form field name for one cell's reference multiselect."""
    if via_pid is None:
        return f"refs_{flow_id}"
    return f"refs_{flow_id}__via{via_pid}"


#: Flow-role choices of the static editor: label key -> (scope, amount).
#: See engine/flow_roles.py. Transformer only, aggregate (not input-specific).
ROLE_CHOICES = {
    "normal": ("all", "share"),
    "pure_share": ("pure", "share"),
    "pure_remainder": ("pure", "remainder"),
    "remainder": ("all", "remainder"),
}
ROLE_LABELS = {
    "normal": "Share (normal)",
    "pure_share": "Pure + share",
    "pure_remainder": "Pure + remainder",
    "remainder": "Remainder",
}


def _role_field(flow_id: str) -> str:
    return f"role_{flow_id}"


def _pure_field(flow_id: str) -> str:
    return f"pure_{flow_id}"


def _role_key(tc) -> str:
    """The editor's role choice for a stored TC row (None -> normal)."""
    if tc is None:
        return "normal"
    for key, (scope, amount) in ROLE_CHOICES.items():
        if (tc.scope, tc.amount) == (scope, amount):
            return key
    return "normal"


def _roles_supported(process) -> bool:
    return process.logic in FLOW_ROLE_LOGICS


def _role_labels(process) -> dict:
    """Role choices offered for a process: a splitter has no pure flows."""
    if process.logic in SPLITTER_ROLE_LOGICS:
        return {k: ROLE_LABELS[k] for k in ("normal", "remainder")}
    return ROLE_LABELS


def _dyn_role_context(process, outgoing_flows, tcs_by_flow) -> dict:
    """Role context of the dynamic editor: a role is per flow, not per year."""
    return dict(
        roles_supported=_roles_supported(process),
        role_labels=_role_labels(process),
        splitter_roles=process.logic in SPLITTER_ROLE_LOGICS,
        role_field=_role_field,
        pure_field=_pure_field,
        flow_roles={
            f.id: {
                "role": _role_key(tcs_by_flow.get(f.id)),
                "pure": ", ".join(getattr(tcs_by_flow.get(f.id), "pure_elements", []) or []),
            }
            for f in outgoing_flows
        },
    )


def _hierarchy_dict(cfg) -> dict:
    """``{id: {"name", "parent"}}`` — the engine's hierarchy shape, from the rules."""
    out = {0: {"name": "material", "parent": None}}
    for rule in cfg.element_hierarchy:
        for child in rule.children:
            out[len(out)] = {"name": child, "parent": rule.parent}
    return out


def _tc_groups(cfg, process, pid):
    """The row groups the TC table is built from.

    An ordinary process has exactly one group: its coefficients are per outflow.
    An input-specific process has one group per *inflow* -- that is the whole
    difference, and expressing it this way means both share one code path
    rather than the editor growing a second mode.

    Each group's coefficients must sum to 1 independently, which is why the
    sum badge is per group rather than per column.
    """
    if process.logic not in INPUT_SPECIFIC_LOGICS:
        return [{"via_id": "", "via_pid": None, "via_label": "", "via_name": ""}]
    groups = []
    for inflow in cfg.flows:
        if inflow.to_process != pid:
            continue
        groups.append(
            {
                "via_id": inflow.id,
                "via_pid": inflow.from_process,
                "via_label": f"P{inflow.from_process} \u2192 {inflow.id}",
                "via_name": inflow.name,
            }
        )
    return groups


def _tc_rows(cfg, process, pid, outgoing_flows):
    """Build the editor's groups with their current values filled in."""
    existing = {
        (tc.flow_id, tc.inflow_id): tc
        for tc in cfg.transfer_coefficients
        if tc.process_id == pid
    }
    groups = _tc_groups(cfg, process, pid)
    for g in groups:
        rows = []
        for flow in outgoing_flows:
            tc = existing.get((flow.id, g["via_id"]))
            rows.append(
                {
                    "flow": flow,
                    "tc_values": tc.values if tc else {},
                    "refs": tc.refs if tc else [],
                    "role": _role_key(tc),
                    "pure": ", ".join(tc.pure_elements) if tc else "",
                }
            )
        g["rows"] = rows
    return groups


def _is_editable_here(process) -> bool:
    """Whether this editor can safely round-trip a process's coefficients.

    Everything TC-eligible qualifies except a *dynamic* input-specific process:
    the static table handles the inflow x outflow matrix, but the dynamic one
    addresses its rows by position and cannot carry the extra dimension.
    """
    if process.logic not in TC_ELIGIBLE_LOGICS:
        return False
    return not (
        process.logic in INPUT_SPECIFIC_LOGICS
        and process.tc_config == TCConfig.dynamic
    )


@router.get("/{name}/tcs")
async def tcs_overview(request: Request, name: str):
    cfg = storage.load_case_study(name)
    tc_processes = [p for p in cfg.processes if _is_editable_here(p)]
    # Listed but not editable here. Kept separate rather than simply omitted:
    # a process the user can see in their model, absent from this page with no
    # explanation, reads as data loss.
    matrix_processes = [
        p
        for p in cfg.processes
        if p.logic in TC_ELIGIBLE_LOGICS and not _is_editable_here(p)
    ]
    return templates.TemplateResponse(
        request,
        "tcs.html",
        _ctx(cfg=cfg, tc_processes=tc_processes, matrix_processes=matrix_processes),
    )


@router.get("/{name}/tcs/{pid}")
async def tc_edit_form(request: Request, name: str, pid: int):
    cfg = storage.load_case_study(name)
    process = next((p for p in cfg.processes if p.id == pid), None)
    if not process:
        raise HTTPException(404)
    if (
        process.logic in INPUT_SPECIFIC_LOGICS
        and process.tc_config == TCConfig.dynamic
    ):
        # The STATIC editor handles the inflow x outflow matrix (see _tc_groups).
        # The dynamic one still cannot: its rows are addressed by position, and
        # adding an inflow dimension on top of that multiplies an existing
        # row-identity weakness. Dynamic matrices stay YAML-authored.
        return RedirectResponse(f"/{name}/tcs", status_code=303)

    outgoing_flows = [f for f in cfg.flows if f.from_process == pid]
    existing_tcs = {
        tc.flow_id: tc for tc in cfg.transfer_coefficients if tc.process_id == pid
    }
    tc_refs = {
        f.id: (existing_tcs[f.id].refs if f.id in existing_tcs else [])
        for f in outgoing_flows
    }
    is_dynamic = process.tc_config == TCConfig.dynamic

    if is_dynamic:
        # Build per-flow rows: flat list of {flow_id, year, tc_values}
        dyn_rows = []
        for flow in outgoing_flows:
            tc = existing_tcs.get(flow.id)
            points = tc.time_series if tc else []
            for pt in points:
                dyn_rows.append(
                    {
                        "flow_id": flow.id,
                        "year": pt.year,
                        "tc_values": pt.values,
                    }
                )
        is_splitter = process.logic in SPLITTERISH_LOGICS
        is_transformer = process.logic in _TRANSFORMER_LOGICS

        # Hierarchy consistency data (Transformer only)
        parent_to_children: dict = {}
        inflow_composition: dict = {}
        if is_transformer and cfg.element_hierarchy:
            parent_to_children = {
                rule.parent: list(rule.children)
                for rule in cfg.element_hierarchy
            }
            # Prefer user-saved composition override; fall back to auto-detection.
            if process.expected_inflow_composition:
                inflow_composition = process.expected_inflow_composition
            else:
                inflow_fids = [f.id for f in cfg.flows if f.to_process == pid]
                comp_map = {fc.flow_id: fc.values for fc in cfg.flow_compositions}
                for fid in inflow_fids:
                    cvals = comp_map.get(fid, {})
                    if any(v > 0 for k, v in cvals.items() if k != "material"):
                        inflow_composition = cvals
                        break
                if not inflow_composition:
                    for fc in cfg.flow_compositions:
                        if any(v > 0 for k, v in fc.values.items() if k != "material"):
                            inflow_composition = fc.values
                            break

        # Matrix context for the hierarchy composition check panel
        import json as _json
        hier_json = [
            {"parent": r.parent, "children": list(r.children)}
            for r in cfg.element_hierarchy
        ] if cfg.element_hierarchy else []
        paths_json = _json.dumps(_rules_to_paths(cfg.element_hierarchy)) if cfg.element_hierarchy else "[]"
        comp_values_json = _json.dumps(
            {e: round(inflow_composition.get(e, 0.0) * 100, 4) for e in cfg.model.elements}
        )
        return templates.TemplateResponse(
            request,
            "tc_edit_dynamic.html",
            _ctx(
                cfg=cfg,
                process=process,
                rows=dyn_rows,
                outgoing_flows=outgoing_flows,
                is_splitter=is_splitter,
                is_transformer=is_transformer,
                tc_refs=tc_refs,
                parent_to_children=parent_to_children,
                inflow_composition=inflow_composition,
                hier_json=hier_json,
                paths_json=paths_json,
                comp_values_json=comp_values_json,
                **_dyn_role_context(process, outgoing_flows, existing_tcs),
            ),
        )
    else:
        is_splitter = process.logic in SPLITTERISH_LOGICS
        is_transformer = process.logic in _TRANSFORMER_LOGICS
        return templates.TemplateResponse(
            request,
            "tc_edit.html",
            _ctx(
                cfg=cfg,
                process=process,
                groups=_tc_rows(cfg, process, pid, outgoing_flows),
                is_splitter=is_splitter,
                is_transformer=is_transformer,
                field_name=_tc_field,
                refs_field_name=_tc_refs_field,
                roles_supported=_roles_supported(process),
                role_labels=_role_labels(process),
                splitter_roles=process.logic in SPLITTER_ROLE_LOGICS,
                role_field=_role_field,
                pure_field=_pure_field,
                is_input_specific=process.logic in INPUT_SPECIFIC_LOGICS,
            ),
        )


@router.post("/{name}/tcs/{pid}")
async def tc_save(request: Request, name: str, pid: int):
    form = await request.form()
    cfg = storage.load_case_study(name)
    elements = cfg.model.elements
    process = next((p for p in cfg.processes if p.id == pid), None)
    if not process:
        raise HTTPException(404)
    if (
        process.logic in INPUT_SPECIFIC_LOGICS
        and process.tc_config == TCConfig.dynamic
    ):
        # The dynamic branch below rebuilds rows from the outgoing flows alone,
        # so it would flatten an (inflow x outflow) matrix into one aggregate row
        # per outflow -- verified destructive: 4 rows became 2, HTTP 303, no
        # warning. The static branch handles the matrix properly; this one does
        # not, so it refuses rather than write.
        raise HTTPException(
            409,
            detail=(
                f"P{pid} uses {process.logic.value} with dynamic TCs. The dynamic "
                f"editor cannot express an inflow x outflow matrix and saving "
                f"would discard the per-inflow rows. Edit them in the study's "
                f"config.yaml, or switch the process to static TCs."
            ),
        )

    outgoing_flows = [f for f in cfg.flows if f.from_process == pid]
    # Flow roles are not edited by the dynamic table; keep them across a save.
    prior_roles = {
        tc.flow_id: tc for tc in cfg.transfer_coefficients if tc.process_id == pid
    }
    cfg.transfer_coefficients = [
        tc for tc in cfg.transfer_coefficients if tc.process_id != pid
    ]

    if process.tc_config == TCConfig.dynamic:
        # Dynamic TC save.
        # Year fields:  tc_{flow_id}_year_{idx}
        # Value fields: tc_{flow_id}_idx_{idx}_{elem}
        import re as _re

        # Parsing is anchored on the actual outgoing-flow IDs and the known
        # element names (a generic `tc_(.+?)_idx_…` regex mis-buckets flow IDs
        # that themselves contain `_idx_` or `_year_`).
        elem_set = set(elements)

        # First collect all year values keyed by (flow_id, idx)
        year_map: dict[tuple[str, str], int] = {}
        for flow in outgoing_flows:
            pat = _re.compile(_re.escape(f"tc_{flow.id}_year_") + r"(\d+)$")
            for key in form.keys():
                m = pat.fullmatch(key)
                if not m:
                    continue
                raw = form.get(key, "")
                try:
                    year_map[(flow.id, m.group(1))] = int(float(raw))
                except (ValueError, TypeError):
                    pass

        # Then collect element values keyed by (flow_id, idx, elem)
        val_data: dict[tuple[str, str], dict[str, float]] = {}
        for flow in outgoing_flows:
            pat = _re.compile(_re.escape(f"tc_{flow.id}_idx_") + r"(\d+)_(.+)$")
            for key in form.keys():
                m = pat.fullmatch(key)
                if not m:
                    continue
                idx, elem = m.group(1), m.group(2)
                if elem not in elem_set:
                    continue
                raw = form.get(key, "")
                try:
                    val = float(raw) if raw else 0.0
                except ValueError:
                    val = 0.0
                val_data.setdefault((flow.id, idx), {})[elem] = val

        # Build time series per flow
        roles_here = _roles_supported(process)
        for flow in outgoing_flows:
            # Collect (year, values) pairs where year is known
            points: list[DynamicTCPoint] = []
            for (fid, idx), year in year_map.items():
                if fid != flow.id:
                    continue
                values = val_data.get((fid, idx), {})
                if year and values:
                    points.append(DynamicTCPoint(year=year, values=values))
            points.sort(key=lambda p: p.year)
            refs = [c.strip() for c in form.getlist(f"refs_{flow.id}") if c.strip()]
            prior = prior_roles.get(flow.id)
            scope = getattr(prior, "scope", "all")
            pure = list(getattr(prior, "pure_elements", []) or [])
            amount = getattr(prior, "amount", "share")
            if roles_here and _role_field(flow.id) in form:
                # A role belongs to the flow (same for every year), exactly as in
                # the static editor.
                role = form.get(_role_field(flow.id), "normal")
                if role not in _role_labels(process):
                    role = "normal"
                scope, amount = ROLE_CHOICES.get(role, ROLE_CHOICES["normal"])
                pure = [
                    p.strip()
                    for p in (form.get(_pure_field(flow.id), "") or "").split(",")
                    if p.strip()
                ] if scope == "pure" else []
                if amount == "remainder":
                    points = []  # derived by the engine: no numbers
                elif process.logic in SPLITTER_ROLE_LOGICS:
                    for pt in points:
                        pt.values = {e: v for e, v in pt.values.items() if e == elements[0]}
                elif scope == "pure":
                    for pt in points:
                        pt.values = {e: v for e, v in pt.values.items() if e in pure}
            cfg.transfer_coefficients.append(
                TransferCoefficient(
                    process_id=pid,
                    flow_id=flow.id,
                    tc_type="dynamic",
                    time_series=points,
                    refs=refs,
                    scope=scope,
                    pure_elements=pure,
                    amount=amount,
                )
            )

        # Validation (mirrors static): at years defined for ALL flows, each
        # validated element must sum to 1.0 across flows. Splitter/DSM validate
        # material only; Transformer validates the non-material elements (material
        # is derived by the engine). Years not shared by every flow are
        # interpolated, so they're not validated.
        is_splitter = process.logic in SPLITTERISH_LOGICS
        validate_elements = elements[:1] if is_splitter else elements[1:]
        proc_tcs = [tc for tc in cfg.transfer_coefficients if tc.process_id == pid]
        # A remainder flow carries no numbers, so it must not empty the common years.
        year_sets = [
            set(pt.year for pt in tc.time_series)
            for tc in proc_tcs
            if tc.amount != "remainder"
        ]
        common_years = (
            sorted(set.intersection(*year_sets)) if year_sets and all(year_sets) else []
        )
        errors = []
        has_roles = process.logic in FLOW_ROLE_LOGICS
        if has_roles:
            # Shares only have to stay <= 1 (the remainder takes the rest); the
            # declaration itself is checked by the engine's own rules.
            from engine.flow_roles import FlowRole, FlowRoleError, validate_process_roles

            for year in common_years:
                for elem in validate_elements:
                    total = sum(
                        next(
                            (p.values.get(elem, 0.0) for p in tc.time_series if p.year == year),
                            0.0,
                        )
                        for tc in proc_tcs
                    )
                    if total > 1.0 + 1e-6:
                        errors.append(
                            f"Year {year}, {elem}: share TCs sum to {total * 100:.2f}% "
                            f"— more than the process receives (must be ≤ 100% with a "
                            f"remainder flow)"
                        )
            try:
                validate_process_roles(
                    pid,
                    {
                        tc.flow_id: FlowRole(tc.scope, tuple(tc.pure_elements), tc.amount)
                        for tc in proc_tcs
                    },
                    elements,
                    _hierarchy_dict(cfg),
                )
            except FlowRoleError as exc:
                errors.append(str(exc))
        for year in ([] if has_roles else common_years):
            for elem in validate_elements:
                total = sum(
                    next(
                        (
                            p.values.get(elem, 0.0)
                            for p in tc.time_series
                            if p.year == year
                        ),
                        0.0,
                    )
                    for tc in proc_tcs
                )
                if abs(total - 1.0) > 1e-6:
                    errors.append(
                        f"Year {year}, {elem}: sum = {total * 100:.2f}% (must be 100%)"
                    )

        if errors:
            dyn_rows = [
                {"flow_id": flow.id, "year": pt.year, "tc_values": pt.values}
                for flow in outgoing_flows
                for tc in proc_tcs
                if tc.flow_id == flow.id
                for pt in tc.time_series
            ]
            tc_refs = {
                f.id: [c.strip() for c in form.getlist(f"refs_{f.id}") if c.strip()]
                for f in outgoing_flows
            }
            return templates.TemplateResponse(
                request,
                "tc_edit_dynamic.html",
                _ctx(
                    cfg=cfg,
                    process=process,
                    rows=dyn_rows,
                    outgoing_flows=outgoing_flows,
                    is_splitter=is_splitter,
                    is_transformer=process.logic in _TRANSFORMER_LOGICS,
                    errors=errors,
                    tc_refs=tc_refs,
                    **_dyn_role_context(
                        process, outgoing_flows, {tc.flow_id: tc for tc in proc_tcs}
                    ),
                ),
                status_code=422,
            )

        # Parse and save expected inflow composition (Transformer only)
        if process.logic in (
            ProcessLogic.transformer,
            ProcessLogic.transformer_remainder,
        ):
            check_comp: dict = {}
            for key in form.keys():
                if key.startswith("check_comp_"):
                    elem = key[len("check_comp_"):]
                    try:
                        pct = float(form.get(key, "") or 0)
                        if pct != 0.0:
                            check_comp[elem] = round(pct / 100, 6)
                    except ValueError:
                        pass
            process.expected_inflow_composition = check_comp if check_comp else None

        storage.save_case_study(cfg)
        return RedirectResponse(f"/{name}/tcs/{pid}?saved=1", status_code=303)

    # Static TC save.
    #
    # One group per inflow for an input-specific process, a single group
    # otherwise -- see _tc_groups. Every field is read by an exact form.get on a
    # name this server generated from its own flow IDs, so nothing here depends
    # on row order or on parsing a field name.
    errors = []
    is_splitter = process.logic in SPLITTERISH_LOGICS
    is_input_specific = process.logic in INPUT_SPECIFIC_LOGICS
    groups = _tc_groups(cfg, process, pid)

    if is_input_specific and not groups:
        raise HTTPException(
            409,
            detail=(
                f"P{pid} uses {process.logic.value} but has no inflows, so there "
                f"are no per-inflow coefficients to define. Add an inflow first."
            ),
        )

    roles_here = _roles_supported(process)
    saved = []
    for g in groups:
        for flow in outgoing_flows:
            values = {}
            for elem in elements:
                raw = form.get(_tc_field(flow.id, g["via_pid"], elem), "")
                try:
                    values[elem] = float(raw) if raw else 0.0
                except ValueError:
                    values[elem] = 0.0
            refs = [
                c.strip()
                for c in form.getlist(_tc_refs_field(flow.id, g["via_pid"]))
                if c.strip()
            ]
            scope, amount, pure = "all", "share", []
            if roles_here:
                role = form.get(_role_field(flow.id), "normal")
                if role not in _role_labels(process):
                    role = "normal"  # e.g. 'pure' posted for a splitter: not offered
                scope, amount = ROLE_CHOICES.get(role, ROLE_CHOICES["normal"])
                if scope == "pure":
                    pure = [
                        p.strip()
                        for p in (form.get(_pure_field(flow.id), "") or "").split(",")
                        if p.strip()
                    ]
                # A remainder flow has no numbers; a pure-share flow keeps one
                # coefficient per pure element and nothing else.
                if amount == "remainder":
                    values = {}
                elif process.logic in SPLITTER_ROLE_LOGICS:
                    # one material coefficient; composition is inherited
                    values = {e: v for e, v in values.items() if e == elements[0]}
                elif scope == "pure":
                    values = {e: v for e, v in values.items() if e in pure}
            saved.append(
                TransferCoefficient(
                    process_id=pid,
                    flow_id=flow.id,
                    inflow_id=g["via_id"],
                    tc_type="static",
                    refs=refs,
                    values=values,
                    scope=scope,
                    pure_elements=pure,
                    amount=amount,
                )
            )

    has_roles = roles_here  # the rule-based logic always validates as roles
    if has_roles:
        # Flow roles: the remainder flow takes what the shares leave, so the
        # shares must stay <= 1 per element; the declaration itself is checked
        # by the engine's own rules.
        from engine.flow_roles import FlowRole, FlowRoleError, validate_process_roles

        for elem in (elements[:1] if is_splitter else elements[1:]):
            total = sum(tc.values.get(elem, 0.0) for tc in saved)
            if total > 1.0 + 1e-6:
                errors.append(
                    f"{elem}: share TCs sum to {total:.4f} — more than the "
                    f"process receives (must be ≤ 1.0 with a remainder flow)"
                )
        try:
            validate_process_roles(
                pid,
                {
                    tc.flow_id: FlowRole(tc.scope, tuple(tc.pure_elements), tc.amount)
                    for tc in saved
                },
                elements,
                _hierarchy_dict(cfg),
            )
        except FlowRoleError as exc:
            errors.append(str(exc))
    else:
        # Splitter/DSM validate the material column; Transformer validates the
        # non-material elements (the engine derives material = sum of WC+DM).
        # For an input-specific process the invariant is per inflow row: each
        # inflow must be fully routed on its own, and a shortfall in one row
        # cannot be paid for by a surplus in another.
        validate_elements = elements[:1] if is_splitter else elements[1:]
        for g in groups:
            row = [tc for tc in saved if tc.inflow_id == g["via_id"]]
            for elem in validate_elements:
                total = sum(tc.values.get(elem, 0.0) for tc in row)
                if abs(total - 1.0) > 1e-6:
                    where = f" (inflow {g['via_id']})" if is_input_specific else ""
                    errors.append(f"{elem}{where}: sum = {total:.4f} (must be 1.0)")

    if errors:
        # Re-render with what the user typed, not with what was stored.
        by_key = {(tc.flow_id, tc.inflow_id): tc for tc in saved}
        for g in groups:
            g["rows"] = [
                {
                    "flow": f,
                    "tc_values": by_key[(f.id, g["via_id"])].values,
                    "refs": by_key[(f.id, g["via_id"])].refs,
                    "role": _role_key(by_key[(f.id, g["via_id"])]),
                    "pure": ", ".join(by_key[(f.id, g["via_id"])].pure_elements),
                }
                for f in outgoing_flows
            ]
        return templates.TemplateResponse(
            request,
            "tc_edit.html",
            _ctx(
                cfg=cfg,
                process=process,
                groups=groups,
                errors=errors,
                is_splitter=is_splitter,
                is_transformer=process.logic in _TRANSFORMER_LOGICS,
                field_name=_tc_field,
                refs_field_name=_tc_refs_field,
                roles_supported=_roles_supported(process),
                role_labels=_role_labels(process),
                splitter_roles=process.logic in SPLITTER_ROLE_LOGICS,
                role_field=_role_field,
                pure_field=_pure_field,
                is_input_specific=is_input_specific,
            ),
            status_code=422,
        )

    cfg.transfer_coefficients.extend(saved)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/tcs/{pid}?saved=1", status_code=303)
