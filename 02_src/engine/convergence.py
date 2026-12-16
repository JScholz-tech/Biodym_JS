# -*- coding: utf-8 -*-
"""
Convergence test shared by the fixed-point solver and every module it calls.

A pass counts as "changed" when any flow or stock moved by more than
``atol + rtol * |new|`` in any cell (``numpy.allclose`` semantics). The
defaults are numpy's own, so a study that sets nothing converges exactly as
before this module existed.

Mathematical notation (see bioDYM_mathematical_formulas.md §4.1):
    Paper symbol      Code variable
    x^(n)(t)      ←→  old   (flow/stock values before the pass)
    x^(n+1)(t)    ←→  new   (flow/stock values after the pass)
    ε_rel         ←→  rtol  (config.SOLVER_RTOL, YAML model.solver_rtol)
    ε_abs         ←→  atol  (config.SOLVER_ATOL, YAML model.solver_atol)

Converged when |x^(n+1) - x^(n)| <= ε_abs + ε_rel * |x^(n+1)| everywhere.
"""

import math

import numpy as np

DEFAULT_RTOL = 1e-5
DEFAULT_ATOL = 1e-8

#: Default cap on fixed-point passes. Every converging study stops long before
#: it; strong loops need ~110 passes (loop gain 0.95) to ~285 (0.98) at rtol 1e-5.
#: Mirrored as literals in config.py and systemdefiner/models/config_schema.py.
DEFAULT_MAX_ITERATIONS = 500
#: Early stop: no decrease of the largest per-pass change over this many passes.
STAGNATION_WINDOW = 50


def changed(old, new, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL):
    """True when ``new`` differs from ``old`` beyond the tolerance."""
    return not np.allclose(old, new, rtol=rtol, atol=atol)


def flow_snapshot(mfa_system):
    """Copy of every flow's values, for measuring the change of one pass."""
    return {k: np.array(f.Values, dtype=float, copy=True) for k, f in mfa_system.FlowDict.items()}


def pass_residual(old, new, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL):
    """Size of one pass's change -> ``(ratio, absolute)``.

    ratio     max |new - old| / (atol + rtol·|new|) over all flows and cells —
              the numpy.allclose ratio (<= 1 everywhere means "no change");
              a diagnostic in units of the tolerance.
    absolute  max |new - old|. Decides stagnation: it shrinks geometrically
              while a loop converges, but stays level for a loop without an
              outlet (values grow by the same amount every pass, so the
              *relative* ratio keeps falling) and for an oscillation.
    Neither decides convergence.
    """
    ratio = absolute = 0.0
    for key, n in new.items():
        o = old.get(key)
        if o is None or o.shape != n.shape or n.size == 0:
            continue
        diff = np.abs(n - o)
        if np.isnan(diff).all():
            continue
        absolute = max(absolute, float(np.nanmax(diff)))
        with np.errstate(invalid="ignore"):
            ratio = max(ratio, float(np.nanmax(diff / (atol + rtol * np.abs(n)))))
    return ratio, absolute


def process_balance_bound(mfa_system, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL):
    """Largest mass-balance residual the solver's stop rule allows, per process.

    The solver stops once no flow cell moved by more than ``atol + rtol·|F|``
    in a pass. A process inside a loop has its outflows computed from inflows
    that the same pass may still move, so after convergence it can be out of
    balance by up to that allowance on each of its flows. Summing it over the
    flows into and out of the process, and over all years, gives a bound
    in the same terms as the mass-balance check (Σ_t |in − out − ΔS|). The
    loops of tutorial T32 converged at rtol 1e-5 stay several times below it.

    Mathematical notation (see bioDYM_mathematical_formulas.md §4.1):
        B_p^e = Σ_t Σ_{f into or out of p} (ε_abs + ε_rel · |F_f^e(t)|)

    Returns
    -------
    dict
        ``{process_id: ndarray (n_elements,)}`` for every process in
        ``mfa_system.ProcessList``; zeros for a process without flows.
    """
    n_elements = len(mfa_system.Elements)
    bound = {p.ID: np.zeros(n_elements) for p in mfa_system.ProcessList}
    for flow in mfa_system.FlowDict.values():
        values = getattr(flow, "Values", None)
        if values is None:
            continue
        values = np.abs(np.asarray(values, dtype=float))
        allowance = (atol + rtol * values).reshape(-1, n_elements).sum(axis=0)
        for pid in {flow.P_Start, flow.P_End}:
            if pid in bound:
                bound[pid] += allowance
    return bound


def _coerce(value, default, name):
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        tol = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}") from None
    if not math.isfinite(tol) or tol < 0:
        raise ValueError(f"{name} must be finite and >= 0, got {value!r}")
    return tol


def resolve_tolerances(config):
    """Return ``(rtol, atol)`` from ``config.SOLVER_RTOL`` / ``SOLVER_ATOL``.

    Missing attributes (older configs, Excel sheets without the rows) fall
    back to numpy's defaults; invalid values raise ``ValueError``.
    """
    rtol = _coerce(getattr(config, "SOLVER_RTOL", None), DEFAULT_RTOL, "SOLVER_RTOL")
    atol = _coerce(getattr(config, "SOLVER_ATOL", None), DEFAULT_ATOL, "SOLVER_ATOL")
    return rtol, atol
