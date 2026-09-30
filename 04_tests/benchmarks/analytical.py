# -*- coding: utf-8 -*-
"""
Independent analytical / numerical references for the bioDYM benchmarks.

RULE: this module imports NOTHING from ``02_src`` (bioDYM) or ODYM -- only
numpy and scipy. Its independence from the engine is the point of a
benchmark (release plan v1.5.0 §4.2, §4.6).

Time convention (shared by all functions): a series has one entry per model
year n = 0 .. T-1. Flows are annual totals of year n; stocks are the value at
the END of year n.

FOMP (first-order decay, two pools) -- bioDYM convention
---------------------------------------------------------
Mathematical notation (see bioDYM_mathematical_formulas.md §3.4):
    Paper symbol    Code variable
    α_L         ←→  f_labile
    k_L, k_R    ←→  k_labile, k_recalcitrant
    I(n)        ←→  inflow[n]            (DM inflow of year n)

The annual inflow arrives as a start-of-year pulse, then the pool decays for
one year with the exact first-order factor:

    S_P(n) = (S_P(n-1) + a_P·I(n)) · e^(-k_P)                (end-of-year stock)
    D_P(n) = (S_P(n-1) + a_P·I(n)) · (1 - e^(-k_P))          (decay in year n)

with a_L = α_L, a_R = 1 - α_L. Unrolled (the form implemented here -- a sum
over cohorts, not a replay of the engine's recursion):

    S_P(n) = a_P · Σ_{c≤n} I(c) · e^(-k_P (n-c+1))

Closed forms:
    single pulse I0 at n=0 (B1):
        S_P(n) = a_P·I0·e^(-k_P (n+1)),   D_P(n) = a_P·I0·e^(-k_P n)(1 - e^(-k_P))
    constant inflow I from n=0 (B2):
        S_P(n) = a_P·I·e^(-k_P)(1 - e^(-k_P (n+1))) / (1 - e^(-k_P))
        D_P(n) = a_P·I·(1 - e^(-k_P (n+1)))
    continuous inflow at rate I (reference the discrete scheme deviates from):
        S_P(τ) = a_P·I/k_P · (1 - e^(-k_P τ)),   compared at τ = n+1.

    Ratio discrete / continuous = k/(e^k - 1) for EVERY n, not only at steady
    state; relative deviation δ(k) = k/(e^k - 1) - 1 ≈ -k/2.

DSM (inflow-driven dynamic stock) -- ODYM discrete convention
-------------------------------------------------------------
Mathematical notation (bioDYM_mathematical_formulas.md §3.2):
    Paper symbol    Code variable
    sf(a)       ←→  survival(ages)       (share of a cohort left at the end of age a)
    κ, λ        ←→  shape, scale         (Weibull)
    α_i         ←→  split                (category inflow split)

A cohort entering in year c is counted in the stock at the end of year n with
sf(n - c), age a = n - c = 0, 1, 2, ...; the survival function is evaluated at
integer ages and sf(-1) := 1, so the outflow of age a is sf(a-1) - sf(a):

    S(n) = Σ_c I(c)·sf(n-c)
    O(n) = Σ_c I(c)·[sf(n-c-1) - sf(n-c)]      (discrete convolution)

Fixed lifetime L:  sf(a) = 1 if a < L else 0  →  O(n) = I(n - ceil(L)).
Weibull:           sf(a) = exp(-(a/λ)^κ)       (closed form, not scipy.stats).
Normal:            sf(a) = 1 - Φ((a-μ)/σ), no truncation (ODYM allocates the
                   negative-age mass to age 0 through 1 - sf(0)).
LogNormal:         see ``sf_lognormal`` (moment matching) vs
                   ``sf_lognormal_odym_convention`` (what ODYM computes).

Recycling loops (B6-B8) -- same-year closure vs one-step lag
------------------------------------------------------------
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

Lag error:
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

import ast

import numpy as np
import scipy.stats


# --------------------------------------------------------------------------
# Error metric
# --------------------------------------------------------------------------
def max_rel_error(actual, reference, floor=1e-12):
    """Max pointwise relative error.

    ``|actual - reference| / max(|reference|, floor·max|reference|)`` -- the
    floor keeps entries that decayed to ~0 (e.g. e^-1595) from turning a
    round-off difference into a huge relative error. Returns 0.0 when the
    reference is identically zero and ``actual`` matches it exactly.
    """
    actual = np.asarray(actual, dtype=float)
    reference = np.asarray(reference, dtype=float)
    scale = np.max(np.abs(reference)) if reference.size else 0.0
    if scale == 0.0:
        return float(np.max(np.abs(actual))) if actual.size else 0.0
    denom = np.maximum(np.abs(reference), floor * scale)
    return float(np.max(np.abs(actual - reference) / denom))


# --------------------------------------------------------------------------
# FOMP
# --------------------------------------------------------------------------
def fomp_pool_discrete(inflow, share, k):
    """Discrete start-of-year-pulse pool for an arbitrary inflow series.

    Cohort sum ``S(n) = share·Σ_{c≤n} I(c)·e^(-k(n-c+1))``; the decay of year n
    is ``D(n) = share·I(n) + S(n-1) - S(n)`` (mass balance of the pool).

    Returns ``(stock, decay)``.
    """
    inflow = np.asarray(inflow, dtype=float)
    n = np.arange(len(inflow))
    age = n[:, None] - n[None, :]  # (year, cohort)
    kernel = np.where(age >= 0, np.exp(-k * (age + 1.0)), 0.0)
    stock = share * kernel @ inflow
    prev = np.concatenate([[0.0], stock[:-1]])
    decay = share * inflow + prev - stock
    return stock, decay


def fomp_pool_pulse(i0, share, k, num_years):
    """B1 closed form: single pulse ``i0`` at year 0. Returns ``(stock, decay)``."""
    n = np.arange(num_years, dtype=float)
    stock = share * i0 * np.exp(-k * (n + 1.0))
    decay = share * i0 * np.exp(-k * n) * (1.0 - np.exp(-k))
    return stock, decay


def fomp_pool_constant(i, share, k, num_years):
    """B2 closed form: constant inflow ``i`` every year. Returns ``(stock, decay)``."""
    n = np.arange(num_years, dtype=float)
    q = np.exp(-k)
    stock = share * i * q * (1.0 - q ** (n + 1.0)) / (1.0 - q)
    decay = share * i * (1.0 - q ** (n + 1.0))
    return stock, decay


def fomp_pool_continuous(i, share, k, num_years):
    """Continuous constant inflow at rate ``i`` per year, stock at τ = n+1."""
    tau = np.arange(1, num_years + 1, dtype=float)
    return share * i / k * (1.0 - np.exp(-k * tau))


def fomp_discretisation_deviation(k):
    """δ(k) = k/(e^k - 1) - 1: relative stock deviation, discrete vs continuous."""
    return k / np.expm1(k) - 1.0


def fomp_two_pool(inflow_dm, f_labile, k_labile, k_recalcitrant, cc_dm):
    """Full two-pool reference on DM, plus the carbon split used by bioDYM.

    ``cc_dm`` (TC/DM of the inflow) is a scalar or a per-year series; each
    cohort keeps its own ratio, so the carbon pools are the same cohort sum
    applied to ``I(c)·r(c)``.

    Returns a dict with ``stock_labile``, ``stock_recalcitrant``, ``stock_dm``,
    ``stock_tc``, ``decay_dm``, ``decay_tc`` and ``decay_non_carbon``.
    """
    inflow_dm = np.asarray(inflow_dm, dtype=float)
    r = np.broadcast_to(np.asarray(cc_dm, dtype=float), inflow_dm.shape)
    s_l, d_l = fomp_pool_discrete(inflow_dm, f_labile, k_labile)
    s_r, d_r = fomp_pool_discrete(inflow_dm, 1.0 - f_labile, k_recalcitrant)
    c_l, dc_l = fomp_pool_discrete(inflow_dm * r, f_labile, k_labile)
    c_r, dc_r = fomp_pool_discrete(inflow_dm * r, 1.0 - f_labile, k_recalcitrant)
    return {
        "stock_labile": s_l,
        "stock_recalcitrant": s_r,
        "stock_dm": s_l + s_r,
        "stock_tc": c_l + c_r,
        "decay_dm": d_l + d_r,
        "decay_tc": dc_l + dc_r,
        "decay_non_carbon": (d_l + d_r) - (dc_l + dc_r),
    }


# --------------------------------------------------------------------------
# DSM
# --------------------------------------------------------------------------
def sf_fixed(ages, lifetime):
    """Fixed lifetime: present while age < L."""
    return (np.asarray(ages, dtype=float) < lifetime).astype(float)


def sf_weibull(ages, shape, scale):
    """Weibull survival exp(-(a/λ)^κ), closed form."""
    a = np.maximum(np.asarray(ages, dtype=float), 0.0)
    return np.exp(-np.power(a / scale, shape))


def sf_normal(ages, mean, std):
    return scipy.stats.norm.sf(np.asarray(ages, dtype=float), loc=mean, scale=std)


def sf_lognormal(ages, mean, std):
    """Log-normal parametrised by the mean/std of the lifetime itself."""
    sigma2 = np.log(1.0 + (std / mean) ** 2)
    mu = np.log(mean) - 0.5 * sigma2
    return scipy.stats.lognorm.sf(
        np.asarray(ages, dtype=float), s=np.sqrt(sigma2), scale=np.exp(mu)
    )


def sf_lognormal_odym_convention(ages, mean, std):
    """Log-normal as ODYM 2024-11-27 parametrises it.

    ODYM's ``compute_sf`` uses σ² = ln(1 + μ²/s²) -- the ratio inverted
    relative to the moment-matching σ² = ln(1 + s²/μ²). The mean is still μ
    (exp(m + σ²/2) = μ for any σ), but the standard deviation becomes μ²/s
    instead of s (T04: mean 20, std 5 → effective std 80). Kept separate so
    the benchmark can pin what the engine does AND flag that it differs from
    the documented meaning of the parameters.
    """
    sigma2 = np.log(1.0 + (mean / std) ** 2)
    mu = np.log(mean) - 0.5 * sigma2
    return scipy.stats.lognorm.sf(
        np.asarray(ages, dtype=float), s=np.sqrt(sigma2), scale=np.exp(mu)
    )


def sf_folded_normal(ages, mean, std):
    """Folded normal of N(μ, σ) (parameters before folding): P(|X| > a)."""
    a = np.asarray(ages, dtype=float)
    return scipy.stats.norm.sf(a, mean, std) + scipy.stats.norm.cdf(-a, mean, std)


def survival(lifetime_type, num_years, mean=None, std=None, shape=None, scale=None):
    """sf(a) for integer ages a = 0 .. num_years-1."""
    ages = np.arange(num_years)
    t = lifetime_type.lower()
    if t == "fixed":
        return sf_fixed(ages, mean)
    if t == "weibull":
        return sf_weibull(ages, shape, scale)
    if t == "normal":
        return sf_normal(ages, mean, std)
    if t == "lognormal":
        return sf_lognormal(ages, mean, std)
    if t == "lognormal_odym":
        return sf_lognormal_odym_convention(ages, mean, std)
    if t == "foldednormal":
        return sf_folded_normal(ages, mean, std)
    raise ValueError(f"unknown lifetime type {lifetime_type!r}")


def dsm_inflow_driven(inflow, sf):
    """Stock and outflow by discrete convolution of the inflow with sf.

    Returns ``(stock, outflow, outflow_by_cohort)``; ``outflow_by_cohort[n, c]``
    is the outflow in year n of the cohort that entered in year c.
    """
    inflow = np.asarray(inflow, dtype=float)
    T = len(inflow)
    sf = np.asarray(sf, dtype=float)[:T]
    leave = np.concatenate([[1.0], sf[:-1]]) - sf  # sf(a-1) - sf(a), sf(-1)=1
    stock = np.convolve(inflow, sf)[:T]
    outflow = np.convolve(inflow, leave)[:T]
    n = np.arange(T)
    age = n[:, None] - n[None, :]
    by_cohort = np.where(age >= 0, leave[np.clip(age, 0, T - 1)], 0.0) * inflow
    return stock, outflow, by_cohort


def dsm_fixed_shift(inflow, lifetime):
    """B3: outflow = inflow shifted by ceil(L) years."""
    inflow = np.asarray(inflow, dtype=float)
    L = int(np.ceil(lifetime))
    out = np.zeros_like(inflow)
    if L < len(inflow):
        out[L:] = inflow[: len(inflow) - L]
    return out


def dsm_element_outflow(inflow_material, element_fraction, sf):
    """B5: element outflow when every cohort keeps its own composition.

    ``O_e(n) = Σ_c I(c)·φ_e(c)·[sf(n-c-1) - sf(n-c)]`` and the matching stock.
    Returns ``(stock_e, outflow_e)``.
    """
    carried = np.asarray(inflow_material, dtype=float) * np.asarray(
        element_fraction, dtype=float
    )
    stock, outflow, _ = dsm_inflow_driven(carried, sf)
    return stock, outflow


# --------------------------------------------------------------------------
# ODYM known results (third reference for B4) -- parsed, not imported
# --------------------------------------------------------------------------
def load_odym_known_results(path, names):
    """Read ``name = np.array([...])`` / ``name = [...]`` literals from ODYM's
    ``DSM_test_known_results.py`` without executing it (it imports ODYM and
    the removed ``imp`` module)."""
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    wanted = set(names)
    found = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if not (isinstance(target, ast.Name) and target.id in wanted):
            continue
        value = node.value
        if isinstance(value, ast.Call) and value.args:  # np.array([...])
            value = value.args[0]
        elif isinstance(value, ast.Dict):
            entry = {}
            for k, v in zip(value.keys, value.values):
                if isinstance(v, ast.Call):  # np.array([...])
                    entry[ast.literal_eval(k)] = np.asarray(
                        ast.literal_eval(v.args[0]), dtype=float
                    )
                else:
                    entry[ast.literal_eval(k)] = ast.literal_eval(v)
            found[target.id] = entry
            continue
        found[target.id] = np.asarray(ast.literal_eval(value), dtype=float)
    missing = wanted - set(found)
    if missing:
        raise KeyError(f"not found in {path}: {sorted(missing)}")
    return found


# --------------------------------------------------------------------------
# Recycling loops (B6-B8)
# --------------------------------------------------------------------------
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


def lag_startup_error(r, num_years):
    """Relative lag error of a single loop under constant inflow: ``r^(n+1)``."""
    return float(r) ** (np.arange(num_years) + 1.0)


def lag_error_linear_growth(r, x0_star, dx_star, num_years):
    """Absolute lag error ``x* - x_lag`` of a single loop whose same-year
    solution grows linearly, ``x*(n) = x0_star + dx_star·n`` (``x_init = 0``)::

        e(n) = r·dx*·(1 - r^n) / (1 - r) + r^(n+1)·x*(0)

    The first term tends to the permanent offset ``r·dx*/(1 - r)``, the second
    is the start-up transient.
    """
    n = np.arange(num_years, dtype=float)
    r = float(r)
    return r * dx_star * (1.0 - r**n) / (1.0 - r) + r ** (n + 1.0) * x0_star
