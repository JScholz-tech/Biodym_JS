# -*- coding: utf-8 -*-
"""ElementColorManager lookups are case-insensitive.

The Sankey HTML/JSON exports build the manager from ``mfa.Elements`` as given
("WC", "DM", "TC"). The lookup used to lowercase only the query, so every
non-material element missed and fell back to the material blue.
"""
from __future__ import annotations

import os
import sys

import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(_ROOT, "02_src"))

from plotting.dynamic_colors import ElementColorManager  # noqa: E402
from plotting.themes import ELEMENT_COLORS  # noqa: E402


@pytest.mark.parametrize("spelling", ["original", "lower"])
def test_known_elements_get_their_own_colour(spelling):
    elements = ["material", "WC", "DM", "TC"]
    if spelling == "lower":
        elements = [e.lower() for e in elements]
    manager = ElementColorManager(elements)
    for element in ("material", "WC", "DM", "TC"):
        assert manager.get_element_color(element) == ELEMENT_COLORS[element.lower()]
        assert manager.get_element_color(element.lower()) == ELEMENT_COLORS[element.lower()]


def test_non_material_elements_do_not_fall_back_to_material():
    manager = ElementColorManager(["material", "WC", "DM", "TC"])
    material = manager.get_element_color("material")
    assert all(
        manager.get_element_color(e) != material for e in ("WC", "DM", "TC")
    )


def test_unknown_elements_keep_distinct_palette_colours():
    manager = ElementColorManager(["material", "Protein", "Lipids"])
    colours = {manager.get_element_color(e) for e in ("material", "Protein", "Lipids")}
    assert len(colours) == 3
    assert manager.get_element_color("protein") == manager.get_element_color("Protein")
