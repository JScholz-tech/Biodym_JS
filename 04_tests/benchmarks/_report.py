# -*- coding: utf-8 -*-
"""
Collects the max relative error of every benchmark case.

Each test calls ``record(case, reference, max_rel_error, note=...)``. The
entries always land in the in-memory ``RESULTS`` list; if the environment
variable ``BIODYM_BENCHMARK_REPORT`` names a file, the list is also written
there as JSON (rewritten after every record, so a partial run still leaves a
valid file). A later script (e.g. the SI table generator) reads that file:

    BIODYM_BENCHMARK_REPORT=bench.json uv run pytest 04_tests/benchmarks -q
"""

import json
import os

ENV_VAR = "BIODYM_BENCHMARK_REPORT"

RESULTS = []


def record(case, reference, max_rel_error, tolerance=None, note=""):
    """Record one benchmark row and return ``max_rel_error`` for chaining."""
    entry = {
        "case": case,
        "reference": reference,
        "max_rel_error": float(max_rel_error),
        "tolerance": None if tolerance is None else float(tolerance),
        "note": note,
    }
    # A re-run of the same (case, reference) replaces the earlier row.
    RESULTS[:] = [
        r for r in RESULTS if not (r["case"] == case and r["reference"] == reference)
    ]
    RESULTS.append(entry)
    path = os.environ.get(ENV_VAR)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(RESULTS, fh, indent=2)
    return entry["max_rel_error"]
