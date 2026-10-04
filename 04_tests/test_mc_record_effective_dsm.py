# -*- coding: utf-8 -*-
"""MC records DSM split samples as *effective* (renormalized) values.

``apply_dsm_parameter_updates`` renormalizes inflow/output splits to sum to 1,
so the raw draw is not what the solver used. The ``<param>_sample`` column must
carry the effective value (as TCs already do) — a sensitivity analysis run on
these columns would otherwise correlate the output against numbers that never
entered the model. Lifetimes (bounds enforced on the draw) and FOMP parameters
(applied unchanged) are effective as drawn.
"""

import os

import pandas as pd
import pytest
import yaml

import engine.mc_simulation as mcs
from engine.mc_simulation import (
    apply_dsm_parameter_updates,
    effective_dsm_split_samples,
    run_mc_simulation,
)
from golden_utils import build_case_study_yaml

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_TESTS_DIR)
# Any tutorial with a multi-category DSM in P1 works. T15 used to be a copy of
# T04 and was used here; it now teaches DSM_Component with a single category,
# so the fixture reads T04 itself (five categories in P1).
T15_YAML = os.path.join(
    _PROJECT_ROOT, "01_data", "01_input", "case_studies", "T04_Dynamic_Stock_Modelling", "config.yaml"
)

SPLIT_1 = "P01_DSM_Inflow_Split_[%]_Cat_1"
SPLIT_2 = "P01_DSM_Inflow_Split_[%]_Cat_2"
LIFETIME_2 = "P01_DSM_Lifetime_Mean_Cat_2"


def test_helper_returns_the_renormalized_split():
    dsm = {
        8: {
            "lifetimes": {"Mean": [20.0, 30.0], "StdDev": [5.0, 8.0]},
            "inflow_split": [0.5, 0.5],
            "output_splits": [[0.7, 0.3], [0.6, 0.4]],
        }
    }
    sampled = {
        "P08_DSM_Inflow_Split_[%]_Cat_1": 3.0,
        "P08_DSM_Output_1_Split_Cat_2": 1.2,
        "P08_DSM_Lifetime_Mean_Cat_1": 25.0,
    }
    eff = effective_dsm_split_samples(sampled, apply_dsm_parameter_updates(dsm, sampled))
    assert eff["P08_DSM_Inflow_Split_[%]_Cat_1"] == pytest.approx(3.0 / 3.5)
    assert eff["P08_DSM_Output_1_Split_Cat_2"] == pytest.approx(1.2 / 1.6)
    assert "P08_DSM_Lifetime_Mean_Cat_1" not in eff  # already effective


def _t15_with_dsm_uncertainty(tmp_path):
    with open(T15_YAML, encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    # Rebuild the structure the assertions below rely on (the former T15):
    # four categories at 25 % each, so Cat 3/4 contribute 0.25 + 0.25.
    dsm = next(p for p in doc["processes"] if p["id"] == 1)["dsm"]
    dsm["categories"] = [dict(c, inflow_split=0.25) for c in dsm["categories"][:4]]
    doc["model"]["run_monte_carlo"] = True
    base = {
        "ref": "", "refs": [], "enabled": True, "min": None, "max": None,
        "mode": None, "operation": "set", "start_year": None, "end_year": None,
        "flow_group": None,
    }
    doc["mc_parameters"] = [
        dict(base, parameter_id=SPLIT_1, distribution="normal", mean=0.25, std=0.05),
        dict(base, parameter_id=SPLIT_2, distribution="normal", mean=0.25, std=0.05),
        dict(base, parameter_id=LIFETIME_2, distribution="normal", mean=20.0, std=3.0),
    ]
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return str(path)


def _run(yaml_path, iterations=4):
    parts = build_case_study_yaml(yaml_path)
    cfg = parts["config_obj"]
    cfg.MC_ITERATIONS = iterations
    cfg.MC_SEED = 7
    return run_mc_simulation(
        parts["mfa_system"],
        parts["all_excel_data"],
        parts["dsm_params"],
        parts["fomp_params"],
        cfg,
        parts["process_logic_map"],
        parts["flow_tc_map"],
    )


@pytest.fixture(scope="module")
def t15_yaml(tmp_path_factory):
    return _t15_with_dsm_uncertainty(tmp_path_factory.mktemp("t15_dsm_mc"))


def test_recorded_splits_are_effective_and_the_stream_is_undisturbed(t15_yaml, monkeypatch):
    with_effective = _run(t15_yaml)
    with monkeypatch.context() as m:
        # Old behaviour: raw draws recorded, nothing overridden.
        m.setattr(mcs, "effective_dsm_split_samples", lambda *a, **k: {})
        raw = _run(t15_yaml)

    for col in (SPLIT_1, SPLIT_2, LIFETIME_2):
        assert f"{col}_sample" in with_effective.columns, col

    # Effective split = raw_i / (raw_1 + raw_2 + 0.25 + 0.25) — Cat 3/4 untouched.
    total = raw[f"{SPLIT_1}_sample"] + raw[f"{SPLIT_2}_sample"] + 0.5
    pd.testing.assert_series_equal(
        with_effective[f"{SPLIT_1}_sample"], raw[f"{SPLIT_1}_sample"] / total,
        check_names=False,
    )
    pd.testing.assert_series_equal(
        with_effective[f"{SPLIT_2}_sample"], raw[f"{SPLIT_2}_sample"] / total,
        check_names=False,
    )

    # Recording draws nothing: every other column is identical.
    others = [
        c for c in raw.columns
        if c not in (f"{SPLIT_1}_sample", f"{SPLIT_2}_sample")
        and not c.endswith("_timeseries")
    ]
    assert f"{LIFETIME_2}_sample" in others
    for col in others:
        pd.testing.assert_series_equal(
            with_effective[col], raw[col], check_names=False, obj=col
        )
