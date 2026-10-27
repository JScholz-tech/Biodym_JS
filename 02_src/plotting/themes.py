# -*- coding: utf-8 -*-
"""
Plotting Themes and Style Standards for BioDYM

Central module for all plot styling. Provides:
- Named theme presets ('exploratory', 'jie') via set_theme() / get_active_theme()
- Color palettes, font settings, figure size presets
- get_publication_layout() for standardised Plotly layout dicts

Usage
-----
    import plotting
    plotting.set_theme('jie')       # once per session → all subsequent plots use JIE style
    plotting.set_theme('exploratory')  # back to wide interactive style
"""

# =============================================================================
# THEME SYSTEM
# =============================================================================

# Module-level active theme — default is 'exploratory' (wide, annotated)
_ACTIVE_THEME = "exploratory"

# Units. The data unit is the study's unit_of_measurement; the display unit is
# what the axes show. Both are independent of the theme, so the screen and an
# export restyled to JIE always agree (plan 261006 D2).
_DATA_UNIT: str = "Mg"
_DISPLAY_UNIT: str = "auto"

#: Mass units the display can convert between, as factors to Mg.
#: t/kt/Mt are shown as written, never renamed to Mg/Gg/Tg.
MASS_UNITS = {"g": 1e-6, "kg": 1e-3, "t": 1.0, "Mg": 1.0, "kt": 1e3, "Gg": 1e3, "Mt": 1e6, "Tg": 1e6}

THEMES = {
    # JIE (Springer Nature): single-column text area = 174 mm wide, max height 234 mm.
    # At 96 dpi screen: 174/25.4*96 = 658 px wide, 234/25.4*96 = 884 px max height.
    # Combination art (color + text) requires ≥600 DPI → export scale = 600/96 = 6.25
    # → final export: 658*6.25 = 4113 px wide = 174 mm at 600 DPI. Use SVG/EPS for vector.
    "jie": {
        "width": 658,
        "height": 440,
        "font_axis": 14,
        "font_tick": 14,
        "font_legend": 14,
        "legend_below": True,
        "show_title": False,
        "x_range": None,  # time axis spans the study, not a fixed window
        "grid_color": "#e8e8e8",
        "grid_dash": "solid",
        "margin": dict(l=70, r=30, t=40, b=100),  # room for subplot titles
        "scientific_y": False,  # readable tick labels, not 2.00e+4
        "template": "plotly_white",
    },
    # Exploratory: wide, annotated, larger fonts — good for interactive notebook use.
    "exploratory": {
        "width": 1000,
        "height": 800,
        "font_axis": 18,
        "font_tick": 16,
        "font_legend": 16,
        "legend_below": True,
        "show_title": True,
        "x_range": None,
        "grid_color": "#E5E5E5",
        "grid_dash": "dot",
        "margin": dict(l=100, r=50, t=100, b=150),
        "scientific_y": False,  # comma-separated thousands (e.g. 4,721,000)
        "template": "plotly_white",
    },
}


def set_theme(name: str) -> None:
    """Set the global plot theme for all subsequent BioDYM plots.

    Call once per notebook session, typically near the top of the notebook:

        import plotting
        plotting.set_theme('jie')

    The theme sets layout only (size, fonts, legend, title, grid). Units are
    set separately with set_mass_unit_from_config() / set_display_unit(), so
    the order of these calls does not matter.

    Parameters
    ----------
    name : str
        Theme name. One of:
        - 'exploratory' (default) — 1000×800 px, large fonts, title visible
        - 'jie' — 672×432 px (7×4.5 in), 11 pt fonts, no title, legend below
    """
    global _ACTIVE_THEME
    if name not in THEMES:
        raise ValueError(f"Unknown theme '{name}'. Choose from: {list(THEMES)}")
    _ACTIVE_THEME = name
    import plotly.io as pio

    pio.templates.default = _template_name(name)


def active_theme_name() -> str:
    """Name of the active theme ('exploratory' or 'jie')."""
    return _ACTIVE_THEME


def get_active_theme() -> dict:
    """Return the currently active theme configuration dict."""
    return THEMES[_ACTIVE_THEME]


def get_theme(name: str) -> dict:
    """Return a named theme config dict without changing the active theme.

    Parameters
    ----------
    name : str
        Theme name ('exploratory' or 'jie').
    """
    if name not in THEMES:
        raise ValueError(f"Unknown theme '{name}'. Choose from: {list(THEMES)}")
    return THEMES[name]


#: Tallest figure that fits the JIE text area (234 mm at 96 dpi).
JIE_MAX_HEIGHT = 884


def _template_name(theme: str) -> str:
    return f"biodym_{theme}"


def _register_templates() -> None:
    """One plotly template per theme (palette, fonts, grid, legend).

    Every figure gets them — also figures built with make_subplots or
    update_xaxes that never pass through apply_theme — because set_theme()
    makes the active one plotly's default template.
    """
    import plotly.graph_objects as go
    import plotly.io as pio

    for name, t in THEMES.items():
        tpl = go.layout.Template(pio.templates["plotly_white"])
        axis = dict(
            gridcolor=t["grid_color"], griddash=t["grid_dash"],
            tickfont=dict(size=t["font_tick"]), title=dict(font=dict(size=t["font_axis"])),
            zerolinecolor=t["grid_color"],
        )
        tpl.layout.update(
            colorway=series_colors(16),
            # black text everywhere (plotly_white's default is a blue-grey)
            font=dict(size=t["font_tick"], color="#000000"),
            title=dict(font=dict(color="#000000")),
            legend=dict(font=dict(size=t["font_legend"])),
            xaxis=axis, yaxis=axis,
        )
        pio.templates[_template_name(name)] = tpl


@__import__("contextlib").contextmanager
def plain_updates(fig):
    """Use instead of ``fig.batch_update()`` where a block adds several shapes
    or annotations one by one.

    Inside batch_update each add_shape/add_annotation rebuilds the list from
    the not-yet-committed layout, so the earlier additions of the same block
    are lost and leave empty entries behind — plotly then draws an empty
    annotation as an arrow at (0, 0) and stretches the axis to include it.
    """
    yield fig


def finalize_figure(fig, theme: str | None = None, resize: bool | None = None):
    """Last layout step of a figure: the theme on every axis, legend, title policy.

    Layout only — traces are never touched, so it can run on a figure built in
    any theme (plan 261006 §2). Changes ``fig`` in place and returns it.

    Parameters
    ----------
    theme : str, optional
        Theme to apply; default the active one.
    resize : bool, optional
        Also set the theme's width and height. Default: in JIE mode yes (the
        figure shows at the true 174 mm column), in exploratory mode no (plot
        functions choose their own size; multi-panel figures are wider).
    """
    name = theme or _ACTIVE_THEME
    t = THEMES[name]
    if resize is None:
        resize = name == "jie"
    if resize:
        w0, h0 = fig.layout.width, fig.layout.height
        height = t["height"]
        # Only figures made taller than the exploratory default (stacked
        # subplot rows) keep their aspect ratio.
        if w0 and h0 and h0 > THEMES["exploratory"]["height"]:
            height = min(max(round(h0 * t["width"] / w0), t["height"]), JIE_MAX_HEIGHT)
        fig.update_layout(width=t["width"], height=height, margin=t["margin"])

    fig.update_layout(template=_template_name(name), font=dict(size=t["font_tick"]))
    if not t["show_title"]:
        text = fig.layout.title.text if fig.layout.title else None
        if text:
            meta = fig.layout.meta if isinstance(fig.layout.meta, dict) else {}
            fig.update_layout(meta={**meta, "title": text})
        # whole-title assignment: inside a widget's batch_update, setting only
        # title.text loses against an earlier fig.layout.title = "…"
        fig.update_layout(title={"text": ""})
    axis_style = dict(
        title_font=dict(size=t["font_axis"]),
        tickfont=dict(size=t["font_tick"]),
        gridcolor=t["grid_color"],
        griddash=t["grid_dash"],
    )
    fig.update_xaxes(**axis_style)
    fig.update_yaxes(**axis_style)
    fig.for_each_xaxis(_plain_year_ticks)
    _apply_panel_titles(fig, t["show_title"])
    # A legend the plot function already put outside the plot area (right of
    # it, or below at a height chosen for its x-axis labels) stays there;
    # only a legend inside the plot is moved below it.
    lg = fig.layout.legend
    outside = (lg.x is not None and lg.x >= 1) or (lg.y is not None and lg.y < 0)
    if t["legend_below"] and not outside:
        fig.update_layout(legend=dict(
            orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5,
        ))
    fig.update_layout(legend=dict(font=dict(size=t["font_legend"])))
    # Screen-only notes (e.g. "N system-boundary processes hidden") are not
    # part of a paper figure (plan 261006 D5).
    if not t["show_title"] and any(a.name == "screen_note" for a in fig.layout.annotations):
        fig.layout.annotations = [a for a in fig.layout.annotations if a.name != "screen_note"]
    # The n/seed note sits above the plot area and needs room there
    if any((a.text or "").startswith("n = ") for a in fig.layout.annotations):
        top = fig.layout.margin.t
        fig.update_layout(margin=dict(t=max(top or 0, 40)))
    return fig


def set_panel_titles(fig, heads, y_full, units, left) -> None:
    """Panel titles of a figure with three side-by-side panels.

    Exploratory: each y axis carries its full label (``y_full``) under the
    panel titles ``heads``. JIE (174 mm): three y titles would run into the
    neighbouring panels, so the units move into the panel titles
    ("Stock (Gg)") and only the left axis is named (``left``). Kept in
    layout.meta so finalize_figure re-applies it for the other theme.
    """
    panels = dict(heads=list(heads), y_full=list(y_full), units=list(units), left=left)
    meta = fig.layout.meta if isinstance(fig.layout.meta, dict) else {}
    fig.update_layout(meta={**meta, "panels": panels})
    # panels passed directly: inside batch_update the meta just set is not
    # readable yet
    _apply_panel_titles(fig, THEMES[_ACTIVE_THEME]["show_title"], panels)


def _apply_panel_titles(fig, full: bool, panels: dict | None = None) -> None:
    if panels is None:
        meta = fig.layout.meta
        panels = meta.get("panels") if isinstance(meta, dict) else None
    if not panels:
        return
    heads = panels["heads"]
    if full:
        y_titles, shown = panels["y_full"], heads
    else:
        y_titles = [panels["left"], "", ""]
        shown = [f"{h} ({u})" for h, u in zip(heads, panels["units"])]
    annotations, found = [], set()
    for a in fig.layout.annotations or ():
        a = a.to_plotly_json()
        base = (a.get("text") or "").split(" (")[0]
        if base in heads:
            a["text"] = shown[heads.index(base)]
            found.add(base)
        annotations.append(a)
    # Panel titles a layout update wiped are added back over each panel
    for k, (head, text) in enumerate(zip(heads, shown)):
        if head not in found:
            ax = fig.layout["xaxis" if k == 0 else f"xaxis{k + 1}"]
            lo, hi = ax.domain or (k / 3, (k + 1) / 3)
            annotations.append(dict(text=text, x=(lo + hi) / 2, y=1.0, xref="paper",
                                    yref="paper", xanchor="center", yanchor="bottom",
                                    showarrow=False))
    # one call: inside a widget's batch_update single-property sets get lost
    fig.update_layout(
        yaxis_title=dict(text=y_titles[0]),
        yaxis2_title=dict(text=y_titles[1]),
        yaxis3_title=dict(text=y_titles[2]),
        annotations=annotations,
    )


def _plain_year_ticks(axis) -> None:
    """A year axis never gets thousands separators (2030, not 2,030)."""
    title = (axis.title.text or "") if axis.title else ""
    if title.strip().lower() == "year" and axis.tickformat in (",", ",d", ",.0f"):
        axis.tickformat = "d"


def apply_jie_layout(fig):
    """Return a copy of ``fig`` restyled to the JIE spec; ``fig`` is untouched.

    Overwrites layout only — size (658 px = 174 mm wide), fonts, grid, legend
    below, no title, margins — on every subplot axis. Traces are copied as they
    are, which is correct because nothing else the theme sets is data: the
    display unit does not depend on the theme (plan 261006 D9). A figure that
    was taller than wide keeps its aspect ratio, up to the JIE page height.
    """
    import plotly.graph_objects as go

    return finalize_figure(go.Figure(fig), "jie", resize=True)


def apply_theme(layout: dict) -> dict:
    """Apply the active theme's size, fonts, grid, legend, and margin to a layout dict.

    Call immediately after get_publication_layout() to apply the current theme:

        layout_config = get_publication_layout(custom_title="...", ...)
        apply_theme(layout_config)
        fig.update_layout(**layout_config)

    Modifies the dict in-place and also returns it for chaining.
    Handles single-axis layouts. For multi-subplot figures (xaxis2, xaxis3, …)
    only the primary axes are updated; subplot axes keep their defaults.

    Parameters
    ----------
    layout : dict
        A layout dict as returned by get_publication_layout().

    Returns
    -------
    dict
        The same dict, modified in-place with theme overrides applied.
    """
    import re as _re

    _t = get_active_theme()
    _sci_fmt = ".3~e" if _t.get("scientific_y", True) else ","

    # Figure size
    layout["width"] = _t["width"]
    layout["height"] = _t["height"]

    # Plotly template (sets overall look before any overrides)
    layout["template"] = _template_name(_ACTIVE_THEME)

    # Global tick font
    layout["font"]["size"] = _t["font_tick"]

    def _patch_xaxis(ax):
        if "title" in ax and isinstance(ax["title"], dict):
            ax["title"].setdefault("font", {})["size"] = _t["font_axis"]
        ax.setdefault("tickfont", {})["size"] = _t["font_tick"]
        ax["gridcolor"] = _t["grid_color"]
        ax["griddash"] = _t.get("grid_dash", "dot")
        x_range = _X_RANGE or _t["x_range"]
        if x_range:
            ax["range"] = list(x_range)
        elif "range" in ax:
            del ax["range"]

    def _patch_yaxis(ay):
        if "title" in ay and isinstance(ay["title"], dict):
            ay["title"].setdefault("font", {})["size"] = _t["font_axis"]
        ay.setdefault("tickfont", {})["size"] = _t["font_tick"]
        ay["gridcolor"] = _t["grid_color"]
        ay["griddash"] = _t.get("grid_dash", "dot")
        ay["tickformat"] = _sci_fmt

    # Primary axes
    if "xaxis" in layout:
        _patch_xaxis(layout["xaxis"])
    if "yaxis" in layout:
        _patch_yaxis(layout["yaxis"])

    # Numbered subplot axes (xaxis2, yaxis3, …)
    _ax_re = _re.compile(r"^([xy]axis)(\d+)$")
    for key, ax in list(layout.items()):
        m = _ax_re.match(key)
        if not m or not isinstance(ax, dict):
            continue
        if m.group(1) == "xaxis":
            _patch_xaxis(ax)
        else:
            _patch_yaxis(ax)

    # Legend font + optional below placement
    if "legend" in layout:
        layout["legend"]["font"]["size"] = _t["font_legend"]
        if _t["legend_below"]:
            layout["legend"].update(
                orientation="h",
                yanchor="top",
                y=-0.22,
                xanchor="center",
                x=0.5,
            )

    # Title visibility. A hidden title is kept in layout.meta: exported file
    # names are built from it (plotting.registry.figure_name).
    if not _t["show_title"]:
        title = layout.pop("title", None)
        text = title.get("text") if isinstance(title, dict) else title
        if text:
            layout["meta"] = {**(layout.get("meta") or {}), "title": text}

    # Margins
    layout["margin"] = _t["margin"]

    # Preserve widget state across tab switches / re-renders
    layout["uirevision"] = "constant"

    return layout


def parse_unit(unit) -> tuple:
    """Split a data unit into ``(mass_unit, element)``.

    ``"Mg"`` → ``("Mg", None)``; ``"Mg C"`` → ``("Mg", "C")``. A unit that is
    not in :data:`MASS_UNITS` (counts, "pieces", typos) → ``(None, None)``.
    """
    parts = str(unit or "").split()
    if not parts or parts[0] not in MASS_UNITS or len(parts) > 2:
        return None, None
    return parts[0], (parts[1] if len(parts) == 2 else None)


def _resolve_display():
    """(scale, mass unit shown, element carried by the data unit or None)."""
    data_mass, data_elem = parse_unit(_DATA_UNIT)
    if data_mass is None:
        return 1.0, _DATA_UNIT, None  # unknown unit: shown as it is, never converted
    shown = data_mass if _DISPLAY_UNIT == "auto" else _DISPLAY_UNIT
    return MASS_UNITS[data_mass] / MASS_UNITS[shown], shown, data_elem


def get_mass_display() -> tuple:
    """Return ``(scale_factor, unit_string)`` for axis values and labels.

    Plot functions multiply the raw data by ``scale_factor`` while building
    traces (never afterwards — hover values would be stale) and use
    ``unit_string`` in labels. The result depends only on the data unit and
    the display unit, never on the theme.

    Returns
    -------
    (scale, unit) : tuple[float, str]
        e.g. ``(1.0, 'Mg')`` by default, ``(1e-3, 'Gg')`` for data in Mg shown
        in Gg, ``(1.0, 'Mg C')`` for a study whose data unit is ``Mg C``.
    """
    scale, shown, elem = _resolve_display()
    return scale, f"{shown} {elem}" if elem else shown


def get_data_unit() -> str:
    """The study's data unit as set by set_mass_unit_from_config()."""
    return _DATA_UNIT


def set_display_unit(unit: str | None = "auto") -> None:
    """Choose the unit the axes show: ``"auto"`` (= data unit) or a mass unit.

    A display unit is only applied when the data unit is a known mass unit;
    otherwise the data is shown unconverted and a warning is printed.
    """
    global _DISPLAY_UNIT
    unit = (str(unit).strip() if unit is not None else "") or "auto"
    if unit != "auto" and unit not in MASS_UNITS:
        print(f"  [themes] unknown display unit '{unit}' — using the data unit. "
              f"Choose from: auto, {', '.join(MASS_UNITS)}")
        unit = "auto"
    _DISPLAY_UNIT = unit
    _warn_if_unconvertible()


def _warn_if_unconvertible():
    if _DISPLAY_UNIT != "auto" and parse_unit(_DATA_UNIT)[0] is None:
        print(f"  [themes] data unit '{_DATA_UNIT}' is not a mass unit — "
              f"display unit '{_DISPLAY_UNIT}' ignored, values shown unconverted.")


def set_mass_unit_from_config(config_obj) -> None:
    """Take the study's data unit from the loaded configuration.

    Checks these attribute names in order (matching common Excel column names):
    ``Unit``, ``Unit_of_Measurement``, ``UoM``, ``Mass_Unit``. A blank, NaN or
    missing value leaves the current data unit. Independent of set_theme():
    the call order does not matter.

    Parameters
    ----------
    config_obj : Config
        Loaded configuration object (e.g. unit 'kg', 'Mg', 'kt', 'Mg C').
    """
    global _DATA_UNIT
    _candidates = ("Unit", "Unit_of_Measurement", "UoM", "Mass_Unit")
    unit = None
    for attr in _candidates:
        val = getattr(config_obj, attr, None)
        if val and isinstance(val, str) and val.strip():
            unit = val.strip()
            break
    if unit is None:
        unit = "Mg"  # reset, so a study without a unit never inherits the previous one
    _DATA_UNIT = unit
    if parse_unit(unit)[0] is None:
        print(f"  [themes] data unit '{unit}' is not a known mass unit — shown unconverted")
    else:
        print(f"  [themes] data unit '{unit}' from config")
    _warn_if_unconvertible()


# =============================================================================
# ELEMENT LABELS
# =============================================================================

#: Built-in names for the standard elements (plan 261006 D3). Per-study names
#: from set_element_labels() take precedence; anything else shows its code.
from element_names import DEFAULT_ELEMENT_LABELS  # noqa: E402  (shared with the SystemDefiner)

#: Bulk fractions are masses of the fraction itself ("Dry matter (Mg)").
#: Every other element is a tracer and carries its symbol in the unit
#: ("Total carbon (Mg C)", "Fe (kt Fe)").
_BULK_ELEMENTS = {"material", "WC", "DM", "Ash_content"}
_TRACER_SYMBOLS = {"TC": "C", "CC": "C", "TOC": "C", "TIC": "C"}

_ELEMENT_LABELS: dict = {}
_STUDY_ELEMENTS: tuple = ()  # the study's own element names, to undo callers' .upper() ('CU' -> 'Cu')

# Shared year of single-year plots and time-axis window (plan 261006 D4).
_REFERENCE_YEAR: int | None = None
_X_RANGE: list | None = None


def set_reference_year(year: int | None) -> None:
    """Year every single-year plot shows; None → the last year of the study."""
    global _REFERENCE_YEAR
    _REFERENCE_YEAR = int(year) if year not in (None, "") else None


def reference_year(years) -> int | None:
    """The reference year if it is one of ``years``, else the last year."""
    years = list(years or [])
    if not years:
        return None
    return _REFERENCE_YEAR if _REFERENCE_YEAR in years else years[-1]


def reference_year_index(years) -> int:
    """Index of :func:`reference_year` in ``years`` (-1 when it is the last)."""
    years = list(years or [])
    year = reference_year(years)
    if year is None or year == years[-1]:
        return -1
    return years.index(year)


def set_x_range(x_range) -> None:
    """Time-axis window ``[from, to]`` for line plots; empty/None → whole study."""
    global _X_RANGE
    try:
        lo, hi = (int(v) for v in (x_range or []))
        _X_RANGE = [lo, hi] if lo < hi else None
    except (TypeError, ValueError):
        _X_RANGE = None


def apply_plot_settings(config_obj, theme: str | None = None, display_unit: str | None = None) -> None:
    """Apply a study's plot settings in one call (plan 261006 D1–D4).

    Reads, with the defaults used when a study (or an Excel input) has none:
    ``Plot_Theme`` ("exploratory"), the data unit (see
    set_mass_unit_from_config), ``Display_Unit`` ("auto"), ``Element_Labels``
    ({}), ``Reference_Year`` (end year) and ``Plot_X_Range`` (whole study).
    ``theme`` / ``display_unit`` override the study's values, e.g. from the
    workflow's PLOT_THEME / DISPLAY_UNIT variables.
    """
    def _get(attr, default=None):
        val = getattr(config_obj, attr, None)
        return default if val is None or (isinstance(val, float) and val != val) else val

    name = str(theme or _get("Plot_Theme", "exploratory")).strip().lower()
    set_theme(name if name in THEMES else "exploratory")
    set_mass_unit_from_config(config_obj)
    set_display_unit(display_unit or _get("Display_Unit", "auto"))
    labels = _get("Element_Labels", {})
    set_element_labels(labels if isinstance(labels, dict) else {})
    set_study_elements(_get("ELEMENTS", []))
    set_reference_year(_get("Reference_Year"))
    set_x_range(_get("Plot_X_Range"))


def plot_settings() -> dict:
    """The plot settings in effect, for run_info.yaml."""
    return {
        "theme": _ACTIVE_THEME,
        "data_unit": _DATA_UNIT,
        "display_unit": get_mass_display()[1],
        "reference_year": _REFERENCE_YEAR,
        "time_axis": list(_X_RANGE) if _X_RANGE else None,
        "element_labels": dict(_ELEMENT_LABELS),
        "export": "JIE spec — 174 mm column, SVG + PNG at 600 DPI",
    }


def set_element_labels(labels: dict | None) -> None:
    """Per-study element names, e.g. ``{"material": "Wet biomass"}``."""
    global _ELEMENT_LABELS
    _ELEMENT_LABELS = {str(k): str(v) for k, v in (labels or {}).items() if v}


def set_study_elements(elements) -> None:
    """The study's element names as written in its configuration, e.g. ``["material", "Fe", "Cu"]``."""
    global _STUDY_ELEMENTS
    if isinstance(elements, str):  # config.ELEMENTS is the comma-separated text of the study
        elements = elements.split(",")
    _STUDY_ELEMENTS = tuple(str(e).strip() for e in (elements or []) if str(e).strip())


def _canonical_element(element) -> str:
    """Undo the ``element.upper()`` callers apply ('MATERIAL' → 'material', 'CU' → 'Cu')."""
    e = str(element)
    for known in (*_ELEMENT_LABELS, *DEFAULT_ELEMENT_LABELS, *_STUDY_ELEMENTS):
        if e.lower() == known.lower():
            return known
    return e


def element_label(element) -> str:
    """Readable element name: per-study label → built-in default → code."""
    e = _canonical_element(element)
    return _ELEMENT_LABELS.get(e) or DEFAULT_ELEMENT_LABELS.get(e) or e


def unit_label(element=None, rate: bool = False) -> str:
    """Unit string for an element: 'Mg', 'Mg C', 'Gg C yr⁻¹', 'kt Fe' …"""
    _, shown, data_elem = _resolve_display()
    unit = shown
    if data_elem:
        unit = f"{shown} {data_elem}"  # the data unit already names the element
    elif element is not None:
        e = _canonical_element(element)
        if e not in _BULK_ELEMENTS and parse_unit(_DATA_UNIT)[0] is not None:
            unit = f"{shown} {_TRACER_SYMBOLS.get(e, e)}"
    return f"{unit} yr⁻¹" if rate else unit


def species_unit(species: str, rate: bool = False) -> str:
    """Unit for a mass of a chemical species: 'Mg CH₄ yr⁻¹', 'Gg CO₂' …

    For outputs that are not model elements (LFG gas masses). The value must
    be scaled with get_mass_display()[0] like any other mass.
    """
    shown = _resolve_display()[1]
    return f"{shown} {species}" + (" yr⁻¹" if rate else "")


def y_label(element, rate: bool = False) -> str:
    """Axis label for a mass of ``element``: 'Dry matter (Mg)', 'Total carbon (Mg C yr⁻¹)'.

    Parameters
    ----------
    element : str
        Element code in any case, e.g. 'TC', 'DM', 'MATERIAL'.
    rate : bool
        True for flows (per year), False for stocks.
    """
    return f"{element_label(element)} ({unit_label(element, rate)})"


# =============================================================================
# MONTE CARLO WORDING
# =============================================================================

# Percentile intervals over the iterations \u2014 never "confidence" intervals,
# which would describe the uncertainty of an estimated mean.
INTERVAL_95 = "95 % interval"
INTERVAL_50 = "50 % interval"


def mc_run_note(mc_results) -> str:
    """Return e.g. 'n = 1,000 iterations, seed 42' for an MC result frame.

    Reads ``attrs['mc_summary']`` written by the MC runners. A dict of frames
    (paired scenario results) is described by its first frame. Without a
    summary, an MC frame (has a ``converged`` column) gives its row count and
    "seed unknown"; anything else (e.g. a sensitivity table) gives "".
    """
    if isinstance(mc_results, dict):
        mc_results = next(iter(mc_results.values()), None)
    if mc_results is None:
        return ""
    summary = getattr(mc_results, "attrs", {}).get("mc_summary") or {}
    if summary:
        n = summary.get("n_success", summary.get("n_iterations"))
        seed = summary.get("seed")
        seed_txt = f"seed {seed}" if seed is not None else "unseeded"
    elif "converged" in getattr(mc_results, "columns", ()):
        n, seed_txt = len(mc_results), "seed unknown"
    else:
        return ""
    if n is None:
        return ""
    return f"n = {int(n):,} iterations, {seed_txt}"


def add_mc_note(fig, mc_results) -> None:
    """Write the n/seed note into the top-right corner above the plot area."""
    note = mc_run_note(mc_results)
    if not note:
        return
    fig.add_annotation(
        text=note,
        xref="paper", yref="paper", x=1.0, y=1.0,
        xanchor="right", yanchor="bottom",
        showarrow=False,
        font=dict(size=max(get_active_theme()["font_tick"] - 4, 10), color="#555555"),
    )
    top = fig.layout.margin.t
    if top is None or top < 40:
        fig.update_layout(margin=dict(t=40))


# =============================================================================
# ESSENTIAL COLOR PALETTES
# =============================================================================

# ── Palette (plan 261006 D11) ────────────────────────────────────────────────
# Okabe-Ito (Okabe & Ito 2008): colour-blind safe, eight colours. Yellow is too
# light for lines on white, so it only fills areas.
OKABE_ITO = {
    "blue": "#0072B2",
    "orange": "#E69F00",
    "green": "#009E73",
    "purple": "#CC79A7",
    "sky": "#56B4E9",
    "vermillion": "#D55E00",
    "black": "#000000",
    "yellow": "#F0E442",
}
# Paul Tol "muted": the next nine colours when a figure has more series.
TOL_MUTED = ["#CC6677", "#332288", "#DDCC77", "#117733", "#88CCEE",
             "#882255", "#44AA99", "#999933", "#AA4499"]
#: Neutral grey for "Other", references and boundaries.
NEUTRAL_GREY = "#999999"
#: Ordered sequential ramp for ordered categories (DSM cohorts, pools).
SEQUENTIAL_BLUES = ["#08306B", "#2171B5", "#4292C6", "#6BAED6", "#9ECAE1", "#C6DBEF"]

#: Series order for lines (no yellow) and for filled areas (yellow last).
_LINE_ORDER = ["blue", "orange", "green", "purple", "sky", "vermillion", "black"]
_FILL_ORDER = _LINE_ORDER[:-1] + ["yellow", "black"]


def series_colors(n: int, fill: bool = False) -> list:
    """``n`` distinct series colours: Okabe-Ito first, then Tol muted, then repeat.

    ``fill=True`` for stacked areas / bars, where Okabe-Ito yellow is usable.
    Beyond 7 (lines) or 8 (fills) the Tol muted colours follow; past that the
    cycle repeats and callers should vary the line style.
    """
    base = [OKABE_ITO[k] for k in (_FILL_ORDER if fill else _LINE_ORDER)] + TOL_MUTED
    return [base[i % len(base)] for i in range(max(int(n), 0))]


def lighten(hex_color: str, factor: float = 0.4) -> str:
    """Blend ``#rrggbb`` toward white — the shade of "Remaining X" segments.

    Falls back to a light grey on bad input.
    """
    s = str(hex_color).lstrip("#")
    try:
        r, g, b = (int(s[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "#cccccc"
    if len(s) != 6:
        return "#cccccc"
    r, g, b = (int(v + (255 - v) * factor) for v in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


#: Every colour a categorical BioDYM figure may use (the rendering test checks it).
PALETTE_COLORS = set(OKABE_ITO.values()) | set(TOL_MUTED) | {NEUTRAL_GREY} | set(SEQUENTIAL_BLUES)
PALETTE_COLORS |= {lighten(c) for c in PALETTE_COLORS}

# Primary BioDYM colour roles, mapped onto the palette.
BIOYM_COLORS = {
    "primary": OKABE_ITO["blue"],
    "secondary": OKABE_ITO["purple"],
    "accent": OKABE_ITO["orange"],
    "neutral": NEUTRAL_GREY,
    "light": "#F8F9FA",  # backgrounds only
    "dark": OKABE_ITO["black"],
    "stock": OKABE_ITO["green"],
    "deterministic": OKABE_ITO["vermillion"],  # deterministic run next to MC results
}

# Element colours: fixed, so an element looks the same in every figure.
ELEMENT_COLORS = {
    "material": OKABE_ITO["blue"],
    "wc": OKABE_ITO["sky"],
    "dm": OKABE_ITO["orange"],
    "tc": OKABE_ITO["purple"],
    "cc": OKABE_ITO["purple"],
    "toc": OKABE_ITO["green"],
    "tic": OKABE_ITO["vermillion"],
    "ash_content": NEUTRAL_GREY,
}
PALETTE_COLORS |= set(ELEMENT_COLORS.values()) | {lighten(c) for c in ELEMENT_COLORS.values()}

# Process Type Colors (for BioDYM process logic)
PROCESS_COLORS = {
    "regular": "#2E86AB",  # Blue - standard MFA processes
    "splitter": "#A23B72",  # Pink - splitter processes
    "transformer": "#F18F01",  # Orange - transformer processes
    "dsm": "#28A745",  # Green - Dynamic Stock Model processes
    "fomp": "#C73E1D",  # Red - First-Order Mineralization Process
    "bom_assembler": "#7B2D8B",  # Purple - BOM Assembler (constrained assembly)
    "lfg": "#1A7A4A",  # Dark green - Landfill Gas processes
}

# Stock colours: the element's colour (a stock and its flows read as one).
STOCK_COLORS = {"default": BIOYM_COLORS["stock"], **ELEMENT_COLORS}

# =============================================================================
# TYPOGRAPHY & LAYOUT
# =============================================================================

# Font Settings
FONT_FAMILY = "Arial, sans-serif"
FONT_SIZE = {"title": 24, "axis_title": 20, "axis_labels": 18, "legend": 16, "tick": 16}

# Standard Figure Sizes (in pixels)
FIGURE_SIZES = {
    "small": (800, 600),
    "medium": (1000, 750),
    "large": (1200, 900),
    "publication": (1000, 800),
    "sankey_wide": (
        2600,
        500,
    ),  # Very wide Sankey (horizontal elongated flow) - increased for better visibility
}

# Standard Margins
MARGINS = {
    "standard": dict(l=80, r=50, t=80, b=80),
    "publication": dict(l=100, r=50, t=100, b=100),
}

# Grid Settings
GRID_STYLE = {"color": "#E5E5E5", "width": 1, "dash": "dot"}

# Background Colors
BACKGROUND_COLORS = {"white": "#FFFFFF", "light_gray": "#FAFAFA"}

# =============================================================================
# EXPORT SETTINGS
# =============================================================================

# High-resolution export settings
# JIE publication: SVG (vector, preferred by Springer) or PNG at scale=6.25 → 600 DPI at 174mm.
EXPORT_SETTINGS = {
    "png": {"width": 1200, "height": 900, "scale": 3, "format": "png"},
    "pdf": {"width": 1200, "height": 900, "format": "pdf"},
    "svg": {"width": 1200, "height": 900, "format": "svg"},
    "print": {"width": 1200, "height": 900, "scale": 4, "format": "png"},
    "jie_svg": {"width": 658, "height": 440, "format": "svg"},  # vector, preferred
    "jie_png": {"width": 658, "height": 440, "scale": 6.25, "format": "png"},  # 600 DPI
}

# =============================================================================
# ESSENTIAL FUNCTIONS
# =============================================================================


def get_publication_layout(
    size="publication",
    margin="publication",
    show_grid=True,
    background="white",
    scientific_y=False,
    scientific_x=False,
    zeroline=True,
    y_title=None,
    x_title=None,
    custom_title=None,
    width=None,
    height=None,
    x_range=None,
    y_range=None,
):
    """Generates a standardized layout configuration for publication-quality plots.

    This function provides a consistent visual style for Plotly figures,
    ensuring they meet publication standards. It configures aspects like
    figure size, margins, fonts, grid visibility, and axis properties.

    Parameters
    ----------
    size : str, optional
        A key from `FIGURE_SIZES` dict (e.g., 'small', 'medium', 'large',
        'publication') to set the overall dimensions of the figure.
        Defaults to 'publication'.
    margin : str, optional
        A key from `MARGINS` dict (e.g., 'standard', 'publication') to set
        the plot margins. Defaults to 'publication'.
    show_grid : bool, optional
        If True, displays grid lines on both x and y axes. Defaults to True.
    background : str, optional
        A key from `BACKGROUND_COLORS` dict (e.g., 'white', 'light_gray')
        to set the plot and paper background colors. Defaults to 'white'.
    scientific_y : bool, optional
        If True, formats the y-axis tick labels using scientific notation.
        Defaults to False.
    scientific_x : bool, optional
        If True, formats the x-axis tick labels using scientific notation.
        Defaults to False.
    zeroline : bool, optional
        If True, displays a zero line on the axes. Defaults to True.
    y_title : str, optional
        The title for the y-axis. Defaults to None.
    x_title : str, optional
        The title for the x-axis. Defaults to None.
    custom_title : str, optional
        A custom main title for the plot. If None, no main title is set.
        Defaults to None.
    width : int, optional
        Custom width for the figure. Overrides `size` parameter.
    height : int, optional
        Custom height for the figure. Overrides `size` parameter.
    x_range : list of two numbers or None, optional
        Explicit x-axis range, e.g. ``[2025, 2125]``. When None the axis
        auto-scales. Defaults to None.
    y_range : list of two numbers or None, optional
        Explicit y-axis range, e.g. ``[0, 6]``. When None the axis
        auto-scales (``rangemode="tozero"`` still applies). Defaults to None.

    Returns
    -------
    dict
        A dictionary representing the Plotly layout configuration.
    """
    layout = {
        "width": width if width else FIGURE_SIZES[size][0],
        "height": height if height else FIGURE_SIZES[size][1],
        "margin": MARGINS[margin],
        "font": {
            "family": FONT_FAMILY,
            "size": FONT_SIZE["axis_labels"],
            "color": BIOYM_COLORS["dark"],
        },
        "title": {
            "font": {
                "family": FONT_FAMILY,
                "size": FONT_SIZE["title"],
                "color": BIOYM_COLORS["dark"],
            },
            "x": 0.5,  # Center title
            "xanchor": "center",
        },
        "xaxis": {
            "title": {
                "text": x_title,
                "font": {
                    "family": FONT_FAMILY,
                    "size": FONT_SIZE["axis_title"],
                    "color": BIOYM_COLORS["dark"],
                },
            },
            "tickfont": {
                "family": FONT_FAMILY,
                "size": FONT_SIZE["tick"],
                "color": BIOYM_COLORS["dark"],
            },
            "gridcolor": GRID_STYLE["color"] if show_grid else "rgba(0,0,0,0)",
            "gridwidth": GRID_STYLE["width"],
            "griddash": GRID_STYLE["dash"],
            "linecolor": BIOYM_COLORS["neutral"],
            "linewidth": 1,
            "zeroline": zeroline,
            "zerolinecolor": BIOYM_COLORS["neutral"] if zeroline else "rgba(0,0,0,0)",
            "tickformat": ".2e" if scientific_x else None,
            **({"range": x_range} if x_range is not None else {}),
        },
        "yaxis": {
            "title": {
                "text": y_title,
                "font": {
                    "family": FONT_FAMILY,
                    "size": FONT_SIZE["axis_title"],
                    "color": BIOYM_COLORS["dark"],
                },
            },
            "tickfont": {
                "family": FONT_FAMILY,
                "size": FONT_SIZE["tick"],
                "color": BIOYM_COLORS["dark"],
            },
            "gridcolor": GRID_STYLE["color"] if show_grid else "rgba(0,0,0,0)",
            "gridwidth": GRID_STYLE["width"],
            "griddash": GRID_STYLE["dash"],
            "linecolor": BIOYM_COLORS["neutral"],
            "linewidth": 1,
            "zeroline": zeroline,
            "zerolinecolor": BIOYM_COLORS["neutral"] if zeroline else "rgba(0,0,0,0)",
            "tickformat": ".2e" if scientific_y else None,
            "rangemode": "tozero",
            **({"range": y_range} if y_range is not None else {}),
        },
        "plot_bgcolor": BACKGROUND_COLORS[background],
        "paper_bgcolor": BACKGROUND_COLORS[background],
        "legend": {
            "font": {
                "family": FONT_FAMILY,
                "size": FONT_SIZE["legend"],
                "color": BIOYM_COLORS["dark"],
            },
            "bgcolor": "rgba(255,255,255,0.8)",
            "bordercolor": BIOYM_COLORS["neutral"],
            "borderwidth": 1,
        },
    }
    if custom_title:
        layout["title"]["text"] = custom_title
    else:
        # If no title is provided, remove the title key to avoid conflicts
        del layout["title"]

    return layout


def get_element_color(element_name):
    """Retrieves the standardized color for a specific element.

    This function maps element names (e.g., 'material', 'wc', 'dm', 'cc')
    to predefined hexadecimal color codes, ensuring consistent coloring across
    all plots that visualize element-specific data.

    Parameters
    ----------
    element_name : str
        The name of the element (case-insensitive).

    Returns
    -------
    str
        The hexadecimal color code (e.g., '#0173B2') for the given element.
        If the element name is not found, it defaults to the primary BioDYM color.
    """
    return ELEMENT_COLORS.get(str(element_name).lower(), BIOYM_COLORS["primary"])


def get_process_color(process_type):
    """Retrieves the standardized color for a specific process type.

    This function maps process types (e.g., 'splitter', 'transformer', 'dsm',
    'fomp') to predefined hexadecimal color codes, ensuring consistent
    coloring across all plots that visualize process-specific data.

    Parameters
    ----------
    process_type : str
        The type of process (case-insensitive).

    Returns
    -------
    str
        The hexadecimal color code (e.g., '#A23B72') for the given process type.
        If the process type is not found, it defaults to the primary BioDYM color.
    """
    return PROCESS_COLORS.get(process_type.lower(), BIOYM_COLORS["primary"])


def get_stock_color(element_name=None):
    """Retrieves the standardized color for stock visualization.

    This function provides a consistent color for stocks, optionally allowing
    for element-specific stock colors if an element name is provided.

    Parameters
    ----------
    element_name : str, optional
        The name of the element for which to retrieve a stock color.
        If None, the default stock color is returned. Defaults to None.

    Returns
    -------
    str
        The hexadecimal color code for the stock.
    """
    if element_name:
        return STOCK_COLORS.get(element_name.lower(), STOCK_COLORS["default"])
    return STOCK_COLORS["default"]


def detect_biodym_process_type(
    process_id,
    process_logic_map=None,
    dsm_params=None,
    fomp_params=None,
    bom_params=None,
    lfg_params=None,
):
    """Automatically detects the BioDYM process type based on configuration.

    Parameters
    ----------
    process_id : int
        The unique identifier of the process.
    process_logic_map : dict, optional
        Maps process IDs to their logic type strings.
    dsm_params : dict, optional
        DSM process configurations (keyed by process ID).
    fomp_params : dict, optional
        FOMP process configurations (keyed by process ID).
    bom_params : dict, optional
        BOM Assembler configurations (keyed by process ID).
    lfg_params : dict, optional
        LFG process configurations (keyed by process ID).

    Returns
    -------
    str
        One of: 'regular', 'splitter', 'transformer', 'dsm', 'fomp',
        'bom_assembler', 'lfg'.
    """
    # Params dicts take priority — they are authoritative for active processes
    if dsm_params and process_id in dsm_params:
        return "dsm"
    if fomp_params and process_id in fomp_params:
        return "fomp"
    if bom_params and process_id in bom_params:
        return "bom_assembler"
    if lfg_params and process_id in lfg_params:
        return "lfg"

    # Fall back to process_logic_map for processes not in params dicts
    if process_logic_map and process_id in process_logic_map:
        logic_type = str(process_logic_map[process_id]).strip().lower()
        known = {"splitter", "transformer", "dsm", "fomp", "bom_assembler", "lfg"}
        if logic_type in known:
            return logic_type

    return "regular"


def create_color_sequence(n_colors, palette="primary"):
    """Generates a sequence of colors for plotting multiple elements or processes.

    This function provides a flexible way to obtain a list of distinct colors
    from predefined palettes. If more colors are requested than available in
    the base palette, additional colors are procedurally generated to ensure
    sufficient variety.

    Parameters
    ----------
    n_colors : int
        The number of colors required in the sequence.
    palette : str, optional
        The name of the color palette to use ('primary', 'element',
        'process'). Defaults to 'primary'.

    Returns
    -------
    list of str
        A list of hexadecimal color codes.
    """
    if palette == "element":
        base_colors = list(ELEMENT_COLORS.values())
    elif palette == "process":
        base_colors = list(PROCESS_COLORS.values())
    else:
        base_colors = list(BIOYM_COLORS.values())

    # If we need more colors than available, generate additional ones
    if n_colors > len(base_colors):
        import colorsys

        additional_colors = []
        for i in range(n_colors - len(base_colors)):
            hue = i / (n_colors - len(base_colors))
            rgb = colorsys.hsv_to_rgb(hue, 0.7, 0.8)
            hex_color = "#{:02x}{:02x}{:02x}".format(
                int(rgb[0] * 255), int(rgb[1] * 255), int(rgb[2] * 255)
            )
            additional_colors.append(hex_color)
        base_colors.extend(additional_colors)

    return base_colors[:n_colors]


def get_export_filename(plot_type, element=None, process=None, timestamp=None):
    """Generates a standardized filename for plot exports.

    This function creates a consistent, descriptive filename for an exported
    plot based on its type, optional element and process names. Uses fixed
    filenames that overwrite previous exports (no timestamp by default).

    Parameters
    ----------
    plot_type : str
        The type of plot (e.g., 'sankey', 'dynamics').
    element : str, optional
        The name of the element to include in the filename. Defaults to None.
    process : str, optional
        The name of the process to include in the filename. Defaults to None.
    timestamp : str, optional
        A custom timestamp (YYYYMMDD_HHMMSS). If provided, will be appended.
        If None, no timestamp is added. Defaults to None.

    Returns
    -------
    str
        The generated standardized filename (e.g.,
        'BioDYM_sankey_carbon_processA').
    """
    filename_parts = ["BioDYM", plot_type]

    if element:
        filename_parts.append(element)
    if process:
        filename_parts.append(process)

    # Only add timestamp if explicitly provided
    if timestamp is not None:
        filename_parts.append(timestamp)

    return "_".join(filename_parts)


# Templates exist from import on; the default theme's is plotly's default.
_register_templates()
set_theme(_ACTIVE_THEME)
