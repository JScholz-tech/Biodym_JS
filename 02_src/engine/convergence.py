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


def changed(old, new, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL):
    """True when ``new`` differs from ``old`` beyond the tolerance."""
    return not np.allclose(old, new, rtol=rtol, atol=atol)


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
