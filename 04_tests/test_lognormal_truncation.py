# -*- coding: utf-8 -*-
"""MC lognormal: Min/Max truncate, they do not clip (2026-10-20).

``mean``/``std`` of a lognormal row are mu and sigma of ln(x). With bounds the
draw is the exp of a normal truncated in log space, sampled by inverse CDF:
no probability mass piles up on a bound, and every draw uses exactly one
uniform from its stream (paired-safe).
"""
from __future__ import annotations

import os
import sys

import numpy as np
from scipy.stats import lognorm

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

from utils import sample_parameters  # noqa: E402

N = 4000
# Median 0.85 on [0, 1]: about a quarter of the untruncated mass lies above 1.
ROW = {"distribution": "lognormal", "mean": np.log(0.85), "std": 0.25, "min": 0.0, "max": 1.0}


def _draws(defn, seed=7, n=N):
    rng = np.random.default_rng(seed)
    return np.array([sample_parameters({"x": defn}, rng=rng)["x"] for _ in range(n)])


def test_no_mass_on_the_bounds():
    x = _draws(ROW)
    assert (x <= 1.0).all() and (x > 0).all()
    assert (x == 1.0).mean() < 0.001  # clipping put ~26 % exactly at 1.0


def test_matches_the_truncated_distribution():
    x = _draws(ROW)
    dist = lognorm(s=ROW["std"], scale=np.exp(ROW["mean"]))
    f_hi = dist.cdf(1.0)
    # Truncated CDF at a few quantiles of the bounded range.
    for q in (0.6, 0.75, 0.9):
        expected = dist.cdf(q) / f_hi
        assert abs((x <= q).mean() - expected) < 0.03


def test_one_uniform_per_draw():
    rng_a = np.random.default_rng(3)
    sample_parameters({"x": ROW}, rng=rng_a)
    rng_b = np.random.default_rng(3)
    rng_b.uniform()
    assert rng_a.uniform() == rng_b.uniform()


def test_lower_bound_truncates_too():
    row = {"distribution": "lognormal", "mean": 0.0, "std": 1.0, "min": 0.5}
    x = _draws(row)
    assert (x >= 0.5).all()
    assert (x == 0.5).mean() < 0.001


def test_unbounded_row_is_unchanged():
    row = {"distribution": "lognormal", "mean": 0.0, "std": 0.5}
    a = _draws(row, n=50)
    rng = np.random.default_rng(7)
    b = np.array([rng.lognormal(0.0, 0.5) for _ in range(50)])
    np.testing.assert_array_equal(a, b)


def test_bounds_without_mass_fall_back_to_the_nearest_bound():
    row = {"distribution": "lognormal", "mean": np.log(10.0), "std": 0.01, "min": 0.0, "max": 1.0}
    assert sample_parameters({"x": row}, rng=np.random.default_rng(1))["x"] == 1.0
