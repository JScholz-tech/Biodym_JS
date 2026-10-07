# -*- coding: utf-8 -*-
"""Built-in readable names for the standard BioDYM elements.

Dependency-free on purpose: the SystemDefiner (no plotting, no engine) shows
them as placeholders in the element editor, and ``plotting.themes`` uses them
for axis labels. A study overrides any of them with ``model.element_labels``.
"""

DEFAULT_ELEMENT_LABELS = {
    "material": "Material",
    "WC": "Water content",
    "DM": "Dry matter",
    "Ash_content": "Ash",
    "TC": "Total carbon",
    "CC": "Total carbon",
    "TOC": "Total organic carbon",
    "TIC": "Total inorganic carbon",
}
