# -*- coding: utf-8 -*-
"""Solver iteration cap, early stop and convergence reporting.

Variants of T32 Part A (one loop, recycle share r at Sorting A):
* r = 0.95: needs ~100+ passes -> converges under the default cap (500), not under 30;
* r = 1.0:  a loop without an outlet; flows grow by the same amount every pass,
            so the run is stopped early (no shrinking change over the window).
"""
import contextlib
import io
import os
import warnings

import pytest
import yaml

from engine import solver
from engine.convergence import DEFAULT_MAX_ITERATIONS, STAGNATION_WINDOW, pass_residual
from golden_utils import build_case_study_yaml

T32 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "01_data", "01_input", "case_studies", "T32_Circular_Flows", "config.yaml")


def _run(tmp_path, r=None, max_iterations="keep", strict=False):
    cfg = yaml.safe_load(open(T32, encoding="utf-8"))
    if r is not None:
        for tc in cfg["transfer_coefficients"]:
            if tc["process_id"] == 2:
                tc["values"]["material"] = r if tc["flow_id"] == "F_02_01" else 1.0 - r
    if max_iterations is None:
        cfg["model"].pop("solver_max_iterations", None)
    elif max_iterations != "keep":
        cfg["model"]["solver_max_iterations"] = max_iterations
    cfg["model"]["solver_strict"] = strict
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        parts = build_case_study_yaml(str(path))
        return solver.run_mfa_calculation(
            parts["mfa_system"], parts["dsm_params"], parts["fomp_params"], parts["config_obj"],
            flow_tc_map=parts["flow_tc_map"], process_logic_map=parts["process_logic_map"],
            lfg_params=parts["lfg_params"], bom_params=parts["bom_params"],
            flow_cap_params=parts["flow_cap_params"], substitution_params=parts["substitution_params"])


def test_default_cap_is_500():
    from systemdefiner.models.config_schema import ModelSettings

    assert DEFAULT_MAX_ITERATIONS == 500
    assert ModelSettings().solver_max_iterations == 500


def test_strong_loop_converges_under_the_default_cap(tmp_path):
    _, _, info = _run(tmp_path, r=0.95, max_iterations=None)
    assert info["converged"]
    assert 30 < info["iterations"] < DEFAULT_MAX_ITERATIONS
    assert info["max_iterations"] == DEFAULT_MAX_ITERATIONS
    assert not info["stagnated"] and not info["max_iterations_hit"]
    assert len(info["residual_log"]) == len(info["change_log"]) == info["iterations"]


def test_an_explicit_cap_of_30_is_respected_and_reported(tmp_path):
    with pytest.warns(RuntimeWarning, match="raise solver_max_iterations"):
        _, _, info = _run(tmp_path, r=0.95, max_iterations=30)
    assert not info["converged"]
    assert info["max_iterations_hit"] and not info["stagnated"]
    assert info["iterations"] == 30


def test_a_loop_without_outlet_stops_early(tmp_path):
    with pytest.warns(RuntimeWarning, match="did not shrink"):
        _, _, info = _run(tmp_path, r=1.0, max_iterations=None)
    assert not info["converged"]
    assert info["stagnated"] and not info["max_iterations_hit"]
    assert info["iterations"] == STAGNATION_WINDOW + 1


def test_strict_mode_raises_on_stagnation(tmp_path):
    with pytest.raises(RuntimeError, match="did not shrink"):
        _run(tmp_path, r=1.0, max_iterations=None, strict=True)


def test_converging_runs_are_unchanged_by_the_new_logs(tmp_path):
    """Default T32 (r = 0.5): same pass count as before, final ratio within tolerance."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        _, _, info = _run(tmp_path)
    assert info["converged"] and info["iterations"] == 17
    assert info["residual_log"][-1] <= 1.0


def test_pass_residual_ratio_and_absolute():
    import numpy as np

    old = {"F": np.array([[100.0, 1.0]])}
    new = {"F": np.array([[101.0, 1.0]])}
    ratio, absolute = pass_residual(old, new, rtol=1e-5, atol=1e-8)
    assert absolute == pytest.approx(1.0)
    assert ratio == pytest.approx(1.0 / (1e-8 + 1e-5 * 101.0))


def test_health_warns_on_a_low_iteration_cap():
    from systemdefiner.health import _model_health
    from systemdefiner.models.config_schema import CaseStudyConfig, ModelSettings

    def msgs(n):
        cfg = CaseStudyConfig(name="cap", model=ModelSettings(solver_max_iterations=n))
        return [i["message"] for i in _model_health(cfg) if "max iterations" in i["message"]]

    assert len(msgs(30)) == 1 and "old default" in msgs(30)[0]
    assert len(msgs(60)) == 1
    assert msgs(500) == []
