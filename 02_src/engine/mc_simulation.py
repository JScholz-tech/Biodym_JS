# -*- coding: utf-8 -*-
"""
Monte Carlo Simulation Engine.

This module provides functions for running Monte Carlo simulations based on
parameters defined in an Excel file.
"""

import pandas as pd
import numpy as np
import copy
import warnings
import zlib

from . import flow_roles as _flow_roles
from . import solver
from .initial_stock_engine import opening_stock as _opening_stock
import data_loader
import mc_validation
from utils import BOUNDARY_PROCESS_LOGICS, sample_parameters


# ── Paired sampling ──────────────────────────────────────────────────────────
# Running Monte Carlo on a scenario as well as on the baseline is only
# meaningful if the two use the SAME draws per iteration: the quantity of
# interest is the distribution of the *difference*, and independent sampling
# inflates its variance by roughly the sum of both variances, destroying the
# cancellation that makes a modest effect visible at all.
#
# Sharing one seeded Generator does NOT achieve that, which is the trap this
# code exists to avoid. Two sites consume a *data-dependent* number of draws
# from the stream:
#
#   * _enforce_physical_bounds rejection-resamples up to 100 times whenever a
#     draw lands non-positive;
#   * normalize_tc_updates (and _redraw_infeasible_role_tcs) resample a TC
#     group in a retry loop whose count depends on the group's draws.
#
# On a shared stream that count shifts every later draw, and the stream
# desynchronises from the first rejection onward — silently.
#
# The fix is to stop sharing a stream at all: derive an independent substream
# per (seed, iteration, identity). For a parameter the identity is its name
# (or its flow_group); for a TC-group retry it is the GROUP — element,
# process, inflow and window — never the system being solved. The retry reads
# nothing from the system but the outflow count and the role set, so a group
# no scenario touches realises identically in every system. (Until 2026-10-20
# the retry stream was keyed per system, which desynchronised 86 of 2,000
# iterations of the JIE R1 paired run.)
#
# A parameter's realised value then
# depends only on its own identity, never on which *other* parameters exist or
# on how many draws they consumed. That makes pairing structural rather than a
# property of call counts, and it is also what lets a scenario add or disable
# its own MC parameters without shifting anyone else's draws.


def _groupable(param_name, defn):
    """True for kinds that may share a draw: flows and FOMP/DSM constants."""
    real = mc_validation.base_name(param_name, defn)
    return mc_validation.classify_parameter(real) in mc_validation.GROUPABLE_KINDS


def _share_group_draws(sampled_params, uncertainty_params):
    """Unpaired mode: give every member of a shared-draw group one value.

    Groups are keyed by (flow_group, start_year, end_year), so different year
    windows stay independent. The value is the alphabetically first member's
    draw — the same representative the paired sampler uses, so both modes
    resolve a group identically.
    """
    groups: dict = {}
    for name, defn in uncertainty_params.items():
        grp = defn.get("flow_group")
        if grp and _groupable(name, defn):
            window = (defn.get("start_year"), defn.get("end_year"))
            groups.setdefault((grp, window), []).append(name)
    for members in groups.values():
        if len(members) < 2:
            continue
        shared = sampled_params.get(min(members))
        if shared is None:
            continue
        for m in members:
            if m in sampled_params:
                sampled_params[m] = shared
    return sampled_params


def _draw_key(param_name, defn):
    """The identity a parameter's draw stream is keyed on.

    Members of a ``flow_group`` share one key so they share one draw — the
    grouping mechanism, expressed through the stream rather than by overwriting
    values afterwards. The year window is part of the key because the same
    parameter may carry several independent windowed entries.
    """
    window = (defn.get("start_year"), defn.get("end_year"))
    group = defn.get("flow_group")
    if group:
        return f"group::{group}::{window[0]}::{window[1]}"
    return f"{param_name}::{window[0]}::{window[1]}"


def _param_rng(seed, iteration, key):
    """An independent draw stream for one parameter in one iteration.

    ``zlib.crc32`` rather than ``hash()``: Python's ``hash()`` is salted per
    process, which would make runs irreproducible across invocations.
    """
    return np.random.default_rng(
        np.random.SeedSequence([int(seed), int(iteration), zlib.crc32(key.encode())])
    )


def _sample_parameters_paired(uncertainty_params, seed, iteration, stats=None):
    """Sample every parameter from its own substream, bounds included.

    Equivalent in intent to ``sample_parameters`` followed by
    ``_enforce_physical_bounds``, but each parameter's rejection retries draw
    from that parameter's own stream, so they cannot disturb any other.

    ``flow_group`` members are resolved by drawing once per group — using the
    lexicographically first member's definition, so the result does not depend
    on dict ordering — and assigning that value to every member.
    """
    # Group members first, so a group is drawn once rather than per member.
    groups: dict = {}
    for name, defn in uncertainty_params.items():
        key = _draw_key(name, defn)
        groups.setdefault(key, []).append(name)

    sampled: dict = {}
    for key, members in groups.items():
        representative = min(members)  # deterministic, unlike dict order
        defn = uncertainty_params[representative]
        rng = _param_rng(seed, iteration, key)
        value = sample_parameters({representative: defn}, rng=rng)[representative]
        value = _enforce_physical_bounds_one(
            representative, defn, value, rng, stats=stats
        )
        for member in members:
            sampled[member] = value
    return sampled


def validate_mc_parameters(mc_params_df, mfa_system, uncertainty_params=None):
    """Validates Monte Carlo parameters to ensure mass balance and prevent conflicts.

    Parameters
    ----------
    mc_params_df : pd.DataFrame
        DataFrame of Monte Carlo parameters loaded from Excel.
    mfa_system : odym.MFAsystem
        The MFA system to validate against.
    uncertainty_params : dict, optional
        Parsed uncertainty definitions (from load_uncertainty_definitions).
        When provided, enables TC group bounds compatibility checks.

    Returns
    -------
    tuple
        A tuple containing:
        - validated_params_df (pd.DataFrame): The validated parameters DataFrame.
        - warnings (list): A list of warning strings for any issues found.
    """
    warnings = []
    validated_params = mc_params_df.copy()
    # Normalise column name: new sheets use MC_Parameter_ID, legacy uses Parameter_Name
    if (
        "MC_Parameter_ID" in validated_params.columns
        and "Parameter_Name" not in validated_params.columns
    ):
        validated_params = validated_params.rename(
            columns={"MC_Parameter_ID": "Parameter_Name"}
        )

    # Check for dynamic TC conflicts
    dynamic_tc_processes = set()
    for flow in mfa_system.FlowDict.values():
        if hasattr(flow, "TC") and isinstance(flow.TC, np.ndarray) and len(flow.TC) > 1:
            process_id = flow.P_Start
            dynamic_tc_processes.add(process_id)

    # Check for TC mass balance issues
    tc_params = validated_params[
        validated_params["Parameter_Name"].str.startswith("TC_", na=False)
    ]

    # Extract process IDs from all TC params and check once per process
    for _, row in tc_params.iterrows():
        tc_name = row["Parameter_Name"]
        # Extract process ID from TC name
        # Supports both formats: TC_05_06 -> process 5, TC_E2_11_00 -> process 11
        try:
            parts = tc_name.split("_")
            if parts[1].startswith("E") and len(parts) >= 4:
                # Element-specific format: TC_E2_11_00
                process_id = int(parts[2])
            else:
                # Standard format: TC_05_06
                process_id = int(parts[1])

            # Check if this process has dynamic TCs
            if process_id in dynamic_tc_processes:
                warnings.append(
                    f"⚠️ WARNING: {tc_name} conflicts with dynamic TCs in process {process_id}"
                )

            # Outflow coverage of the TC group: mc_validation.tc_coverage_issues
            # (appended at the end of this function).

        except (ValueError, IndexError):
            warnings.append(f"⚠️ WARNING: Could not parse process ID from {tc_name}")

    # --- TC group bounds compatibility check ---
    if uncertainty_params:
        tc_groups = _group_tc_params(uncertainty_params)

        process_name_map = {p.ID: p.Name for p in mfa_system.ProcessList}

        for (elem_prefix, process_id, via, window), group in tc_groups.items():
            if len(group) < 2:
                continue

            proc_name = process_name_map.get(process_id, f"ID {process_id}")
            elem_label = f" [{elem_prefix}]" if elem_prefix else ""
            if via is not None:
                elem_label += f" [inflow from P{via}]"
            if window != (None, None):
                elem_label += f" [years {window[0] or '…'}–{window[1] or '…'}]"

            # Check if all TCs in this group have min/max bounds
            bounds = {}
            missing_bounds = []
            for tc_name, defn in group.items():
                tc_min = defn.get("min")
                tc_max = defn.get("max")
                if tc_min is not None and tc_max is not None:
                    bounds[tc_name] = (tc_min, tc_max)
                else:
                    missing_bounds.append(tc_name)

            if missing_bounds:
                warnings.append(
                    f"   TC group {proc_name}{elem_label}: "
                    f"{', '.join(missing_bounds)} missing Min/Max bounds "
                    f"-- rejection sampling disabled, using proportional normalization."
                )
                continue

            # Check feasibility: sum(min) <= 1.0 and sum(max) >= 1.0
            sum_min = sum(b[0] for b in bounds.values())
            sum_max = sum(b[1] for b in bounds.values())

            if sum_min > 1.0:
                warnings.append(
                    f"   INFEASIBLE: TC group {proc_name}{elem_label}: "
                    f"sum(Min) = {sum_min:.4f} > 1.0 -- no valid combination exists. "
                    f"Please widen the parameter ranges."
                )
            elif sum_max < 1.0:
                warnings.append(
                    f"   INFEASIBLE: TC group {proc_name}{elem_label}: "
                    f"sum(Max) = {sum_max:.4f} < 1.0 -- no valid combination exists. "
                    f"Please widen the parameter ranges."
                )
            else:
                warnings.append(
                    f"   TC group {proc_name}{elem_label}: bounds compatible "
                    f"(sum min={sum_min:.3f}, sum max={sum_max:.3f}). "
                    f"Rejection sampling enabled."
                )

    # --- Shared-draw group validation (flows, FOMP/DSM constants) ---
    if uncertainty_params:
        flow_group_registry: dict = {}
        for pname, defn in uncertainty_params.items():
            grp = defn.get("flow_group")
            if not grp:
                continue
            if not _groupable(pname, defn):
                continue  # error raised via mc_validation.operation_issues
            # Group by (name, time-window) so different windows of the same flow are validated separately
            _window = (defn.get("start_year"), defn.get("end_year"))
            flow_group_registry.setdefault((grp, _window), []).append(pname)

        for (grp, _window), members in flow_group_registry.items():
            _win_str = f" [years {_window[0]}–{_window[1]}]" if any(_window) else ""
            if len(members) == 1:
                warnings.append(
                    f"   WARNING: MC_Flow_Group '{grp}'{_win_str} has only one member ('{members[0]}'). "
                    f"A group needs at least two members to have an effect."
                )
                continue

            # Inconsistent operations: raised via mc_validation.flow_group_issues.

            # Check consistent distribution type across group members
            dists = {uncertainty_params[m]["distribution"] for m in members}
            if len(dists) > 1:
                warnings.append(
                    f"   WARNING: MC_Flow_Group '{grp}'{_win_str} — members have different distribution "
                    f"types {dists}. Only one member's definition is drawn (the "
                    f"alphabetically first); other distributions are ignored."
                )
            else:
                warnings.append(
                    f"   Draw group '{grp}'{_win_str}: {len(members)} members share one sample "
                    f"({list(dists)[0]}). Members: {members}"
                )

    # --- Operator and year-bound validation per parameter type ---
    # The ERROR rules (operation per parameter kind, windows on DSM/FOMP,
    # flow groups on non-flows, recalcitrant rows) live in mc_validation and
    # RAISE at the end of this function. They used to be printed as "ERROR"
    # while the run continued — a 'multiply' on a DSM lifetime then used the
    # factor (~1.0) as the lifetime in years. Only the advisory warnings stay.
    if uncertainty_params:
        dynamic_tc_names = set()
        for pname, param in mfa_system.ParameterDict.items():
            vals = getattr(param, "Values", None)
            if vals is not None and hasattr(vals, "__len__") and len(vals) > 1:
                dynamic_tc_names.add(pname)

        for pname, defn in uncertainty_params.items():
            if not pname.startswith("TC_"):
                continue
            has_window = "start_year" in defn or "end_year" in defn
            # A windowed TC may be keyed as TC_x::N; check the real name.
            base_tc = defn.get("tc_id", pname)
            if has_window and base_tc not in dynamic_tc_names:
                warnings.append(
                    f"   WARNING: '{base_tc}' — start_year/end_year specified, but this TC "
                    f"is static. The solver applies a windowed TC draw only to dynamic "
                    f"TCs, so this draw is dropped (the run stops in the pre-flight check)."
                )
            # Absurdly large std on a fraction is almost certainly a
            # data-entry error (e.g. a percent value entered as 5 not 0.05).
            std = defn.get("std")
            if std is not None and std > 1.0:
                warnings.append(
                    f"   WARNING: '{base_tc}' — StdDev={std:g} is very large for a "
                    f"transfer coefficient (fractions live in [0, 1]). "
                    f"Did you mean {std / 100:g}? Draws will mostly fall outside [0, 1]."
                )

    # --- Overlapping-window check for multi-window TCs ---
    # The same TC may appear in several rows, one per year window. Overlapping
    # windows are allowed (later insertion-order entry wins in the overlap), but
    # they are usually a mistake, so warn.
    if uncertainty_params:
        windows_by_tc: dict = {}
        for pname, defn in uncertainty_params.items():
            if not pname.startswith("TC_"):
                continue
            base_tc = defn.get("tc_id", pname)
            sy = defn.get("start_year")
            ey = defn.get("end_year")
            if sy is None and ey is None:
                continue
            lo = sy if sy is not None else -(10**9)
            hi = ey if ey is not None else (10**9)
            windows_by_tc.setdefault(base_tc, []).append((lo, hi, sy, ey))

        for base_tc, wins in windows_by_tc.items():
            wins.sort()
            for a, b in zip(wins, wins[1:]):
                if a[1] >= b[0]:  # a.hi overlaps b.lo
                    warnings.append(
                        f"   WARNING: '{base_tc}' has overlapping year windows "
                        f"({a[2] or '…'}–{a[3] or '…'} and {b[2] or '…'}–{b[3] or '…'}). "
                        f"In the overlap the later-defined window wins."
                    )

    # --- Shared rules (mc_validation): errors raise, warnings are reported ---
    if uncertainty_params:
        issues = mc_validation.definitions_issues(uncertainty_params)
        issues += mc_validation.tc_coverage_issues(
            [(k, d) for k, d in uncertainty_params.items() if k.startswith("TC_")],
            _outflows_by_process(mfa_system),
            # Role processes are never normalised: their remainder flow takes
            # what the drawn shares leave, so a partial group is intended.
            skip_processes=set(getattr(mfa_system, "_flow_roles", None) or {}),
            process_names={p.ID: p.Name for p in mfa_system.ProcessList},
        )
        mc_validation.raise_if_errors(issues)
        warnings.extend(f"   WARNING: {i.message}" for i in mc_validation.warnings_(issues))

    return validated_params, warnings


def _outflows_by_process(mfa_system):
    """``{process_id: [(flow_id, to_process), ...]}`` from an ODYM system."""
    out: dict = {}
    for fid, flow in mfa_system.FlowDict.items():
        out.setdefault(flow.P_Start, []).append((fid, getattr(flow, "P_End", None)))
    for flows in out.values():
        flows.sort(key=lambda t: str(t[0]))
    return out


def _dsm_slot(param_name):
    """``(process_id, param_base, category_idx, output_idx)`` for a DSM name, else None."""
    try:
        process_id = int(param_name.split("_")[0][1:])
        clean = "_".join(param_name.split("_")[1:]).replace("_[%]", "").replace("[%]", "")
        if "_Cat_" not in clean:
            return None
        param_base, cat = clean.split("_Cat_")
        output_idx = None
        if param_base.startswith("DSM_Output_") and param_base.endswith("_Split"):
            output_idx = int(param_base.split("_")[2]) - 1
        return process_id, param_base, int(cat) - 1, output_idx
    except (ValueError, IndexError):
        return None


def _engine_baseline(name, mfa_system, dsm_params, fomp_params):
    """The model's deterministic value of an MC parameter, or None.

    None also when the value is not a single number (a dynamic TC, a flow
    series) — the band/multiply rules then have nothing to compare against.
    """
    kind = mc_validation.classify_parameter(name)
    try:
        if kind == "dsm":
            slot = _dsm_slot(name)
            if slot is None or slot[0] not in (dsm_params or {}):
                return None
            pid, base, cat, out_idx = slot
            p = dsm_params[pid]
            lt = p.get("lifetimes", {})
            seq = {
                "DSM_Lifetime_Mean": lt.get("Mean"),
                "DSM_Lifetime_StdDev": lt.get("StdDev"),
                "DSM_Lifetime_Shape": lt.get("Shape"),
                "DSM_Lifetime_Scale": lt.get("Scale"),
                "DSM_Inflow_Split": p.get("inflow_split"),
            }.get(base)
            if out_idx is not None:
                cats = p.get("output_splits") or []
                seq = cats[cat] if cat < len(cats) else None
                cat = out_idx
            if seq is None or cat >= len(seq) or seq[cat] is None:
                return None
            v = float(seq[cat])
            return None if np.isnan(v) else v
        if kind == "fomp":
            pid = int(name[1:].split("_")[0])
            v = (fomp_params or {}).get(pid, {}).get(name.split("_", 1)[1])
            return None if v is None else float(v)
        if kind in ("tc", "other"):
            param = mfa_system.ParameterDict.get(name)
            if param is None or getattr(param, "Values", None) is None:
                return None
            vals = np.atleast_1d(np.asarray(param.Values, dtype=float))
            if vals.size == 0 or not np.allclose(vals, vals.flat[0]):
                return None
            return float(vals.flat[0])
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        return None
    return None


def _target_issues(
    uncertainty_params, mfa_system, dsm_params, fomp_params, process_logic_map,
    substitution_params,
):
    """Rows that are drawn but never reach the solved system (mc_validation).

    A flow the solver recomputes, a DSM/FOMP name the logic does not read, a TC
    window that does not fit the TC's kind, a flow content fraction, a name
    that matches nothing. ``run_mc_simulation`` used to print the last kind as a
    warning only, and the others not at all.
    """
    flows = getattr(mfa_system, "FlowDict", None) or {}
    params = getattr(mfa_system, "ParameterDict", None) or {}
    elements = list(getattr(mfa_system, "Elements", None) or [])
    computed = mc_validation.computed_flow_reasons(
        {fid: getattr(fl, "P_Start", None) for fid, fl in flows.items()},
        process_logic_map, dsm_params, substitution_params,
    )
    content = {f"{e}_{fid}" for e in elements for fid in flows}
    dsm_params = dsm_params or {}
    fomp_params = fomp_params or {}
    issues: list = []
    seen: set = set()
    for key, defn in uncertainty_params.items():
        real = mc_validation.base_name(key, defn)
        kind = mc_validation.classify_parameter(real)
        if kind == "tc":
            if real in params and (real, key) not in seen:
                seen.add((real, key))
                vals = getattr(params[real], "Values", None)
                dynamic = isinstance(vals, np.ndarray) and vals.ndim >= 1 and vals.size > 1
                varies = dynamic and not np.allclose(vals, vals.flat[0])
                iss = mc_validation.tc_time_issue(key, defn, dynamic=dynamic, varies=varies)
                if iss is not None:
                    issues.append(iss)
            continue
        if real in seen:
            continue
        seen.add(real)
        iss = None
        if kind == "flow":
            if real in computed:
                iss = mc_validation.MCIssue(
                    "error", real, "", None, mc_validation.computed_flow_rule(computed[real])
                )
        elif kind == "dsm":
            parsed = mc_validation.parse_dsm_parameter(real)
            proc = dsm_params.get(parsed[0]) if parsed else None
            n_cat = lt_type = None
            shape_scale = False
            if proc is not None:
                lt = proc.get("lifetimes") or {}
                n_cat = len(proc.get("inflow_split") or lt.get("Mean") or [])
                i = parsed[2] - 1
                # The engine's default lifetime type is Normal (dsm_model).
                types = lt.get("Type") or "Normal"
                lt_type = types[i] if isinstance(types, list) and i < len(types) else (
                    types if not isinstance(types, list) else None)

                def _given(seq):
                    return bool(seq) and 0 <= i < len(seq) and seq[i] is not None

                shape_scale = _given(lt.get("Shape")) and _given(lt.get("Scale"))
            iss = mc_validation.dsm_target_issue(
                real, is_dsm_process=proc is not None, n_categories=n_cat or 0,
                lifetime_type=lt_type, has_shape_scale=shape_scale,
            )
        elif kind == "fomp":
            try:
                pid = int(real[1:].split("_")[0])
            except ValueError:
                pid = None
            iss = mc_validation.fomp_target_issue(real, is_fomp_process=pid in fomp_params)
        elif real in content:
            iss = mc_validation.content_fraction_issue(real)
        elif mc_validation.scenario_parameter_type(real) == "IS":
            iss = mc_validation.initial_stock_issue(real)
        elif real not in params:
            # Not a TC/flow/DSM/FOMP name and not registered in ParameterDict
            # (FlowCap caps are): nothing applies it.
            iss = mc_validation.unknown_name_issue(real)
        if iss is not None:
            issues.append(iss)
    return issues


def preflight_validate(
    uncertainty_params, mfa_system, dsm_params, fomp_params, process_logic_map=None,
    substitution_params=None,
):
    """Model-aware MC checks, run once before the first iteration.

    Complements the row rules the loaders already enforce with the ones that
    need the model: a ``multiply`` on a DSM/FOMP constant must have a baseline
    to scale, a ``set`` row's band should contain the baseline, and a TC group
    should cover every outflow of its process. Errors raise ONE ValueError
    listing every bad row; warnings are printed. The row rules are re-checked
    too (errors only — the loader already printed their warnings), so a caller
    that built ``uncertainty_params`` by hand is covered.

    Returns the list of model-aware warnings (``mc_validation.MCIssue``).
    """
    if not uncertainty_params:
        return []
    issues = mc_validation.definitions_issues(uncertainty_params)
    context: list = []
    for key, defn in uncertainty_params.items():
        real = mc_validation.base_name(key, defn)
        baseline = _engine_baseline(real, mfa_system, dsm_params, fomp_params)
        iss = mc_validation.multiply_baseline_issue(
            key, defn, baseline is not None and baseline != 0.0
        )
        if iss is not None:
            context.append(iss)
        iss = mc_validation.baseline_band_issue(key, defn, baseline)
        if iss is not None:
            context.append(iss)

    issues += mc_validation.unknown_tc_issues(
        [(k, d) for k, d in uncertainty_params.items() if k.startswith("TC_")],
        [k for k in getattr(mfa_system, "ParameterDict", {}) if str(k).startswith("TC_")],
    )
    context += _target_issues(
        uncertainty_params, mfa_system, dsm_params, fomp_params, process_logic_map,
        substitution_params,
    )

    logic = process_logic_map or {}
    self_normalising = {
        pid for pid, lg in logic.items() if str(lg) in ("DSM", "DSM_Component")
    } | set(getattr(mfa_system, "_flow_roles", None) or {})
    context += mc_validation.tc_coverage_issues(
        [(k, d) for k, d in uncertainty_params.items() if k.startswith("TC_")],
        _outflows_by_process(mfa_system),
        skip_processes=self_normalising,
        process_names={p.ID: p.Name for p in getattr(mfa_system, "ProcessList", [])},
    )
    mc_validation.raise_if_errors(issues + context)
    mc_validation.print_warnings(context)
    return mc_validation.warnings_(context)


def _resolve_constant_draw(param_name, drawn, baseline, uncertainty_params):
    """The value a DSM/FOMP constant takes for one draw.

    ``set`` (the default): the draw IS the value. ``multiply``: the draw is a
    factor on the baseline (the scenario-modified value when MC runs inside a
    scenario). Before this existed a 'multiply' row used the factor itself, so
    a lifetime of 20 years became ~1.0 years with no error.
    """
    defn = (uncertainty_params or {}).get(param_name) or {}
    op = mc_validation.normalise_operation(defn.get("operation"))
    if op != "multiply":
        return drawn
    if baseline is None:
        raise ValueError(
            f"MC {param_name}: 'multiply' needs a baseline value to scale, but "
            f"the model has none for this parameter. Use 'set' instead."
        )
    return float(baseline) * drawn


def apply_dsm_parameter_updates(dsm_params, sampled_params, uncertainty_params=None):
    """Applies Monte Carlo sampled parameter values to DSM processes.

    Parameters
    ----------
    dsm_params : dict
        The original DSM parameters dictionary, keyed by process ID.
    sampled_params : dict
        A dictionary of parameter values sampled for a single MC iteration.
    uncertainty_params : dict, optional
        The uncertainty definitions. Needed only to honour ``operation:
        multiply`` (factor x baseline); without it every draw is absolute.

    Returns
    -------
    dict
        An updated copy of the DSM parameters dictionary with sampled values applied.
    """
    updated_dsm_params = copy.deepcopy(dsm_params)

    # Track which splits were modified so we can normalize them afterward
    modified_inflow_splits = set()
    modified_output_splits = set()  # (process_id, category_idx)

    for param_name, sampled_value in sampled_params.items():
        # Check if this is a DSM parameter (contains _DSM_)
        if "_DSM_" not in param_name:
            continue

        try:
            # Extract process ID from parameter name (e.g., "P08_DSM_Lifetime_Mean_Cat_1" -> 8)
            if not param_name.startswith("P"):
                continue

            process_id = int(param_name.split("_")[0][1:])  # Extract ## from P##

            if process_id not in updated_dsm_params:
                print(
                    f"⚠️ WARNING: Process {process_id} not found in DSM parameters for {param_name}"
                )
                continue

            # Remove P##_ prefix and [%] if present
            param_name_clean = "_".join(param_name.split("_")[1:])
            param_name_clean = param_name_clean.replace("_[%]", "").replace("[%]", "")

            # Parse DSM parameter name (e.g., "DSM_Lifetime_Mean_Cat_1")
            if "_Cat_" not in param_name_clean:
                print(
                    f"⚠️ WARNING: DSM parameter '{param_name}' does not follow expected naming convention (P##_DSM_..._Cat_#)"
                )
                continue

            parts = param_name_clean.split("_Cat_")
            param_base = parts[0]  # e.g., "DSM_Lifetime_Mean"
            category_idx = int(parts[1]) - 1  # Convert to 0-based index

            # 'multiply' rows carry a factor: resolve it against the baseline.
            baseline = _engine_baseline(param_name, None, dsm_params, None)
            sampled_value = _resolve_constant_draw(
                param_name, sampled_value, baseline, uncertainty_params
            )

            # Map parameter to DSM structure and apply sampled value
            if param_base == "DSM_Lifetime_Mean":
                if category_idx < len(
                    updated_dsm_params[process_id]["lifetimes"]["Mean"]
                ):
                    updated_dsm_params[process_id]["lifetimes"]["Mean"][
                        category_idx
                    ] = sampled_value
            elif param_base == "DSM_Lifetime_StdDev":
                if category_idx < len(
                    updated_dsm_params[process_id]["lifetimes"]["StdDev"]
                ):
                    updated_dsm_params[process_id]["lifetimes"]["StdDev"][
                        category_idx
                    ] = sampled_value
            elif param_base == "DSM_Lifetime_Shape":
                shapes = updated_dsm_params[process_id]["lifetimes"].setdefault(
                    "Shape",
                    [None] * len(updated_dsm_params[process_id]["inflow_split"]),
                )
                if category_idx < len(shapes):
                    shapes[category_idx] = sampled_value
            elif param_base == "DSM_Lifetime_Scale":
                scales = updated_dsm_params[process_id]["lifetimes"].setdefault(
                    "Scale",
                    [None] * len(updated_dsm_params[process_id]["inflow_split"]),
                )
                if category_idx < len(scales):
                    scales[category_idx] = sampled_value
            elif param_base == "DSM_Inflow_Split":
                if category_idx < len(updated_dsm_params[process_id]["inflow_split"]):
                    updated_dsm_params[process_id]["inflow_split"][category_idx] = (
                        sampled_value
                    )
                    modified_inflow_splits.add(process_id)

            elif param_base.startswith("DSM_Output_") and param_base.endswith("_Split"):
                # Extract output number (e.g., "DSM_Output_1_Split_Cat_2" -> output 0, cat 1)
                output_num = int(param_base.split("_")[2]) - 1
                if category_idx < len(updated_dsm_params[process_id]["output_splits"]):
                    if output_num < len(
                        updated_dsm_params[process_id]["output_splits"][category_idx]
                    ):
                        updated_dsm_params[process_id]["output_splits"][category_idx][
                            output_num
                        ] = sampled_value
                        modified_output_splits.add((process_id, category_idx))

        except (ValueError, IndexError) as e:
            print(f"⚠️ WARNING: Could not parse DSM parameter name: {param_name} - {e}")
            continue

    # Normalize modified splits so they sum to 1.0
    for process_id in modified_inflow_splits:
        splits = updated_dsm_params[process_id]["inflow_split"]
        total = sum(splits)
        if total > 0:
            updated_dsm_params[process_id]["inflow_split"] = [s / total for s in splits]

    for process_id, cat_idx in modified_output_splits:
        splits = updated_dsm_params[process_id]["output_splits"][cat_idx]
        total = sum(splits)
        if total > 0:
            updated_dsm_params[process_id]["output_splits"][cat_idx] = [
                s / total for s in splits
            ]

    return updated_dsm_params


def effective_dsm_split_samples(sampled_params, updated_dsm_params):
    """Returns the *effective* (post-normalization) value of every sampled DSM split.

    :func:`apply_dsm_parameter_updates` renormalizes inflow and output splits so
    they sum to 1.0, so the raw draw in ``sampled_params`` is not the value the
    solver used. Lifetimes are already effective when drawn (bounds are enforced
    on the draw itself), and FOMP parameters are applied unchanged, so splits are
    the only DSM/FOMP entries that need this. Reads only — draws nothing.

    Returns
    -------
    dict
        ``{param_name: effective_value}`` for the DSM split parameters that could
        be resolved; other parameters are absent.
    """
    effective = {}
    for param_name in sampled_params:
        if "_DSM_" not in param_name or not param_name.startswith("P"):
            continue
        try:
            process_id = int(param_name.split("_")[0][1:])
            clean = "_".join(param_name.split("_")[1:])
            clean = clean.replace("_[%]", "").replace("[%]", "")
            if "_Cat_" not in clean or process_id not in updated_dsm_params:
                continue
            base, cat = clean.split("_Cat_")
            cat_idx = int(cat) - 1
            proc = updated_dsm_params[process_id]
            if base == "DSM_Inflow_Split":
                effective[param_name] = float(proc["inflow_split"][cat_idx])
            elif base.startswith("DSM_Output_") and base.endswith("_Split"):
                out_idx = int(base.split("_")[2]) - 1
                effective[param_name] = float(proc["output_splits"][cat_idx][out_idx])
        except (ValueError, IndexError, KeyError, TypeError):
            continue
    return effective


def apply_fomp_parameter_updates(fomp_params, sampled_params, uncertainty_params=None):
    """Applies Monte Carlo sampled parameter values to FOMP processes.

    Parameters
    ----------
    fomp_params : dict
        The original FOMP parameters dictionary, keyed by process ID.
    sampled_params : dict
        A dictionary of parameter values sampled for a single MC iteration.
    uncertainty_params : dict, optional
        The uncertainty definitions. Needed only to honour ``operation:
        multiply`` (factor x baseline); without it every draw is absolute.

    Returns
    -------
    dict
        An updated copy of the FOMP parameters dictionary with sampled values applied.
    """
    updated_fomp_params = copy.deepcopy(fomp_params)

    for param_name, sampled_value in sampled_params.items():
        # Check if this is a FOMP parameter (starts with P and contains FOMP-specific keywords)
        if param_name.startswith("P") and (
            "_decay_" in param_name or "_Inflow_fraction_f" in param_name
        ):
            try:
                # Extract process ID from parameter name (e.g., "P08_decay_k1 (Labile pool)" -> 8)
                process_id = int(param_name[1:].split("_")[0])

                # Extract the base parameter name (e.g., "decay_k1 (Labile pool)")
                base_param_name = param_name.split("_", 1)[1]  # Remove "P08_" prefix

                # Apply the sampled value to the correct process and parameter
                if process_id in updated_fomp_params:
                    updated_fomp_params[process_id][base_param_name] = (
                        _resolve_constant_draw(
                            param_name,
                            sampled_value,
                            fomp_params[process_id].get(base_param_name),
                            uncertainty_params,
                        )
                    )
                else:
                    print(
                        f"⚠️ WARNING: Process {process_id} not found in FOMP parameters for {param_name}"
                    )

            except (ValueError, IndexError) as e:
                print(
                    f"⚠️ WARNING: Could not parse FOMP parameter name: {param_name} - {e}"
                )
                continue

    return updated_fomp_params


def _parse_tc_group_key(tc_name):
    """Extracts (element_prefix, process_id, via) from a TC parameter name.

    ``via`` identifies the *inflow* an input-specific coefficient applies to
    (``TC_E1_09_27_via10``) and is ``None`` for an ordinary one. It belongs in
    the group key because the sum-to-1 invariant holds per inflow row: without
    it, a process's whole inflow x outflow matrix lands in a single group and
    normalisation rescales every coefficient by roughly 1/n_inflows -- believable
    output, broken mass balance, and no warning, because the n_outgoing guard
    below cannot trip when the group is larger than the outflow count rather
    than smaller.

    Parameters
    ----------
    tc_name : str
        TC parameter name, e.g. ``TC_05_06``, ``TC_E2_11_00`` or
        ``TC_E2_11_00_via04``.

    Returns
    -------
    tuple or None
        ``(element_prefix, process_id, via)`` on success, ``None`` on parse
        failure.
    """
    parts = tc_name.split("_")
    via = None
    if parts and parts[-1].startswith("via"):
        try:
            via = int(parts[-1][3:])
        except ValueError:
            return None
        parts = parts[:-1]
    try:
        if len(parts) > 1 and parts[1].startswith("E") and len(parts) >= 4:
            return (parts[1], int(parts[2]), via)
        else:
            return (None, int(parts[1]), via)
    except (ValueError, IndexError):
        return None


def _group_tc_params(uncertainty_params):
    """Groups TC uncertainty definitions by (element_prefix, process_id).

    Parameters
    ----------
    uncertainty_params : dict
        Full uncertainty definitions dict (keys are parameter names).

    Returns
    -------
    dict
        ``{(elem_prefix, process_id): {tc_name: definition_dict, ...}, ...}``
    """
    tc_groups = {}
    for tc_name, defn in uncertainty_params.items():
        if not tc_name.startswith("TC_"):
            continue
        base_key = _parse_tc_group_key(tc_name)
        if base_key is not None:
            # Include the year window in the key: TCs only need to sum to 1.0
            # together when they cover the same years (see normalize_tc_updates).
            window = (defn.get("start_year"), defn.get("end_year"))
            tc_groups.setdefault((*base_key, window), {})[tc_name] = defn
    return tc_groups


def _role_tc_total(tc_updates, mfa_system, elem_prefix, process_id, uncertainty_params=None):
    """Σ of one element's share coefficients of a role process, per year.

    Sampled values come from ``tc_updates``, all others from the system's
    parameters (every coefficient of a role process belongs to a share flow —
    remainder flows have none).

    A sampled value counts only in the years its MC row covers
    (``start_year``/``end_year``), exactly as the solver applies it; outside
    that window the coefficient keeps its baseline series. Checking a windowed
    draw against every year would reject draws that are feasible where they
    apply, because a sibling share may be large in years the draw never
    touches, and silently trim the sampled distribution (found 12.12.2026:
    a 2021-2124 draw of a collection share was capped by a landfill share that
    is non-zero only before 2005). Multi-window rows (``name::N``) are matched
    to their coefficient through ``tc_id``.
    """
    uncertainty_params = uncertainty_params or {}
    years = None
    total = 0.0
    for name, param in mfa_system.ParameterDict.items():
        if not name.startswith("TC_"):
            continue
        key = _parse_tc_group_key(name)
        if key is None or key[0] != elem_prefix or key[1] != process_id or key[2] is not None:
            continue
        value = param.Values
        for upd_name, upd in tc_updates.items():
            defn = uncertainty_params.get(upd_name, {})
            spec = upd if isinstance(upd, dict) else {}
            if spec.get("tc_id", defn.get("tc_id", upd_name)) != name:
                continue
            drawn = spec.get("value") if spec else upd
            start_y = spec.get("start_year", defn.get("start_year"))
            end_y = spec.get("end_year", defn.get("end_year"))
            base = np.asarray(value, dtype=float)
            if (start_y is None and end_y is None) or base.ndim == 0:
                value = drawn
                continue
            if years is None:
                years = np.asarray(mfa_system.IndexTable.Classification["Time"].Items)
            mask = np.ones(len(years), dtype=bool)
            if start_y is not None:
                mask &= years >= start_y
            if end_y is not None:
                mask &= years <= end_y
            value = np.array(np.broadcast_to(base, years.shape), dtype=float)
            drawn = np.asarray(drawn, dtype=float)
            value[mask] = drawn[mask] if drawn.shape == years.shape else drawn
        total = total + np.asarray(value, dtype=float)
    return np.atleast_1d(total)


def _redraw_infeasible_role_tcs(
    tc_updates,
    mfa_system,
    uncertainty_params,
    rng=None,
    max_retries=100,
    stats=None,
    rng_for_group=None,
):
    """Redraws sampled TCs of a role process whose shares exceed the inflow.

    The share coefficients of a Transformer with flow roles are absolute
    fractions of one inflow; the remainder flow takes the rest. A draw where
    they sum to more than 1 for an element is physically impossible (it would
    leave a negative remainder). It is redrawn — the sampled TCs of that
    process and element only — up to ``max_retries`` times. Every redraw is
    counted in ``stats["role_redraws"][process_id]``: rejection trims the
    tails of the input distributions, so it has to stay visible.

    The material coefficient (E1) is skipped: material is derived. For a
    ``Splitter_Remainder`` process it is the opposite — material is the only
    coefficient, and the check runs on it alone.

    ``rng_for_group`` (paired mode) maps a group key to that group's own
    stream, so the redraws of one group cannot depend on which system is being
    solved; without it every group redraws from ``rng``.

    Raises
    ------
    ValueError
        When no feasible draw is found.
    """
    role_processes = set(getattr(mfa_system, "_flow_roles", None) or {})
    if not role_processes or not uncertainty_params:
        return
    logic_map = getattr(mfa_system, "_process_logic_map", None) or {}
    splitter_rem = {
        pid for pid in role_processes
        if logic_map.get(pid) == _flow_roles.SPLITTER_REMAINDER_LOGIC
    }
    groups = {}
    for tc_name in tc_updates:
        if not tc_name.startswith("TC_"):
            continue
        base = uncertainty_params.get(tc_name, {}).get("tc_id", tc_name)
        key = _parse_tc_group_key(base)
        if key is None or key[1] not in role_processes:
            continue
        # Transformer roles: material (E1) is derived, so its group is skipped.
        # Splitter_Remainder: material is THE coefficient (one share per flow,
        # all elements alike), and the only group.
        is_material = key[0] in (None, "E1")
        if is_material != (key[1] in splitter_rem):
            continue
        groups.setdefault((key[0], key[1]), []).append(tc_name)

    for (elem_prefix, process_id), names in groups.items():
        attempts = 0
        group_rng = None
        while np.any(
            _role_tc_total(tc_updates, mfa_system, elem_prefix, process_id,
                           uncertainty_params) > 1.0 + 1e-12
        ):
            if attempts >= max_retries:
                raise ValueError(
                    f"Process {process_id} (flow roles), element {elem_prefix}: no "
                    f"draw with share coefficients summing to ≤ 1 found in "
                    f"{max_retries} attempts — the sampled ranges of {names} leave "
                    "no room for the remainder flow."
                )
            if group_rng is None:
                group_rng = (
                    rng_for_group(f"roles::{elem_prefix}::{process_id}")
                    if rng_for_group is not None
                    else rng
                )
            redraw = sample_parameters(
                {n: uncertainty_params[n] for n in names}, rng=group_rng
            )
            tc_updates.update(redraw)
            attempts += 1
        if attempts and stats is not None:
            redraws = stats.setdefault("role_redraws", {})
            redraws[process_id] = redraws.get(process_id, 0) + attempts


def normalize_tc_updates(
    tc_updates,
    mfa_system,
    uncertainty_params=None,
    max_retries=100,
    rng=None,
    rng_for_group=None,
    stats=None,
):
    """Normalizes sampled TC values so they sum to 1.0 per process and element.

    When ``uncertainty_params`` is provided and **all** TCs in a group have
    Min/Max bounds, this function uses *rejection sampling*: it normalizes the
    sampled values and checks whether every normalized value still falls within
    its defined [min, max] range. If not, it resamples from the original
    distributions and tries again (up to ``max_retries`` attempts).

    Falls back to simple proportional normalization when bounds are missing or
    rejection sampling cannot find a valid combination.

    Parameters
    ----------
    tc_updates : dict
        Dictionary of parameter names to sampled values. Modified in-place.
        Only entries starting with ``TC_`` are considered.
    mfa_system : odym.MFAsystem
        The MFA system, used to count outgoing flows per process.
    uncertainty_params : dict, optional
        Parsed uncertainty definitions. When provided, enables rejection
        sampling for groups where all TCs have min/max bounds.
    max_retries : int, optional
        Maximum number of resample attempts before falling back to
        proportional normalization. Default 100.
    rng : numpy.random.Generator, optional
        Stream for the rejection retries (unpaired mode).
    rng_for_group : callable, optional
        Paired mode: maps a group key (element, process, inflow, window) to
        that group's own stream. The retries of a group then never depend on
        the system being solved, so an untouched group realises identically
        in the baseline and every scenario. Takes precedence over ``rng``.
    stats : dict, optional
        When given, a rejection that gives up after ``max_retries`` and falls
        back to proportional normalization is counted in
        ``stats["tc_rejection_fallbacks"][process_id]``.

    Returns
    -------
    dict
        The same ``tc_updates`` dictionary with normalized TC values.
    """
    # Group TC entries from tc_updates by (element_prefix, process_id, window).
    # The year window is part of the key because two TCs are only mass-balance
    # siblings (must sum to 1.0) when they apply to the *same* years. Without
    # this, staggered windows of the same process would be normalized together.
    tc_groups = {}
    for tc_name, value in tc_updates.items():
        if not tc_name.startswith("TC_"):
            continue
        base_key = _parse_tc_group_key(tc_name)
        if base_key is None:
            continue
        defn = uncertainty_params.get(tc_name, {}) if uncertainty_params else {}
        window = (defn.get("start_year"), defn.get("end_year"))
        tc_groups.setdefault((*base_key, window), {})[tc_name] = value

    role_processes = set(getattr(mfa_system, "_flow_roles", None) or {})
    for (elem_prefix, process_id, via, window), group in tc_groups.items():
        if process_id in role_processes:
            # A remainder flow takes what these leave: never scale them to 1.
            continue  # feasibility (Σ ≤ 1) is enforced by _redraw_infeasible_role_tcs
        if len(group) < 2:
            continue  # Single TC — nothing to normalize

        # Count outgoing flows for this process. A group is one inflow's row for
        # an input-specific process, so the expected size is the outflow count
        # either way.
        n_outgoing = sum(
            1 for f in mfa_system.FlowDict.values() if f.P_Start == process_id
        )
        if len(group) < n_outgoing:
            # Not all outgoing flows are covered by this group, so proportional
            # normalization would silently redistribute mass across flows the
            # MC run never touched — skip it, but surface the gap: this is a
            # likely config error (an incomplete uncertainty-parameter group).
            where = f" inflow-from-P{via}" if via is not None else ""
            warnings.warn(
                f"normalize_tc_updates: TC group for element '{elem_prefix}' "
                f"process {process_id}{where} (window {window}) covers "
                f"{len(group)} of {n_outgoing} outgoing flows — skipping "
                f"normalization. "
                "Sampled values may not sum to 1.0, risking mass creation. "
                "Add uncertainty parameters for the missing flow(s).",
                UserWarning,
                stacklevel=2,
            )
            continue

        # Check if bounds are available for all TCs in this group
        bounds = {}
        if uncertainty_params:
            all_have_bounds = True
            for tc_name in group:
                defn = uncertainty_params.get(tc_name, {})
                tc_min = defn.get("min")
                tc_max = defn.get("max")
                if tc_min is not None and tc_max is not None:
                    bounds[tc_name] = (tc_min, tc_max)
                else:
                    all_have_bounds = False
                    break
            if not all_have_bounds:
                bounds = {}

        if not bounds:
            # No bounds available — proportional normalization only
            total = sum(group.values())
            if total > 0:
                for tc_name in group:
                    tc_updates[tc_name] = group[tc_name] / total
            continue

        # --- Rejection sampling with bounds ---
        accepted = False
        group_rng = None
        for attempt in range(max_retries):
            if attempt == 0:
                # First try: normalize the already-sampled values
                candidate = dict(group)
            else:
                # Resample just the TCs in this group from their distributions
                if group_rng is None:
                    group_rng = (
                        rng_for_group(
                            f"normalise::{elem_prefix}::{process_id}::{via}"
                            f"::{window[0]}::{window[1]}"
                        )
                        if rng_for_group is not None
                        else rng
                    )
                tc_subset = {tc_name: uncertainty_params[tc_name] for tc_name in group}
                candidate = sample_parameters(tc_subset, rng=group_rng)

            total = sum(candidate.values())
            if total <= 0:
                continue
            normalized = {k: v / total for k, v in candidate.items()}

            # Check if all normalized values are within bounds
            within_bounds = all(
                bounds[tc_name][0] <= normalized[tc_name] <= bounds[tc_name][1]
                for tc_name in normalized
            )

            if within_bounds:
                accepted = True
                for tc_name, value in normalized.items():
                    tc_updates[tc_name] = value
                break

        if not accepted:
            # Fallback to proportional normalization of original samples
            elem_label = f" [{elem_prefix}]" if elem_prefix else ""
            print(
                f"   [MC] Rejection sampling failed after {max_retries} attempts "
                f"for process {process_id}{elem_label}. "
                f"Using proportional normalization (values may exceed defined bounds)."
            )
            if stats is not None:
                fallbacks = stats.setdefault("tc_rejection_fallbacks", {})
                fallbacks[process_id] = fallbacks.get(process_id, 0) + 1
            total = sum(group.values())
            if total > 0:
                for tc_name in group:
                    tc_updates[tc_name] = group[tc_name] / total

    return tc_updates


#: Sampled parameters matching these name markers must be strictly positive
#: (mean lifetimes, Weibull shape/scale, first-order decay constants) or
#: non-negative (lifetime standard deviations). Draws outside the valid range
#: are rejection-resampled to preserve the distribution shape within bounds.
_STRICTLY_POSITIVE_MARKERS = (
    "_DSM_Lifetime_Mean",
    "_DSM_Lifetime_Shape",
    "_DSM_Lifetime_Scale",
    "_decay_",
)
_NON_NEGATIVE_MARKERS = ("_DSM_Lifetime_StdDev",)


def _enforce_physical_bounds(
    sampled_params, uncertainty_params, rng=None, max_retries=100, stats=None
):
    """Rejection-resample physically impossible draws (negative rates/lifetimes).

    Modifies ``sampled_params`` in place and returns it. If a valid draw
    cannot be found within ``max_retries`` (a distribution with almost all
    mass below zero), the value is clamped to a small positive epsilon and a
    warning is printed — such a distribution definition is almost certainly
    a data-entry error.
    """
    for param_name, value in sampled_params.items():
        sampled_params[param_name] = _enforce_physical_bounds_one(
            param_name,
            uncertainty_params.get(param_name),
            value,
            rng,
            max_retries=max_retries,
            stats=stats,
        )
    return sampled_params


def _enforce_physical_bounds_one(
    param_name, defn, value, rng, max_retries=100, stats=None
):
    """Bounds enforcement for a single parameter — the per-parameter core.

    Factored out so paired sampling can run it on that parameter's own
    substream: the retry count is data-dependent, so on a shared stream it
    shifts every subsequent draw (see the paired-sampling note at the top of
    this module). A clamp after ``max_retries`` is counted in
    ``stats["physical_bound_clamps"][param_name]`` when ``stats`` is given.
    """
    strictly_positive = any(m in param_name for m in _STRICTLY_POSITIVE_MARKERS)
    non_negative = any(m in param_name for m in _NON_NEGATIVE_MARKERS)
    if not (strictly_positive or non_negative):
        return value

    def _valid(v):
        return v > 0 if strictly_positive else v >= 0

    if _valid(value):
        return value

    resampled = False
    if defn:
        for _ in range(max_retries):
            value = sample_parameters({param_name: defn}, rng=rng)[param_name]
            if _valid(value):
                resampled = True
                break

    if not resampled:
        epsilon = 1e-9
        print(
            f"[MC] WARNING: {param_name} produced no physically valid draw "
            f"after {max_retries} attempts — clamped to {epsilon}. "
            f"Check its distribution definition."
        )
        value = epsilon if strictly_positive else 0.0
        if stats is not None:
            clamps = stats.setdefault("physical_bound_clamps", {})
            clamps[param_name] = clamps.get(param_name, 0) + 1

    return value


_FALLBACK_COLUMNS = ("tc_rejection_fallbacks", "physical_bound_clamps")


def report_sampling_fallbacks(rows, label="[MC]"):
    """Totals of the two silent sampling fallbacks over a run, with a warning.

    ``rows`` are iteration result dicts. Returns ``(n_tc_rejection_fallbacks,
    n_physical_bound_clamps)``; prints one line per nonzero total. A counter
    that stayed 0 in every iteration is removed from the rows, so a healthy run
    keeps its result shape (as ``role_redraws`` appears only where it applies);
    the totals always go into ``mc_summary``.
    """
    n_fallbacks = sum(r.get("tc_rejection_fallbacks", 0) for r in rows)
    n_clamps = sum(r.get("physical_bound_clamps", 0) for r in rows)
    for column, total in zip(_FALLBACK_COLUMNS, (n_fallbacks, n_clamps)):
        if not total:
            for r in rows:
                r.pop(column, None)
    if n_fallbacks:
        print(
            f"{label} WARNING: {n_fallbacks} TC group draw(s) found no normalised "
            "combination inside the stated ranges and fell back to proportional "
            "normalisation (see the 'tc_rejection_fallbacks' column)."
        )
    if n_clamps:
        print(
            f"{label} WARNING: {n_clamps} draw(s) found no physically valid value "
            "and were clamped (see the 'physical_bound_clamps' column)."
        )
    return n_fallbacks, n_clamps


def _run_single_mc_iteration(
    iteration_num,
    mfa_system_setup,
    uncertainty_params,
    dsm_params,
    fomp_params,
    config,
    flow_tc_map,
    process_logic_map,
    rng=None,
    lfg_params=None,
    bom_params=None,
    flow_cap_params=None,
    substitution_params=None,
    paired_seed=None,
    presampled=None,
    system_key="baseline",
):
    """Runs a single iteration of the Monte Carlo simulation.

    This function samples all stochastic parameters, applies them to the system,
    runs the solver, and collects the results for this single iteration.

    Parameters
    ----------
    iteration_num : int
        The current iteration number (e.g., 1, 2, 3...).
    mfa_system_setup : odym.MFAsystem
        A clean, configured MFA system to use as a base.
    uncertainty_params : dict
        The dictionary of uncertainty definitions.
    dsm_params : dict
        Configuration dictionary for DSM processes.
    fomp_params : dict
        Configuration dictionary for FOMP processes.
    config : object
        The main configuration object.
    flow_tc_map : dict
        A map from Flow_IDs to their TC_IDs.
    process_logic_map : dict
        A map from Process_IDs to their logic.
    lfg_params, bom_params, flow_cap_params, substitution_params : dict, optional
        Module configuration dicts passed through to the solver unmodified
        (not sampled), so these process logic types stay active during MC.
    paired_seed : int, optional
        Enables paired sampling. When given, parameters are drawn from
        per-(seed, iteration, identity) substreams instead of from ``rng``, so
        this iteration realises identical values across every system solved
        from it. Required for a scenario-minus-baseline difference to mean
        anything; see the paired-sampling note at the top of this module.
        ``None`` keeps the legacy single-generator behaviour exactly.
    presampled : dict, optional
        Parameter values already drawn for this iteration by the caller —
        scenario lever draws, shared across the systems of one iteration.
        Applied on top of the sampled parameters.
    system_key : str
        Identifies which system is being solved ("baseline" or a scenario
        name). Deliberately NOT part of any draw key: the TC-group retry
        streams are keyed per group, so a group no scenario touches realises
        identically in every system (see the paired-sampling note at the top
        of this module).

    Returns
    -------
    dict
        A dictionary containing all the results for this single iteration:
        ``<param>_sample`` per drawn parameter, ``S_<stock>_<element>`` (plus
        ``_timeseries``) per stock, the mass-balance diagnostics, and — only
        when ``config.MC_RECORD_FLOWS`` is set — ``Q_<flow_id>_<element>``
        (plus ``_timeseries``) per flow. See :func:`_record_flow_results`.
    """
    # Counters of the silent fallbacks (rejection gave up, physical clamp):
    # recorded per iteration so a run can prove that none occurred.
    sample_stats = {}

    # --- 3a. Sample parameters ---
    if paired_seed is not None:
        # Paired mode: every parameter draws from its own (seed, iteration,
        # identity) substream, so this iteration's values are identical across
        # the baseline and every scenario solved against it. Group members and
        # bounds retries are handled inside; no consolidation pass is needed.
        sampled_params = _sample_parameters_paired(
            uncertainty_params, paired_seed, iteration_num, stats=sample_stats
        )
        if presampled is not None:
            # Scenario levers: drawn once by the caller for this iteration and
            # shared across the systems solved from it.
            sampled_params.update(presampled)
    else:
        sampled_params = sample_parameters(uncertainty_params, rng=rng)
        _enforce_physical_bounds(
            sampled_params, uncertainty_params, rng=rng, stats=sample_stats
        )

        # --- 3a2. Shared-draw groups: every member takes one member's draw ---
        _share_group_draws(sampled_params, uncertainty_params)

    # TC/DSM/FOMP entries only — F_... flows are handled separately
    tc_updates = {k: v for k, v in sampled_params.items() if not k.startswith("F_")}

    # --- 3b. Apply DSM parameter updates ---
    updated_dsm_params = apply_dsm_parameter_updates(
        dsm_params, sampled_params, uncertainty_params
    )

    # --- 3b2. Apply FOMP parameter updates ---
    updated_fomp_params = apply_fomp_parameter_updates(
        fomp_params, sampled_params, uncertainty_params
    )

    # --- 3b3. Build flow updates from F_... entries ---
    # List of (flow_id, spec) tuples — allows multiple windowed specs for the same flow
    flow_updates = []
    for param_name, sampled_value in sampled_params.items():
        if not param_name.startswith("F_"):
            continue
        defn = uncertainty_params.get(param_name, {})
        flow_id = defn.get(
            "flow_id", param_name
        )  # strips ::N suffix to get real flow name
        entry = {
            "value": sampled_value,
            "operation": defn.get("operation", "multiply"),
        }
        if "start_year" in defn:
            entry["start_year"] = defn["start_year"]
        if "end_year" in defn:
            entry["end_year"] = defn["end_year"]
        flow_updates.append((flow_id, entry))

    # --- 3d. Normalize TCs per process to maintain mass balance ---
    # Pass uncertainty_params to enable rejection sampling with bounds checking.
    # In paired mode every TC group retries from its OWN stream, keyed per
    # (seed, iteration, group) — never per system. The retry reads nothing from
    # the system but the outflow count and the role set, so a group that no
    # scenario touches realises identically in the baseline and every
    # scenario; a group a scenario does touch (suppressed member, lever)
    # differs, as it should.
    if paired_seed is not None:

        def rng_for_group(key):
            return _param_rng(paired_seed, iteration_num, key)

    else:
        rng_for_group = None
    normalize_tc_updates(
        tc_updates,
        mfa_system_setup,
        uncertainty_params=uncertainty_params,
        rng=rng,
        rng_for_group=rng_for_group,
        stats=sample_stats,
    )
    # Transformers with flow roles are not normalised; their share coefficients
    # only have to leave a non-negative remainder.
    role_stats = {}
    _redraw_infeasible_role_tcs(
        tc_updates,
        mfa_system_setup,
        uncertainty_params,
        rng=rng,
        stats=role_stats,
        rng_for_group=rng_for_group,
    )

    # --- 3d2. Upgrade year-windowed TC entries to dict format (after normalization) ---
    for param_name in list(tc_updates.keys()):
        if not param_name.startswith("TC_"):
            continue
        defn = uncertainty_params.get(param_name, {})
        start_y = defn.get("start_year")
        end_y = defn.get("end_year")
        if start_y is not None or end_y is not None:
            tc_updates[param_name] = {
                "value": tc_updates[param_name],
                "start_year": start_y,
                "end_year": end_y,
                # Real TC name for the solver's ParameterDict lookup (the dict
                # key itself may be ::N-suffixed for multi-window TCs).
                "tc_id": defn.get("tc_id", param_name),
            }

    # Log sampled values for the first 3 iterations only (to verify without flooding)
    if iteration_num <= 3:
        print(
            f"\n   --- Iteration {iteration_num} sampled values (post-normalization) ---"
        )
        for param, value in sampled_params.items():
            if param.startswith("TC_"):
                tc_val = tc_updates.get(param, value)
                normalized_val = tc_val["value"] if isinstance(tc_val, dict) else tc_val
                if abs(normalized_val - value) > 1e-8:
                    print(
                        f"   {param} = {value:.6f} -> {normalized_val:.6f} (normalized)"
                    )
                else:
                    print(f"   {param} = {value:.6f}")
            elif param.startswith("F_"):
                defn_log = uncertainty_params.get(param, {})
                op = defn_log.get("operation", "multiply")
                sy = defn_log.get("start_year", "—")
                ey = defn_log.get("end_year", "—")
                window = f"  [{sy}–{ey}]" if (sy != "—" or ey != "—") else ""
                grp = defn_log.get("flow_group")
                grp_tag = f"  group={grp}" if grp else ""
                flow_id = defn_log.get("flow_id", param)
                display = flow_id if flow_id == param else f"{flow_id} [{param}]"
                print(f"   {display} = {value:.6f}  op={op}{window}{grp_tag}")
            else:
                print(f"   {param} = {value:.6f}")

    # --- 3e. Run Solver ---
    # LFG/BOM/FlowCap params are passed through unmodified (not yet sampled),
    # so that processes with these logic types stay active during MC runs.
    mfa_system_run, _, solver_info = solver.run_mfa_calculation(
        mfa_system_setup,
        updated_dsm_params,
        updated_fomp_params,
        config,
        flow_tc_map=flow_tc_map,
        process_logic_map=process_logic_map,
        tc_updates=tc_updates,
        flow_updates=flow_updates if flow_updates else None,
        lfg_params=lfg_params or {},
        bom_params=bom_params or {},
        flow_cap_params=flow_cap_params or {},
        substitution_params=substitution_params or {},
        # Never raise on a hierarchy violation inside the loop: a raising
        # iteration is skipped, and dropping exactly the inconsistent draws
        # would bias the results without a trace. Count them instead.
        strict_hierarchy=False,
    )

    # --- 3f. Collect Results ---
    iteration_results = {
        "iteration": iteration_num,
        "converged": bool(solver_info.get("converged", True)),
        "hierarchy_over_flow_years": int(
            solver_info.get("hierarchy_over_flow_years", 0)
        ),
        # Both are 0 in a healthy run; nonzero means some draw left its stated
        # range (rejection gave up) or was clamped to a physical bound.
        "tc_rejection_fallbacks": int(
            sum(sample_stats.get("tc_rejection_fallbacks", {}).values())
        ),
        "physical_bound_clamps": int(
            sum(sample_stats.get("physical_bound_clamps", {}).values())
        ),
    }
    if getattr(mfa_system_setup, "_flow_roles", None):
        # Only for studies with flow roles, so no other results change shape.
        iteration_results["role_redraws"] = int(
            sum(role_stats.get("role_redraws", {}).values())
        )
    for param, value in tc_updates.items():
        # Windowed TCs are stored as dicts; record the scalar sample only.
        iteration_results[f"{param}_sample"] = (
            value["value"] if isinstance(value, dict) else value
        )
    # DSM splits are renormalized inside apply_dsm_parameter_updates, so the raw
    # draw above is not what the solver used. Record the effective value, as for
    # TCs — a sensitivity analysis on these columns must see the real inputs.
    for param, value in effective_dsm_split_samples(
        sampled_params, updated_dsm_params
    ).items():
        iteration_results[f"{param}_sample"] = value
    # Flow draws were NOT recorded, so only TC/DSM/FOMP samples were auditable.
    # That is the wrong half to omit: shared flow uncertainty (a `flow_group`
    # over input flows) is usually the family that makes a paired comparison
    # work, and without these columns nobody can check that the baseline and a
    # scenario really did draw the same values.
    for param, value in sampled_params.items():
        if param.startswith("F_"):
            iteration_results[f"{param}_sample"] = value

    for stock in mfa_system_run.StockDict.values():
        for i_elem, element_name in enumerate(mfa_system_run.Elements):
            iteration_results[f"{stock.Name}_{element_name}"] = stock.Values[-1, i_elem]
            iteration_results[f"{stock.Name}_{element_name}_timeseries"] = stock.Values[
                :, i_elem
            ].tolist()

    # Flows are recorded only on request: they are the many and the stocks the
    # few. Without them every flow-based key figure (cascade factor, resource
    # efficiency, material quota) is left without an uncertainty band, because
    # no stock can carry it — see _record_flow_results for the memory cost.
    if _resolve_mc_record_flows(config):
        _record_flow_results(iteration_results, mfa_system_run)

    # --- 3g. Per-process mass balance check ---
    # Uses S-based stock changes (S[t] - S[t-1]) instead of dS from StockDict.
    # The solver's calculate_final_balances overwrites dS = inflow - outflow for
    # every process, making any dS-based check tautologically zero.
    # Using the actual S trajectory preserves the DSM model's independent stock
    # calculation, enabling detection of real mass balance discrepancies.
    boundary_processes = {
        pid for pid, logic in process_logic_map.items()
        if logic in BOUNDARY_PROCESS_LOGICS
    }

    n_elements = len(mfa_system_run.Elements)
    num_years = len(mfa_system_run.IndexTable.Classification["Time"].Items)

    # Build per-process inflow/outflow sums (dict-based)
    process_inflows = {}
    process_outflows = {}
    for flow in mfa_system_run.FlowDict.values():
        if flow.P_End not in process_inflows:
            process_inflows[flow.P_End] = np.zeros((num_years, n_elements))
        process_inflows[flow.P_End] += flow.Values
        if flow.P_Start not in process_outflows:
            process_outflows[flow.P_Start] = np.zeros((num_years, n_elements))
        process_outflows[flow.P_Start] += flow.Values

    # Track total system input (outflows from boundary processes = system inputs)
    total_input = np.zeros(n_elements)
    for pid in boundary_processes:
        if pid in process_outflows:
            total_input += process_outflows[pid].sum(axis=0)

    # Per-process balance: error_p = inflow_p - outflow_p - delta_S_p
    # where delta_S is derived from actual S values, not from solver-overwritten dS
    total_abs_error = np.zeros(n_elements)
    for p in mfa_system_run.ProcessList:
        if p.ID in boundary_processes:
            continue

        inflow = process_inflows.get(p.ID, np.zeros((num_years, n_elements)))
        outflow = process_outflows.get(p.ID, np.zeros((num_years, n_elements)))

        # Derive stock change from actual S trajectory (not dS)
        s_stock = mfa_system_run.StockDict.get(f"S_{p.ID}")
        if s_stock is not None:
            S = s_stock.Values  # (num_years, n_elements)
            # delta_S[t] = S[t] - S[t-1] with S[-1] = the initial stock (stock
            # at the end of the year before the run), so year 0 is checked too.
            previous = np.vstack([_opening_stock(mfa_system_run, p.ID), S[:-1]])
            process_error = inflow - outflow - (S - previous)
        else:
            # No stock entry: full check with delta_S = 0
            process_error = inflow - outflow

        total_abs_error += np.abs(process_error).sum(axis=0)

    # Store per-element errors for detailed reporting
    for i_elem, element_name in enumerate(mfa_system_run.Elements):
        iteration_results[f"mb_error_{element_name}"] = total_abs_error[i_elem]
        iteration_results[f"mb_input_{element_name}"] = total_input[i_elem]

    iteration_results["mass_balance_error_abs"] = total_abs_error.sum()
    iteration_results["mass_balance_error_rel"] = total_abs_error.sum() / max(
        total_input.sum(), 1e-10
    )

    return iteration_results


def generate_mc_setup_report(
    uncertainty_params, mfa_system, dsm_params, fomp_params, mc_params_df
):
    """Generates a detailed report of the Monte Carlo simulation setup.

    Parameters
    ----------
    uncertainty_params : dict
        Dictionary of uncertainty definitions.
    mfa_system : odym.MFAsystem
        The MFA system to validate against.
    dsm_params : dict
        Configuration dictionary for DSM processes.
    fomp_params : dict
        Configuration dictionary for FOMP processes.
    mc_params_df : pd.DataFrame
        DataFrame of Monte Carlo parameters loaded from Excel.

    Returns
    -------
    str
        A formatted string containing the setup report.
    """
    report_lines = [
        "_" * 80,
        "MONTE CARLO SIMULATION SETUP REPORT".center(80),
        "_" * 80,
    ]

    # 1. Uncertainty Parameter Summary
    report_lines.append("\n1. UNCERTAINTY PARAMETERS LOADED:")
    if not uncertainty_params:
        report_lines.append("   No uncertainty parameters defined.")
    else:
        for name, definition in uncertainty_params.items():
            dist = definition["distribution"]
            if dist == "normal":
                params = f"mean={definition['mean']}, std={definition['std']}"
            elif dist == "uniform":
                params = f"min={definition['min']}, max={definition['max']}"
            elif dist == "triangular":
                params = f"min={definition['min']}, mode={definition['mode']}, max={definition['max']}"
            elif dist == "lognormal":
                params = f"mean={definition['mean']}, std={definition['std']}"
            else:
                params = "unknown parameters"
            op = definition.get("operation")
            sy = definition.get("start_year")
            ey = definition.get("end_year")
            extras = ""
            if op:
                extras += f"  op={op}"
            if sy is not None or ey is not None:
                extras += f"  years={sy or '…'}–{ey or '…'}"
            report_lines.append(f"   - {name}: {dist.capitalize()}({params}){extras}")

    # 2. Parameter-to-Model Mapping
    report_lines.append("\n2. PARAMETER-TO-MODEL MAPPING:")
    process_name_map = {p.ID: p.Name for p in mfa_system.ProcessList}

    for name in uncertainty_params:
        target = "Unknown"
        defn = uncertainty_params[name]
        op = defn.get("operation", "multiply" if name.startswith("F_") else "set")
        sy = defn.get("start_year")
        ey = defn.get("end_year")
        window = f" [years {sy}–{ey}]" if (sy or ey) else ""

        if name.startswith("F_"):
            try:
                flow_id = defn.get(
                    "flow_id", name
                )  # real flow name (strips ::N suffix)
                parts = flow_id.split("_")
                p_start, p_end = int(parts[1]), int(parts[2])
                start_name = process_name_map.get(p_start, f"ID {p_start}")
                end_name = process_name_map.get(p_end, f"ID {p_end}")
                exists = flow_id in mfa_system.FlowDict
                status = "" if exists else " — WARNING: flow not found in system"
                grp = defn.get("flow_group")
                grp_tag = f"  [group: {grp}]" if grp else ""
                target = (
                    f"Flow ({op}): {start_name} -> {end_name}{window}{grp_tag}{status}"
                )
            except (ValueError, IndexError):
                target = "Flow (could not parse process IDs)"
        elif name.startswith("TC_"):
            try:
                parts = name.split("_")
                if parts[1].startswith("E") and len(parts) >= 4:
                    element_id = parts[1]
                    p_start, p_end = int(parts[2]), int(parts[3])
                    start_name = process_name_map.get(p_start, f"ID {p_start}")
                    end_name = process_name_map.get(p_end, f"ID {p_end}")
                    target = f"Transfer Coefficient ({element_id}) for flow: {start_name} -> {end_name}{window}"
                else:
                    p_start, p_end = int(parts[1]), int(parts[2])
                    start_name = process_name_map.get(p_start, f"ID {p_start}")
                    end_name = process_name_map.get(p_end, f"ID {p_end}")
                    target = f"Transfer Coefficient for flow: {start_name} -> {end_name}{window}"
            except (ValueError, IndexError):
                target = "Transfer Coefficient (could not parse process IDs)"
        elif "_DSM_" in name:
            try:
                process_id = int(name.split("_")[0][1:])
                proc_name = process_name_map.get(process_id, f"ID {process_id}")
                if process_id in dsm_params:
                    param_type = "_".join(name.split("_")[1:])
                    target = f"DSM parameter '{param_type}' for Process {process_id} ('{proc_name}')"
                else:
                    target = f"DSM parameter for non-DSM Process {process_id} ('{proc_name}') - WILL BE IGNORED"
            except (ValueError, IndexError):
                target = "DSM parameter (could not parse process ID)"
        elif name.startswith("P") and (
            "_decay_" in name or "_Inflow_fraction_f" in name
        ):
            try:
                process_id = int(name[1:].split("_")[0])
                proc_name = process_name_map.get(process_id, f"ID {process_id}")
                if process_id in fomp_params:
                    param_type = "_".join(name.split("_")[1:])
                    target = f"FOMP parameter '{param_type}' for Process {process_id} ('{proc_name}')"
                else:
                    target = f"FOMP parameter for non-FOMP Process {process_id} ('{proc_name}') - WILL BE IGNORED"
            except (ValueError, IndexError):
                target = "FOMP parameter (could not parse process ID)"

        report_lines.append(f"   - {name} -> {target}")

    # 3. Validation and Warnings
    report_lines.append("\n3. VALIDATION AND WARNINGS:")
    _, warnings = validate_mc_parameters(mc_params_df, mfa_system, uncertainty_params)
    if not warnings:
        report_lines.append("   No validation warnings. ✅")
    else:
        for warning in warnings:
            report_lines.append(f"   {warning}")

    report_lines.append("_" * 80)
    return "\n".join(report_lines)


#: Default MC seed — fixed so Monte Carlo runs are reproducible by default.
#: Override with a Configuration-sheet row "MC_Seed" (int), or set it to
#: "random" / "none" for unseeded, non-reproducible sampling.
DEFAULT_MC_SEED = 42


def _resolve_mc_seed(config):
    """Return the MC seed from config, or None for unseeded sampling."""
    seed = getattr(config, "MC_SEED", DEFAULT_MC_SEED)
    if seed is None:
        return None
    if isinstance(seed, str) and seed.strip().lower() in ("", "none", "random"):
        return None
    try:
        return int(seed)
    except (TypeError, ValueError):
        print(
            f"[MC] WARNING: invalid MC_Seed value {seed!r} — "
            f"using default seed {DEFAULT_MC_SEED}."
        )
        return DEFAULT_MC_SEED


#: Truthy spellings accepted for "MC_Record_Flows". An Excel configuration
#: sheet hands the value over as text, and bool("FALSE") is True — casting
#: would switch recording on for every Excel study that tried to switch it off.
_TRUE_WORDS = frozenset({"true", "yes", "y", "on", "1"})

#: Warn above this many recorded values (flows x elements x years x iterations).
#: Series are stored as Python lists, ~32 bytes per value, so 10 M values is
#: roughly 300 MB of result frame.
_RECORD_FLOWS_WARN_VALUES = 10_000_000


def _resolve_mc_record_flows(config):
    """Return True when per-flow recording was requested, else False.

    Reads the ``MC_RECORD_FLOWS`` attribute (YAML key ``mc_record_flows``,
    Configuration-sheet row ``MC_Record_Flows``). Anything unrecognised is
    off: a misspelled switch must not silently multiply the result frame.
    """
    value = getattr(config, "MC_RECORD_FLOWS", False)
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_WORDS
    if isinstance(value, bool):
        return value
    try:
        if value is None or np.isnan(value):
            return False
    except TypeError:
        return False
    try:
        return bool(int(value))
    except (TypeError, ValueError):
        return False


def _record_flow_results(iteration_results, mfa_system):
    """Record every flow per element into one Monte Carlo result row.

    Writes, per flow ``f`` and element ``e``, in the same shape as the stock
    columns so a band plot can reuse the stock code path:

    ``Q_<flow_id>_<element>``
        final-year value, ``F_f^e(T)``
    ``Q_<flow_id>_<element>_timeseries``
        the full series as a list, ``F_f^e(t)``

    The prefix is ``Q_`` rather than ``F_``: ``F_<name>_sample`` is already the
    drawn *parameter* of a flow, and several consumers classify parameters by
    that prefix. ``Q_`` is claimed by nothing.

    A column name is parsed by matching a **known element suffix** — flow IDs
    contain underscores themselves, so splitting on ``_`` does not work.

    Cost: the series are Python lists, roughly 32 bytes per value, and there
    are ``flows x elements x years x iterations`` of them. That is nothing for
    a single-year study and gigabytes for a 76-year one at 1000 iterations,
    which is why recording is opt-in and ``run_mc_simulation`` warns.
    """
    elements = list(mfa_system.Elements)
    for flow_id, flow in mfa_system.FlowDict.items():
        values = getattr(flow, "Values", None)
        if values is None:
            continue
        for i_elem, element_name in enumerate(elements):
            column = f"Q_{flow_id}_{element_name}"
            iteration_results[column] = values[-1, i_elem]
            iteration_results[f"{column}_timeseries"] = values[:, i_elem].tolist()


def run_mc_simulation(
    mfa_system_setup,
    input_data,
    dsm_params,
    fomp_params,
    config,
    process_logic_map,
    flow_tc_map,
    lfg_params=None,
    bom_params=None,
    flow_cap_params=None,
    substitution_params=None,
):
    """Runs a Monte Carlo simulation by repeatedly sampling parameters.

    This function orchestrates the Monte Carlo simulation. It sets up the
    configuration, builds lookup maps, and then calls a helper function
    in a loop to run each iteration.

    Parameters
    ----------
    mfa_system_setup : odym.MFAsystem
        A fully configured but unsolved MFA system.
    input_data : dict
        The complete dictionary of data from the Excel file.
    dsm_params : dict
        Configuration dictionary for DSM processes.
    fomp_params : dict
        Configuration dictionary for FOMP processes.
    config : object
        The configuration object with simulation settings.
    process_logic_map : dict
        A map from process ID to its logic ('Splitter'/'Transformer').
    flow_tc_map : dict
        A map from Flow_IDs to their TC_IDs.
    lfg_params : dict, optional
        Configuration dictionary for LFG processes. Not sampled, but required
        so LFG processes stay active during MC iterations.
    bom_params : dict, optional
        Configuration dictionary for BOM_Assembler processes (same reason).
    flow_cap_params : dict, optional
        Configuration dictionary for FlowCap processes (same reason).
    substitution_params : dict, optional
        Configuration dictionary for Input_Substitution processes (same reason).

    Returns
    -------
    pd.DataFrame or None
        A DataFrame containing the results of all Monte Carlo iterations, or
        None if no uncertainty parameters are defined. One row per successful
        iteration; ``attrs["mc_summary"]`` carries the batch summary, including
        ``flows_recorded``.

    Notes
    -----
    Set ``MC_Record_Flows`` (YAML ``mc_record_flows``) to add one
    ``Q_<flow_id>_<element>`` column pair per flow and element, which is what
    a flow-based key figure needs to get an uncertainty band at all. It is off
    by default because of the memory cost — see :func:`_record_flow_results`.
    """
    # --- 1. Configuration ---
    # Re-register FlowCap cap parameters on the base system: the solver
    # deep-copies it each iteration, and register_cap_parameters is a no-op
    # for keys that already exist (same pattern as the scenario engine).
    if flow_cap_params:
        from engine import flow_cap as _fc

        _fc.register_cap_parameters(mfa_system_setup, flow_cap_params)

    n_iterations = getattr(config, "MC_ITERATIONS", 100)
    seed = _resolve_mc_seed(config)
    rng = np.random.default_rng(seed)
    uncertainty_params = data_loader.load_uncertainty_definitions(input_data)
    input_data.get("4_1_Uncertainty_Parameters", pd.DataFrame())

    if not uncertainty_params:
        print("\n[MC] No uncertainty parameters defined. Skipping simulation.")
        return None

    # Model-aware checks; raises before the first iteration on any error.
    preflight_validate(
        uncertainty_params, mfa_system_setup, dsm_params, fomp_params, process_logic_map,
        substitution_params=substitution_params,
    )

    print(f"\n[MC] Running Monte Carlo simulation with {n_iterations} iterations...")
    if seed is not None:
        print(f"[MC] RNG seed: {seed} (set 'MC_Seed' in the configuration to change)")
    else:
        print("[MC] RNG seed: none (results are NOT reproducible across runs)")

    # --- 1a. Flow recording (opt-in, off by default) ---
    record_flows = _resolve_mc_record_flows(config)
    if record_flows:
        _n_years = len(mfa_system_setup.IndexTable.Classification["Time"].Items)
        _n_values = (
            len(mfa_system_setup.FlowDict)
            * len(mfa_system_setup.Elements)
            * _n_years
            * n_iterations
        )
        print(
            f"[MC] Recording every flow per element "
            f"('MC_Record_Flows'): {len(mfa_system_setup.FlowDict)} flows x "
            f"{len(mfa_system_setup.Elements)} elements."
        )
        if _n_values > _RECORD_FLOWS_WARN_VALUES:
            print(
                f"[MC] WARNING: that is {_n_values / 1e6:.0f} million recorded "
                f"values (~{_n_values * 32 / 1e9:.1f} GB held in memory, series "
                f"are Python lists). Lower 'MC_Iterations' or switch "
                f"'MC_Record_Flows' off if the run is killed."
            )
    else:
        print("[MC] Flow recording: off (set 'MC_Record_Flows' to record flows)")

    # --- 1b. Pre-flight check: verify all F_... entries exist in FlowDict ---
    known_flows = set(mfa_system_setup.FlowDict.keys())
    _seen_flow_ids: set = set()
    missing_flows = []
    for _name, _defn in uncertainty_params.items():
        if not _name.startswith("F_"):
            continue
        _flow_id = _defn.get("flow_id", _name)
        if _flow_id in _seen_flow_ids:
            continue
        _seen_flow_ids.add(_flow_id)
        if _flow_id not in known_flows:
            missing_flows.append(_flow_id)
    if missing_flows:
        # Used to be printed as "ERROR" while the run went ahead with no
        # uncertainty on these flows.
        raise ValueError(
            "The following flow IDs in MC_Parameter_ID were not found in the "
            "model's FlowDict, so the MC run would produce NO uncertainty for "
            "them. Check that MC_Parameter_ID exactly matches the Flow_ID in "
            f"'1_2_Data_Flows'. Missing: {missing_flows}. "
            f"Available flows: {sorted(known_flows)}"
        )

    # --- 3. Main Simulation Loop ---
    results_list = []
    failed_runs = []
    print(f"[MC] Using {len(uncertainty_params)} validated parameters...")

    # Scale progress reporting: ~20 progress updates total
    progress_interval = max(1, n_iterations // 20)

    for i in range(n_iterations):
        if (i + 1) % progress_interval == 0 or (i + 1) == n_iterations:
            print(f"  ... iteration {i + 1}/{n_iterations}")

        try:
            iteration_results = _run_single_mc_iteration(
                i + 1,
                mfa_system_setup,
                uncertainty_params,
                dsm_params,  # Pass DSM parameters for MC sampling
                fomp_params,
                config,
                flow_tc_map,
                process_logic_map,
                rng=rng,
                lfg_params=lfg_params,
                bom_params=bom_params,
                flow_cap_params=flow_cap_params,
                substitution_params=substitution_params,
            )
        except Exception as exc:
            # One bad sample must not kill the whole batch: record it, skip
            # the iteration (no partial/NaN row), and keep going.
            failed_runs.append({"iteration": i + 1, "error": repr(exc)})
            print(f"[MC] WARNING: iteration {i + 1} failed and was skipped: {exc!r}")
            continue
        results_list.append(iteration_results)

    # --- 4. Batch summary ---
    n_failed = len(failed_runs)
    n_success = len(results_list)
    n_nonconverged = sum(1 for r in results_list if not r.get("converged", True))
    print(
        f"[MC] Simulation finished: {n_success} succeeded, {n_failed} failed, "
        f"{n_nonconverged} did not converge."
    )
    if n_failed:
        print(f"[MC] Failed iterations: {[f['iteration'] for f in failed_runs]}")
    if n_nonconverged:
        print(
            "[MC] WARNING: non-converged iterations are included in the results "
            "(filter on the 'converged' column to exclude them)."
        )
    n_hierarchy_over = sum(
        1 for r in results_list if r.get("hierarchy_over_flow_years", 0) > 0
    )
    n_role_redraws = sum(r.get("role_redraws", 0) for r in results_list)
    n_tc_fallbacks, n_clamps = report_sampling_fallbacks(results_list)
    if n_role_redraws:
        print(
            f"[MC] Flow roles: {n_role_redraws} draw(s) redrawn because share "
            "coefficients exceeded the inflow — the sampled distributions are "
            "truncated there (see the 'role_redraws' column)."
        )
    if n_hierarchy_over:
        print(
            f"[MC] WARNING: {n_hierarchy_over} of {n_success} iterations have flows "
            "where child elements exceed their parent (e.g. more TC than DM) — "
            "see the 'hierarchy_over_flow_years' column. Usually independently "
            "sampled per-element TCs on one Transformer outflow."
        )

    results_df = pd.DataFrame(results_list)
    results_df.attrs["mc_summary"] = {
        "n_iterations": n_iterations,
        "n_success": n_success,
        "n_failed": n_failed,
        "n_nonconverged": n_nonconverged,
        "n_hierarchy_over": n_hierarchy_over,
        "n_role_redraws": n_role_redraws,
        "n_tc_rejection_fallbacks": n_tc_fallbacks,
        "n_physical_bound_clamps": n_clamps,
        "failed_runs": failed_runs,
        "seed": seed,
        "flows_recorded": record_flows,
    }
    return results_df
