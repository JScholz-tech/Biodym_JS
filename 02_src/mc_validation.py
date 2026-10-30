# -*- coding: utf-8 -*-
"""Monte Carlo parameter rules, in one place.

Every rule that decides whether an MC uncertainty row is usable lives here, so
the engine (``data_loader`` at load time, ``engine.mc_simulation`` before the
first iteration) and the SystemDefiner health report apply the *same* rules
instead of three drifting copies.

The module is deliberately dependency-free (``math`` + ``re`` only): the
SystemDefiner must not import the engine tree, and the engine must not import
``systemdefiner``. Callers resolve the context a rule needs (a baseline value, a
process's outflows) from their own data model and pass it in.

Why this exists
---------------
Before this module an invalid row failed *during* the run, or not at all:

* a reversed ``uniform`` raised numpy's ``ValueError: high - low < 0`` inside
  every iteration, which the batch loop swallowed as "iteration failed";
* ``operation: multiply`` on ``P##_DSM_Lifetime_Mean_Cat_#`` was reported as
  "ERROR" by ``validate_mc_parameters`` and then used the factor (~1.0) as the
  lifetime in years — silently wrong stocks;
* a sampled ``Inflow_fraction_f (Recalcitrant pool)`` row was discarded, because
  the FOMP engine fixes that fraction at ``1 - f_labile``;
* a TC group covering only some outflows of a process silently skipped
  normalisation.

Rules return :class:`MCIssue` records. ``level`` is ``"error"`` (the row cannot
be run as written) or ``"warn"`` (it runs, but probably not as intended).
:func:`raise_if_errors` turns all errors into ONE ``ValueError`` listing every
bad row, so a user fixes the sheet in one pass rather than one row per run.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

#: Distributions ``utils.sample_parameters`` can draw from.
KNOWN_DISTRIBUTIONS = ("normal", "uniform", "triangular", "lognormal")

#: ``replace`` is the scenario-engine word for ``set``; the YAML loader used to
#: default to it. Both mean "the draw is the absolute value".
OPERATION_ALIASES = {"replace": "set"}

#: Operations each parameter kind supports.
#:
#: * flows: all three (``engine.solver`` applies them to the flow series);
#: * TCs: absolute only — they are renormalised across siblings afterwards;
#: * DSM / FOMP constants: absolute, or ``multiply`` = factor x baseline
#:   (``apply_dsm_parameter_updates`` / ``apply_fomp_parameter_updates``).
#:   ``add`` is rejected there: the physical-bounds resampling treats every
#:   draw of a lifetime or decay constant as the value itself and would reject
#:   the legitimate negative deltas an ``add`` row needs;
#: * anything else registered in ParameterDict (FlowCap caps, content
#:   fractions): absolute only.
ALLOWED_OPERATIONS = {
    "flow": ("set", "multiply", "add"),
    "tc": ("set",),
    "dsm": ("set", "multiply"),
    "fomp": ("set", "multiply"),
    "other": ("set",),
}

#: Above this, ``exp(mu)`` of a lognormal overflows a float.
_LOGNORMAL_MU_MAX = 700.0

# TC_E{n}_{from}_{to}[_via{pid}] (current) or TC_{from}_{to} (legacy).
_TC_ELEMENT = re.compile(r"^TC_E(\d+)_(\d+)_(\d+)(?:_via(\d+))?$")
_TC_LEGACY = re.compile(r"^TC_(\d+)_(\d+)$")


@dataclass(frozen=True)
class MCIssue:
    """One finding about one MC row."""

    level: str  # "error" | "warn"
    parameter: str
    field: str
    value: object
    rule: str

    @property
    def message(self) -> str:
        if self.field:
            return f"MC {self.parameter}: {self.field}={_fmt(self.value)} — {self.rule}"
        return f"MC {self.parameter}: {self.rule}"


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    return repr(v) if isinstance(v, str) else str(v)


# ── Parameter classification ─────────────────────────────────────────────────


def base_name(name: str, defn: Optional[Mapping] = None) -> str:
    """The real parameter ID behind a loader key.

    Loaders disambiguate repeated windowed rows as ``NAME::N`` and keep the real
    ID in ``flow_id`` / ``tc_id``.
    """
    defn = defn or {}
    return str(defn.get("tc_id") or defn.get("flow_id") or str(name).split("::")[0])


def parse_tc_name(name: str):
    """``(element_label, from_pid, to_pid, via)`` for a TC name, else ``None``.

    ``element_label`` is ``"E{n}"`` or ``None`` for the legacy ``TC_ff_tt`` form.
    Mirrors ``engine.mc_simulation._parse_tc_group_key`` (which also keys on the
    element and the inflow) without importing the engine.
    """
    name = str(name).strip()
    m = _TC_ELEMENT.fullmatch(name)
    if m:
        via = int(m.group(4)) if m.group(4) is not None else None
        return (f"E{m.group(1)}", int(m.group(2)), int(m.group(3)), via)
    m = _TC_LEGACY.fullmatch(name)
    if m:
        return (None, int(m.group(1)), int(m.group(2)), None)
    return None


def classify_parameter(name: str) -> str:
    """``flow`` | ``tc`` | ``dsm`` | ``fomp`` | ``other`` — by naming convention.

    The same convention the MC engine uses to route a draw
    (``run_mc_simulation`` pre-flight check 1c).
    """
    name = str(name).strip()
    if name.startswith("F_"):
        return "flow"
    if name.startswith("TC_") and parse_tc_name(name) is not None:
        return "tc"
    if name.startswith("P") and "_DSM_" in name:
        return "dsm"
    if name.startswith("P") and ("_decay_" in name or "_Inflow_fraction_f" in name):
        return "fomp"
    return "other"


def scenario_parameter_type(name: str, declared: str = "") -> str:
    """``Flow`` | ``TC`` | ``DSM`` | ``FOMP`` | ``IS`` for a scenario row.

    The declared ``parameter_type`` wins; otherwise the name decides, in the
    order ``system_setup.apply_scenario`` routes a modification. Unknown names
    fall back to ``TC`` as there.
    """
    if declared is None or (isinstance(declared, float) and math.isnan(declared)):
        declared = ""
    declared = str(declared).strip()
    if declared:
        return "IS" if declared == "Initial Stock" else declared
    name = str(name).strip()
    if "_DSM_" in name:
        return "DSM"
    if name.startswith("F_"):
        return "Flow"
    if name.startswith("TC_"):
        return "TC"
    if "_IS_" in name or (name.startswith("P") and "IS_" in name):
        return "IS"
    if "decay_k" in name or "Inflow_fraction" in name:
        return "FOMP"
    return "TC"


def scenario_window_issue(name: str, declared: str, start_year, end_year,
                          static: bool = False) -> Optional[str]:
    """Why a scenario row's year window cannot work, or ``None``.

    ``apply_scenario`` honours a window only for flows and dynamic TCs. DSM and
    FOMP constants and static parameters (static TCs) are one value for the
    whole run, so a window is ignored and the value applies to every year; an
    initial stock is one value at the start year. ``static`` is resolved by the
    caller (process TC configuration in the SystemDefiner, the parameter's
    values in the engine).
    """
    if start_year is None and end_year is None:
        return None
    window = (f"{'…' if start_year is None else start_year}–"
              f"{'…' if end_year is None else end_year}")
    kind = scenario_parameter_type(name, declared)
    if kind == "IS":
        return (f"'{name}' changes an initial stock, which is one value at the start "
                f"year, so the year window {window} has no meaning. Remove the window.")
    if kind in ("DSM", "FOMP"):
        return (f"'{name}' is a {kind} constant (one value for the whole run): the year "
                f"window {window} is ignored and the change applies to every year. "
                f"Remove the window; year windows work on flows and dynamic TCs only.")
    if static:
        return (f"'{name}' is static (one value for the whole run): the year window "
                f"{window} is ignored and the change applies to every year. For a TC, "
                f"switch the process to dynamic TCs to change it for some years only; "
                f"otherwise remove the window.")
    return None


def is_recalcitrant_fraction(name: str) -> bool:
    """``P##_Inflow_fraction_f (Recalcitrant pool)`` — fixed by the engine."""
    low = str(name).lower()
    return "inflow_fraction" in low and "recalcitrant" in low


def normalise_operation(op) -> Optional[str]:
    """Lower-cased operation with aliases resolved; ``None`` when unset."""
    if op is None:
        return None
    op = str(op).strip().lower()
    if not op:
        return None
    return OPERATION_ALIASES.get(op, op)


def default_operation(name) -> str:
    """The operation of a row that does not name one, by parameter kind.

    Flows scale their baseline (``multiply``) — the engine's convention for a
    blank operation, so an ``N(1, 0.1)`` row means ±10 % and not "set the flow
    to about 1". Everything else is absolute (``set``); TCs allow nothing else.
    One rule for the editor, the loaders and the Excel import.
    """
    return "multiply" if classify_parameter(name) == "flow" else "set"


# ── Row rules ────────────────────────────────────────────────────────────────


def _num(defn: Mapping, key: str):
    v = defn.get(key)
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return v  # reported as non-numeric by the caller
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def distribution_issues(name: str, defn: Mapping) -> list[MCIssue]:
    """Rules on the distribution and its numeric fields.

    ``defn`` uses the loader keys ``distribution, mean, std, min, max, mode``.
    For ``lognormal``, ``mean``/``std`` are mu/sigma of the underlying normal
    (``numpy.random.Generator.lognormal``) — i.e. in LOG space — while
    ``min``/``max`` are linear clip bounds. The median of the draw is exp(mu).
    """
    issues: list[MCIssue] = []

    def err(field, value, rule):
        issues.append(MCIssue("error", name, field, value, rule))

    def warn(field, value, rule):
        issues.append(MCIssue("warn", name, field, value, rule))

    raw_dist = defn.get("distribution")
    dist = str(raw_dist).strip().lower() if raw_dist is not None else ""
    if dist not in KNOWN_DISTRIBUTIONS:
        err(
            "distribution",
            raw_dist if raw_dist not in (None, "") else "(empty)",
            f"unknown distribution; must be one of {', '.join(KNOWN_DISTRIBUTIONS)}.",
        )
        return issues

    vals = {}
    for key in ("mean", "std", "min", "max", "mode"):
        v = _num(defn, key)
        if v is None:
            continue
        if not isinstance(v, float) or math.isinf(v):
            err(key, v, "must be a finite number.")
            continue
        vals[key] = v

    def need(*keys):
        missing = [k for k in keys if k not in vals]
        for k in missing:
            err(k, "(empty)", f"required for a {dist} distribution.")
        return not missing

    lo, hi = vals.get("min"), vals.get("max")

    if dist == "uniform":
        if need("min", "max"):
            if lo > hi:
                err("min", lo, f"must be < max={hi:g} (uniform range is reversed).")
            elif lo == hi:
                warn("min", lo, f"equals max — a degenerate uniform that always draws {lo:g}.")

    elif dist == "triangular":
        if need("min", "mode", "max"):
            mode = vals["mode"]
            if lo >= hi:
                err("min", lo, f"must be < max={hi:g} for a triangular distribution.")
            elif not (lo <= mode <= hi):
                err("mode", mode, f"must lie within [min, max] = [{lo:g}, {hi:g}].")

    elif dist == "normal":
        if need("mean", "std"):
            if vals["std"] < 0:
                err("std", vals["std"], "standard deviation must be >= 0.")
        if lo is not None and hi is not None:
            if lo > hi:
                err("min", lo, f"must be < max={hi:g} (truncation range is reversed).")
            elif lo == hi:
                err("min", lo, "equals max — a truncated normal needs min < max.")

    elif dist == "lognormal":
        if need("mean", "std"):
            mu, sigma = vals["mean"], vals["std"]
            if sigma < 0:
                err("std", sigma, "sigma (log space) must be >= 0.")
            if mu > _LOGNORMAL_MU_MAX:
                err(
                    "mean", mu,
                    "lognormal mean is mu in LOG space and exp(mu) overflows — "
                    "enter ln(value), not the value itself.",
                )
        if lo is not None and hi is not None:
            if lo > hi:
                err("min", lo, f"must be < max={hi:g} (clip range is reversed).")
            elif lo == hi:
                warn("min", lo, f"equals max — every draw is clipped to {lo:g}.")
            elif "mean" in vals and vals["mean"] <= _LOGNORMAL_MU_MAX:
                median = math.exp(vals["mean"])
                if not (lo <= median <= hi):
                    warn(
                        "mean", vals["mean"],
                        f"the draw's median exp(mu)={median:g} lies outside the clip "
                        f"range [{lo:g}, {hi:g}], so most draws are clipped to a bound "
                        f"(mean/std are log-space mu/sigma).",
                    )
    return issues


def operation_issues(name: str, defn: Mapping) -> list[MCIssue]:
    """Rules on the operation, year window and flow group for one row."""
    issues: list[MCIssue] = []
    real = base_name(name, defn)
    kind = classify_parameter(real)
    raw_op = defn.get("operation")
    op = normalise_operation(raw_op)

    if is_recalcitrant_fraction(real):
        issues.append(MCIssue(
            "error", real, "", None,
            "the recalcitrant inflow fraction is not a free parameter — the FOMP "
            "engine fixes it at 1 − f_labile, so a sampled value is silently "
            "discarded. Sample the labile fraction "
            "('P##_Inflow_fraction_f (Labile pool)') instead and remove this row.",
        ))

    if op is not None and op not in ("set", "multiply", "add"):
        issues.append(MCIssue(
            "error", real, "operation", raw_op,
            "unknown operation; must be one of set, multiply, add.",
        ))
    elif op is not None and op not in ALLOWED_OPERATIONS[kind]:
        allowed = ", ".join(ALLOWED_OPERATIONS[kind])
        if kind == "tc":
            why = ("transfer coefficients are sampled as absolute values and "
                   "renormalised across their siblings.")
        elif kind in ("dsm", "fomp"):
            why = ("use 'set' for an absolute value or 'multiply' for a factor on "
                   "the baseline value; 'add' is not supported for these constants.")
        else:
            why = "this parameter is applied as an absolute value."
        issues.append(MCIssue(
            "error", real, "operation", raw_op,
            f"not valid for a {kind.upper() if kind != 'other' else 'model'} "
            f"parameter (allowed: {allowed}) — {why}",
        ))

    if kind in ("dsm", "fomp") and (
        defn.get("start_year") is not None or defn.get("end_year") is not None
    ):
        issues.append(MCIssue(
            "error", real, "start_year/end_year",
            f"{defn.get('start_year')}–{defn.get('end_year')}",
            "year windows do not apply to DSM/FOMP parameters (they are "
            "time-invariant constants). Remove the year columns.",
        ))

    if defn.get("flow_group") and kind not in GROUPABLE_KINDS:
        issues.append(MCIssue(
            "error", real, "flow_group", defn.get("flow_group"),
            "a shared-draw group (MC_Flow_Group) is valid for flows (F_…) and "
            "FOMP/DSM constants (P##_…) only — transfer coefficients are "
            "renormalised across their siblings and cannot share a draw.",
        ))
    return issues


def row_issues(name: str, defn: Mapping) -> list[MCIssue]:
    """All rules that need nothing but the row itself."""
    return distribution_issues(name, defn) + operation_issues(name, defn)


#: Parameter kinds that may share one draw through MC_Flow_Group. Flows: one
#: multiplier for several inflows (e.g. a plant's carbon and water). FOMP/DSM:
#: one constant for several processes that model the same thing (e.g. two SOC
#: pools of the same soil, split only for bookkeeping) — drawn independently
#: they would decay at two rates in one run.
GROUPABLE_KINDS = ("flow", "fomp", "dsm")

#: Fields that define the draw itself; a group uses ONE member's definition.
_DRAW_FIELDS = ("distribution", "mean", "std", "min", "max", "mode")


def flow_group_issues(uncertainty_params: Mapping[str, Mapping]) -> list[MCIssue]:
    """Rules across the members of one shared-draw group (per year window).

    All members must be the same kind (flow / FOMP / DSM) and use the same
    operation. FOMP/DSM members must also carry the same distribution and
    parameters: the engine draws once, from one member's definition, so a
    differing row would be silently overridden. (Flow groups keep their
    historic rule — a differing distribution is only warned about by the
    engine.)
    """
    groups: dict = {}
    for name, defn in uncertainty_params.items():
        grp = defn.get("flow_group")
        if not grp or classify_parameter(base_name(name, defn)) not in GROUPABLE_KINDS:
            continue
        window = (defn.get("start_year"), defn.get("end_year"))
        groups.setdefault((grp, window), []).append((name, defn))
    issues = []
    for (grp, _window), members in groups.items():
        label = f"draw group '{grp}'"
        kinds = {classify_parameter(base_name(n, d)) for n, d in members}
        if len(kinds) > 1:
            issues.append(MCIssue(
                "error", label, "flow_group", sorted(kinds),
                "one shared draw cannot mix parameter kinds (flows, FOMP and DSM "
                "constants have different units and meanings).",
            ))
            continue
        ops = {normalise_operation(d.get("operation")) or "multiply" for _, d in members}
        if len(ops) > 1:
            issues.append(MCIssue(
                "error", label, "operation", sorted(ops),
                "members of one group share one draw, so they must use "
                "the same operation.",
            ))
        if kinds <= {"fomp", "dsm"}:
            draws = {tuple(_num(d, k) if k != "distribution"
                           else str(d.get(k) or "").strip().lower()
                           for k in _DRAW_FIELDS) for _, d in members}
            if len(draws) > 1:
                issues.append(MCIssue(
                    "error", label, "distribution", sorted(n for n, _ in members),
                    "members share one draw, so they must have the same "
                    "distribution and parameters (only one definition is used).",
                ))
    return issues


def definitions_issues(uncertainty_params: Mapping[str, Mapping]) -> list[MCIssue]:
    """Row rules for every definition plus the cross-row flow-group rule."""
    issues: list[MCIssue] = []
    for name, defn in uncertainty_params.items():
        issues.extend(row_issues(name, defn))
    issues.extend(flow_group_issues(uncertainty_params))
    return issues


# ── Rules that need model context ────────────────────────────────────────────


def band_of(defn: Mapping):
    """``(min, max)`` when the row declares both bounds, else ``None``."""
    lo, hi = _num(defn, "min"), _num(defn, "max")
    if isinstance(lo, float) and isinstance(hi, float) and lo <= hi:
        return lo, hi
    return None


def is_absolute(name: str, defn: Mapping) -> bool:
    """Whether a draw replaces the value outright (``set``)."""
    op = normalise_operation(defn.get("operation"))
    kind = classify_parameter(base_name(name, defn))
    if op is None:
        # Unset: flows default to 'multiply' in the engine, everything else is
        # always absolute.
        return kind != "flow"
    return op == "set"


def baseline_band_issue(name: str, defn: Mapping, baseline) -> Optional[MCIssue]:
    """Warn when a ``set`` row's band excludes the model's own baseline value.

    A band that does not contain the deterministic value means the Monte Carlo
    result is not an uncertainty range *around* the reported baseline — the
    two describe different models (``JIE_Wheat_Straw_AD`` P7 ``f_labile``:
    baseline 0.0006, band [0.01, 0.16]).
    """
    if baseline is None or not is_absolute(name, defn):
        return None
    band = band_of(defn)
    if band is None:
        return None
    try:
        b = float(baseline)
    except (TypeError, ValueError):
        return None
    lo, hi = band
    tol = 1e-9 * max(1.0, abs(b))
    if lo - tol <= b <= hi + tol:
        return None
    return MCIssue(
        "warn", base_name(name, defn), "baseline", b,
        f"the model's deterministic value lies outside this row's band "
        f"[{lo:g}, {hi:g}] — the Monte Carlo spread does not bracket the "
        f"reported baseline result.",
    )


def multiply_baseline_issue(name: str, defn: Mapping, baseline_known: bool) -> Optional[MCIssue]:
    """A ``multiply`` row on a DSM/FOMP constant needs a baseline to scale."""
    real = base_name(name, defn)
    if classify_parameter(real) not in ("dsm", "fomp"):
        return None
    if normalise_operation(defn.get("operation")) != "multiply" or baseline_known:
        return None
    return MCIssue(
        "error", real, "operation", "multiply",
        "'multiply' scales the baseline value, but this parameter has no "
        "(non-zero) baseline in the model (category or process missing, or the "
        "lifetime type does not use it). Use 'set' with absolute values.",
    )


def unknown_tc_issues(
    tc_rows: Iterable[tuple[str, Mapping]], known_ids: Iterable[str]
) -> list[MCIssue]:
    """Error for a TC row whose ID names no transfer coefficient of the model.

    Such a row is drawn and recorded as a ``_sample`` column but never applied
    (the solver skips update keys it does not know), so the run silently has no
    uncertainty on that TC. Typical cause: the legacy ``TC_ff_tt`` form in a
    model whose TCs are element-prefixed (``TC_E1_ff_tt``).
    """
    known = {str(k) for k in known_ids}
    issues: list[MCIssue] = []
    seen: set = set()
    for key, defn in tc_rows:
        real = base_name(key, defn)
        parsed = parse_tc_name(real)
        if parsed is None or real in known or real in seen:
            continue
        seen.add(real)
        _, frm, to, via = parsed
        tail = f"_{frm:02d}_{to:02d}" + (f"_via{via}" if via is not None else "")
        near = sorted(k for k in known if re.fullmatch(r"TC_(E\d+_)?" + re.escape(tail[1:]), k))
        hint = f" Did you mean {', '.join(near)}?" if near else ""
        issues.append(MCIssue(
            "error", real, "", None,
            f"matches no transfer coefficient of the model, so it would be drawn "
            f"but never applied.{hint}",
        ))
    return issues


def tc_coverage_issues(
    tc_rows: Iterable[tuple[str, Mapping]],
    outflows: Mapping[int, list],
    skip_processes: Iterable[int] = (),
    process_names: Optional[Mapping[int, str]] = None,
) -> list[MCIssue]:
    """Warn when a TC group covers only some outflows of its process.

    Sampled TCs are renormalised per (element, process, inflow, year window)
    group, and only when the group covers every outflow of the process
    (``normalize_tc_updates``). Otherwise the raw draws are used next to the
    untouched sibling TCs and the outflows no longer sum to 1 — silently.

    Parameters
    ----------
    tc_rows
        ``(key, definition)`` pairs of MC TC rows.
    outflows
        ``{process_id: [(flow_id, to_process), ...]}``.
    skip_processes
        Processes that renormalise their own outflows (DSM).
    """
    skip = set(skip_processes)
    names = process_names or {}
    groups: dict = {}
    for key, defn in tc_rows:
        real = base_name(key, defn)
        parsed = parse_tc_name(real)
        if parsed is None:
            continue
        elem, frm, to, via = parsed
        window = (defn.get("start_year"), defn.get("end_year"))
        groups.setdefault((elem, frm, via, window), set()).add(to)

    issues = []
    for (elem, frm, via, window), covered_to in sorted(
        groups.items(), key=lambda kv: (kv[0][1], str(kv[0][0]), str(kv[0][2]), str(kv[0][3]))
    ):
        if frm in skip:
            continue
        outs = outflows.get(frm) or []
        if len(outs) < 2:
            continue
        covered = [fid for fid, to in outs if to in covered_to]
        uncovered = [fid for fid, to in outs if to not in covered_to]
        if not uncovered:
            continue
        label = f"P{frm}"
        if names.get(frm):
            label += f" {names[frm]}"
        where = []
        if elem:
            where.append(f"element {elem}")
        if via is not None:
            where.append(f"inflow from P{via}")
        if window != (None, None):
            where.append(f"years {window[0] or '…'}–{window[1] or '…'}")
        where_s = f" ({', '.join(where)})" if where else ""
        issues.append(MCIssue(
            "warn", f"TC group {label}{where_s}", "", None,
            f"MC rows cover {len(covered)} of {len(outs)} outflows "
            f"(covered: {', '.join(covered) or '—'}; not covered: "
            f"{', '.join(uncovered)}). Normalisation is skipped for a partial "
            f"group, so the drawn TCs and the fixed siblings need not sum to 1 "
            f"and mass is created or destroyed. Add rows for the uncovered "
            f"outflows (tight bounds around their baseline are fine).",
        ))
    return issues


# ── Reporting ────────────────────────────────────────────────────────────────


def errors(issues: Iterable[MCIssue]) -> list[MCIssue]:
    return [i for i in issues if i.level == "error"]


def warnings_(issues: Iterable[MCIssue]) -> list[MCIssue]:
    return [i for i in issues if i.level == "warn"]


def raise_if_errors(issues: Iterable[MCIssue], where: str = "Monte Carlo parameters") -> None:
    """Raise ONE ``ValueError`` listing every error, or return quietly."""
    errs = errors(issues)
    if not errs:
        return
    lines = "\n".join(f"  - {i.message}" for i in errs)
    raise ValueError(
        f"{len(errs)} invalid {where} row(s) — fix these before running Monte Carlo:\n{lines}"
    )


def print_warnings(issues: Iterable[MCIssue], prefix: str = "[MC] WARNING") -> None:
    for i in warnings_(issues):
        print(f"{prefix}: {i.message}")
