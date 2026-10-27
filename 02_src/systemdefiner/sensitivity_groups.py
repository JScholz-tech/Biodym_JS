"""Normalized MC parameter groups, found from the config before any run.

The sensitivity analysis (``analysis.sensitivity``) detects groups of inputs
bound by an exact linear relation in the MC *results*. This module finds the
same groups from the *config*, so the Sensitivity page can show them — and the
consistency check can warn about a missing reference member — before anything
has been run. The rules mirror what the engine normalizes:

* **TCs** — ``normalize_tc_updates`` groups enabled TC rows by element,
  process, input source (``via``) and year window, and normalizes a group only
  when it covers every outflow of the process. Then every member is recorded,
  and they sum to one in each run.
* **DSM inflow splits** — ``apply_dsm_parameter_updates`` renormalizes all
  categories as soon as one is sampled, but only the sampled ones are recorded.
  The recorded columns sum to one only when *every* category is sampled.

A member drawn from a zero-width distribution (``uniform(0, 0)``, σ = 0) is a
constant: the analysis drops it, so it does not count towards the group size.

DSM output splits are not covered here (their output count is not in the
catalog); the data-driven detection still catches them at analysis time.

A group of two collapses onto one input automatically (the alias screen); from
three members on, a reference member must be chosen for the PRCC of the others
to be meaningful.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from systemdefiner import tc_names
from systemdefiner.models.config_schema import CaseStudyConfig, ProcessLogic

# Legacy aggregate TC names without an element index (``TC_05_06``).
_LEGACY_TC = re.compile(r"^TC_(\d+)_(\d+)$")
_DSM_SPLIT = re.compile(r"^P(\d+)_DSM_Inflow_Split_\[%\]_Cat_(\d+)$")


@dataclass
class SensitivityGroup:
    """One normalized group of MC parameters."""

    key: str  # stable form field key, e.g. "tc:3:9:-:-:-"
    kind: str  # "tc" | "dsm_inflow"
    title: str  # e.g. "Pyrolysis (P9) · DM · 3 outflows"
    members: list[str] = field(default_factory=list)  # parameter IDs
    labels: dict[str, str] = field(default_factory=dict)  # parameter ID -> label
    references: list[str] = field(default_factory=list)  # marked members

    @property
    def size(self) -> int:
        return len(self.members)

    @property
    def needs_reference(self) -> bool:
        return self.size >= 3

    @property
    def reference(self) -> Optional[str]:
        return self.references[0] if len(self.references) == 1 else None


def _is_fixed(mp) -> bool:
    """Whether a row draws a constant (zero-width range or zero spread)."""
    if mp.distribution in ("uniform", "triangular"):
        return mp.min is not None and mp.max is not None and mp.max <= mp.min
    if mp.distribution in ("normal", "lognormal"):
        return mp.std is not None and mp.std <= 0
    return False


def _tc_key(pid: str):
    """``(element_index or None, from, to, via)`` for a TC name, else None."""
    parsed = tc_names.parse(pid)
    if parsed is not None:
        return parsed.element_index, parsed.from_process, parsed.to_process, parsed.via
    m = _LEGACY_TC.fullmatch(pid)
    if m:
        return None, int(m.group(1)), int(m.group(2)), None
    return None


def normalized_groups(cfg: CaseStudyConfig) -> list[SensitivityGroup]:
    """Groups of enabled MC rows that the engine normalizes to sum to one."""
    proc_name = {p.id: p.name for p in cfg.processes}
    elements = list(cfg.model.elements or [])
    n_out: dict[int, int] = {}
    for f in cfg.flows:
        n_out[f.from_process] = n_out.get(f.from_process, 0) + 1

    def pname(pid: int) -> str:
        return f"{proc_name.get(pid, f'P{pid}')} (P{pid})"

    rows = [mp for mp in cfg.mc_parameters if mp.enabled and (mp.parameter_id or "").strip()]
    groups: list[SensitivityGroup] = []

    # ── TCs ────────────────────────────────────────────────────────────────
    tc_groups: dict[tuple, list] = {}
    for mp in rows:
        pid = mp.parameter_id.strip()
        k = _tc_key(pid)
        if k is None:
            continue
        elem, frm, to, via = k
        gkey = (elem, frm, via, mp.start_year, mp.end_year)
        tc_groups.setdefault(gkey, []).append((pid, to, mp))
    for (elem, frm, via, sy, ey), members in tc_groups.items():
        ids = [m[0] for m in members]
        if len(ids) < 2 or len(set(ids)) != len(ids) or len(ids) < n_out.get(frm, 0):
            continue  # single, duplicated, or partial coverage: not normalized
        fixed = [m for m in members if _is_fixed(m[2])]
        members = [m for m in members if not _is_fixed(m[2])]
        ids = [m[0] for m in members]
        if len(ids) < 2:
            continue  # at most one member varies: nothing to disentangle
        elem_label = (
            elements[elem - 1] if elem and 0 < elem <= len(elements) else
            (f"E{elem}" if elem else "all constituents")
        )
        parts = [pname(frm), elem_label]
        if via is not None:
            parts.append(f"inflow from {pname(via)}")
        if sy is not None or ey is not None:
            parts.append(f"years {sy or '…'}–{ey or '…'}")
        parts.append(f"{len(ids)} outflows" + (f" (+{len(fixed)} fixed)" if fixed else ""))
        groups.append(SensitivityGroup(
            key=f"tc:{elem or '-'}:{frm}:{via if via is not None else '-'}:{sy or '-'}:{ey or '-'}",
            kind="tc",
            title=" · ".join(parts),
            members=ids,
            labels={pid: f"→ {pname(to)}" for pid, to, _ in members},
            references=[pid for pid, _, mp in members if mp.sensitivity_reference],
        ))

    # ── DSM inflow splits ──────────────────────────────────────────────────
    dsm: dict[int, list] = {}
    for mp in rows:
        m = _DSM_SPLIT.fullmatch(mp.parameter_id.strip())
        if m:
            dsm.setdefault(int(m.group(1)), []).append((mp.parameter_id.strip(), int(m.group(2)), mp))
    for proc in cfg.processes:
        if proc.id not in dsm or proc.logic not in (ProcessLogic.dsm, ProcessLogic.dsm_component):
            continue
        cats = proc.dsm.categories if proc.dsm else []
        members = sorted(dsm[proc.id], key=lambda m: m[1])
        cat_ids = {m[1] for m in members}
        if len(cats) < 2 or cat_ids != set(range(1, len(cats) + 1)) or len(members) != len(cats):
            continue  # not every category sampled once: no exact relation recorded
        members = [m for m in members if not _is_fixed(m[2])]
        if len(members) < 2:
            continue
        groups.append(SensitivityGroup(
            key=f"dsm:{proc.id}",
            kind="dsm_inflow",
            title=f"{pname(proc.id)} · DSM inflow split · {len(members)} categories",
            members=[m[0] for m in members],
            labels={
                pid: f"Cat {ci} ({cats[ci - 1].name})" for pid, ci, _ in members
            },
            references=[pid for pid, _, mp in members if mp.sensitivity_reference],
        ))
    return groups


def sensitivity_issues(cfg: CaseStudyConfig) -> list[dict]:
    """Consistency findings for the sensitivity reference marks."""
    issues: list[dict] = []
    grouped: set[str] = set()
    for g in normalized_groups(cfg):
        grouped.update(g.members)
        if len(g.references) > 1:
            issues.append({"level": "error", "message": (
                f"Sensitivity: {g.title} has {len(g.references)} reference members "
                f"({', '.join(g.references)}). Mark exactly one."
            )})
        elif g.needs_reference and not g.references:
            issues.append({"level": "warn", "message": (
                f"Sensitivity: {g.title} is a normalized group without a reference "
                "member, so its PRCCs are biased towards zero. Choose one on the "
                "Sensitivity page."
            )})
    for mp in cfg.mc_parameters:
        pid = (mp.parameter_id or "").strip()
        if mp.sensitivity_reference and mp.enabled and pid not in grouped:
            issues.append({"level": "warn", "message": (
                f"Sensitivity: {pid} is marked as a reference member but is not "
                "part of a normalized group, so the mark has no effect."
            )})
    return issues
