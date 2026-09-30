# -*- coding: utf-8 -*-
"""DRAFT — plain-numpy reference solutions for recycling loops (benchmark B7).

Standalone on purpose: imports nothing from ``02_src``, so it can serve as an
independent reference for bioDYM. It is a draft for the phase-2 benchmarks of
the v1.6.0 release (B6-B8); the final tests are written once the solver
tolerance setting and ``04_tests/benchmarks/analytical.py`` are merged, and
this file is expected to be folded into that module.

Two ways of closing a loop in a yearly MFA
-------------------------------------------
Write the per-year process throughputs as a vector ``x(t)``, the external
inflows as ``u(t)`` and the loop routing (transfer coefficients of the flows
that return to an upstream process) as a matrix ``A``, with ``A[i, j]`` the
share of process ``j``'s throughput sent to process ``i``.

* **Same-year closure** (what bioDYM's fixed-point solver converges to)::

      x*(t) = u(t) + A x*(t)   =>   x*(t) = (Id - A)^-1 u(t)

  For a single loop with recycle share ``r``: ``x*(t) = u(t) / (1 - r)``.

* **One-step-lag workaround** (common in dynamic MFA codes that solve flows
  in a fixed upstream-to-downstream order and cannot close a loop within a
  time step — the recycled flow is taken from the previous year)::

      x_lag(t) = u(t) + A x_lag(t - 1),    x_lag(t0 - 1) = x_init  (default 0)

  Only the recycle flows need the lag; with ``A = A_forward + A_recycle``
  and the forward (acyclic) part closed within the year, the recursion is
  the same with ``M = (Id - A_forward)^-1 A_recycle`` in place of ``A`` and
  ``(Id - A_forward)^-1 u`` in place of ``u`` (see ``one_step_lag_solution``).
  Everything below holds with that substitution; for a single loop ``M = r``.

Lag error
---------
The error ``e(t) = x*(t) - x_lag(t)`` obeys::

    e(t) = A (x*(t) - x*(t - 1)) + A e(t - 1),    e(t0) = A (x*(t0) - x_init)

so it has two parts:

1. **Start-up transient** — for constant inflow ``u`` and ``x_init = 0``::

       x_lag(t) = sum_{k=0..n} A^k u,       n = t - t0
       e(t)     = A^(n+1) x*

   For a single loop the relative error is exactly ``r^(n+1)``: the lagged
   model starts at ``x = u`` and approaches ``u / (1 - r)`` geometrically.
   It takes ``ln(eps) / ln(r) - 1`` years to fall below a relative error
   ``eps`` (r = 0.5: 16 years for 1e-5; r = 0.9: 109 years).

2. **Persistent bias under changing inflow** — once the transient has died
   out, a single loop whose same-year solution changes by ``dx*`` per year
   (e.g. linearly growing inflow) keeps a steady offset::

       e_inf = r * dx* / (1 - r)

   i.e. the lagged model trails the same-year solution by ``r / (1 - r)``
   years of growth (r = 0.5: one year, r = 0.9: nine years). With several
   coupled loops the same holds with ``(Id - M)^-1 M`` in place of
   ``r / (1 - r)``.

Mass balance: the lagged model is balanced over the whole horizon only if the
recycled flow still "in transit" at the end, ``A_recycle x_lag(t_end)``, is
counted as a stock; per year, inflow and outflow of the loop differ by
``A_recycle (x_lag(t) - x_lag(t - 1))``.
"""

from __future__ import annotations

import numpy as np


def _as_inputs(u, A, check_gain=True):
    """Normalize ``u`` to shape (T, n) and ``A`` to shape (n, n)."""
    A = np.atleast_2d(np.asarray(A, dtype=float))
    u = np.asarray(u, dtype=float)
    if u.ndim == 1:
        u = u[:, None] if A.shape == (1, 1) else u[None, :]
    n = A.shape[0]
    if A.shape != (n, n) or u.shape[1] != n:
        raise ValueError(f"shape mismatch: A {A.shape}, u {u.shape}")
    rho = max(abs(np.linalg.eigvals(A)))
    if check_gain and rho >= 1:
        raise ValueError(f"loop gain (spectral radius of A) {rho:.3g} >= 1")
    return u, A


def same_year_solution(u, A):
    """Same-year closure ``x*(t) = (Id - A)^-1 u(t)`` for every year.

    Parameters
    ----------
    u : array_like, shape (T,) or (T, n)
        External inflow into each process per year. A 1-D ``u`` with a
        scalar ``A`` is a single loop over ``T`` years.
    A : float or array_like, shape (n, n)
        Loop routing; ``A[i, j]`` = share of process j's throughput sent to i.

    Returns
    -------
    ndarray, shape (T, n)
    """
    u, A = _as_inputs(u, A)
    return np.linalg.solve(np.eye(A.shape[0]) - A, u.T).T


def one_step_lag_solution(u, A_recycle, A_forward=None, x_init=None):
    """One-step-lag workaround (benchmark B7): recycle flows lag one year.

    Forward flows are closed within the year, the recycle flows use last
    year's throughput::

        x(t) = u(t) + A_forward x(t) + A_recycle x(t - 1)
             = (Id - A_forward)^-1 (u(t) + A_recycle x(t - 1))

    i.e. the lagged model of the module docstring with
    ``M = (Id - A_forward)^-1 A_recycle`` in place of ``A`` and inflow
    ``(Id - A_forward)^-1 u``. ``A_forward`` must be acyclic (nilpotent).

    Parameters
    ----------
    u : array_like, shape (T,) or (T, n)
    A_recycle : float or array_like, shape (n, n)
        Routing of the flows that go back upstream (lagged).
    A_forward : array_like, shape (n, n), optional
        Routing of the downstream flows (same year). Default: none.
    x_init : array_like, shape (n,), optional
        Throughput in the year before the first one. Default: zero.

    Returns
    -------
    ndarray, shape (T, n)
    """
    u, A_recycle = _as_inputs(u, A_recycle, check_gain=False)
    n = A_recycle.shape[0]
    A_forward = np.zeros((n, n)) if A_forward is None else np.asarray(A_forward, float)
    _as_inputs(u, A_forward + A_recycle)  # gain check on the full loop
    fwd_inv = np.linalg.inv(np.eye(n) - A_forward)
    x = np.empty_like(u)
    prev = np.zeros(n) if x_init is None else np.asarray(x_init, float)
    for t in range(u.shape[0]):
        x[t] = fwd_inv @ (u[t] + A_recycle @ prev)
        prev = x[t]
    return x


def lag_relative_error(u, A_recycle, A_forward=None, x_init=None):
    """Relative error ``(x* - x_lag) / x*`` of the lagged model, per year."""
    u_arr, A_rec = _as_inputs(u, A_recycle, check_gain=False)
    A_fwd = 0.0 if A_forward is None else np.asarray(A_forward, float)
    exact = same_year_solution(u_arr, A_rec + A_fwd)
    lagged = one_step_lag_solution(u_arr, A_rec, A_forward, x_init)
    return np.divide(
        exact - lagged, exact, out=np.zeros_like(exact), where=exact != 0
    )


#: Tutorial T32_Circular_Flows in this module's notation (forward / recycle).
#: Part A: x = (X1, X2) = (Processing A, Sorting A); P1 -> P2 all, P2 returns
#: r = 0.5 to P1.
T32_A_FORWARD = np.array([[0.0, 0.0],
                          [1.0, 0.0]])
T32_A_RECYCLE = np.array([[0.0, 0.5],
                          [0.0, 0.0]])
#: Part B: x = (X4, X5, X6); P4 -> P5 all, P5 -> P6 0.4 (forward);
#: P5 returns 0.3 to P4, P6 returns 0.5 to P5 (recycle).
T32_B_FORWARD = np.array([[0.0, 0.0, 0.0],
                          [1.0, 0.0, 0.0],
                          [0.0, 0.4, 0.0]])
T32_B_RECYCLE = np.array([[0.0, 0.3, 0.0],
                          [0.0, 0.0, 0.5],
                          [0.0, 0.0, 0.0]])


if __name__ == "__main__":
    T = 26  # 2025-2050, as in T32
    inflow = 100.0

    print("Single loop, constant inflow 100, recycle share r")
    for r in (0.5, 0.8, 0.9):
        err = lag_relative_error(np.full(T, inflow), r)[:, 0]
        print(
            f"  r={r}: rel. error year 1 {err[0]:.3f}, year 5 {err[4]:.2e}, "
            f"year {T} {err[-1]:.2e}  (formula r^(n+1): {r ** T:.2e})"
        )

    print("Single loop r = 0.5, inflow growing 5 Mg/yr from 100")
    u = inflow + 5.0 * np.arange(T)
    exact = same_year_solution(u, 0.5)[:, 0]
    lagged = one_step_lag_solution(u, 0.5)[:, 0]
    print(
        f"  final-year gap {exact[-1] - lagged[-1]:.4f} Mg/yr "
        f"(formula r*dx*/(1-r) = {0.5 * 10.0 / 0.5:.4f})"
    )

    for name, fwd, rec in (("A", T32_A_FORWARD, T32_A_RECYCLE),
                           ("B", T32_B_FORWARD, T32_B_RECYCLE)):
        uu = np.zeros((T, fwd.shape[0]))
        uu[:, 0] = inflow
        exact = same_year_solution(uu, fwd + rec)
        err = lag_relative_error(uu, rec, fwd)
        gain = max(abs(np.linalg.eigvals(np.linalg.inv(np.eye(len(fwd)) - fwd) @ rec)))
        print(
            f"T32 Part {name}: same-year x* = {exact[0].round(6)}, lag gain {gain:.4f}, "
            f"lagged rel. error X_first year 1 {err[0, 0]:.3f}, "
            f"year 5 {err[4, 0]:.2e}, year {T} {err[-1, 0]:.2e}"
        )
