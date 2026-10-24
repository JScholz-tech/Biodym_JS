"""Scenario Manager routes and the MC-parameter editor.

Two routers because the original ``main.py`` declared the MC-parameter routes
after the elements editor — ``mc_router`` is included at that position in
``main.py`` to keep the registration order identical.

Moved verbatim from ``main.py``.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from systemdefiner import storage
from systemdefiner.cascades import _delete_scenario_cascade
from systemdefiner.deps import _ctx, templates
from systemdefiner.models.config_schema import (
    McDistribution,
    McParameter,
    ScenarioDefinition,
    ScenarioModification,
)
from systemdefiner.scenario_params import (
    _DIST_FIELDS,
    _MC_DISTRIBUTIONS,
    _MC_OPERATIONS,
    _SCENARIO_OPERATIONS,
    _SCENARIO_PARAM_TYPES,
    _build_scenario_params,
)


def _dist_fields_json() -> str:
    """``_DIST_FIELDS`` serialised for the templates.

    It used to exist twice — authoritative in Python (mismatched fields are
    nulled on save) and again as a JS literal in ``mc_parameters.html``, which
    additionally carried a ``DIST_REQUIRED`` map with no Python counterpart.
    Drift between them silently nulled saved values, so both editors now render
    from this one source.
    """
    import json as _json

    return _json.dumps({d: sorted(f) for d, f in _DIST_FIELDS.items()})


def _scenario_issues(cfg, scenario_name=None):
    """Consistency findings relevant to the scenario / MC editors.

    These are rendered only on the study overview today, so a bad parameter
    name or a compounding window is invisible on the page that created it.
    Filtering by mention keeps each editor to the findings its own rows caused.
    """
    from systemdefiner.consistency import check_config_consistency

    wanted = ("Scenario ", "MC parameter", "outflow TCs", "both drive")
    issues = [
        i
        for i in check_config_consistency(cfg)
        if any(w in i["message"] for w in wanted)
    ]
    if scenario_name:
        issues = [
            i
            for i in issues
            if f"'{scenario_name}'" in i["message"] or "MC parameter" in i["message"]
        ]
    return issues


router = APIRouter()


@router.get("/{name}/scenarios")
async def scenarios_list(request: Request, name: str):
    cfg = storage.load_case_study(name)
    return templates.TemplateResponse(
        request,
        "scenarios.html",
        _ctx(
            cfg=cfg, operations=_SCENARIO_OPERATIONS, param_types=_SCENARIO_PARAM_TYPES
        ),
    )


@router.post("/{name}/scenarios/new")
async def scenario_new(request: Request, name: str):
    form = await request.form()
    scenario_name = (form.get("scenario_name") or "").strip()
    if not scenario_name:
        raise HTTPException(400, "Scenario name is required")
    # The name becomes a URL path segment (/{name}/scenarios/{sname}) — a
    # slash would make the scenario unreachable and undeletable.
    if "/" in scenario_name or "\\" in scenario_name:
        raise HTTPException(400, "Scenario name must not contain slashes")
    cfg = storage.load_case_study(name)
    if any(s.name == scenario_name for s in cfg.scenarios):
        raise HTTPException(400, f"Scenario '{scenario_name}' already exists")
    cfg.scenarios.append(ScenarioDefinition(name=scenario_name))
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/scenarios/{scenario_name}", status_code=303)


@router.get("/{name}/scenarios/{sname}")
async def scenario_edit_form(request: Request, name: str, sname: str):
    cfg = storage.load_case_study(name)
    scenario = next((s for s in cfg.scenarios if s.name == sname), None)
    if not scenario:
        raise HTTPException(404)
    import json as _json

    params_json = _json.dumps(_build_scenario_params(cfg))
    return templates.TemplateResponse(
        request,
        "scenario_edit.html",
        _ctx(
            cfg=cfg,
            scenario=scenario,
            operations=_SCENARIO_OPERATIONS,
            param_types=_SCENARIO_PARAM_TYPES,
            params_json=params_json,
            distributions=_MC_DISTRIBUTIONS,
            dist_fields_json=_dist_fields_json(),
            issues=_scenario_issues(cfg, sname),
        ),
    )


@router.post("/{name}/scenarios/{sname}")
async def scenario_save(request: Request, name: str, sname: str):
    form = await request.form()
    cfg = storage.load_case_study(name)
    scenario = next((s for s in cfg.scenarios if s.name == sname), None)
    if not scenario:
        raise HTTPException(404)

    # Rows are addressed by a stable uid, not by position. The editor renders
    # modifications and their uncertainty in two separate tables, and the
    # second holds rows for only some modifications — so a shared positional
    # index cannot address both (modification 3 may be uncertainty row 1).
    # `mod_order` carries the application order explicitly, which matters:
    # overlapping `replace` windows are order-dependent, so the order must be a
    # stored fact rather than an artifact of DOM position.
    import re as _re

    present = {
        m.group(1)
        for k in form.keys()
        for m in [_re.match(r"^(?:mod|unc)_([0-9a-f]{8})_", k)]
        if m
    }
    # Rows named the old positional way (mod_0_…) match nothing above, so
    # without this they would be dropped in silence and the save would wipe
    # every modification. Fail instead.
    legacy = sorted(
        {
            k
            for k in form.keys()
            if _re.match(r"^(?:mod|unc)_", k)
            and not _re.match(r"^(?:mod|unc)_[0-9a-f]{8}_", k)
            and k != "mod_order"
        }
    )
    if legacy:
        raise HTTPException(
            400,
            "Scenario rows are addressed by an 8-hex-character row id, not by "
            f"position. Unrecognised field(s): {', '.join(legacy[:5])}"
            f"{' …' if len(legacy) > 5 else ''}. Reload the editor and save again.",
        )

    order = [u for u in (form.get("mod_order") or "").split(",") if u.strip()]
    if present and not order:
        raise HTTPException(
            400,
            "mod_order is missing but modification rows were submitted, so the "
            "application order of the rows would be lost.",
        )

    if len(order) != len(set(order)):
        raise HTTPException(400, "mod_order contains duplicate row ids")
    unknown = [u for u in order if u not in present]
    if unknown:
        raise HTTPException(
            400, f"mod_order references unknown row id(s): {', '.join(unknown)}"
        )
    unordered = present - set(order)
    if unordered:
        raise HTTPException(
            400,
            f"row(s) submitted but missing from mod_order: {', '.join(sorted(unordered))}",
        )

    def _opt_int(key):
        v = (form.get(key) or "").strip()
        try:
            return int(v) if v else None
        except ValueError:
            return None

    def _opt_float(key):
        v = (form.get(key) or "").strip()
        try:
            return float(v) if v else None
        except ValueError:
            return None

    mods = []
    for uid in order:
        pname = (form.get(f"mod_{uid}_parameter_name") or "").strip()
        if not pname:
            continue

        # An uncertainty block exists only when a distribution was chosen;
        # blank means this modification stays deterministic.
        dist = (form.get(f"unc_{uid}_distribution") or "").strip()
        uncertainty = None
        if dist:
            allowed = _DIST_FIELDS.get(dist, set())
            uncertainty = McDistribution(
                distribution=dist,
                **{
                    f: (_opt_float(f"unc_{uid}_{f}") if f in allowed else None)
                    for f in ("mean", "std", "min", "max", "mode")
                },
                group=(form.get(f"unc_{uid}_group") or "").strip() or None,
            )

        mods.append(
            ScenarioModification(
                uid=uid,
                parameter_name=pname,
                parameter_type=(form.get(f"mod_{uid}_parameter_type") or "").strip(),
                operation=form.get(f"mod_{uid}_operation", "replace"),
                new_value=float(form.get(f"mod_{uid}_new_value", 0) or 0),
                start_year=_opt_int(f"mod_{uid}_start_year"),
                end_year=_opt_int(f"mod_{uid}_end_year"),
                uncertainty=uncertainty,
                refs=[c.strip() for c in form.getlist(f"mod_{uid}_refs") if c.strip()],
            )
        )

    scenario.modifications = mods
    # run_mc ("Paired MC") is chosen in §2 Calculation Settings, not here.
    storage.save_case_study(cfg)
    return RedirectResponse(
        f"/{name}/scenarios/{quote(scenario.name, safe='')}?saved=1", status_code=303
    )


@router.post("/{name}/scenarios/{sname}/delete")
async def scenario_delete(request: Request, name: str, sname: str):
    cfg = storage.load_case_study(name)
    _delete_scenario_cascade(cfg, sname)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/scenarios", status_code=303)


# ── MC Parameters ────────────────────────────────────────────────────────────

mc_router = APIRouter()


@mc_router.get("/{name}/mc_parameters")
async def mc_params_form(request: Request, name: str):
    import json as _json

    if not storage.case_study_exists(name):
        raise HTTPException(404)
    cfg = storage.load_case_study(name)
    params_json = _json.dumps(_build_scenario_params(cfg))
    return templates.TemplateResponse(
        request,
        "mc_parameters.html",
        _ctx(
            cfg=cfg,
            params_json=params_json,
            distributions=_MC_DISTRIBUTIONS,
            operations=_MC_OPERATIONS,
            dist_fields_json=_dist_fields_json(),
            issues=_scenario_issues(cfg),
        ),
    )


@mc_router.post("/{name}/mc_parameters")
async def mc_params_save(request: Request, name: str):
    import re as _re

    if not storage.case_study_exists(name):
        raise HTTPException(404)
    form = await request.form()
    cfg = storage.load_case_study(name)

    indices: set[int] = set()
    for key in form.keys():
        m = _re.match(r"^mc_(\d+)_", key)
        if m:
            indices.add(int(m.group(1)))

    def _f(i: int, key: str):
        v = (form.get(f"mc_{i}_{key}") or "").strip()
        try:
            return float(v) if v else None
        except (ValueError, TypeError):
            return None

    def _iv(i: int, key: str):
        v = (form.get(f"mc_{i}_{key}") or "").strip()
        try:
            return int(v) if v else None
        except (ValueError, TypeError):
            return None

    # The reference mark for the sensitivity analysis is edited on its own page
    # and is not part of this form; carry it over from the stored rows, matched
    # by parameter and year window (the identity of a row on this page).
    _ref_marked = {
        (mp.parameter_id, mp.start_year, mp.end_year)
        for mp in cfg.mc_parameters if mp.sensitivity_reference
    }

    mc_params: list[McParameter] = []
    for i in sorted(indices):
        pid = (form.get(f"mc_{i}_parameter_id") or "").strip()
        if not pid:
            continue
        dist = form.get(f"mc_{i}_distribution") or "normal"
        active = _DIST_FIELDS.get(dist, set())
        mc_params.append(
            McParameter(
                parameter_id=pid,
                enabled=(f"mc_{i}_enabled" in form),
                distribution=dist,
                mean=_f(i, "mean") if "mean" in active else None,
                std=_f(i, "std") if "std" in active else None,
                min=_f(i, "min") if "min" in active else None,
                max=_f(i, "max") if "max" in active else None,
                mode=_f(i, "mode") if "mode" in active else None,
                operation=(form.get(f"mc_{i}_operation") or None),  # kind default
                start_year=_iv(i, "start_year"),
                end_year=_iv(i, "end_year"),
                flow_group=(form.get(f"mc_{i}_flow_group") or None) or None,
                refs=[c.strip() for c in form.getlist(f"mc_{i}_refs") if c.strip()],
                sensitivity_reference=(
                    pid, _iv(i, "start_year"), _iv(i, "end_year")
                ) in _ref_marked,
            )
        )

    cfg.mc_parameters = mc_params
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/mc_parameters?saved=1", status_code=303)


# ── Sensitivity ──────────────────────────────────────────────────────────────


@mc_router.get("/{name}/sensitivity")
async def sensitivity_form(request: Request, name: str):
    from systemdefiner.sensitivity_groups import normalized_groups, sensitivity_issues

    if not storage.case_study_exists(name):
        raise HTTPException(404)
    cfg = storage.load_case_study(name)
    groups = normalized_groups(cfg)
    group_of = {pid: g for g in groups for pid in g.members}
    labels = {p["name"]: p["label"] for p in _build_scenario_params(cfg)}
    return templates.TemplateResponse(
        request,
        "sensitivity.html",
        _ctx(
            cfg=cfg,
            groups=groups,
            group_of=group_of,
            labels=labels,
            issues=sensitivity_issues(cfg),
        ),
    )


@mc_router.post("/{name}/sensitivity")
async def sensitivity_save(request: Request, name: str):
    """Store one reference member per group and the relevance rule.

    Each group posts ``ref__<group key>`` = the chosen parameter ID, or empty
    for none. Marks outside the groups shown are cleared: the page is the only
    editor of the mark, and a stale one would leave a member out unseen.
    """
    from systemdefiner.sensitivity_groups import normalized_groups

    if not storage.case_study_exists(name):
        raise HTTPException(404)
    form = await request.form()
    cfg = storage.load_case_study(name)

    chosen: set[str] = set()
    for g in normalized_groups(cfg):
        ref = (form.get(f"ref__{g.key}") or "").strip()
        if ref in g.members:
            chosen.add(ref)
    for mp in cfg.mc_parameters:
        mp.sensitivity_reference = (mp.parameter_id or "").strip() in chosen

    def _num(key, default, lo, hi):
        try:
            v = float((form.get(key) or "").strip())
        except ValueError:
            return default
        return v if lo <= v <= hi else default

    cfg.sensitivity.min_abs = _num("min_abs", cfg.sensitivity.min_abs, 0.0, 1.0)
    cfg.sensitivity.alpha = _num("alpha", cfg.sensitivity.alpha, 1e-12, 1.0)
    cfg.sensitivity.r2_threshold = _num("r2_threshold", cfg.sensitivity.r2_threshold, 0.0, 1.0)
    storage.save_case_study(cfg)
    return RedirectResponse(f"/{name}/sensitivity?saved=1", status_code=303)
