"""Catalog of scenario/MC-selectable parameters + editor constants.

Moved verbatim from ``main.py``.
"""
from __future__ import annotations

from systemdefiner import tc_names
from systemdefiner.models.config_schema import (
    INPUT_SPECIFIC_LOGICS,
    TC_ELIGIBLE_LOGICS,
    ProcessLogic,
)

#: The Transformer family: a coefficient per element rather than one for
#: material with the composition carried along.
_TRANSFORMER_LOGICS = frozenset(
    {
        ProcessLogic.transformer,
        ProcessLogic.transformer_input_specific,
        ProcessLogic.transformer_inflow_composition,
    }
)

_SCENARIO_OPERATIONS = ["replace", "multiply", "add"]
_SCENARIO_PARAM_TYPES = ["", "Flow", "TC", "DSM", "FOMP", "IS"]

_MC_DISTRIBUTIONS = ["normal", "lognormal", "uniform", "triangular"]
_MC_OPERATIONS = ["set", "multiply", "add"]

# Fields active for each distribution type
_DIST_FIELDS = {
    "normal": {"mean", "std", "min", "max"},
    "lognormal": {"mean", "std", "min", "max"},
    "uniform": {"min", "max"},
    "triangular": {"min", "mode", "max"},
}


def _build_scenario_params(cfg) -> list[dict]:
    """Build the list of known, selectable parameters for the scenario editor.

    ``step`` is always ``"any"``: the editors copy it onto ``<input type=number>``,
    and a finite step makes the browser reject every finer value (0.0005 with
    step 0.001) and silently block the whole form's submit — small literature
    values could not be entered, and any other edit on the page (e.g. deleting a
    row) was lost with it.
    """
    params: list[dict] = []
    unit = cfg.model.unit_of_measurement or "Mg"

    # ── Flows ──────────────────────────────────────────────────────────────────
    proc_names = {p.id: p.name for p in cfg.processes}
    for flow in cfg.flows:
        src = proc_names.get(flow.from_process, f"P{flow.from_process}")
        dst = proc_names.get(flow.to_process, f"P{flow.to_process}")
        params.append(
            {
                "name": flow.id,
                "label": f"{flow.id} — {flow.name} ({src} → {dst})",
                "group": "Flows",
                "type": "Flow",
                "hint": f"{unit}/yr",
                "step": "any",
                "min": "0",
                "max": "",
            }
        )

    # ── Transfer Coefficients ──────────────────────────────────────────────────
    # Iterate processes → outgoing flows so entries are generated even when no
    # TC is stored (e.g. Transformer with tc_config=Dynamic and empty 2_3 sheet).
    # BioDYM naming (matches the Excel template): every element uses
    # TC_E{n}_{from:02d}_{to:02d}, with E1 = material, E2 = WC, …
    _tc_eligible = TC_ELIGIBLE_LOGICS
    # Build TC lookup: (process_id, flow_id, inflow_id) → TC (for current values)
    _tc_lookup: dict[tuple, object] = {}
    for _tc in cfg.transfer_coefficients:
        _key = (_tc.process_id, _tc.flow_id, _tc.inflow_id)
        if _key not in _tc_lookup:
            _tc_lookup[_key] = _tc

    seen_flow_proc: set[tuple] = set()
    for proc in cfg.processes:
        if proc.logic not in _tc_eligible:
            continue
        outgoing = [f for f in cfg.flows if f.from_process == proc.id]
        # An input-specific process has one coefficient per (inflow, outflow)
        # pair, so it contributes one selectable parameter per pair. `via` is the
        # inflow's source process, matching the exported name.
        if proc.logic in INPUT_SPECIFIC_LOGICS:
            inflow_variants = [
                (f.id, f.from_process)
                for f in cfg.flows
                if f.to_process == proc.id
            ]
        else:
            inflow_variants = [("", None)]

        # One flat pass over the (outflow, inflow) pairs, so the body below
        # stays a single loop level.
        cells = [
            (flow, inflow_id, via)
            for flow in outgoing
            for inflow_id, via in inflow_variants
        ]
        for flow, inflow_id, via in cells:
            pair = (proc.id, flow.id, inflow_id)
            if pair in seen_flow_proc:
                continue
            seen_flow_proc.add(pair)

            from_p = flow.from_process
            to_p = flow.to_process
            src = proc_names.get(from_p, f"P{from_p}")
            dst = proc_names.get(to_p, f"P{to_p}")
            via_note = f" | inflow from P{via}" if via is not None else ""
            group_note = " (per inflow)" if via is not None else ""
            mat_tc_name = tc_names.build(1, from_p, to_p, via)
            stored_tc = _tc_lookup.get((proc.id, flow.id, inflow_id))
            if (
                proc.logic == ProcessLogic.splitter_remainder
                and stored_tc is not None
                and stored_tc.amount == "remainder"
            ):
                # The remainder is derived (inflow − shares): nothing to set.
                continue

            if proc.logic in _TRANSFORMER_LOGICS:
                # TC naming mirrors yaml_to_excel_dataframes: n = idx+1 (1-based),
                # TC_E{n}_from_to for every element incl. material (E1) — same
                # convention for static and dynamic TCs (see data_loader.py
                # 2_2_static_TCs / 2_3_dynamic_TCs).
                for e_idx, elem in enumerate(cfg.model.elements):
                    n = e_idx + 1
                    tc_pname = tc_names.build(n, from_p, to_p, via)
                    cur = (
                        stored_tc.values.get(elem)
                        if stored_tc and stored_tc.values
                        else None
                    )
                    cur_str = f"  [current: {cur:.3f}]" if cur is not None else ""
                    params.append(
                        {
                            "name": tc_pname,
                            "label": (
                                f"{tc_pname} — {flow.name} | {elem} (E{n})"
                                f"{via_note}{cur_str}"
                            ),
                            "group": f"TCs — Transformer (per element){group_note}",
                            "type": "TC",
                            "hint": f"fraction 0–1  ({elem})",
                            "step": "any",
                            "min": "0",
                            "max": "1",
                        }
                    )
            else:
                # Splitter / DSM: material TC only
                cur = (
                    stored_tc.values.get("material")
                    if stored_tc and stored_tc.values
                    else None
                )
                cur_str = f"  [current: {cur:.3f}]" if cur is not None else ""
                params.append(
                    {
                        "name": mat_tc_name,
                        "label": (
                            f"{mat_tc_name} — {flow.name} | material"
                            f"{via_note}{cur_str}"
                        ),
                        "group": f"TCs — Splitter / DSM (material){group_note}",
                        "type": "TC",
                        "hint": "fraction 0–1  (material)",
                        "step": "any",
                        "min": "0",
                        "max": "1",
                    }
                )

    # ── DSM Parameters ─────────────────────────────────────────────────────────
    for proc in cfg.processes:
        if proc.logic not in (ProcessLogic.dsm, ProcessLogic.dsm_component) or not proc.dsm:
            continue
        pid, pn = proc.id, proc.name
        cats = proc.dsm.categories if proc.dsm.categories else []
        n_cats = max(len(cats), 1)
        for ci in range(1, n_cats + 1):
            cat_label = cats[ci - 1].name if ci <= len(cats) else f"Cat {ci}"
            params.extend(
                [
                    {
                        "name": f"P{pid:02d}_DSM_Inflow_Split_[%]_Cat_{ci}",
                        "label": f"P{pid:02d} {pn} — Inflow Split Cat {ci} ({cat_label})",
                        "group": "DSM",
                        "type": "DSM",
                        "hint": "fraction 0–1",
                        "step": "any",
                        "min": "0",
                        "max": "1",
                    },
                    {
                        "name": f"P{pid:02d}_DSM_Lifetime_Mean_Cat_{ci}",
                        "label": f"P{pid:02d} {pn} — Lifetime Mean Cat {ci} ({cat_label})",
                        "group": "DSM",
                        "type": "DSM",
                        "hint": "years",
                        "step": "any",
                        "min": "0",
                        "max": "",
                    },
                    {
                        "name": f"P{pid:02d}_DSM_Lifetime_StdDev_Cat_{ci}",
                        "label": f"P{pid:02d} {pn} — Lifetime Std Dev Cat {ci} ({cat_label})",
                        "group": "DSM",
                        "type": "DSM",
                        "hint": "years",
                        "step": "any",
                        "min": "0",
                        "max": "",
                    },
                    {
                        "name": f"P{pid:02d}_DSM_Lifetime_Shape_Cat_{ci}",
                        "label": f"P{pid:02d} {pn} — Weibull Shape Cat {ci} ({cat_label})",
                        "group": "DSM",
                        "type": "DSM",
                        "hint": "shape k>0",
                        "step": "any",
                        "min": "0",
                        "max": "",
                    },
                    {
                        "name": f"P{pid:02d}_DSM_Lifetime_Scale_Cat_{ci}",
                        "label": f"P{pid:02d} {pn} — Weibull Scale Cat {ci} ({cat_label})",
                        "group": "DSM",
                        "type": "DSM",
                        "hint": "scale λ>0",
                        "step": "any",
                        "min": "0",
                        "max": "",
                    },
                ]
            )

    # ── FOMP Parameters ────────────────────────────────────────────────────────
    # Names match the Excel MC_Parameter_ID convention so imported YAMLs resolve
    for proc in cfg.processes:
        if proc.logic != ProcessLogic.fomp:
            continue
        pid, pn = proc.id, proc.name
        params.extend(
            [
                {
                    "name": f"P{pid:02d}_Inflow_fraction_f (Labile pool)",
                    "label": f"P{pid:02d} {pn} — Inflow frac labile",
                    "group": "FOMP",
                    "type": "FOMP",
                    "hint": "fraction 0–1",
                    "step": "any",
                    "min": "0",
                    "max": "1",
                },
                {
                    "name": f"P{pid:02d}_decay_k1 (Labile pool)",
                    "label": f"P{pid:02d} {pn} — k labile",
                    "group": "FOMP",
                    "type": "FOMP",
                    "hint": "yr⁻¹",
                    "step": "any",
                    "min": "0",
                    "max": "",
                },
                {
                    "name": f"P{pid:02d}_Inflow_fraction_f (Recalcitrant pool)",
                    "label": f"P{pid:02d} {pn} — Inflow frac recalcitrant (no effect: engine uses 1 − labile)",
                    "group": "FOMP",
                    "type": "FOMP",
                    "hint": "fraction 0–1 (inert — vary the labile fraction instead)",
                    "step": "any",
                    "min": "0",
                    "max": "1",
                },
                {
                    "name": f"P{pid:02d}_decay_k2 (Recalcitrant pool)",
                    "label": f"P{pid:02d} {pn} — k recalcitrant",
                    "group": "FOMP",
                    "type": "FOMP",
                    "hint": "yr⁻¹",
                    "step": "any",
                    "min": "0",
                    "max": "",
                },
            ]
        )

    # ── LFG site parameters: intentionally NOT offered ─────────────────────────
    # The engine cannot apply LFG parameter modifications yet: apply_scenario
    # has no LFG branch and the MC engine has no apply_lfg_parameter_updates(),
    # so entries like "P{id}_MCF" would be selectable but silently ignored.
    # Re-add an "LFG" group here once both engine paths exist (Finding B in
    # 260706_Report_SystemDefiner_ScenarioMC_ParameterCoverage.md).

    # ── FlowCap capacity caps ──────────────────────────────────────────────────
    # The cap series is registered in ParameterDict under cap_tc_id, so both
    # the scenario engine (generic ParameterDict branch) and MC (tc_updates
    # path) can modify it. The name is intentionally NOT typed "TC": it must
    # bypass TC normalization, which it does because it has no process-pair.
    for proc in cfg.processes:
        if proc.logic != ProcessLogic.flowcap or not proc.flowcap:
            continue
        cap_id = proc.flowcap.cap_tc_id or f"TC_Cap_{proc.id:02d}"
        params.append(
            {
                "name": cap_id,
                "label": f"P{proc.id:02d} {proc.name} — capacity cap",
                "group": "FlowCap",
                "type": "",
                "hint": f"{unit}/yr cap",
                "step": "any",
                "min": "0",
                "max": "",
            }
        )

    # ── Input_Substitution: no bespoke catalog entry needed ─────────────────────
    # Its demand target lives on a normal flow_data-driven flow, so it's already
    # covered by the generic "Flows" catalog entries above (every flow gets one,
    # keyed by its Flow_ID) — no special-casing required.

    # ── Initial stocks ─────────────────────────────────────────────────────────
    # Applied by apply_scenario's "IS" branch. The MC engine has no IS support,
    # so these are hidden on the MC Parameters page via scenario_only.
    for entry in cfg.initial_stocks:
        pid = entry.process_id
        pn = proc_names.get(pid, f"P{pid}")
        params.append(
            {
                "name": f"P{pid:02d}_IS_material_quantity[UoM]",
                "label": f"P{pid:02d} {pn} — initial stock quantity",
                "group": "Initial Stock",
                "type": "IS",
                "hint": unit,
                "step": "any",
                "min": "0",
                "max": "",
                "scenario_only": True,
            }
        )
        for e_idx, elem in enumerate(cfg.model.elements):
            if e_idx == 0 or elem not in (entry.composition or {}):
                continue
            params.append(
                {
                    "name": f"P{pid:02d}_IS_E{e_idx + 1}_[%]({elem})",
                    "label": f"P{pid:02d} {pn} — initial stock {elem} fraction",
                    "group": "Initial Stock",
                    "type": "IS",
                    "hint": f"fraction 0–1  ({elem})",
                    "step": "any",
                    "min": "0",
                    "max": "1",
                    "scenario_only": True,
                }
            )

    return params
