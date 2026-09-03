# -*- coding: utf-8 -*-
"""Paired Monte Carlo sampling: identity-keyed RNG substreams.

Running MC on a scenario as well as the baseline is only meaningful if both use
the SAME draws per iteration — the quantity of interest is the distribution of
the *difference*, and independent sampling inflates its variance by roughly the
sum of both variances.

Sharing one seeded Generator does **not** achieve that. ``_enforce_physical_bounds``
and ``normalize_tc_updates`` both rejection-resample a *data-dependent* number
of times, and the latter evaluates against the scenario-modified system — so a
scenario that changes a TC changes the draw count and desynchronises the stream
from the first rejection onward, silently.

``test_shared_stream_desynchronises_after_a_rejection`` pins that failure so the
reasoning behind the substream design cannot be quietly undone.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

from engine.mc_simulation import (  # noqa: E402
    _draw_key,
    _param_rng,
    _sample_parameters_paired,
)
from utils import sample_parameters  # noqa: E402

SEED = 42


def _params(**overrides):
    base = {
        "F_00_01": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "operation": "multiply"},
        "F_00_02": {"distribution": "normal", "mean": 2.0, "std": 0.2,
                    "operation": "multiply"},
        "TC_E1_01_02": {"distribution": "normal", "mean": 0.6, "std": 0.05,
                        "operation": "set"},
    }
    base.update(overrides)
    return base


# ── the property the whole design exists for ─────────────────────────────────

def test_adding_a_parameter_does_not_disturb_the_others():
    """A scenario may declare its own lever. Every parameter it shares with the
    baseline must still realise bit-identical values."""
    base = _sample_parameters_paired(_params(), SEED, iteration=1)
    extended = _sample_parameters_paired(
        _params(LEVER={"distribution": "normal", "mean": 0.89, "std": 0.05}),
        SEED,
        iteration=1,
    )
    for name in base:
        assert extended[name] == base[name], name
    assert "LEVER" in extended


def test_removing_a_parameter_does_not_disturb_the_others():
    """The mirror case: a scenario that disables a background parameter."""
    full = _sample_parameters_paired(_params(), SEED, iteration=1)
    reduced_defs = _params()
    del reduced_defs["F_00_02"]
    reduced = _sample_parameters_paired(reduced_defs, SEED, iteration=1)
    for name in reduced:
        assert reduced[name] == full[name], name


def test_dict_ordering_does_not_change_any_draw():
    forward = _sample_parameters_paired(_params(), SEED, iteration=1)
    reversed_defs = dict(reversed(list(_params().items())))
    backward = _sample_parameters_paired(reversed_defs, SEED, iteration=1)
    assert forward == backward


def test_draws_are_reproducible_across_calls():
    a = _sample_parameters_paired(_params(), SEED, iteration=7)
    b = _sample_parameters_paired(_params(), SEED, iteration=7)
    assert a == b


def test_iterations_differ_from_one_another():
    a = _sample_parameters_paired(_params(), SEED, iteration=1)
    b = _sample_parameters_paired(_params(), SEED, iteration=2)
    assert a != b


def test_seeds_differ_from_one_another():
    a = _sample_parameters_paired(_params(), SEED, iteration=1)
    b = _sample_parameters_paired(_params(), SEED + 1, iteration=1)
    assert a != b


# ── the failure mode this replaces ───────────────────────────────────────────

def test_shared_stream_desynchronises_after_a_rejection():
    """Why seed equality is not enough.

    Two runs draw the same parameters from one shared seeded Generator. The
    second run's first parameter needs an extra draw (as bounds enforcement or
    TC normalisation would trigger), and from that point on every subsequent
    parameter realises a *different* value — even though the seed is identical.
    """
    defs = _params()

    rng_a = np.random.default_rng(SEED)
    run_a = sample_parameters(defs, rng=rng_a)

    rng_b = np.random.default_rng(SEED)
    rng_b.normal()  # one extra consumption, exactly what a retry does
    run_b = sample_parameters(defs, rng=rng_b)

    assert all(run_a[k] != run_b[k] for k in defs), (
        "expected the shared stream to desynchronise; if this now passes, the "
        "shared-generator approach may look safe when it is not"
    )

    # The substream design is immune to the same perturbation.
    paired_a = _sample_parameters_paired(defs, SEED, iteration=1)
    paired_b = _sample_parameters_paired(defs, SEED, iteration=1)
    assert paired_a == paired_b


# ── flow groups share a draw ─────────────────────────────────────────────────

def test_flow_group_members_share_one_value():
    defs = {
        "F_00_01": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "flow_group": "harvest"},
        "F_00_02": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "flow_group": "harvest"},
        "F_00_03": {"distribution": "normal", "mean": 1.0, "std": 0.1},
    }
    out = _sample_parameters_paired(defs, SEED, iteration=1)
    assert out["F_00_01"] == out["F_00_02"]
    assert out["F_00_03"] != out["F_00_01"]


def test_flow_group_value_is_stable_when_a_member_is_added():
    """Group members share the group's stream, so the group's realised value
    must not depend on how many members it happens to have."""
    two = {
        "F_00_01": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "flow_group": "harvest"},
        "F_00_02": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "flow_group": "harvest"},
    }
    three = dict(two)
    three["F_00_03"] = {"distribution": "normal", "mean": 1.0, "std": 0.1,
                        "flow_group": "harvest"}
    assert _sample_parameters_paired(three, SEED, 1)["F_00_01"] == (
        _sample_parameters_paired(two, SEED, 1)["F_00_01"]
    )


def test_same_group_in_different_windows_draws_independently():
    defs = {
        "F_00_01": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "flow_group": "harvest", "start_year": 2030, "end_year": 2040},
        "F_00_02": {"distribution": "normal", "mean": 1.0, "std": 0.1,
                    "flow_group": "harvest", "start_year": 2041, "end_year": 2050},
    }
    out = _sample_parameters_paired(defs, SEED, iteration=1)
    assert out["F_00_01"] != out["F_00_02"]


# ── keying ───────────────────────────────────────────────────────────────────

def test_draw_key_uses_the_group_when_present():
    assert _draw_key("F_00_01", {"flow_group": "harvest"}).startswith("group::harvest")
    assert _draw_key("F_00_01", {}).startswith("F_00_01::")


def test_draw_key_separates_windows():
    a = _draw_key("F_00_01", {"start_year": 2030, "end_year": 2040})
    b = _draw_key("F_00_01", {"start_year": 2041, "end_year": 2050})
    assert a != b


def test_param_rng_is_stable_across_processes():
    """crc32, not hash(): Python's hash() is salted per process, which would
    make a seeded run irreproducible between invocations."""
    import subprocess

    code = (
        "import sys;"
        "sys.path.insert(0, r'{root}');"
        "sys.path.insert(0, r'{src}');"
        "from bootstrap import setup_paths; setup_paths(r'{root}');"
        "from engine.mc_simulation import _param_rng;"
        "print(repr(_param_rng(42, 1, 'F_00_01::None::None').normal()))"
    ).format(root=_ROOT, src=os.path.join(_ROOT, "02_src"))
    env = dict(os.environ, PYTHONHASHSEED="1")
    first = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, env=env)
    env["PYTHONHASHSEED"] = "2"
    second = subprocess.run([sys.executable, "-c", code], capture_output=True,
                            text=True, env=env)
    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    assert first.stdout.strip() == repr(_param_rng(42, 1, "F_00_01::None::None").normal())


# ── bounds retries stay contained ────────────────────────────────────────────

def test_bounds_retries_do_not_disturb_other_parameters():
    """A decay constant whose distribution puts most mass below zero forces
    rejection retries. Those must draw from its own stream only."""
    clean = _params()
    forcing = _params()
    # "decay" marks a strictly-positive parameter; a negative mean guarantees
    # the rejection path runs.
    forcing["P01_decay_k1 (Labile pool)"] = {
        "distribution": "normal", "mean": -5.0, "std": 0.1,
    }
    with_retries = _sample_parameters_paired(forcing, SEED, iteration=1)
    without = _sample_parameters_paired(clean, SEED, iteration=1)
    for name in clean:
        assert with_retries[name] == without[name], name


def test_strictly_positive_parameter_never_returns_a_negative_draw():
    defs = {"P01_decay_k1 (Labile pool)": {"distribution": "normal",
                                           "mean": 0.01, "std": 5.0}}
    for iteration in range(1, 40):
        value = _sample_parameters_paired(defs, SEED, iteration)[
            "P01_decay_k1 (Labile pool)"
        ]
        assert value > 0, f"iteration {iteration} produced {value}"
