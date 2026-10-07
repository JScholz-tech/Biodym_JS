"""run_info.yaml — what produced the files in a study's output folder.

Written next to every export so a figure or table can be traced back to the
exact configuration, bioDYM version and Monte Carlo seed that made it
(reviewer request R2.2: every number reproducible from config + seed).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import os
from importlib import metadata

import yaml

MANIFEST_NAME = "run_info.yaml"


def _version() -> str:
    try:
        return metadata.version("biodym-js")
    except metadata.PackageNotFoundError:
        return "unknown"


_TEXT_SUFFIXES = (".yaml", ".yml", ".json", ".txt", ".csv")


def file_sha256(path) -> str | None:
    """SHA-256 of an input file.

    Text configs are read with universal newlines, so a CRLF (Windows) and an
    LF (Linux CI) checkout of the same YAML give the same digest; binary inputs
    (Excel) are hashed byte for byte.
    """
    if not path or not os.path.isfile(path):
        return None
    if str(path).lower().endswith(_TEXT_SUFFIXES):
        with open(path, encoding="utf-8", newline=None, errors="surrogateescape") as fh:
            data = fh.read().encode("utf-8", errors="surrogateescape")
    else:
        with open(path, "rb") as fh:
            data = fh.read()
    return hashlib.sha256(data).hexdigest()


def build_run_manifest(
    *,
    study: str,
    input_file: str,
    config_obj=None,
    solver_info: dict | None = None,
    scenarios: list[str] | None = None,
    mc_results=None,
    files: list[str] | None = None,
    plots: dict | None = None,
) -> dict:
    """Everything needed to say which run produced an output folder."""
    manifest: dict = {
        "study": study,
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "biodym_version": _version(),
        "input_file": str(input_file).replace("\\", "/") if input_file else None,
        "input_sha256": file_sha256(input_file),
    }
    if config_obj is not None:
        manifest["time_horizon"] = [
            int(getattr(config_obj, "Start_Year", 0) or 0),
            int(getattr(config_obj, "End_Year", 0) or 0),
        ]
    if solver_info:
        manifest["solver"] = {
            "converged": bool(solver_info.get("converged")),
            "iterations": int(solver_info.get("iterations", 0)),
        }
    manifest["scenarios"] = list(scenarios or [])
    if mc_results is not None and not getattr(mc_results, "empty", True):
        summary = getattr(mc_results, "attrs", {}).get("mc_summary", {})
        manifest["monte_carlo"] = {
            "seed": summary.get("seed", getattr(config_obj, "MC_SEED", None)),
            "iterations_requested": summary.get(
                "n_iterations", getattr(config_obj, "MC_ITERATIONS", None)
            ),
            "iterations_completed": int(len(mc_results)),
            "failed": int(summary.get("n_failed", 0) or 0),
        }
    else:
        manifest["monte_carlo"] = None
    if files:
        manifest["files"] = sorted(str(f).replace("\\", "/") for f in files)
    if plots:
        manifest["plots"] = dict(plots)  # plotting.plot_settings()
    return manifest


def write_run_manifest(folder: str, manifest: dict) -> str:
    """Write ``<folder>/run_info.yaml`` and return its path."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, MANIFEST_NAME)
    # Figures are exported separately (plotting.export_figures); a later
    # results export must not drop their list.
    if "figures" not in manifest and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            old = yaml.safe_load(fh) or {}
        if old.get("figures"):
            manifest = {**manifest, "figures": old["figures"]}
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# Written by bioDYM — which run produced the files in this folder.\n")
        yaml.safe_dump(manifest, fh, sort_keys=False, allow_unicode=True)
    return path
