# -*- coding: utf-8 -*-
"""
Tutorial loading + variants for the analytical benchmarks (WP-B, B1-B5).

A benchmark runs a *tutorial* config through the normal bioDYM load path
(``golden_utils.build_case_study_yaml`` -- the same code path the golden
regression uses) and compares the solved system with an independent
reference from ``analytical.py``.

Variants (constant inflow, a different lifetime type, a composition that
changes between cohorts) are applied programmatically:

* ``mutate_yaml``   edits a deep copy of the parsed tutorial YAML, which is
  written to pytest's ``tmp_path`` and loaded from there -- the variant goes
  through exactly the same loader as the tutorial itself.
* ``mutate_system`` edits the built, unsolved MFA system. Used only where the
  YAML schema cannot express the variant (flow compositions are static per
  flow, so a composition that changes between cohorts is written into the
  boundary inflow array directly).

The tutorial files on disk and the golden ``.npz`` files are never touched.
"""

import copy
import os
from types import SimpleNamespace

import numpy as np
import yaml

from golden_utils import build_case_study_yaml
from engine import solver

_BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(_BENCH_DIR))
CASE_STUDIES_DIR = os.path.join(PROJECT_ROOT, "01_data", "01_input", "case_studies")
ODYM_KNOWN_RESULTS = os.path.join(
    PROJECT_ROOT,
    "06_framework",
    "ODYM-master_20241127",
    "odym",
    "modules",
    "test",
    "DSM_test_known_results.py",
)

T06 = "T06_First_Order_Decay"
T04 = "T04_Dynamic_Stock_Modelling"


def tutorial_yaml_path(tutorial):
    return os.path.join(CASE_STUDIES_DIR, tutorial, "config.yaml")


def load_tutorial_yaml(tutorial):
    """Parsed tutorial config (a fresh dict -- safe to mutate)."""
    with open(tutorial_yaml_path(tutorial), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def process_cfg(cfg, pid):
    return next(p for p in cfg["processes"] if p["id"] == pid)


def time_axis(cfg):
    return np.arange(cfg["model"]["start_year"], cfg["model"]["end_year"] + 1)


def set_flow_series(cfg, flow_id, series, start_year=None):
    """Replace the material flow_data of ``flow_id`` by a full year series."""
    start = cfg["model"]["start_year"] if start_year is None else start_year
    entry = next(
        e
        for e in cfg["flow_data"]
        if e["flow_id"] == flow_id and e.get("element", "material") == "material"
    )
    entry["values"] = {str(start + n): float(v) for n, v in enumerate(series)}


def flow_composition(cfg, flow_id):
    return next(c for c in cfg["flow_compositions"] if c["flow_id"] == flow_id)[
        "values"
    ]


def run_tutorial(tutorial, tmp_path, mutate_yaml=None, mutate_system=None):
    """Load ``tutorial`` (optionally mutated), solve it and return a namespace
    with the solved system and accessors ``flow(fid, element)``,
    ``stock(pid, element)`` and ``inflow(fid, element)``."""
    cfg = load_tutorial_yaml(tutorial)
    if mutate_yaml is not None:
        mutate_yaml(cfg)
    variant_dir = tmp_path / tutorial
    variant_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = variant_dir / "config.yaml"
    with open(yaml_path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True)

    parts = build_case_study_yaml(str(yaml_path))
    if mutate_system is not None:
        mutate_system(parts["mfa_system"])
    inflow_system = copy.deepcopy(parts["mfa_system"])

    mfa_system, dsm_details, solver_info = solver.run_mfa_calculation(
        parts["mfa_system"],
        parts["dsm_params"],
        parts["fomp_params"],
        parts["config_obj"],
        flow_tc_map=parts["flow_tc_map"],
        process_logic_map=parts["process_logic_map"],
        lfg_params=parts["lfg_params"],
        bom_params=parts["bom_params"],
        flow_cap_params=parts["flow_cap_params"],
        substitution_params=parts["substitution_params"],
    )
    assert solver_info["converged"], f"{tutorial} variant did not converge"
    elements = list(mfa_system.Elements)

    def flow(fid, element="material"):
        return np.asarray(mfa_system.FlowDict[fid].Values[:, elements.index(element)])

    def stock(pid, element="material"):
        return np.asarray(
            mfa_system.StockDict[f"S_{pid}"].Values[:, elements.index(element)]
        )

    def inflow(fid, element="material"):
        """The boundary inflow as it entered the solver (after any variant)."""
        return np.asarray(
            inflow_system.FlowDict[fid].Values[:, elements.index(element)]
        ).copy()

    return SimpleNamespace(
        cfg=cfg,
        parts=parts,
        mfa_system=mfa_system,
        dsm_details=dsm_details,
        solver_info=solver_info,
        elements=elements,
        years=np.asarray(mfa_system.IndexTable.Classification["Time"].Items),
        flow=flow,
        stock=stock,
        inflow=inflow,
    )
