# -*- coding: utf-8 -*-
"""
Monte Carlo Plotting Module.

This file contains functions for plotting Monte Carlo analysis results.
Combines functionality from monte_carlo.py and mc_visuals.py with publication standards.
"""

import numpy as np
import plotly.graph_objects as go
from ipywidgets import (
    Dropdown,
    VBox,
    HBox,
    Output,
    SelectMultiple,
    Label,
    Button,
    Layout,
)
from IPython.display import clear_output
from .registry import display, register as _register_figure

from .themes import (
    plain_updates,
    series_colors,
    element_label,
    get_publication_layout,
    get_element_color,
    BIOYM_COLORS,
    apply_theme,
    get_mass_display,
    y_label,
    INTERVAL_95,
    INTERVAL_50,
    add_mc_note,
    reference_year_index,
)
from .export_publication import export_figure
from engine.element_utils import flow_display_labels, process_display_labels



def _deterministic(mfa_system_results, stock_id, element, year_index=-1):
    """Baseline (non-MC) value of a stock at a year, or None."""
    if mfa_system_results is None:
        return None
    stock = getattr(mfa_system_results, "StockDict", {}).get(stock_id)
    try:
        idx = list(mfa_system_results.Elements).index(element)
        return float(stock.Values[year_index, idx])
    except (AttributeError, ValueError, IndexError, TypeError):
        return None


def _add_reference_lines(fig, values, deterministic=None, color=None, show_band=True):
    """95 % band, median and deterministic value as vertical markers.

    Returns (median, p2.5, p97.5) of ``values`` for the caller's annotation.
    """
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return None, None, None
    lo, med, hi = np.percentile(v, [2.5, 50, 97.5])
    line_color = color or BIOYM_COLORS["dark"]
    # Plain shapes on yref="paper": add_vline/add_vrect fail inside a
    # FigureWidget.batch_update() before any axis exists (plotly concatenates
    # " domain" onto a None axis reference).
    if show_band:
        fig.add_shape(type="rect", x0=lo, x1=hi, y0=0, y1=1, yref="paper",
                      fillcolor=line_color, opacity=0.08, line_width=0, layer="below")
    _vline(fig, med, dict(color=line_color, width=2))
    if deterministic is not None and np.isfinite(deterministic):
        _vline(fig, deterministic, dict(color=BIOYM_COLORS["deterministic"], width=2, dash="dot"))
    return med, lo, hi


def _rows_height(layout_config, n_rows, per_row):
    """Figure height for a row-per-item chart (tornado, heatmap).

    The publication layout reserves ~250 px of top/bottom margin; a height of
    "base + rows × k" left a one-row chart with no plot area at all — an
    invisible tornado bar and plotly's "Something went wrong with axis
    scaling" for a one-row heatmap.
    """
    margin = layout_config.get("margin", {}) or {}
    return int(margin.get("t", 100) + margin.get("b", 150) + max(160, per_row * n_rows))


def _vline(fig, x, line):
    """Vertical line across the plot area (see _add_reference_lines)."""
    fig.add_shape(type="line", x0=x, x1=x, y0=0, y1=1, yref="paper", line=line)


def _flow_labels(mfa_system_results):
    """{flow_id: label}: description, else route, ID only to tell twins apart."""
    if mfa_system_results is None or not hasattr(mfa_system_results, "FlowDict"):
        return {}
    return flow_display_labels(mfa_system_results, route_fallback=True)


def _stock_label(stock_id, mfa_system_results):
    """``S_3`` → the name of process 3; the bare stock ID without a system."""
    try:
        pid = int(stock_id.split("_")[1])
    except (IndexError, ValueError):
        return stock_id
    if mfa_system_results is None or not hasattr(mfa_system_results, "ProcessList"):
        return stock_id
    return process_display_labels(mfa_system_results).get(pid, stock_id)


def _at_reference_year(mc_results_df, year_index, mfa_system_results):
    """Resolve ``year_index=None`` to the study's reference year.

    An explicit index is the caller's: the dashboard passes a frame already
    cut to that year. For None, the frame is cut here, because the plain MC
    columns hold end-year values and would not match a deterministic value
    read at another year. Returns ``(frame, year_index)``.
    """
    if year_index is not None:
        return mc_results_df, year_index
    try:
        years = list(mfa_system_results.IndexTable.Classification["Time"].Items)
    except AttributeError:
        return mc_results_df, -1
    ix = reference_year_index(years)
    if ix != -1 and mc_results_df is not None and not mc_results_df.empty:
        from reporting.mc_views import mc_at_year

        mc_results_df = mc_at_year(mc_results_df, ix)
    return mc_results_df, ix


def _order_elements(elements, mfa_system_results=None):
    """Model order with material first — alphabetical order opened every view on DM."""
    from reporting.mc_views import ordered_elements

    return ordered_elements(elements, getattr(mfa_system_results, "Elements", None))

def plot_interactive_mc_histogram(mc_results_df, mfa_system_results=None):
    """Creates an interactive histogram of stock distributions from Monte Carlo results.

    This function visualizes the probability distribution of a selected stock
    and element from Monte Carlo simulation results. It displays a histogram
    along with the mean and standard deviation, styled for publication quality.
    Process names are used for better readability when an MFA system is provided.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        DataFrame containing the detailed Monte Carlo simulation results.
        Expected columns follow the format 'S_X_ELEMENT' (e.g., 'S_0_CC').
    mfa_system_results : odym.MFAsystem, optional
        The MFA system object, used to map process IDs (e.g., 0 in 'S_0')
        to meaningful process names for display. Defaults to None.

    Notes
    -----
    The plot is interactive, allowing the user to select the process and
    the element to display. It includes a mean line and an annotation for
    mean and standard deviation. The histogram shows frequency (count) rather
    than probability density.
    """
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return

    # Extract unique stock and element names from column headers
    # MC simulation creates columns like: S_7_CC, S_8_DM, etc.
    stock_ids = sorted(
        list(
            set(
                col.split("_")[0] + "_" + col.split("_")[1]
                for col in mc_results_df.columns
                if col.startswith("S_")
                and len(col.split("_")) >= 2
                and not col.endswith("_timeseries")
            )
        )
    )
    elements = sorted(
        list(
            set(
                "_".join(col.split("_")[2:])
                for col in mc_results_df.columns
                if col.startswith("S_")
                and len(col.split("_")) >= 3
                and not col.endswith("_timeseries")
            )
        )
    )

    # Display names: the process name (unique; ID only to tell twins apart)
    stock_display_names = []
    stock_id_to_display = {}
    for stock_id in stock_ids:
        display_name = _stock_label(stock_id, mfa_system_results)
        stock_display_names.append(display_name)
        stock_id_to_display[stock_id] = display_name

    # --- Create Widgets ---
    stock_dropdown = Dropdown(options=stock_display_names, description="Process:")
    elements = _order_elements(elements, mfa_system_results)
    element_dropdown = Dropdown(options=elements, description="Constituent:")
    fig_widget = go.FigureWidget()

    def update_plot(change):
        """Callback to update the plot when a dropdown value changes."""
        display_name = stock_dropdown.value
        element = element_dropdown.value

        # Find the corresponding stock_id
        stock_id = None
        for sid, dname in stock_id_to_display.items():
            if dname == display_name:
                stock_id = sid
                break

        if not stock_id:
            return

        col_name = f"{stock_id}_{element}"

        with plain_updates(fig_widget):  # several shapes/annotations below
            fig_widget.data = []
            fig_widget.layout.shapes = []
            fig_widget.layout.annotations = []

            if col_name not in mc_results_df.columns:
                fig_widget.update_layout(title_text=f"No data available for {col_name}")
                return

            _sc, _unit = get_mass_display()
            data_series = mc_results_df[col_name] * _sc
            mean_val = data_series.mean()
            std_val = data_series.std()
            element_color = get_element_color(element)

            # Add Histogram Trace with frequency (count)
            fig_widget.add_trace(
                go.Histogram(
                    x=data_series,
                    nbinsx=30,
                    name="Distribution",
                    marker_color=element_color,
                    opacity=0.8,
                    histnorm="",  # Use count instead of probability density
                )
            )

            # Add Mean Line
            fig_widget.add_shape(
                type="line",
                x0=mean_val,
                x1=mean_val,
                y0=0,
                y1=1,
                yref="paper",
                line=dict(color=BIOYM_COLORS["dark"], width=2, dash="dash"),
            )

            # Add Mean and Std Annotation
            fig_widget.add_annotation(
                x=mean_val,
                y=1.05,
                yref="paper",
                text=f"Mean: {mean_val:.2f} {_unit}<br>Std: {std_val:.2f} {_unit}",
                showarrow=False,
                font=dict(color=BIOYM_COLORS["dark"], size=15),
                bgcolor="rgba(255, 255, 255, 0.9)",
                bordercolor=BIOYM_COLORS["dark"],
                borderwidth=1,
            )

            # Apply publication layout
            layout_config = get_publication_layout(
                size="large",
                show_grid=True,
                scientific_x=True,
                custom_title=f"Monte Carlo Distribution: {display_name} ({element_label(element)})",
                x_title=y_label(element.upper()),
                y_title="Frequency",
            )
            apply_theme(layout_config)
            layout_config["xaxis"].pop("range", None)
            layout_config["xaxis"]["tickformat"] = ","  # comma thousands, no scientific
            layout_config["showlegend"] = False
            fig_widget.update_layout(**layout_config)
            add_mc_note(fig_widget, mc_results_df)

    # --- Link Widgets and Display ---
    stock_dropdown.observe(update_plot, names="value")
    element_dropdown.observe(update_plot, names="value")

    export_btn = Button(
        description="Export PNG/SVG",
        button_style="success",
        icon="download",
        layout=Layout(width="160px"),
    )

    def _do_export(b):
        try:
            name = (
                f"mc_histogram_{stock_dropdown.value}_{element_dropdown.value}".replace(
                    " ", "_"
                )
            )
            paths = export_figure(
                fig_widget,
                name,
                formats=["png", "svg"],
                quality="publication",
                size="large",
            )
            print(f"✅ Exported: {', '.join(paths)}")
        except Exception as e:
            print(f"❌ Export failed: {e}")

    export_btn.on_click(_do_export)

    # Initial plot call
    update_plot(None)

    # Display layout
    controls = HBox([stock_dropdown, element_dropdown, export_btn], layout=Layout(flex_flow="row wrap"))
    display(VBox([controls, fig_widget]))


_SENSITIVITY_AXIS_LABELS = {
    "prcc": "PRCC (partial rank correlation)",
    "spearman": "Spearman rank correlation ρ",
    "pearson": "Pearson correlation r",
}


def _check_sensitivity_method(method):
    method = str(method).lower()
    if method not in _SENSITIVITY_AXIS_LABELS:
        raise ValueError(
            f"method must be one of {list(_SENSITIVITY_AXIS_LABELS)}, got {method!r}"
        )
    return method


def _sensitivity_table(mc_results_df, output_vars, method, options=None):
    """Coefficients for all offered outputs from analysis.sensitivity (quiet).

    Computed over every output at once so that the Bonferroni correction
    behind ``relevant`` counts the same tests as the sensitivity table.
    ``options`` are further ``compute_sensitivity`` keywords (reference
    members, relevance rule — see ``analysis.sensitivity.sensitivity_options``).
    """
    from analysis.sensitivity import compute_sensitivity

    if isinstance(output_vars, str):
        output_vars = [output_vars]
    return compute_sensitivity(
        mc_results_df, outputs=list(output_vars), method=(method,), verbose=False,
        **(options or {}),
    )


def _tornado_figure(table, output_var, method, fig=None, top_n=None,
                    p_threshold=None, input_label=None, output_label=None):
    """Signed coefficient bars, largest |coefficient| on top.

    ``fig`` may be a ``go.FigureWidget`` to update in place; a new
    ``go.Figure`` is returned otherwise. ``top_n`` keeps the strongest inputs;
    with ``p_threshold`` bars whose p-value exceeds it are drawn faded,
    otherwise bars that are not ``relevant`` (effect size and corrected
    p-value, see :func:`analysis.sensitivity.compute_sensitivity`) are;
    members of a normalized group without a reference carry a ⚠;
    ``input_label`` / ``output_label`` turn IDs into readable names.
    """
    if "output" in table.columns:
        table = table[table["output"] == output_var]
    data = table.dropna(subset=[method])
    data = data.reindex(data[method].abs().sort_values(ascending=True).index)
    if top_n:
        data = data.iloc[-int(top_n):]
    name = input_label or (lambda x: x)
    groups = data["group"].fillna("") if "group" in data.columns else [""] * len(data)
    labels = [
        (f"{name(p)} (+{len(a.split(', '))})" if a else name(p))
        + (" ⚠" if "no reference" in g else "")
        for p, a, g in zip(data["parameter"], data["aliases"].fillna(""), groups)
    ]
    colors = [
        BIOYM_COLORS["primary"] if v >= 0 else BIOYM_COLORS["secondary"]
        for v in data[method]
    ]
    pcol = f"{method}_p"
    if p_threshold is not None and pcol in data.columns:
        opacity = [0.3 if (_is_finite(pv) and pv > p_threshold) else 0.85 for pv in data[pcol]]
    elif "relevant" in data.columns:
        opacity = [0.85 if bool(r) else 0.3 for r in data["relevant"]]
    else:
        opacity = [0.8] * len(data)
    fig = fig if fig is not None else go.Figure()
    fig.data = []
    fig.add_trace(
        go.Bar(
            y=labels,
            x=data[method].to_numpy(),
            orientation="h",
            marker=dict(color=colors, opacity=opacity),
            customdata=data[[f"{method}_p", "n"]].to_numpy(),
            hovertemplate=(
                "%{y}<br>coefficient = %{x:.3f}<br>"
                "p = %{customdata[0]:.2g}<br>n = %{customdata[1]}<extra></extra>"
            ),
        )
    )
    title = f"Sensitivity ({method.upper()}): {(output_label or (lambda x: x))(output_var)}"
    if "r2_rank" in data.columns and len(data) and _is_finite(data["r2_rank"].iloc[0]):
        title += f"  ·  R²_rank = {float(data['r2_rank'].iloc[0]):.2f}"
    layout_config = get_publication_layout(
        size="large",
        show_grid=True,
        custom_title=title,
        x_title=_SENSITIVITY_AXIS_LABELS[method],
        y_title="Input Parameter",
    )
    apply_theme(layout_config)
    layout_config["xaxis"]["range"] = [-1.05, 1.05]
    layout_config["height"] = _rows_height(layout_config, len(data), 32)
    layout_config["margin"]["l"] = 150  # Adjust left margin for long labels
    layout_config.setdefault("yaxis", {})["automargin"] = True
    fig.update_layout(**layout_config)
    return fig


def _is_finite(value):
    try:
        return np.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def plot_interactive_tornado(mc_results_df, method="prcc", outputs=None, methods=None,
                             top_n=None, p_threshold=None, input_label=None,
                             sensitivity_options=None):
    """Creates an interactive tornado plot for global sensitivity analysis.

    Ranks the sampled inputs (``*_sample`` columns) by their influence on the
    selected output, using :func:`analysis.sensitivity.compute_sensitivity`.
    Bars show the **signed** coefficient (blue positive, pink negative),
    largest magnitude on top. Flow-group members that share one draw (and
    other exact rank-aliases) collapse onto one bar, labelled ``(+m)``.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        DataFrame containing the detailed Monte Carlo simulation results.
        Expected columns include output variables (e.g., 'S_X_ELEMENT') and
        parameter samples (e.g., 'param_name_sample').
    method : {"prcc", "spearman", "pearson"}
        Initial coefficient (also selectable in the widget). Default PRCC:
        monotonic influence of each input with the others held fixed.
        Spearman is the unconditioned rank cross-check; Pearson (linear) is
        what earlier versions plotted, kept for comparison.
    outputs : list or dict, optional
        Output columns to offer; a dict maps a readable label to a column.
        Default: every final-year ``S_*`` column.
    methods : sequence, optional
        Methods offered in the widget (default all three). The dashboard
        offers PRCC and Spearman only.
    top_n, p_threshold, input_label : optional
        Strongest inputs to show, the p-value above which bars are faded
        (default: fade bars that are not ``relevant``), and a function turning
        a parameter ID into a readable name.
    sensitivity_options : dict, optional
        Further ``compute_sensitivity`` keywords — the study's reference
        members and relevance rule, from
        :func:`analysis.sensitivity.sensitivity_options`.

    Notes
    -----
    PRCC ranks monotonic influence; it does not apportion variance or capture
    interactions. See :mod:`analysis.sensitivity` for the full limitations.

    Each selection draws a new figure into an ``Output`` area rather than
    updating a ``FigureWidget`` in place: under Voilà the in-place update did
    not reach the page, so the dropdowns appeared dead. The current figure is
    kept as ``.figure`` on the displayed box.
    """
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return
    method = _check_sensitivity_method(method)

    if outputs is None:
        output_vars = sorted(
            [
                col
                for col in mc_results_df.columns
                if col.startswith("S_") and not col.endswith("_timeseries")
            ]
        )
    elif isinstance(outputs, dict):
        output_vars = list(outputs.items())
    else:
        output_vars = list(outputs)
    param_vars = sorted(
        [col for col in mc_results_df.columns if col.endswith("_sample")]
    )

    if not output_vars or not param_vars:
        print("Insufficient data for tornado plot.")
        return

    # --- Create Widgets ---
    output_dropdown = Dropdown(options=output_vars, description="Output:",
                               style={"description_width": "initial"},
                               layout=Layout(width="360px"))
    _all_methods = [("PRCC", "prcc"), ("Spearman", "spearman"), ("Pearson", "pearson")]
    _offered = [m for m in _all_methods if methods is None or m[1] in methods]
    if method not in [m[1] for m in _offered]:
        method = _offered[0][1]
    method_dropdown = Dropdown(
        options=_offered,
        value=method,
        description="Method:",
        layout=Layout(width="220px"),
    )
    message = Output()
    plot_area = Output()
    output_cols = [c[1] if isinstance(c, tuple) else c for c in output_vars]
    tables = {}  # method -> full table, computed once
    container = VBox()  # (controls, message, plot area)
    container.figure = None

    def _draw(fig):
        # Replace the Output's state outright: clear_output() only messages the
        # front end, so appended entries would pile up in the synced state and
        # every redraw would re-render all earlier figures. The bundle comes
        # from the active plotly renderers, as for fig.show().
        container.figure = fig
        if fig is not None:
            _register_figure(fig, "interactive_tornado")
        if fig is None:
            plot_area.outputs = ()
            return
        bundle = fig._repr_mimebundle_(include=None, exclude=None) or {}
        bundle.setdefault("text/plain", "<plotly figure>")
        plot_area.outputs = (
            {"output_type": "display_data", "data": bundle, "metadata": {}},
        )

    def update_plot(change):
        """Callback to draw the plot for the selected output and method."""
        output_var = output_dropdown.value
        m = method_dropdown.value
        message.clear_output()
        try:
            if m not in tables:
                tables[m] = _sensitivity_table(
                    mc_results_df, output_cols, m, sensitivity_options
                )
            table = tables[m]
            table = table[table["output"] == output_var]
        except ValueError as e:
            _draw(None)
            with message:
                print(f"Sensitivity not available: {e}")
            return
        if table.empty:
            _draw(None)
            with message:
                names = {c: lbl for lbl, c in output_vars} if output_vars and isinstance(output_vars[0], tuple) else {}
                print(f"{names.get(output_var, output_var)} does not vary across the runs — nothing to rank.")
            return
        labels_by_col = {v: k for k, v in output_vars} if output_vars and isinstance(output_vars[0], tuple) else {}
        fig = _tornado_figure(table, output_var, m, top_n=top_n,
                              p_threshold=p_threshold, input_label=input_label,
                              output_label=lambda c: labels_by_col.get(c, c))
        add_mc_note(fig, mc_results_df)
        _draw(fig)

    # --- Link Widgets and Display ---
    output_dropdown.observe(update_plot, names="value")
    method_dropdown.observe(update_plot, names="value")

    export_btn = Button(
        description="Export PNG/SVG",
        button_style="success",
        icon="download",
        layout=Layout(width="160px"),
    )

    def _do_export(b):
        try:
            name = (
                f"mc_tornado_{method_dropdown.value}_{output_dropdown.value}"
            ).replace(" ", "_")
            if container.figure is None:
                print("Nothing to export.")
                return
            paths = export_figure(
                container.figure,
                name,
                formats=["png", "svg"],
                quality="publication",
                size="large",
            )
            print(f"✅ Exported: {', '.join(paths)}")
        except Exception as e:
            print(f"❌ Export failed: {e}")

    export_btn.on_click(_do_export)


    controls = HBox([output_dropdown, method_dropdown, export_btn], layout=Layout(flex_flow="row wrap"))
    container.children = (controls, message, plot_area)
    update_plot(None)
    display(container)


def plot_sensitivity_heatmap(
    mc_results_df, outputs=None, method="prcc", parameters=None, show=False, run_info=None
):
    """Heatmap of a sensitivity coefficient: parameters (rows) × outputs (columns).

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        Either detailed MC results (the table is computed here via
        :func:`analysis.sensitivity.compute_sensitivity`) or an already
        computed sensitivity table (has ``output`` and ``parameter`` columns).
    outputs : list or dict, optional
        Passed to ``compute_sensitivity`` (default: final-year ``S_*`` stocks).
    method : {"prcc", "spearman", "pearson"}
        Coefficient to show (must be a column when a table is passed).
    parameters : list, optional
        Passed to ``compute_sensitivity``.
    show : bool
        Call ``fig.show()`` before returning.
    run_info : pd.DataFrame, optional
        The MC frame the table came from, for the "n = …, seed …" note when a
        computed table (which does not carry it) is passed.

    Returns
    -------
    plotly.graph_objects.Figure or None
        ``None`` when there is nothing to plot.
    """
    from analysis.sensitivity import compute_sensitivity, sensitivity_matrix

    method = _check_sensitivity_method(method)
    if mc_results_df is None or len(mc_results_df) == 0:
        print("No Monte Carlo results to plot.")
        return None
    if {"output", "parameter"}.issubset(mc_results_df.columns):
        table = mc_results_df
        if method not in table.columns:
            raise ValueError(f"The sensitivity table carries no {method!r} column.")
    else:
        table = compute_sensitivity(
            mc_results_df,
            outputs=outputs,
            method=(method,),
            parameters=parameters,
            verbose=False,
        )
    if table.empty:
        print("No varying output — nothing to plot.")
        return None

    matrix = sensitivity_matrix(table, method)
    # Most influential parameter (max |coefficient| over outputs) on top.
    matrix = matrix.loc[matrix.abs().max(axis=1).sort_values(ascending=True).index]
    # Same row labels as the tornado: a flow group or two-member TC group shows
    # how many inputs it stands for, an unresolved normalized group a ⚠.
    per_param = table.drop_duplicates("parameter").set_index("parameter")
    aliases = per_param["aliases"].fillna("") if "aliases" in per_param else {}
    groups = per_param["group"].fillna("") if "group" in per_param else {}

    def _row_label(p):
        a = aliases.get(p, "") if len(aliases) else ""
        g = groups.get(p, "") if len(groups) else ""
        return (
            str(p) + (f" (+{len(a.split(', '))})" if a else "")
            + (" ⚠" if "no reference" in g else "")
        )
    z = matrix.to_numpy(dtype=float)
    text = [[f"{v:.2f}" if np.isfinite(v) else "" for v in row] for row in z]

    fig = go.Figure(
        go.Heatmap(
            z=z,
            x=[str(c) for c in matrix.columns],
            y=[_row_label(i) for i in matrix.index],
            zmin=-1,
            zmax=1,
            colorscale="RdBu",
            reversescale=True,
            text=text,
            texttemplate="%{text}",
            colorbar=dict(title=method.upper()),
            hovertemplate="%{y} → %{x}<br>%{z:.3f}<extra></extra>",
        )
    )
    layout_config = get_publication_layout(
        size="large",
        show_grid=False,
        custom_title=f"Sensitivity matrix — {_SENSITIVITY_AXIS_LABELS[method]}",
        x_title="Output",
        y_title="Input Parameter",
    )
    apply_theme(layout_config)
    layout_config["xaxis"].pop("range", None)
    layout_config["yaxis"].pop("range", None)
    layout_config["height"] = _rows_height(layout_config, len(matrix.index), 32)
    layout_config["margin"]["l"] = 180
    fig.update_layout(**layout_config)
    add_mc_note(fig, run_info if run_info is not None else mc_results_df)
    if show:
        _register_figure(fig)
        fig.show()
    return fig


def plot_interactive_mc_paths(mc_results_df, mfa_system_results=None, year_index=None):
    """Creates an interactive Monte Carlo paths plot showing multiple simulation trajectories.

    This function visualizes the time-series evolution of a selected stock
    across multiple Monte Carlo simulation runs. It displays individual paths
    as a "fan" of uncertainty, along with the median path, the 95 % interval
    (2.5th-97.5th percentile) and the inner 50 % interval (interquartile range).

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        DataFrame containing the detailed Monte Carlo simulation results.
        Expected columns include 'S_X_ELEMENT' for aggregated results and
        'S_X_ELEMENT_timeseries' for the full time-series paths.
    mfa_system_results : odym.MFAsystem, optional
        The MFA system object, used to map process IDs (e.g., 0 in 'S_0')
        to meaningful process names for display. Defaults to None.

    Notes
    -----
    The plot is interactive, allowing the user to select the process and
    the element to display. For performance, the number of individual paths
    displayed is limited (e.g., to 100) by sampling evenly from all iterations.
    Both intervals are percentiles over all iterations, not confidence intervals.
    """
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return

    # Extract unique stock and element names from column headers
    # MC simulation creates columns like: S_7_CC, S_8_DM, etc.
    stock_ids = sorted(
        list(
            set(
                col.split("_")[0] + "_" + col.split("_")[1]
                for col in mc_results_df.columns
                if col.startswith("S_")
                and len(col.split("_")) >= 2
                and not col.endswith("_timeseries")
            )
        )
    )
    elements = sorted(
        list(
            set(
                "_".join(col.split("_")[2:])
                for col in mc_results_df.columns
                if col.startswith("S_")
                and len(col.split("_")) >= 3
                and not col.endswith("_timeseries")
            )
        )
    )

    # Display names: the process name (unique; ID only to tell twins apart)
    stock_display_names = []
    stock_id_to_display = {}
    for stock_id in stock_ids:
        display_name = _stock_label(stock_id, mfa_system_results)
        stock_display_names.append(display_name)
        stock_id_to_display[stock_id] = display_name

    # Recorded flows (mc_record_flows) join the selector after the stocks.
    flow_prefix = {}
    for (flow_id, _elem), _col in _discover_flow_columns(
        mc_results_df, _elements_from_mc_columns(mc_results_df, mfa_system_results)
    ).items():
        key = f"Q_{flow_id}"
        if key not in stock_id_to_display:
            label = f"Flow: {_flow_labels(mfa_system_results).get(flow_id, flow_id)}"
            stock_id_to_display[key] = label
            stock_display_names.append(label)
            flow_prefix[key] = flow_id

    # --- Create Widgets ---
    stock_dropdown = Dropdown(options=stock_display_names, description="Process:")
    elements = _order_elements(elements, mfa_system_results)
    element_dropdown = Dropdown(options=elements, description="Constituent:")
    fig_widget = go.FigureWidget()

    def update_plot(change):
        """Callback to update the plot when the dropdown value changes."""
        display_name = stock_dropdown.value
        element = element_dropdown.value

        # Find the corresponding stock_id
        stock_id = None
        for sid, dname in stock_id_to_display.items():
            if dname == display_name:
                stock_id = sid
                break

        if not stock_id:
            return

        col_name = f"{stock_id}_{element}"
        element_color = get_element_color(element)

        _sc, _unit = get_mass_display()

        with plain_updates(fig_widget):  # several shapes/annotations below
            fig_widget.data = []
            fig_widget.layout.annotations = []
            fig_widget.layout.shapes = []

            if col_name not in mc_results_df.columns:
                fig_widget.update_layout(title_text=f"No data available for {col_name}")
                return

            # Get the time series data from actual MC calculations
            timeseries_col_name = f"{col_name}_timeseries"

            if timeseries_col_name not in mc_results_df.columns:
                fig_widget.update_layout(
                    title_text=f"No time series data available for {col_name}"
                )
                return

            # Extract actual time series data from MC results
            paths_data = []
            time_points = None

            # Use real simulation years if available
            if mfa_system_results and hasattr(mfa_system_results, "IndexTable"):
                time_points = mfa_system_results.IndexTable.Classification["Time"].Items

            for i in range(len(mc_results_df)):
                # Get the actual time series for this iteration
                timeseries_data = mc_results_df[timeseries_col_name].iloc[i]

                # Convert to numpy array if it's stored as a list
                if isinstance(timeseries_data, list):
                    path_values = np.array(timeseries_data)
                else:
                    path_values = timeseries_data

                paths_data.append(path_values * _sc)

                # Fallback: use 0-based index if no system provided
                if time_points is None:
                    time_points = np.arange(len(path_values))

            # Statistics use every iteration; only the drawn fan is thinned.
            all_paths = np.array(paths_data)

            # Limit to 100 paths for performance
            if len(paths_data) > 100:
                # Sample evenly across all iterations
                step = len(paths_data) // 100
                paths_data = paths_data[::step][:100]

            if not paths_data:
                fig_widget.update_layout(title_text=f"No data available for {col_name}")
                return

            # Plot all individual paths (like the Python for Finance approach)
            for i, path_values in enumerate(paths_data):
                fig_widget.add_trace(
                    go.Scatter(
                        x=time_points,
                        y=path_values,
                        mode="lines",
                        line=dict(color=element_color, width=1),
                        opacity=0.6,
                        showlegend=False,
                        name=f"Path {i + 1}",
                    )
                )

            # Median path (robust for skewed draws; matches the Summary table)
            median_path = np.median(all_paths, axis=0)
            fig_widget.add_trace(
                go.Scatter(
                    x=time_points,
                    y=median_path,
                    mode="lines",
                    line=dict(color=BIOYM_COLORS["dark"], width=3),
                    name="Median",
                    showlegend=True,
                )
            )

            # 95 % interval (2.5th-97.5th) and inner 50 % interval (IQR) as shaded
            # bands — the same percentile interval every other MC view reports.
            lower_95 = np.percentile(all_paths, 2.5, axis=0)
            upper_95 = np.percentile(all_paths, 97.5, axis=0)
            lower_50 = np.percentile(all_paths, 25, axis=0)
            upper_50 = np.percentile(all_paths, 75, axis=0)
            _dark = BIOYM_COLORS["dark"]
            _rgb = ", ".join(str(int(_dark[k:k + 2], 16)) for k in (1, 3, 5))
            for lo, hi, alpha, label in ((lower_95, upper_95, 0.12, INTERVAL_95),
                                         (lower_50, upper_50, 0.25, INTERVAL_50)):
                fig_widget.add_trace(
                    go.Scatter(x=time_points, y=hi, mode="lines", line=dict(width=0),
                               showlegend=False, hoverinfo="skip", name=f"{label} upper")
                )
                fig_widget.add_trace(
                    go.Scatter(x=time_points, y=lo, mode="lines", line=dict(width=0),
                               fill="tonexty", fillcolor=f"rgba({_rgb}, {alpha})",
                               showlegend=True, name=label)
                )

            # Apply publication layout
            # Deterministic (non-MC) path for comparison
            det_obj = None
            if mfa_system_results is not None:
                if stock_id in flow_prefix:
                    det_obj = getattr(mfa_system_results, "FlowDict", {}).get(flow_prefix[stock_id])
                else:
                    det_obj = getattr(mfa_system_results, "StockDict", {}).get(stock_id)
            try:
                det_idx = list(mfa_system_results.Elements).index(element)
                det_path = np.asarray(det_obj.Values[:, det_idx], dtype=float) * _sc
                fig_widget.add_trace(
                    go.Scatter(
                        x=time_points,
                        y=det_path,
                        mode="lines",
                        line=dict(color=BIOYM_COLORS["deterministic"], width=2, dash="dot"),
                        name="Deterministic",
                    )
                )
            except (AttributeError, ValueError, IndexError, TypeError):
                pass

            # Year the other Uncertainty views refer to
            if year_index is not None and time_points is not None and len(time_points):
                try:
                    _vline(fig_widget, list(time_points)[year_index],
                           dict(color=BIOYM_COLORS["dark"], width=1, dash="dot"))
                except IndexError:
                    pass

            layout_config = get_publication_layout(
                size="large",
                show_grid=True,
                scientific_y=True,
                custom_title=f"Simulation Trajectories - {display_name} ({element_label(element)})",
                x_title="Year",
                y_title=y_label(element.upper()),
            )
            apply_theme(layout_config)
            layout_config["xaxis"].pop("range", None)
            layout_config["xaxis"]["tickformat"] = "d"  # plain years, never 2,025
            layout_config["showlegend"] = True
            fig_widget.update_layout(**layout_config)
            add_mc_note(fig_widget, mc_results_df)

    # --- Link Widgets and Display ---
    stock_dropdown.observe(update_plot, names="value")
    element_dropdown.observe(update_plot, names="value")

    export_btn = Button(
        description="Export PNG/SVG",
        button_style="success",
        icon="download",
        layout=Layout(width="160px"),
    )

    def _do_export(b):
        try:
            name = f"mc_paths_{stock_dropdown.value}_{element_dropdown.value}".replace(
                " ", "_"
            )
            paths = export_figure(
                fig_widget,
                name,
                formats=["png", "svg"],
                quality="publication",
                size="large",
            )
            print(f"✅ Exported: {', '.join(paths)}")
        except Exception as e:
            print(f"❌ Export failed: {e}")

    export_btn.on_click(_do_export)

    # Initial plot call
    update_plot(None)

    # Display layout
    controls = HBox([stock_dropdown, element_dropdown, export_btn], layout=Layout(flex_flow="row wrap"))
    display(VBox([controls, fig_widget]))


def plot_interactive_mc_multiple_histograms(mc_results_df, mfa_system_results=None, year_index=None):
    """Creates multiple interactive histogram plots for selected Monte Carlo results.

    This function provides a multi-select interface to choose several stocks and
    displays a separate, interactive histogram for each one. The plots are
    rendered inside a Jupyter widget layout, updating dynamically when the
    selection changes. It uses `go.FigureWidget` to ensure compatibility with
    `ipywidgets`.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        DataFrame containing the Monte Carlo simulation results. Expected
        columns follow the format 'S_X_ELEMENT' (e.g., 'S_0_CC').
    mfa_system_results : odym.MFAsystem, optional
        The MFA system object, used to map process IDs (e.g., 0 in 'S_0')
        to meaningful process names for display. Defaults to None.

    Notes
    -----
    Each histogram includes a mean line and an annotation for mean and standard
    deviation, styled for publication quality. The plots are contained within
    a `VBox` widget, allowing for a flexible display of multiple distributions.
    """
    mc_results_df, year_index = _at_reference_year(mc_results_df, year_index, mfa_system_results)
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return

    # Extract unique stock IDs and elements from DataFrame columns
    stock_ids = sorted(
        list(
            set(
                f"{col.split('_')[0]}_{col.split('_')[1]}"
                for col in mc_results_df.columns
                if col.startswith("S_")
                and len(col.split("_")) >= 3
                and not col.endswith("_timeseries")
            )
        )
    )
    elements = sorted(
        list(
            set(
                "_".join(col.split("_")[2:])
                for col in mc_results_df.columns
                if col.startswith("S_")
                and len(col.split("_")) >= 3
                and not col.endswith("_timeseries")
            )
        )
    )

    if not stock_ids or not elements:
        print("No valid stock data found in Monte Carlo results.")
        return

    # Display names: the process name (unique; ID only to tell twins apart)
    stock_id_to_display = {
        stock_id: _stock_label(stock_id, mfa_system_results) for stock_id in stock_ids
    }
    stock_display_names = [stock_id_to_display[sid] for sid in stock_ids]

    # --- Create Widgets ---
    elements = _order_elements(elements, mfa_system_results)
    element_dropdown = Dropdown(options=elements, description="Constituent:")
    stock_multiselect = SelectMultiple(
        options=stock_display_names,
        value=[stock_display_names[0]] if stock_display_names else [],
        description="Select Stocks:",
        rows=min(10, len(stock_display_names)),
        layout={"width": "400px"},
    )
    plot_container = VBox()  # Container for the histogram widgets

    def render_histogram(out, stock_id, element, display_name):
        """Render a single histogram into an Output widget."""
        col_name = f"{stock_id}_{element}"
        with out:
            clear_output(wait=True)
            if col_name not in mc_results_df.columns:
                print(f"No data for {col_name}")
                return

            _sc, _unit = get_mass_display()
            scaled_series = mc_results_df[col_name] * _sc
            element_color = get_element_color(element)

            fig = go.Figure()
            fig.add_trace(
                go.Histogram(
                    x=scaled_series,
                    nbinsx=30,
                    name="Distribution",
                    marker_color=element_color,
                    opacity=0.8,
                    histnorm="",
                )
            )
            det = _deterministic(mfa_system_results, stock_id, element, year_index)
            det_s = det * _sc if det is not None else None
            med, lo, hi = _add_reference_lines(fig, scaled_series, det_s)
            if med is not None:
                det_txt = f" · deterministic {det_s:,.4g}" if det_s is not None else ""
                # top left: the n/seed note holds the top right
                fig.add_annotation(
                    x=0.0,
                    xref="paper",
                    xanchor="left",
                    y=1.0,
                    yanchor="bottom",
                    yref="paper",
                    text=f"median {med:,.4g} {_unit} · 95 %: {lo:,.4g}–{hi:,.4g}{det_txt}",
                    showarrow=False,
                    font=dict(color=BIOYM_COLORS["dark"], size=13),
                    bgcolor="rgba(255,255,255,0.85)",
                )
            layout_config = get_publication_layout(
                size="medium",
                show_grid=True,
                custom_title=f"MC Distribution — {display_name} ({element_label(element)})",
                x_title=y_label(element.upper()),
                y_title="Frequency",
            )
            apply_theme(layout_config)
            layout_config["xaxis"].pop("range", None)
            layout_config["xaxis"]["tickformat"] = ","  # comma thousands, no scientific
            layout_config["showlegend"] = False
            fig.update_layout(**layout_config)
            add_mc_note(fig, mc_results_df)

            export_btn = Button(
                description="Export PNG/SVG",
                button_style="success",
                icon="download",
                layout=Layout(width="160px"),
            )

            def _do_export(b, _fig=fig, _stock_id=stock_id, _element=element):
                try:
                    name = f"mc_histogram_{_stock_id}_{_element}".replace(" ", "_")
                    paths = export_figure(
                        _fig,
                        name,
                        formats=["png", "svg"],
                        quality="publication",
                        size="medium",
                    )
                    print(f"✅ Exported: {', '.join(paths)}")
                except Exception as e:
                    print(f"❌ Export failed: {e}")

            export_btn.on_click(_do_export)
            display(export_btn)
            _register_figure(fig)
            fig.show()

    def update_plots(change):
        """Rebuild Output widgets for each selected stock."""
        element = element_dropdown.value
        selected_display_names = stock_multiselect.value
        display_to_stock_id = {v: k for k, v in stock_id_to_display.items()}

        outputs = []
        for display_name in selected_display_names:
            stock_id = display_to_stock_id.get(display_name)
            if stock_id:
                out = Output()
                render_histogram(out, stock_id, element, display_name)
                outputs.append(out)

        plot_container.children = (
            tuple(outputs) if outputs else (Label("No data for selection."),)
        )

    # --- Link Widgets and Display ---
    element_dropdown.observe(update_plots, names="value")
    stock_multiselect.observe(update_plots, names="value")

    # Initial display
    update_plots(None)

    controls = HBox([stock_multiselect, element_dropdown], layout=Layout(flex_flow="row wrap"))
    display(VBox([controls, plot_container]))


def plot_interactive_mc_stock_comparison(mc_results_df, mfa_system_results=None, year_index=None):
    """Creates an interactive plot to compare Monte Carlo result distributions.

    This function overlays histograms for multiple selected stocks on the same
    axes, allowing for direct comparison of their frequency distributions. It uses
    the project's publication style and is fully interactive within a Jupyter
    widget environment.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        DataFrame with detailed MC results, with columns like 'S_X_ELEMENT'.
    mfa_system_results : odym.MFAsystem, optional
        MFA system object to map process IDs to descriptive names. Defaults to None.

    Notes
    -----
    The plot is interactive, allowing the user to select multiple stocks and
    an element to compare their distributions. Histograms are overlaid with
    a degree of transparency to facilitate comparison, and a color cycle is
    used to distinguish between different stock distributions.
    """
    mc_results_df, year_index = _at_reference_year(mc_results_df, year_index, mfa_system_results)
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return

    # Extract unique stock IDs and elements from DataFrame columns
    stock_ids = sorted(
        [
            col.rsplit("_", 1)[0]
            for col in mc_results_df.columns
            if col.startswith("S_") and not col.endswith("_timeseries")
        ]
    )
    stock_ids = sorted(list(set(stock_ids)))
    elements = sorted(
        list(
            set(
                col.rsplit("_", 1)[1]
                for col in mc_results_df.columns
                if col.startswith("S_") and not col.endswith("_timeseries")
            )
        )
    )

    if not stock_ids or not elements:
        print("No valid stock data found in Monte Carlo results.")
        return

    # Display names: the process name (unique; ID only to tell twins apart)
    stock_id_to_display = {
        stock_id: _stock_label(stock_id, mfa_system_results) for stock_id in stock_ids
    }
    stock_display_names = [stock_id_to_display[sid] for sid in stock_ids]

    # --- Create Widgets ---
    elements = _order_elements(elements, mfa_system_results)
    element_dropdown = Dropdown(options=elements, description="Constituent:")
    stock_multiselect = SelectMultiple(
        options=stock_display_names,
        value=[stock_display_names[0]] if stock_display_names else [],
        description="Compare Stocks:",
        rows=min(10, len(stock_display_names)),
        layout={"width": "400px"},
    )
    fig_widget = go.FigureWidget()

    def update_plot(change):
        """Callback to update the plot when widget values change."""
        element = element_dropdown.value
        selected_display_names = stock_multiselect.value

        with plain_updates(fig_widget):  # several shapes/annotations below
            fig_widget.data = []
            fig_widget.layout.annotations = []
            fig_widget.layout.shapes = []

            if not selected_display_names:
                fig_widget.layout.title = "Please select at least one stock to compare."
                return

            # Define a color cycle for the histograms
            color_cycle = series_colors(17)

            # Reverse mapping from display name back to stock_id
            display_to_stock_id = {v: k for k, v in stock_id_to_display.items()}

            for i, display_name in enumerate(selected_display_names):
                stock_id = display_to_stock_id.get(display_name)
                if not stock_id:
                    continue

                col_name = f"{stock_id}_{element}"
                if col_name not in mc_results_df.columns:
                    continue

                data_series = mc_results_df[col_name]
                _sc, _unit = get_mass_display()
                color = color_cycle[i % len(color_cycle)]

                # Add histogram trace with a fixed opacity for visibility
                fig_widget.add_trace(
                    go.Histogram(
                        x=data_series * _sc,
                        nbinsx=30,
                        name=display_name,
                        marker_color=color,
                        opacity=0.6,
                        histnorm="",
                    )
                )
                det = _deterministic(mfa_system_results, stock_id, element, year_index)
                _add_reference_lines(fig_widget, data_series * _sc,
                                     det * _sc if det is not None else None,
                                     color=color, show_band=False)

            # Apply publication layout
            layout_config = get_publication_layout(
                size="large",
                show_grid=True,
                scientific_x=True,
                custom_title=f"Stock Uncertainty Comparison - {element_label(element)}",
                x_title=y_label(element.upper()),
                y_title="Frequency (Count)",
            )
            apply_theme(layout_config)
            layout_config["xaxis"].pop("range", None)
            layout_config["xaxis"]["tickformat"] = ","  # comma thousands, no scientific
            # CRITICAL FIX: Set barmode to 'overlay' for comparison
            layout_config["barmode"] = "overlay"
            fig_widget.update_layout(**layout_config)
            add_mc_note(fig_widget, mc_results_df)

    # --- Link Widgets and Display ---
    element_dropdown.observe(update_plot, names="value")
    stock_multiselect.observe(update_plot, names="value")

    export_btn = Button(
        description="Export PNG/SVG",
        button_style="success",
        icon="download",
        layout=Layout(width="160px"),
    )

    def _do_export(b):
        try:
            name = f"mc_stock_comparison_{element_dropdown.value}".replace(" ", "_")
            paths = export_figure(
                fig_widget,
                name,
                formats=["png", "svg"],
                quality="publication",
                size="large",
            )
            print(f"✅ Exported: {', '.join(paths)}")
        except Exception as e:
            print(f"❌ Export failed: {e}")

    export_btn.on_click(_do_export)

    # Initial plot call
    update_plot(None)

    # Display layout
    controls = HBox([stock_multiselect, element_dropdown, export_btn], layout=Layout(flex_flow="row wrap"))
    display(VBox([controls, fig_widget]))


def plot_interactive_mc_boxplot(mc_results_df, mfa_system_results=None, year_index=None):
    """Creates an interactive box plot of Monte Carlo stock distributions.

    Complements the histogram views by summarising the uncertainty of several
    stocks side by side: one box per selected stock for a chosen element,
    showing the median, inter-quartile range, whiskers, and outlier points.
    When a solved MFA system is supplied, the deterministic baseline value of
    each stock's final year is overlaid as a marker for reference.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        DataFrame containing the Monte Carlo simulation results. Expected
        columns follow the format 'S_X_ELEMENT' (e.g., 'S_0_TC'). The
        per-iteration final-year stock columns are used (the '_timeseries'
        columns are ignored).
    mfa_system_results : odym.MFAsystem, optional
        The MFA system object, used to map process IDs to readable names and
        to overlay each stock's deterministic baseline final-year value.
        Defaults to None.

    Notes
    -----
    Uses ``go.Box`` with ``boxpoints="outliers"`` inside a ``go.FigureWidget``
    for ipywidgets compatibility, mirroring the other Monte Carlo plots. A
    multi-select chooses the stocks and a dropdown chooses the element.
    """
    mc_results_df, year_index = _at_reference_year(mc_results_df, year_index, mfa_system_results)
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return

    # Extract unique stock IDs and elements from column headers (same
    # convention as the histogram plots: S_<pid>_<ELEMENT>).
    stock_ids = sorted(
        set(
            f"{col.split('_')[0]}_{col.split('_')[1]}"
            for col in mc_results_df.columns
            if col.startswith("S_")
            and len(col.split("_")) >= 3
            and not col.endswith("_timeseries")
        )
    )
    elements = sorted(
        set(
            "_".join(col.split("_")[2:])
            for col in mc_results_df.columns
            if col.startswith("S_")
            and len(col.split("_")) >= 3
            and not col.endswith("_timeseries")
        )
    )

    if not stock_ids or not elements:
        print("No valid stock data found in Monte Carlo results.")
        return

    # Display names: the process name (unique; ID only to tell twins apart)
    stock_id_to_display = {
        stock_id: _stock_label(stock_id, mfa_system_results) for stock_id in stock_ids
    }
    display_to_stock_id = {v: k for k, v in stock_id_to_display.items()}
    stock_display_names = [stock_id_to_display[sid] for sid in stock_ids]

    def _baseline_value(stock_id, elem_idx):
        """Deterministic stock value at the selected year, or None if unavailable."""
        if mfa_system_results is None:
            return None
        stock = getattr(mfa_system_results, "StockDict", {}).get(stock_id)
        if stock is None or getattr(stock, "Values", None) is None:
            return None
        try:
            return float(stock.Values[year_index, elem_idx])
        except (IndexError, TypeError):
            return None

    # --- Widgets ---
    elements = _order_elements(elements, mfa_system_results)
    element_dropdown = Dropdown(options=elements, description="Constituent:")
    default_selection = stock_display_names[: min(4, len(stock_display_names))]
    stock_multiselect = SelectMultiple(
        options=stock_display_names,
        value=default_selection,
        description="Select Stocks:",
        rows=min(10, len(stock_display_names)),
        layout={"width": "400px"},
    )
    fig_widget = go.FigureWidget()

    def update_plot(change):
        element = element_dropdown.value
        selected = list(stock_multiselect.value)
        elem_idx = (
            mfa_system_results.Elements.index(element)
            if mfa_system_results
            and hasattr(mfa_system_results, "Elements")
            and element in mfa_system_results.Elements
            else None
        )
        _sc, _unit = get_mass_display()
        element_color = get_element_color(element)

        with plain_updates(fig_widget):  # several shapes/annotations below
            fig_widget.data = []
            fig_widget.layout.annotations = []
            fig_widget.layout.shapes = []

            if not selected:
                fig_widget.update_layout(title_text="Select at least one stock")
                return

            baseline_x, baseline_y = [], []
            for display_name in selected:
                stock_id = display_to_stock_id.get(display_name)
                col_name = f"{stock_id}_{element}"
                if col_name not in mc_results_df.columns:
                    continue
                fig_widget.add_trace(
                    go.Box(
                        y=mc_results_df[col_name] * _sc,
                        name=display_name,
                        boxpoints="outliers",
                        marker_color=element_color,
                        line=dict(color=BIOYM_COLORS["dark"]),
                        opacity=0.8,
                    )
                )
                if elem_idx is not None:
                    base = _baseline_value(stock_id, elem_idx)
                    if base is not None:
                        baseline_x.append(display_name)
                        baseline_y.append(base * _sc)

            # Overlay the deterministic baseline as diamond markers
            if baseline_x:
                fig_widget.add_trace(
                    go.Scatter(
                        x=baseline_x,
                        y=baseline_y,
                        mode="markers",
                        name="Deterministic baseline",
                        marker=dict(
                            symbol="diamond",
                            size=11,
                            color=BIOYM_COLORS["dark"],
                            line=dict(width=1, color="white"),
                        ),
                    )
                )

            layout_config = get_publication_layout(
                size="large",
                show_grid=True,
                custom_title=f"Monte Carlo Spread by Stock ({element_label(element)})",
                x_title="Stock",
                y_title=y_label(element.upper()),
            )
            apply_theme(layout_config)
            layout_config["yaxis"].pop("range", None)
            layout_config["showlegend"] = bool(baseline_x)
            fig_widget.update_layout(**layout_config)
            add_mc_note(fig_widget, mc_results_df)

    element_dropdown.observe(update_plot, names="value")
    stock_multiselect.observe(update_plot, names="value")

    export_btn = Button(
        description="Export PNG/SVG",
        button_style="success",
        icon="download",
        layout=Layout(width="160px"),
    )

    def _do_export(b):
        try:
            name = f"mc_boxplot_{element_dropdown.value}".replace(" ", "_")
            paths = export_figure(
                fig_widget,
                name,
                formats=["png", "svg"],
                quality="publication",
                size="large",
            )
            print(f"✅ Exported: {', '.join(paths)}")
        except Exception as e:
            print(f"❌ Export failed: {e}")

    export_btn.on_click(_do_export)

    update_plot(None)

    controls = HBox([stock_multiselect, element_dropdown, export_btn], layout=Layout(flex_flow="row wrap"))
    display(VBox([controls, fig_widget]))


def plot_paired_scenario_effect(paired_results, mfa_system_results=None, metrics=None, default=None):
    """Interactive two-panel view of a paired MC scenario comparison.

    The feature this visualises exists because of a contrast that no single
    chart carries:

    * **Left — Levels.** The baseline and scenario distributions of the chosen
      metric. They overlap heavily whenever a large share of the spread is
      *shared* input uncertainty, which is the normal case. Reported this way a
      real effect looks untestable.
    * **Right — Paired effect.** The same run, differenced per iteration and
      expressed as a percentage of the baseline. The shared factor divides out,
      so the effect can be sharp — often a spike — even though neither level is.

    Showing only the right panel would leave a reader no reason to believe the
    left one was ever a problem; showing only the left one is the mistake the
    feature exists to correct. Hence both, on the same metric, side by side.

    Parameters
    ----------
    paired_results : dict
        ``{"baseline": DataFrame, "<scenario>": DataFrame, ...}`` from
        ``engine.scenario_engine.run_paired_mc_analysis``.
    mfa_system_results : odym.MFAsystem, optional
        Used only to label stocks with their process names.
    """
    if not paired_results or "baseline" not in paired_results:
        print("No paired scenario results to plot.")
        return

    base_df = paired_results["baseline"]
    scenarios = [k for k in paired_results if k != "baseline"]
    if base_df is None or base_df.empty or not scenarios:
        print("No paired scenario results to plot.")
        return

    # ``metrics`` narrows the offer (e.g. one element, no boundary totals);
    # ``default`` preselects one — the dashboard passes the largest effect.
    available = [
        c
        for c in base_df.columns
        if c.startswith("S_")
        and not c.startswith("dS_")
        and not c.endswith("_timeseries")
        and "_sample" not in c
        and all(c in paired_results[s].columns for s in scenarios)
    ]
    metrics = [m for m in (metrics or available) if m in available]
    if not metrics:
        print("No stock metric is present in the baseline and every scenario.")
        return

    name_map = {}
    if mfa_system_results is not None and hasattr(mfa_system_results, "ProcessList"):
        name_map = {p.ID: p.Name for p in mfa_system_results.ProcessList}

    def _label(metric):
        parts = metric.split("_")
        try:
            pid = int(parts[1])
        except (ValueError, IndexError):
            return metric
        element = "_".join(parts[2:]) or "?"
        return f"{name_map.get(pid, f'P{pid}')} ({element})"

    metric_dd = Dropdown(
        options=[(_label(m), m) for m in metrics],
        value=default if default in metrics else metrics[0],
        description="Metric:",
        layout=Layout(width="420px"),
    )
    out = Output()

    def _aligned(metric, scenario):
        """Baseline and scenario values for the SAME iterations.

        Aligned on the iteration id rather than by position: a dropped
        iteration would otherwise shift one series against the other and
        silently unpair the comparison.
        """
        s_df = paired_results[scenario]
        if "_iteration" in base_df.columns and "_iteration" in s_df.columns:
            shared = sorted(set(base_df["_iteration"]) & set(s_df["_iteration"]))
            b = base_df.set_index("_iteration").loc[shared, metric]
            s = s_df.set_index("_iteration").loc[shared, metric]
        else:
            n = min(len(base_df), len(s_df))
            b, s = base_df[metric].iloc[:n], s_df[metric].iloc[:n]
        return b.astype(float), s.astype(float)

    def _draw(*_):
        metric = metric_dd.value
        with out:
            clear_output(wait=True)

            levels = go.Figure()
            levels.add_trace(
                go.Histogram(
                    x=base_df[metric].astype(float),
                    name="Baseline",
                    opacity=0.6,
                    marker_color=BIOYM_COLORS.get("neutral", "#888888"),
                )
            )
            effects = go.Figure()

            for idx, scenario in enumerate(scenarios):
                colour = series_colors(len(scenarios))[idx]
                b, s = _aligned(metric, scenario)
                levels.add_trace(
                    go.Histogram(x=s, name=scenario, opacity=0.6, marker_color=colour)
                )
                rel = ((s - b) / b).replace([np.inf, -np.inf], np.nan).dropna() * 100.0
                if rel.empty:
                    continue
                share = (
                    float((rel > 0).mean()) if rel.mean() > 0 else float((rel < 0).mean())
                )
                effects.add_trace(
                    go.Histogram(
                        x=rel,
                        name=f"{scenario} — {rel.mean():+.2f}% (sign held {share:.0%})",
                        opacity=0.7,
                        marker_color=colour,
                    )
                )

            element = ("_".join(metric.split("_")[2:]) or "material").upper()

            lvl_layout = get_publication_layout(
                size="large",
                show_grid=True,
                custom_title=f"Levels — baseline vs scenario · {_label(metric)}",
                x_title=y_label(element),
                y_title="Iterations",
            )
            apply_theme(lvl_layout)
            levels.update_layout(**lvl_layout)
            add_mc_note(levels, paired_results)
            # legend well below the x-axis title, with room for it
            levels.update_layout(barmode="overlay", height=480, margin=dict(b=140),
                legend=dict(orientation="h", y=-0.35, x=0.5, xanchor="center"))

            eff_layout = get_publication_layout(
                size="large",
                show_grid=True,
                custom_title=f"Paired effect — per-iteration difference · {_label(metric)}",
                x_title="Effect relative to baseline [%]",
                y_title="Iterations",
            )
            apply_theme(eff_layout)
            effects.update_layout(**eff_layout)
            add_mc_note(effects, paired_results)
            # legend well below the x-axis title, with room for it
            effects.update_layout(barmode="overlay", height=480, margin=dict(b=140),
                legend=dict(orientation="h", y=-0.35, x=0.5, xanchor="center"))
            # "No effect" reference. A distribution sitting clear of this line is
            # the claim; one straddling it is not.
            effects.add_vline(x=0, line_width=2, line_dash="dash", line_color=BIOYM_COLORS["deterministic"])

            display(levels)
            display(effects)
            print(
                "Left: the two level distributions, which overlap whenever much "
                "of the spread is shared input uncertainty.\n"
                "Right: the same run differenced per iteration — the shared "
                "factor divides out, so the effect can be sharp even when "
                "neither level is.\n"
                "'Sign held' is the share of iterations in which the effect kept "
                "its direction."
            )

    metric_dd.observe(_draw, names="value")
    display(VBox([metric_dd, out]))
    _draw()


def _discover_flow_columns(mc_results_df, elements):
    """Map ``Q_<flow_id>_<element>`` result columns to (flow_id, element).

    A flow ID contains underscores of its own (``F_00_01``), and so may an
    element (``Ash_content``), so the column name is split by matching a
    **known element suffix** rather than on the separator.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        Monte Carlo results carrying ``Q_`` columns (written only when
        ``mc_record_flows`` was set for the run).
    elements : sequence of str
        The model's element names.

    Returns
    -------
    dict
        ``{(flow_id, element): column_name}``. Empty when the run recorded no
        flows, which is the default.
    """
    # Longest first: "TOC" must not be matched as "C" if both exist.
    ordered = sorted(elements, key=len, reverse=True)
    found = {}
    for col in mc_results_df.columns:
        if not col.startswith("Q_") or col.endswith("_timeseries"):
            continue
        for element in ordered:
            suffix = f"_{element}"
            if col.endswith(suffix):
                flow_id = col[2 : -len(suffix)]
                if flow_id:
                    found[(flow_id, element)] = col
                break
    return found


def _elements_from_mc_columns(mc_results_df, mfa_system_results=None):
    """Best available element list for interpreting MC result columns.

    Prefers the solved system. Falls back to the stock columns of the frame
    itself, which are named ``S_<process_id>_<element>`` with an integer
    process ID — so everything after the second underscore is the element,
    ``Ash_content`` included.
    """
    if mfa_system_results is not None and getattr(mfa_system_results, "Elements", None):
        return list(mfa_system_results.Elements)
    return sorted(
        {
            col.split("_", 2)[2]
            for col in mc_results_df.columns
            if col.startswith("S_")
            and len(col.split("_")) >= 3
            and not col.endswith("_timeseries")
            and not col.endswith("_sample")
        }
    )


def plot_interactive_mc_flow_intervals(mc_results_df, mfa_system_results=None, year_index=None):
    """Ranked uncertainty intervals for the recorded flows, one row per flow.

    The Monte Carlo plots elsewhere in this module describe *stocks*. A stock
    cannot express a cascade factor, a resource efficiency or a material quota
    — those are sums over internal flows — so this view reads the
    ``Q_<flow_id>_<element>`` columns that ``mc_record_flows`` records and
    shows, per flow and for the chosen element:

    * the median as a dot,
    * the 95 % interval (2.5th-97.5th percentile, as in every other MC view)
      as a horizontal bar,
    * the deterministic final-year value as a diamond, when a solved system
      is supplied.

    Flows are ranked by median, largest at the top, and the list is capped so
    a 200-flow study stays readable.

    Parameters
    ----------
    mc_results_df : pd.DataFrame
        Monte Carlo results. Requires ``Q_`` columns, i.e. a run with
        ``mc_record_flows`` switched on; says so and returns otherwise.
    mfa_system_results : odym.MFAsystem, optional
        Solved system, used for process names in the flow labels and for the
        deterministic overlay.

    Notes
    -----
    Values are final-year, matching the stock plots. The percentile band is
    the spread across iterations, not a confidence interval on a mean.
    """
    mc_results_df, year_index = _at_reference_year(mc_results_df, year_index, mfa_system_results)
    if mc_results_df is None or mc_results_df.empty:
        print("No Monte Carlo results to plot.")
        return

    elements = _elements_from_mc_columns(mc_results_df, mfa_system_results)
    flow_columns = _discover_flow_columns(mc_results_df, elements) if elements else {}

    if not flow_columns:
        print(
            "No recorded flows in these Monte Carlo results.\n"
            "Switch 'Record Flows in Monte Carlo' on for the study "
            "(YAML: mc_record_flows: true) and run again — without it only "
            "stocks carry an uncertainty band."
        )
        return

    # Keep the model's own element order, so the view opens on 'material'
    # rather than on whatever sorts first ('Ash_content').
    recorded = {element for _, element in flow_columns}
    recorded_elements = _order_elements([e for e in elements if e in recorded] or sorted(recorded), mfa_system_results)
    flow_ids = sorted({flow_id for flow_id, _ in flow_columns})

    flow_dict = getattr(mfa_system_results, "FlowDict", {}) or {}

    flow_labels = _flow_labels(mfa_system_results)

    def _flow_label(flow_id):
        """Description, else '<source> → <target>'; flow ID only for twins."""
        return flow_labels.get(flow_id, flow_id)

    def _deterministic(flow_id, element):
        """Value of the solved run at the selected year, or None."""
        flow = flow_dict.get(flow_id)
        values = getattr(flow, "Values", None)
        if values is None:
            return None
        try:
            return float(values[year_index, list(mfa_system_results.Elements).index(element)])
        except (IndexError, ValueError, TypeError):
            return None

    max_slider_max = max(5, min(40, len(flow_ids)))
    element_dropdown = Dropdown(
        options=recorded_elements,
        value=recorded_elements[0],
        description="Constituent:",
    )
    top_n_dropdown = Dropdown(
        options=[n for n in (10, 20, 30, 40, 60) if n <= max_slider_max]
        or [max_slider_max],
        value=min(20, max_slider_max),
        description="Show top:",
    )
    rank_dropdown = Dropdown(
        options=[("largest flows", "size"), ("most uncertain (CV)", "cv")],
        value="size",
        description="Rank by:",
    )
    fig_widget = go.FigureWidget()

    def update_plot(change=None):
        element = element_dropdown.value
        top_n = top_n_dropdown.value
        rank_by = rank_dropdown.value
        scale, _unit = get_mass_display()
        element_color = get_element_color(element)

        rows = []
        for flow_id in flow_ids:
            column = flow_columns.get((flow_id, element))
            if column is None:
                continue
            series = mc_results_df[column].dropna()
            if series.empty:
                continue
            rows.append(
                {
                    "flow_id": flow_id,
                    "label": _flow_label(flow_id),
                    "lo": float(np.percentile(series, 2.5)) * scale,
                    "median": float(np.median(series)) * scale,
                    "hi": float(np.percentile(series, 97.5)) * scale,
                    "cv": (float(series.std(ddof=1)) / abs(float(series.mean()))
                           if float(series.mean()) else 0.0),
                }
            )

        rows.sort(key=lambda r: r["cv"] if rank_by == "cv" else r["median"])
        rows = rows[-top_n:]  # the top of the ranking ends up at the top of the chart

        with plain_updates(fig_widget):  # several shapes/annotations below
            fig_widget.data = []
            fig_widget.layout.annotations = []
            if not rows:
                fig_widget.update_layout(
                    title_text=f"No recorded flow carries constituent {element}"
                )
                return

            labels = [r["label"] for r in rows]
            medians = [r["median"] for r in rows]

            fig_widget.add_trace(
                go.Scatter(
                    x=medians,
                    y=labels,
                    mode="markers",
                    name="Median (95 % interval)",
                    marker=dict(size=10, color=element_color),
                    error_x=dict(
                        type="data",
                        symmetric=False,
                        array=[r["hi"] - r["median"] for r in rows],
                        arrayminus=[r["median"] - r["lo"] for r in rows],
                        color=BIOYM_COLORS["dark"],
                        thickness=1.5,
                        width=6,
                    ),
                    customdata=[[r["lo"], r["hi"], r["cv"]] for r in rows],
                    hovertemplate=(
                        "%{y}<br>median %{x:.3g}"
                        "<br>P2.5 %{customdata[0]:.3g} · P97.5 %{customdata[1]:.3g}"
                        "<br>CV %{customdata[2]:.1%}"
                        "<extra></extra>"
                    ),
                )
            )

            det_x, det_y = [], []
            for row in rows:
                value = _deterministic(row["flow_id"], element)
                if value is not None:
                    det_x.append(value * scale)
                    det_y.append(row["label"])
            if det_x:
                fig_widget.add_trace(
                    go.Scatter(
                        x=det_x,
                        y=det_y,
                        mode="markers",
                        name="Deterministic",
                        marker=dict(
                            symbol="diamond",
                            size=9,
                            color=BIOYM_COLORS["dark"],
                            line=dict(width=1, color="white"),
                        ),
                        hovertemplate="%{y}<br>deterministic %{x:.3g}<extra></extra>",
                    )
                )

            shown = len(rows)
            total = len({fid for fid, el in flow_columns if el == element})
            title = f"Flow Uncertainty ({element_label(element)})"
            if shown < total:
                which = "most uncertain" if rank_by == "cv" else "largest"
                title += f" — {shown} {which} of {total}"

            layout_config = get_publication_layout(
                size="large",
                show_grid=True,
                custom_title=title,
                x_title=y_label(element, rate=True),
                y_title="Flow",
            )
            apply_theme(layout_config)
            layout_config["xaxis"].pop("range", None)
            layout_config["yaxis"].pop("range", None)
            layout_config["yaxis"]["automargin"] = True
            layout_config["showlegend"] = True
            fig_widget.update_layout(**layout_config)
            add_mc_note(fig_widget, mc_results_df)

    element_dropdown.observe(update_plot, names="value")
    top_n_dropdown.observe(update_plot, names="value")
    rank_dropdown.observe(update_plot, names="value")

    export_btn = Button(
        description="Export PNG/SVG",
        button_style="success",
        icon="download",
        layout=Layout(width="160px"),
    )

    def _do_export(b):
        try:
            name = f"mc_flow_intervals_{element_dropdown.value}".replace(" ", "_")
            paths = export_figure(
                fig_widget,
                name,
                formats=["png", "svg"],
                quality="publication",
                size="large",
            )
            print(f"✅ Exported: {', '.join(paths)}")
        except Exception as e:
            print(f"❌ Export failed: {e}")

    export_btn.on_click(_do_export)

    update_plot()

    controls = HBox([element_dropdown, top_n_dropdown, rank_dropdown, export_btn], layout=Layout(flex_flow="row wrap"))
    display(VBox([controls, fig_widget]))
