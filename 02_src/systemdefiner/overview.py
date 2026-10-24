"""Study overview: one status line per numbered section.

The overview is a read view — it answers "what is this model, and where is
something missing?" without any form on it. Each row links to its section;
rows, numbers and titles come from ``nav.SECTIONS`` so they cannot drift from
the tabs, and a section registered by a private track gets a row too.
"""
from __future__ import annotations

from collections import Counter

from systemdefiner import nav
from systemdefiner.models.config_schema import TC_ELIGIBLE_LOGICS, ProcessLogic


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _tc_status(cfg) -> tuple[int, int]:
    """(complete, total) over processes whose outflows are TC-driven.

    Complete = every outgoing flow has at least one TC entry carrying data
    (for input-specific processes: in at least one inflow's row).
    """
    total = complete = 0
    for p in cfg.processes:
        if p.logic not in TC_ELIGIBLE_LOGICS:
            continue
        outflows = {f.id for f in cfg.flows if f.from_process == p.id}
        if not outflows:
            continue
        total += 1
        with_data = {
            tc.flow_id
            for tc in cfg.transfer_coefficients
            if tc.process_id == p.id and (tc.values or tc.time_series)
        }
        if outflows <= with_data:
            complete += 1
    return complete, total


def issues_by_section(health: list[dict]) -> dict:
    """{section key or None: [issues, errors first]} for the overview."""
    grouped: dict = {}
    for issue in sorted(health, key=lambda i: i["level"] != "error"):
        grouped.setdefault(issue.get("section"), []).append(issue)
    return grouped


def error_sections(cfg) -> set[str]:
    """Sections with at least one error — red dots in the tab bar."""
    from systemdefiner.health import _model_health

    try:
        return {i.get("section") for i in _model_health(cfg) if i["level"] == "error"}
    except Exception:
        return set()  # a broken config must not take the navigation down


def section_rows(cfg, health: list[dict] | None = None) -> list[dict]:
    """Status for each numbered section, in tab order, with its issues."""
    from systemdefiner.routers.flows import _input_flows

    m = cfg.model
    sections = nav.study_nav(cfg.name, f"/{cfg.name}")["sections"]

    # 1 General
    general = [
        f"{m.start_year}–{m.end_year}",
        m.unit_of_measurement or "no unit set",
        _plural(len(m.elements), "constituent") + (f" ({', '.join(m.elements)})" if m.elements else ""),
        _plural(len(cfg.element_hierarchy), "hierarchy rule"),
    ]

    # 2 Calculation
    module_flags = [("DSM", m.run_dsm_calculation, (ProcessLogic.dsm, ProcessLogic.dsm_component)),
                    ("FOMP", m.run_fomp_calculation, (ProcessLogic.fomp,)),
                    ("LFG", m.run_lfg_calculation, (ProcessLogic.lfg,))]
    used = [label for label, on, logics in module_flags
            if on and any(p.logic in logics for p in cfg.processes)]
    selected = [s for s in m.selected_scenarios if s]
    calc = [
        "modules: " + (", ".join(used) if used else "none in use"),
        (f"scenario analysis on ({_plural(len(selected), 'scenario')})"
         if m.run_scenario_analysis else "scenario analysis off"),
        (f"Monte Carlo on ({m.mc_iterations} iterations, seed {m.mc_seed})"
         if m.run_monte_carlo else "Monte Carlo off"),
    ]

    # 3 Processes
    logic_counts = Counter(p.logic.value for p in cfg.processes)
    tc_done, tc_total = _tc_status(cfg)
    proc = [_plural(len(cfg.processes), "process", "processes")]
    if logic_counts:
        proc.append(", ".join(f"{n} {k}" for k, n in logic_counts.most_common()))
    if tc_total:
        proc.append(f"TCs complete for {tc_done} of {tc_total}")

    # 4 Flows
    inputs = _input_flows(cfg)
    input_ids = {f.id for f in inputs}
    with_comp = input_ids & {c.flow_id for c in cfg.flow_compositions}
    with_data = input_ids & {d.flow_id for d in cfg.flow_data}
    flows = [_plural(len(cfg.flows), "flow"), _plural(len(inputs), "input flow")]
    if inputs:
        flows += [f"composition for {len(with_comp)} of {len(inputs)}",
                  f"input data for {len(with_data)} of {len(inputs)}"]

    # 5 Scenarios & uncertainty
    enabled_mc = sum(1 for p in cfg.mc_parameters if p.enabled)
    scen = [_plural(len(cfg.scenarios), "scenario"),
            _plural(len(cfg.mc_parameters), "MC parameter") + (f" ({enabled_mc} enabled)" if cfg.mc_parameters else "")]

    # References
    refs = [_plural(len(cfg.references), "reference")]

    status = {"general": general, "calculation": calc, "processes": proc, "flows": flows,
              "scenarios": scen, "references": refs}
    empty = {
        "processes": not cfg.processes,
        "flows": not cfg.flows,
        "scenarios": not cfg.scenarios and not cfg.mc_parameters,
        "references": not cfg.references,
    }
    grouped = issues_by_section(health or [])
    rows = []
    for sec in sections:
        key = sec["key"]
        found = grouped.get(key, [])
        # A section registered by a private track lists its pages as status.
        lines = status.get(key) or [p["label"] for p in sec["pages"]]
        rows.append({
            "num": sec["num"],
            "title": sec["title"],
            "href": sec["href"],
            "status": " · ".join(lines),
            "empty": empty.get(key, False),
            "issues": found,
            "n_errors": sum(1 for i in found if i["level"] == "error"),
            "n_warns": sum(1 for i in found if i["level"] != "error"),
        })
    return rows
