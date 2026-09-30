# -*- coding: utf-8 -*-
"""
Figures for the analytical benchmarks (SI of the JIE revision).

Plain matplotlib (``matplotlib.figure.Figure``, no pyplot state, so the
caller picks the backend and the output format). Each function runs bioDYM
through the same tutorial loader as the benchmark tests (``_tutorials``) and
compares it with the independent references in ``analytical.py``.

Usable from outside the test suite, e.g.::

    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location(
        "bench_figures", pathlib.Path("04_tests/benchmarks/figures.py"))
    figures = importlib.util.module_from_spec(spec); spec.loader.exec_module(figures)
    figures.figure_b7_lag_error().savefig("b7_lag_error.pdf")
"""

import contextlib
import io
import os
import pathlib
import sys
import tempfile

_BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
_TESTS_DIR = os.path.dirname(_BENCH_DIR)
_PROJECT_ROOT = os.path.dirname(_TESTS_DIR)
for _p in (_BENCH_DIR, _TESTS_DIR, os.path.join(_PROJECT_ROOT, "02_src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bootstrap import setup_paths  # noqa: E402

setup_paths(_PROJECT_ROOT)

from matplotlib.figure import Figure  # noqa: E402

import analytical as an  # noqa: E402
from _tutorials import run_tutorial  # noqa: E402

T32 = "T32_Circular_Flows"
_TIGHT = {"solver_rtol": 1e-12, "solver_atol": 0.0, "solver_max_iterations": 1000}


def _run_t32_single_loop(r, workdir):
    """Solve T32 with recycle share ``r`` in Part A at a tight tolerance.
    Returns ``(years, inflow, X1)``; solver chatter is suppressed."""

    def mutate(cfg):
        for t in cfg["transfer_coefficients"]:
            if t["flow_id"] == "F_02_01":
                t["values"]["material"] = r
            elif t["flow_id"] == "F_02_03":
                t["values"]["material"] = 1.0 - r
        cfg["model"].update(_TIGHT)

    with contextlib.redirect_stdout(io.StringIO()):
        res = run_tutorial(T32, pathlib.Path(workdir) / f"r{r}", mutate_yaml=mutate)
    return res.years, res.inflow("F_00_01"), res.flow("F_01_02")


def figure_b7_lag_error(recycle_shares=(0.5, 0.9), workdir=None, figsize=(6.0, 4.0)):
    """B7: relative error of the one-step-lag workaround against bioDYM's
    same-year solution of the T32 single loop, per year (log y-axis).

    For each recycle share r the markers are ``(X_bioDYM - X_lag) / X_bioDYM``
    of the Processing A throughput under constant inflow; the thin line is
    the closed form ``r^(n+1)``. bioDYM is solved at rtol 1e-12, atol 0.

    Parameters
    ----------
    recycle_shares : sequence of float
        Values of r to plot (default 0.5 and 0.9).
    workdir : path-like, optional
        Where the variant YAMLs are written; a temporary directory by default.
    figsize : tuple
        Figure size in inches.

    Returns
    -------
    matplotlib.figure.Figure
    """
    fig = Figure(figsize=figsize, layout="constrained")
    ax = fig.add_subplot()
    with tempfile.TemporaryDirectory() as tmp:
        base = workdir if workdir is not None else tmp
        for r in recycle_shares:
            years, inflow, x_bio = _run_t32_single_loop(r, base)
            x_lag = an.one_step_lag_solution(inflow, r)[:, 0]
            rel = (x_bio - x_lag) / x_bio
            (pts,) = ax.plot(years, rel, ls="none", marker="o", ms=4,
                             label=f"lag vs bioDYM, r = {r}")
            ax.plot(years, an.lag_startup_error(r, len(years)), ls="-", lw=1,
                    color=pts.get_color(), label=f"closed form $r^{{n+1}}$, r = {r}")
    ax.set_yscale("log")
    ax.set_xlabel("Year")
    ax.set_ylabel("Relative error of the lagged throughput")
    ax.set_title("B7: one-step lag vs bioDYM same-year closure (T32 Part A)")
    ax.grid(True, which="major", alpha=0.3)
    ax.legend(frameon=False, fontsize="small")
    return fig


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "b7_lag_error.png"
    figure_b7_lag_error().savefig(out, dpi=150)
    print(f"saved {out}")
