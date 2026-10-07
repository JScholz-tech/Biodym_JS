# -*- coding: utf-8 -*-
"""
Regression tests for flow_display_labels() and its use in the composition chart.

The bug: plot_flow_composition() used each flow's descriptive name as the bar
chart's y-category. Descriptive names are not unique, and a stacked bar chart
sums every bar that shares a category. In a converted wood-sector study 123 of
203 flows shared 45 names — nine flows called "Rinde" were drawn as a single
bar at 900 %, and 78 flows were not visible at all. No warning fired, because
the per-flow validation (correctly) runs on flow IDs. The chart whose purpose is
to expose composition errors therefore silently misreported which flows it showed.

The validator had the same ambiguity one level down: it reported violations by
descriptive name, so a violation on one "Rinde" flow would have flagged all nine.
"""

import contextlib
import io
from types import SimpleNamespace

import numpy as np
import pytest

from engine.element_utils import (
    flow_display_labels,
    process_display_labels,
    validate_element_hierarchy,
)
from plotting import composition

ELEMENTS = ["material", "Holz", "Rinde"]
HIERARCHY = {
    1: {"name": "material", "parent": None},
    2: {"name": "Holz", "parent": "material"},
    3: {"name": "Rinde", "parent": "material"},
}


def _system(flows, descriptions, years=(2023,)):
    """Minimal duck-typed mfa_system. `flows` maps flow ID -> [material, Holz, Rinde]."""
    flow_dict = {
        fid: SimpleNamespace(
            P_Start=1, P_End=2, Values=np.array([vals for _ in years], dtype=float)
        )
        for fid, vals in flows.items()
    }
    return SimpleNamespace(
        Elements=ELEMENTS,
        FlowDict=flow_dict,
        IndexTable=SimpleNamespace(Classification={"Time": SimpleNamespace(Items=list(years))}),
        _element_hierarchy=HIERARCHY,
        _flow_descriptions=descriptions,
    )


# --------------------------------------------------------------------------
# flow_display_labels
# --------------------------------------------------------------------------

def test_unique_names_are_kept_as_they_are():
    s = _system({"F_01_02": [1, 1, 0], "F_03_04": [1, 1, 0]},
                {"F_01_02": "Sawlogs", "F_03_04": "Chips"})
    assert flow_display_labels(s) == {"F_01_02": "Sawlogs", "F_03_04": "Chips"}


def test_shared_names_get_the_flow_id_appended():
    s = _system({"F_01_02": [1, 1, 0], "F_03_04": [1, 1, 0], "F_05_06": [1, 1, 0]},
                {"F_01_02": "Bark", "F_03_04": "Bark", "F_05_06": "Chips"})
    labels = flow_display_labels(s)
    assert labels == {"F_01_02": "Bark [F_01_02]", "F_03_04": "Bark [F_03_04]",
                      "F_05_06": "Chips"}


def test_missing_description_falls_back_to_the_flow_id():
    s = _system({"F_01_02": [1, 1, 0]}, {})
    assert flow_display_labels(s) == {"F_01_02": "F_01_02"}


def test_labels_are_unique_even_when_a_description_mimics_the_suffix():
    # A description that literally reads like a disambiguated label must not
    # collide with one — the uniqueness guarantee is the whole point.
    s = _system({"F_01_02": [1, 1, 0], "F_03_04": [1, 1, 0], "F_05_06": [1, 1, 0]},
                {"F_01_02": "Bark", "F_03_04": "Bark", "F_05_06": "Bark [F_01_02]"})
    labels = flow_display_labels(s)
    assert len(set(labels.values())) == len(labels)



def _with_processes(system, names):
    system.ProcessList = [SimpleNamespace(ID=pid, Name=name) for pid, name in names.items()]
    return system


def test_route_fallback_names_undescribed_flows_by_their_processes():
    s = _with_processes(_system({"F_01_02": [1, 1, 0], "F_03_04": [1, 1, 0]}, {"F_03_04": "Chips"}),
                        {1: "Sawmill", 2: "Board plant"})
    labels = flow_display_labels(s, route_fallback=True)
    assert labels == {"F_01_02": "Sawmill → Board plant", "F_03_04": "Chips"}
    assert flow_display_labels(s)["F_01_02"] == "F_01_02"  # default unchanged


def test_two_flows_on_one_route_get_distinct_labels():
    """Scenario legends showed two identical 'Atmosphere → Cultivation' entries."""
    s = _with_processes(_system({"F_01_02": [1, 1, 0], "F_01_02_2": [1, 1, 0]}, {}),
                        {1: "Atmosphere", 2: "Cultivation"})
    labels = flow_display_labels(s, route_fallback=True)
    assert labels == {"F_01_02": "Atmosphere → Cultivation [F_01_02]",
                      "F_01_02_2": "Atmosphere → Cultivation [F_01_02_2]"}


def test_process_labels_are_names_and_twins_get_their_id():
    s = SimpleNamespace(ProcessList=[SimpleNamespace(ID=0, Name="Environment"),
                                     SimpleNamespace(ID=3, Name="Landfill"),
                                     SimpleNamespace(ID=4, Name="Landfill"),
                                     SimpleNamespace(ID=5, Name="")])
    assert process_display_labels(s) == {0: "Environment", 3: "Landfill [P3]",
                                         4: "Landfill [P4]", 5: "P5"}

# --------------------------------------------------------------------------
# plot_flow_composition — the chart that drew 900 %
# --------------------------------------------------------------------------

def _draw(system):
    """Runs the widget headlessly and returns {y-category: summed bar length}."""
    captured = []
    original = composition.display
    composition.display = lambda obj, *a, **k: captured.append(obj)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            composition.plot_flow_composition(system, enable_export=False)
    finally:
        composition.display = original
    fig = next(o for o in captured if hasattr(o, "data"))
    totals = {}
    for trace in fig.data:
        for y, x in zip(trace.y, trace.x):
            totals[y] = totals.get(y, 0.0) + x
    return totals


def test_flows_sharing_a_name_get_one_bar_each_and_none_exceeds_100_percent():
    # Three bark flows with the same name, each correctly 100 % composed.
    s = _system(
        {"F_01_02": [10.0, 0.0, 10.0], "F_03_04": [5.0, 0.0, 5.0], "F_05_06": [8.0, 8.0, 0.0]},
        {"F_01_02": "Rinde", "F_03_04": "Rinde", "F_05_06": "Holz"},
    )
    bars = _draw(s)
    assert len(bars) == 3, f"one bar per flow expected, got {sorted(bars)}"
    for label, total in bars.items():
        assert total == pytest.approx(100.0), f"{label}: {total} %"


# --------------------------------------------------------------------------
# validate_element_hierarchy — flags only the flow that is actually wrong
# --------------------------------------------------------------------------

def test_violation_is_reported_for_the_offending_flow_only():
    # Two flows named "Rinde"; only F_03_04 is over-allocated (children 12 > parent 10).
    s = _system({"F_01_02": [10.0, 0.0, 10.0], "F_03_04": [10.0, 2.0, 10.0]},
                {"F_01_02": "Rinde", "F_03_04": "Rinde"})
    over = validate_element_hierarchy(s)["material"]["over"]
    assert [label for label, _year, _pct in over] == ["Rinde [F_03_04]"]
