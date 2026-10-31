"""Model-health checks shown on the case-study overview page.

Moved verbatim from ``main.py``.
"""
from __future__ import annotations

import math

from systemdefiner.consistency import check_config_consistency
from systemdefiner.models.config_schema import (
    DSM_LIFETIME_TYPES,
    TC_ELIGIBLE_LOGICS,
    ProcessLogic,
    StockConfig,
    TCConfig,
)

# Supported units of measurement (mass). Used as a label only — the engine does
# not convert between units, so this just keeps the model's unit consistent.
_UOM_OPTIONS = [
    ("g", "g: grams"),
    ("kg", "kg: kilograms"),
    ("t", "t: tonnes"),
    ("Mg", "Mg: megagrams (= tonnes)"),
    ("kt", "kt: kilotonnes"),
    ("Gg", "Gg: gigagrams (= kilotonnes)"),
    ("Mt", "Mt: megatonnes"),
    ("Tg", "Tg: teragrams (= megatonnes)"),
]

# Plot layout and display unit (plan 261006). The display unit converts the
# data unit for the axes only; it never touches the model.
_PLOT_THEME_OPTIONS = [
    ("exploratory", "Exploratory: wide, with titles"),
    ("jie", "JIE: 174 mm journal column"),
]
_DISPLAY_UNIT_OPTIONS = [("auto", "Auto: unit of measurement")] + [
    (v, label) for v, label in _UOM_OPTIONS
]


def _model_health(cfg) -> list[dict]:
    """Return a list of issues that would hinder a model run.

    Each issue is ``{level, message, section, url}``: level is 'error' (likely
    breaks the engine) or 'warn' (probably unintended); section is the study
    section key (nav.SECTIONS) it belongs to, url the page that fixes it
    (None = the section's first page). ``at()`` sets both for a block of checks.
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

    def edit(pid):
        return f"{b}/processes/{pid}/edit"

    proc_ids = {p.id for p in cfg.processes}
    flow_ids = {f.id for f in cfg.flows}
    boundary = proc_ids | {0}  # process 0 is the implicit system boundary

    at("processes", f"{b}/processes")
    if not cfg.processes:
        err("No processes defined.")
    at("flows", f"{b}/flows")
    if cfg.processes and not cfg.flows:
        warn("No flows defined.")

    # The first element is the conserved total-mass balance and the hierarchy
    # root. The engine hard-codes the name "material" (index lookups plus
    # element == "material" gates), so renaming it breaks FOMP, composition
    # plots, flow-data matching and hierarchy recalculation.
    at("general", f"{b}/elements")
    elems = cfg.model.elements
    if elems and elems[0] != "material":
        err(
            f"First constituent is '{elems[0]}' but must be named 'material' "
            f"(the total mass balance / hierarchy root). Rename it back to 'material' "
            f"and set a readable name in its label field instead."
        )

    # Plot settings (§1 General). Never block a run — they only affect figures.
    at("general", f"{b}/general")
    m = cfg.model
    _mass = {v for v, _ in _UOM_OPTIONS}
    if m.display_unit != "auto" and (m.unit_of_measurement or "").split(" ")[0] not in _mass:
        warn(f"Display unit '{m.display_unit}' is ignored: the unit of measurement "
             f"'{m.unit_of_measurement}' is not a mass unit, so it cannot be converted.")
    if m.reference_year is not None and not (m.start_year <= m.reference_year <= m.end_year):
        warn(f"Reference year {m.reference_year} lies outside the study "
             f"({m.start_year}–{m.end_year}); single-year plots use the end year instead.")
    if m.plot_x_range and (m.plot_x_range[0] > m.end_year or m.plot_x_range[1] < m.start_year):
        warn(f"Time axis {m.plot_x_range[0]}–{m.plot_x_range[1]} does not overlap the study "
             f"({m.start_year}–{m.end_year}); plots show the whole study instead.")

    # Flows pointing at processes that don't exist
    at("flows")
    for f in cfg.flows:
        if f.from_process not in boundary:
            err(f"Flow {f.id}: source process P{f.from_process} does not exist.",
                f"{b}/flows/{f.id}/edit")
        if f.to_process not in boundary:
            err(f"Flow {f.id}: target process P{f.to_process} does not exist.",
                f"{b}/flows/{f.id}/edit")

    # Disconnected processes
    touched = {f.from_process for f in cfg.flows} | {f.to_process for f in cfg.flows}
    at("processes")
    for p in cfg.processes:
        if p.id not in touched:
            warn(f"P{p.id} {p.name}: no flows (disconnected).", edit(p.id))

    # DSM inflow split must sum to 1
    for p in cfg.processes:
        if p.dsm and p.dsm.categories:
            s = sum((c.inflow_split or 0.0) for c in p.dsm.categories)
            if abs(s - 1.0) > 1e-6:
                warn(
                    f"P{p.id} {p.name}: DSM inflow split sums to {s * 100:.1f}% (should be 100%).",
                    edit(p.id),
                )

    # An unknown lifetime type makes ODYM drop the category's survival to zero.
    for p in cfg.processes:
        for c in (p.dsm.categories if p.dsm else []):
            if (c.lifetime_type or "").strip().lower() not in DSM_LIFETIME_TYPES:
                err(
                    f"P{p.id} {p.name}: DSM category '{c.name}' has unknown lifetime type "
                    f"'{c.lifetime_type}' (use Fixed, Normal, FoldedNormal, LogNormal or Weibull).",
                    edit(p.id),
                )

    # An LFG landfill releases only gas carbon and leachate; ash, inert dry matter
    # and undecayed carbon stay behind. Without a stock that mass is not booked.
    # FOMP likewise: without a stock its pool is not written, so the carbon it
    # retains is invisible and the process looks out of balance (T14 tutorial).
    for p in cfg.processes:
        if p.logic == ProcessLogic.fomp and p.stock == StockConfig.no_stock:
            warn(
                f"P{p.id} {p.name}: FOMP process has no stock. The carbon its pools "
                f"retain is not booked and the process does not balance; set Stock "
                f"to 'Stock'.",
                edit(p.id),
            )
    for p in cfg.processes:
        if p.logic == ProcessLogic.lfg and p.stock == StockConfig.no_stock:
            warn(
                f"P{p.id} {p.name}: LFG process has no stock. The waste it retains "
                f"(ash, inert and undecayed carbon) is not booked; set Stock to 'Stock'.",
                edit(p.id),
            )

    # TC-eligible processes with outgoing flows but no TCs (or only empty TC stubs)
    _tc_elig = TC_ELIGIBLE_LOGICS
    tc_pids_with_data = {
        tc.process_id for tc in cfg.transfer_coefficients
        if tc.time_series or tc.values  # has actual data, not just an empty stub
        # a flow role is a definition too: a remainder flow has no numbers
        or tc.scope != "all" or tc.amount != "share"
    }
    for p in cfg.processes:
        if p.logic in _tc_elig and p.tc_config != TCConfig.no_tc:
            if any(f.from_process == p.id for f in cfg.flows) and p.id not in tc_pids_with_data:
                warn(
                    f"P{p.id} {p.name}: outgoing flows but no transfer coefficients defined.",
                    f"{b}/tcs/{p.id}",
                )

    # TCs that the engine drops because the process is set to "No TC". A process
    # with a single outflow passes everything on regardless, so it is skipped.
    for p in cfg.processes:
        if p.logic in _tc_elig and p.tc_config == TCConfig.no_tc and p.id in tc_pids_with_data:
            if sum(1 for f in cfg.flows if f.from_process == p.id) > 1:
                warn(
                    f"P{p.id} {p.name}: has transfer coefficients but TC Configuration is "
                    f"'No TC'; the engine ignores them (set it to Static or Dynamic).",
                    edit(p.id),
                )

    # Input flows without flow data. A DSM_Component spare-part inflow is
    # computed by the engine (stock x component share / component lifetime),
    # so it needs no data of its own.
    input_pids = {p.id for p in cfg.processes if p.logic == ProcessLogic.input} | {0}
    fd_ids = {fd.flow_id for fd in cfg.flow_data}
    spare_inflows = {
        c.sparepart_inflow
        for p in cfg.processes
        if p.logic == ProcessLogic.dsm_component and p.dsm
        for c in p.dsm.components
    }
    at("flows", f"{b}/flow_data")
    for f in cfg.flows:
        if f.from_process in input_pids and f.id not in fd_ids and f.id not in spare_inflows:
            warn(f"Input flow {f.id} has no flow data.")

    # BOM processes without a target_Product
    at("processes")
    for p in cfg.processes:
        if p.logic == ProcessLogic.bom_assembler:
            # The BOM Assembler derives its element split from transfer
            # coefficients — with TCs disabled the engine produces wrong
            # results silently, so TCs are mandatory here.
            if p.tc_config == TCConfig.no_tc:
                err(
                    f"P{p.id} {p.name}: BOM_Assembler requires transfer coefficients "
                    f"(set TC Configuration to Static or Dynamic in the process editor).",
                    edit(p.id),
                )
            entry = next((e for e in cfg.bom_assembly if e.process_id == p.id), None)
            if not entry or not any(
                bf.output_flow_type == "target_Product" for bf in entry.flows
            ):
                warn(f"P{p.id} {p.name}: BOM process has no target_Product flow.",
                     f"{b}/bom/{p.id}")

    # FOMP processes: must have parameters and a (sensible) primary outflow
    at("processes")
    for p in cfg.processes:
        if p.logic == ProcessLogic.fomp:
            here["url"] = edit(p.id)
            fm = p.fomp
            if not fm:
                warn(f"P{p.id} {p.name}: FOMP process has no FOMP parameters defined.")
                continue
            if not fm.outflow_id:
                warn(
                    f"P{p.id} {p.name}: FOMP process has no outflow flow defined "
                    f"(set the decay outflow in the process editor)."
                )
            if not (0.0 <= (fm.f_labile or 0.0) <= 1.0):
                warn(
                    f"P{p.id} {p.name}: FOMP labile fraction {fm.f_labile} is outside 0–1."
                )
            if (fm.k_labile or 0.0) < 0 or (fm.k_recalcitrant or 0.0) < 0:
                warn(f"P{p.id} {p.name}: FOMP decay rate is negative.")

    # Monte Carlo parameter sanity — catches the percentage-vs-fraction trap.
    # TC_… are fractions (0–1); F_… flows are absolute amounts (a multiplier near
    # 1.0 under 'multiply'). A flow has no normalisation safety net, so a wrong
    # magnitude there silently blows up the result.
    def _flow_baseline(fid: str):
        fd = next(
            (d for d in cfg.flow_data if d.flow_id == fid and d.element == "material"),
            None,
        )
        if fd and fd.values:
            return max(fd.values.values())
        return None

    at("scenarios", f"{b}/mc_parameters")
    for mp in cfg.mc_parameters:
        pid = (mp.parameter_id or "").strip()
        if not pid:
            continue
        # A lognormal carries mu and sigma of the UNDERLYING normal, i.e. in log
        # space (`numpy.random.Generator.lognormal(mean, sigma)`, the engine's
        # `utils.sample_parameters`). Its mean is therefore negative for every
        # coefficient below 1 and ~ln(x) for an absolute amount — both perfectly
        # valid. Compare exp(mu), the median of the draw, so these checks answer
        # the question they are actually asking: is the value plausible?
        lognormal = (mp.distribution or "").strip().lower() == "lognormal"

        def _lin(name, v):
            if v is None:
                return None
            return math.exp(v) if (lognormal and name == "mean") else v

        vals = {
            k: _lin(k, v)
            for k, v in (("mean", mp.mean), ("min", mp.min), ("max", mp.max), ("mode", mp.mode))
            if v is not None
        }
        mean_lin = vals.get("mean")
        op = (mp.operation or "").strip().lower()
        if pid.startswith("TC"):
            over = {k: v for k, v in vals.items() if v > 1.0}
            if over:
                shown = ", ".join(f"{k}={v:g}" for k, v in over.items())
                warn(
                    f"MC {pid}: transfer coefficients are fractions 0–1, but {shown} > 1. "
                    f"Did you enter a percentage? (Use 0.3, not 30.)"
                )
            if any(v < 0 for v in vals.values()):
                warn(f"MC {pid}: transfer coefficient has a negative value.")
        elif pid.startswith("F"):
            if op in ("multiply", "scale"):
                if mean_lin is not None and (mean_lin <= 0 or mean_lin > 5):
                    warn(
                        f"MC {pid}: 'multiply' expects a multiplier near 1.0 (e.g. 1.1 for +10%), "
                        f"but mean={mean_lin:g}. Did you enter an absolute amount or a percentage?"
                    )
            elif op in ("set", "replace", "add"):
                base = _flow_baseline(pid)
                if base and base > 0 and mean_lin and mean_lin > 0:
                    ratio = mean_lin / base
                    if ratio > 10 or ratio < 0.1:
                        warn(
                            f"MC {pid}: mean={mean_lin:g} is {ratio:.0f}× the baseline flow "
                            f"(~{base:g}); check the units and magnitude."
                        )

    # InitialStock processes without a defined stock
    at("processes")
    for p in cfg.processes:
        if p.stock in (
            StockConfig.initial_stock_cohort,
            StockConfig.initial_stock_decay,
        ):
            e = next((s for s in cfg.initial_stocks if s.process_id == p.id), None)
            if not e or (e.material_quantity or 0) <= 0:
                warn(
                    f"P{p.id} {p.name}: initial-stock process has no initial stock quantity.",
                    f"{b}/initial_stock/{p.id}",
                )
            elif p.logic == ProcessLogic.fomp:
                url = f"{b}/initial_stock/{p.id}"
                if p.stock == StockConfig.initial_stock_cohort:
                    warn(
                        f"P{p.id} {p.name}: age cohorts apply to DSM only. A FOMP initial "
                        f"stock decays in its pools; use Stock_with_InitialStock_Decay.",
                        edit(p.id),
                    )
                comp = e.composition or {}
                carbon = next((c for c in ("TC", "CC") if c in comp), None)
                if (comp.get("WC") or 0) > 0:
                    warn(
                        f"P{p.id} {p.name}: FOMP pools hold dry matter only, so the initial "
                        f"stock's water (WC {comp['WC']:g}) is ignored; set it to 0.",
                        url,
                    )
                if carbon and (comp.get(carbon) or 0) > (comp.get("DM") or 0):
                    warn(
                        f"P{p.id} {p.name}: initial stock has more {carbon} than DM; "
                        f"the run will stop on this.",
                        url,
                    )
                if not 0.0 <= (e.labile_share or 0.0) <= 1.0:
                    warn(
                        f"P{p.id} {p.name}: initial stock labile share {e.labile_share:g} "
                        f"is outside 0–1.",
                        url,
                    )
            elif p.logic not in (ProcessLogic.dsm, ProcessLogic.dsm_component):
                warn(
                    f"P{p.id} {p.name}: initial stock only decays through a DSM or FOMP "
                    f"process; on '{p.logic.value}' it stays in the stock and only the "
                    f"flows change it.",
                    edit(p.id),
                )

    # Orphaned initial-stock entries: present in the config but the process is
    # gone or no longer an initial-stock process, so the engine ignores them.
    _is_proc = {p.id: p for p in cfg.processes}
    for s in cfg.initial_stocks:
        p = _is_proc.get(s.process_id)
        if p is None:
            warn(f"Initial stock references P{s.process_id}, which does not exist.")
        elif p.stock not in (
            StockConfig.initial_stock_cohort,
            StockConfig.initial_stock_decay,
        ):
            warn(
                f"P{s.process_id} {p.name}: has an initial-stock entry but its stock "
                f"config is '{p.stock.value}', so the entry is ignored (set an InitialStock "
                f"stock config, or remove it via the process editor).",
                edit(s.process_id),
            )

    # FlowCap processes without a defined cap (otherwise the cap is silently ignored)
    for p in cfg.processes:
        if p.logic == ProcessLogic.flowcap:
            here["url"] = edit(p.id)
            fc = p.flowcap
            if not fc or not fc.capped_flow_id:
                warn(
                    f"P{p.id} {p.name}: FlowCap process has no capped flow defined "
                    f"(set the capped/overflow flows in the process editor)."
                )
            elif not fc.cap_series:
                warn(
                    f"P{p.id} {p.name}: FlowCap has a capped flow but no cap values "
                    f"(add a Year + cap to the capacity series)."
                )

    # Input_Substitution processes without a defined Substitution flow
    # (otherwise the process is silently inert — the engine skips it).
    _flow_data_ids = {fd.flow_id for fd in cfg.flow_data}
    for p in cfg.processes:
        if p.logic == ProcessLogic.input_substitution:
            here["url"] = edit(p.id)
            is_ = p.input_substitution
            if not is_ or not is_.consumed_flow_id:
                warn(
                    f"P{p.id} {p.name}: Input_Substitution process has no Substitution "
                    f"flow defined (set the supply/substitution/overflow flows in the "
                    f"process editor)."
                )
                continue
            consumed_flow = next(
                (f for f in cfg.flows if f.id == is_.consumed_flow_id), None
            )
            if consumed_flow is None:
                continue  # already reported by the dangling-pointer check below
            # Topology rule (not structurally enforced by the schema): named
            # via residual_flow_id when set; otherwise the engine discovers
            # the "System input" outflow at runtime as whichever other
            # P_Start==pid flow isn't substitution/overflow. Either way it
            # must share its to_process with the Substitution flow so both
            # combine automatically at the downstream consumer.
            if is_.residual_flow_id:
                residual_flow = next(
                    (f for f in cfg.flows if f.id == is_.residual_flow_id), None
                )
                if residual_flow is None:
                    continue  # reported by the dangling-pointer check below
            else:
                claimed = {is_.consumed_flow_id, is_.surplus_flow_id}
                residual_candidates = [
                    f for f in cfg.flows if f.from_process == p.id and f.id not in claimed
                ]
                if len(residual_candidates) != 1:
                    err(
                        f"P{p.id} {p.name}: Input_Substitution expects exactly one other "
                        f"outflow (the System input flow) besides the substitution/"
                        f"overflow flows, found {len(residual_candidates)}, so the engine "
                        f"will skip this process."
                    )
                    continue
                residual_flow = residual_candidates[0]
            if residual_flow.to_process != consumed_flow.to_process:
                warn(
                    f"P{p.id} {p.name}: the System input flow "
                    f"'{residual_flow.id}' (→ P{residual_flow.to_process}) "
                    f"and the Substitution flow '{is_.consumed_flow_id}' "
                    f"(→ P{consumed_flow.to_process}) must target the same downstream "
                    f"process."
                )
            # The demand target comes from a normal flow_data entry on the
            # System input flow, exactly like a plain Input flow — same page.
            if residual_flow.id not in _flow_data_ids:
                warn(
                    f"P{p.id} {p.name}: no demand target defined for the System input "
                    f"flow '{residual_flow.id}'. Add its time series on the Input Flow "
                    f"Time Series page.",
                    f"{b}/flow_data",
                )
            # Supply flows must be genuine inflows. A supply entry pointing at
            # this process's own outflow (easy to pick by accident before the
            # process editor filtered the dropdown) makes the engine read a
            # flow's value as its own supply while overwriting it — a
            # self-referential feedback loop that oscillates forever instead
            # of converging, discovered via exactly this mistake.
            for fid in is_.supply_flow_ids:
                supply_flow = next((f for f in cfg.flows if f.id == fid), None)
                if supply_flow is None:
                    continue  # reported by the dangling-pointer check below
                if supply_flow.to_process != p.id:
                    err(
                        f"P{p.id} {p.name}: supply flow '{fid}' "
                        f"(P{supply_flow.from_process} → P{supply_flow.to_process}) "
                        f"is not an inflow of this process, so it will be ignored (or, if "
                        f"it's this process's own outflow, cause the solver to never "
                        f"converge)."
                    )

    # Dangling outflow pointers
    def _chk(pid, pname, label, fid):
        if fid and fid not in flow_ids:
            warn(f"P{pid} {pname}: {label} '{fid}' is not a defined flow.", edit(pid))

    for p in cfg.processes:
        if p.fomp:
            _chk(p.id, p.name, "FOMP outflow", p.fomp.outflow_id)
            _chk(p.id, p.name, "FOMP secondary outflow", p.fomp.outflow_id_2)
        if p.lfg:
            _chk(p.id, p.name, "LFG CH4 outflow", p.lfg.outflow_ch4_id)
            _chk(p.id, p.name, "LFG CO2 outflow", p.lfg.outflow_co2_id)
            _chk(p.id, p.name, "LFG leachate outflow", p.lfg.outflow_leachate_id)
        if p.flowcap:
            _chk(p.id, p.name, "FlowCap capped flow", p.flowcap.capped_flow_id)
            _chk(p.id, p.name, "FlowCap overflow flow", p.flowcap.overflow_flow_id)
        if p.input_substitution:
            _chk(
                p.id, p.name,
                "Input_Substitution Substitution flow",
                p.input_substitution.consumed_flow_id,
            )
            _chk(
                p.id, p.name,
                "Input_Substitution Overflow",
                p.input_substitution.surplus_flow_id,
            )
            _chk(
                p.id, p.name,
                "Input_Substitution System input",
                p.input_substitution.residual_flow_id,
            )
            for fid in p.input_substitution.supply_flow_ids:
                _chk(p.id, p.name, "Input_Substitution supply flow", fid)

    # Selected scenarios that aren't defined
    at("calculation", f"{b}/calculation")
    # A low pass cap leaves strong recycling loops unconverged (the solver only
    # warns unless solver_strict). 30 was the default before v1.5.1 and is
    # stored in most older configs.
    if cfg.model.solver_max_iterations < 100:
        warn(
            f"Solver: max iterations is {cfg.model.solver_max_iterations}"
            f"{' (the old default)' if cfg.model.solver_max_iterations == 30 else ''}. "
            f"Recycling loops above ~80 % may not converge; the default is now 500."
        )
    defined = {s.name for s in cfg.scenarios}
    for nm in cfg.model.selected_scenarios:
        if nm and nm not in defined:
            warn(f"Selected scenario '{nm}' is not defined in the Scenario Manager.")

    # Cross-reference invariants (dangling scenario/MC names, stale element
    # keys, TC ownership, ID drift, …) — shared with the test suite.
    issues.extend(check_config_consistency(cfg))

    return issues
