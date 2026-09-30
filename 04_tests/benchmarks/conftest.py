# -*- coding: utf-8 -*-
"""Fixtures for the analytical benchmarks -- see ``_tutorials.py``.

This directory is a package (``__init__.py``) so this file does not shadow
``04_tests/app/conftest.py`` as the top-level module ``conftest`` (app tests
do ``from conftest import ...``). The benchmark helpers are imported as
top-level modules (``analytical``, ``_report``, ``_tutorials``), so the
directory is put on ``sys.path`` here -- the same pattern as
``04_tests/conftest.py``. ``analytical.py`` can thus also be imported by
path from outside the test suite (e.g. the SI table generator).
"""

import os
import sys

_BENCH_DIR = os.path.dirname(os.path.abspath(__file__))
if _BENCH_DIR not in sys.path:
    sys.path.insert(0, _BENCH_DIR)

import pytest  # noqa: E402

from _tutorials import run_tutorial  # noqa: E402


@pytest.fixture
def run_variant(tmp_path):
    """``run_variant(tutorial, mutate_yaml=None, mutate_system=None)``:
    load a tutorial config through the normal bioDYM path, apply a variant,
    solve, and return the result namespace (see ``run_tutorial``)."""

    def _runner(tutorial, mutate_yaml=None, mutate_system=None):
        return run_tutorial(tutorial, tmp_path, mutate_yaml, mutate_system)

    return _runner
