# -*- coding: utf-8 -*-
"""
KPI Dashboard Module for BioDYM MFA.

This module contains functions to calculate, display, and export key
performance indicators (KPIs) for the MFA system.
"""

import pandas as pd
import numpy as np
import os

from utils import BOUNDARY_PROCESS_LOGICS, safe_sheet_name


def calculate_system_kpis(mfa_results, process_logic_map):
    """
    Calculates a set of system-level KPIs for all elements in the MFA results.

    Parameters
    ----------
    mfa_results : odym.MFAsystem
        The solved MFA system object.
    process_logic_map : dict
        A dictionary mapping Process_IDs to their logic.

    Returns
    -------
    pd.DataFrame
        A DataFrame containing the calculated KPIs for each year and element.
    """
    years = mfa_results.IndexTable.Classification["Time"].Items
    elements = mfa_results.Elements

    # Boundary processes are labeled "Input" and/or "Output".
    # In many ODYM systems, the environment (process 0) is labeled "Input"
    # and serves as both source and sink — flows FROM it are system inputs,
    # flows TO it are system outputs.
    boundary_processes = {
        pid for pid, logic in process_logic_map.items()
        if logic in BOUNDARY_PROCESS_LOGICS
    }

    all_kpi_data = []

    for element_idx, element_name in enumerate(elements):
        kpi_data_per_element = []
        for i, year in enumerate(years):
            # Total Input (flows FROM boundary processes into the system)
            total_input = sum(
                f.Values[i, element_idx]
                for f in mfa_results.FlowDict.values()
                if f.P_Start in boundary_processes
            )

            # Total Output (flows TO boundary processes from the system)
            total_output = sum(
                f.Values[i, element_idx]
                for f in mfa_results.FlowDict.values()
                if f.P_End in boundary_processes
            )

            # Net Stock Change (exclude boundary process stocks to avoid
            # double-counting — their dS reflects input/output already measured)
            net_stock_change = sum(
                s.Values[i, element_idx]
                for s in mfa_results.StockDict.values()
                if s.Name.startswith("dS_")
                and int(s.Name.split("_")[1]) not in boundary_processes
            )

            # Mass Balance Error
            balance_error = total_input - total_output - net_stock_change

            # Critical Deviation (%)
            critical_deviation = (
                (balance_error / total_input * 100) if total_input != 0 else 0
            )

            kpi_data_per_element.append(
                {
                    "Year": year,
                    "Element": element_name,
                    "Total Input": total_input,
                    "Total Output": total_output,
                    "Net Stock Change": net_stock_change,
                    "Mass Balance Error": balance_error,
                    "Critical Deviation (%)": critical_deviation,
                }
            )
        all_kpi_data.extend(kpi_data_per_element)

    return pd.DataFrame(all_kpi_data)


def calculate_system_overview(mfa_results, process_logic_map, kpi_df):
    """
    Calculates system-wide overview KPIs including cumulative totals.

    Parameters
    ----------
    mfa_results : odym.MFAsystem
        The solved MFA system object.
    process_logic_map : dict
        A dictionary mapping Process_IDs to their logic.
    kpi_df : pd.DataFrame
        The detailed KPI dataframe from calculate_system_kpis.

    Returns
    -------
    pd.DataFrame
        System overview with cumulative and aggregate metrics.
    """
    years = mfa_results.IndexTable.Classification["Time"].Items
    elements = mfa_results.Elements
    unit = mfa_results.Unit or "Mg"

    # Boundary processes are labeled "Input"/"Output" (see calculate_system_kpis).
    # Their stock reflects net cumulative input/output already captured by
    # Total_Input/Total_Output above, so summing it into the system-wide stock
    # metrics below would double-count it and can cancel out the real
    # (non-boundary) process stocks that the residence-time calc cares about.
    boundary_processes = {
        pid for pid, logic in process_logic_map.items()
        if logic in BOUNDARY_PROCESS_LOGICS
    }

    overview_data = []

    for element_idx, element_name in enumerate(elements):
        element_kpis = kpi_df[kpi_df["Element"] == element_name]

        # Basic temporal metrics
        first_year = element_kpis.iloc[0]
        last_year = element_kpis.iloc[-1]

        # Cumulative totals over entire time period
        cumulative_input = element_kpis["Total Input"].sum()
        cumulative_output = element_kpis["Total Output"].sum()
        cumulative_stock_change = element_kpis["Net Stock Change"].sum()

        # Calculate throughput (sum of all flows over all years)
        all_flows = np.array(
            [f.Values[:, element_idx] for f in mfa_results.FlowDict.values()]
        )
        cumulative_throughput = all_flows.sum()  # Total material handled
        throughput_first = all_flows[:, 0].sum()
        throughput_last = all_flows[:, -1].sum()
        throughput_avg = all_flows.mean(axis=1).sum()
        throughput_peak = all_flows.sum(axis=0).max()
        throughput_peak_year = years[all_flows.sum(axis=0).argmax()]

        # Calculate stock metrics (excluding boundary-process stocks, see above)
        stock_keys = [
            k
            for k in mfa_results.StockDict.keys()
            if k.startswith("S_")
            and int(k.split("_")[1]) not in boundary_processes
        ]
        if stock_keys:
            all_stocks = np.array(
                [mfa_results.StockDict[k].Values[:, element_idx] for k in stock_keys]
            )
            total_stocks = all_stocks.sum(axis=0)

            current_stock = total_stocks[-1]
            peak_stock = total_stocks.max()
            peak_stock_year = years[total_stocks.argmax()]
            avg_stock = total_stocks.mean()

            # Residence time = Average Stock / Average Annual Throughput
            avg_annual_throughput = throughput_avg if throughput_avg > 0 else 1
            residence_time = (
                avg_stock / avg_annual_throughput if avg_annual_throughput > 0 else 0
            )
        else:
            current_stock = 0
            peak_stock = 0
            peak_stock_year = years[0]
            avg_stock = 0
            residence_time = 0

        # Growth rates
        input_growth = (
            (
                (last_year["Total Input"] - first_year["Total Input"])
                / first_year["Total Input"]
                * 100
            )
            if first_year["Total Input"] > 0
            else 0
        )
        output_growth = (
            (
                (last_year["Total Output"] - first_year["Total Output"])
                / first_year["Total Output"]
                * 100
            )
            if first_year["Total Output"] > 0
            else 0
        )
        throughput_growth = (
            ((throughput_last - throughput_first) / throughput_first * 100)
            if throughput_first > 0
            else 0
        )

        overview_data.append(
            {
                "Element": element_name,
                "Unit": unit,
                # Cumulative totals over the entire simulation period
                "Total_Material_Handled": cumulative_throughput,
                "Total_Input": cumulative_input,
                "Total_Output": cumulative_output,
                "Net_Stock_Accumulation": cumulative_stock_change,
                # Annual rates, first vs. last simulated year (unit/a)
                "Year_First": first_year["Year"],
                "Input_First": first_year["Total Input"],
                "Output_First": first_year["Total Output"],
                "Throughput_First": throughput_first,
                "Year_Last": last_year["Year"],
                "Input_Last": last_year["Total Input"],
                "Output_Last": last_year["Total Output"],
                "Throughput_Last": throughput_last,
                # Peaks across the simulation (unit/a for throughput, unit for stock)
                "Throughput_Peak": throughput_peak,
                "Throughput_Peak_Year": throughput_peak_year,
                "Stock_Peak": peak_stock,
                "Stock_Peak_Year": peak_stock_year,
                # Simulation-period averages
                "Throughput_Average": throughput_avg,
                "Stock_Average": avg_stock,
                "Residence_Time_Years": residence_time,
                # Growth first -> last year (%)
                "Input_Growth_Percent": input_growth,
                "Output_Growth_Percent": output_growth,
                "Throughput_Growth_Percent": throughput_growth,
                # Current (end-of-period) system stock
                "Current_Stock": current_stock,
            }
        )

    return pd.DataFrame(overview_data)


def calculate_stock_analysis(mfa_results):
    """
    Calculates detailed stock analysis for each process and element.

    Returns
    -------
    pd.DataFrame
        Stock analysis with per-process metrics.
    """
    years = mfa_results.IndexTable.Classification["Time"].Items
    elements = mfa_results.Elements
    unit = mfa_results.Unit or "Mg"

    stock_data = []

    for stock_key in mfa_results.StockDict.keys():
        if not stock_key.startswith("S_"):
            continue

        process_id = int(stock_key.split("_")[1])
        process_name = next(
            (p.Name for p in mfa_results.ProcessList if p.ID == process_id),
            f"Process_{process_id}",
        )

        stock_obj = mfa_results.StockDict[stock_key]
        ds_obj = mfa_results.StockDict.get(f"dS_{process_id}")

        for element_idx, element_name in enumerate(elements):
            stock_ts = stock_obj.Values[:, element_idx]

            if stock_ts.max() < 1e-6:  # Skip if essentially zero
                continue

            # Stocks are year-end values (ODYM), so stock_ts[0] already holds the
            # first year's net addition. The opening stock (= the defined initial
            # stock, 0 without one) is that value minus the first year's change.
            end_first_year = stock_ts[0]
            initial_stock = (
                end_first_year - ds_obj.Values[0, element_idx]
                if ds_obj is not None else end_first_year
            )
            final_stock = stock_ts[-1]
            peak_stock = stock_ts.max()
            peak_year = years[stock_ts.argmax()]
            avg_stock = stock_ts.mean()

            # Calculate average inflow for residence time
            inflows = [
                f.Values[:, element_idx]
                for f in mfa_results.FlowDict.values()
                if f.P_End == process_id
            ]
            avg_inflow = sum(inflows).mean() if inflows else 0
            residence_time = avg_stock / avg_inflow if avg_inflow > 1e-6 else 0

            stock_data.append(
                {
                    "Process_ID": process_id,
                    "Process_Name": process_name,
                    "Element": element_name,
                    "Initial_Stock": initial_stock,
                    "First_Year_End_Stock": end_first_year,
                    "Final_Stock": final_stock,
                    # Change over the whole horizon (= the ΔS of the figures).
                    "Net_Stock_Change": final_stock - initial_stock,
                    "Peak_Stock": peak_stock,
                    "Peak_Year": peak_year,
                    "Average_Stock": avg_stock,
                    "Residence_Time_Years": residence_time,
                    "Unit": unit,
                }
            )

    return pd.DataFrame(stock_data)


def _net_stock_changes(mfa_results, element_name):
    """{process_id: final stock - opening stock} for one constituent.

    The opening stock is the end of the first year minus that year's change
    (dS_<id>), as in `calculate_stock_analysis`.
    """
    elements = list(mfa_results.Elements)
    if element_name not in elements:
        return {}
    e = elements.index(element_name)
    out = {}
    for key, stock in mfa_results.StockDict.items():
        if not key.startswith("S_"):
            continue
        pid = int(key.split("_")[1])
        values = stock.Values[:, e]
        ds = mfa_results.StockDict.get(f"dS_{pid}")
        opening = values[0] - ds.Values[0, e] if ds is not None else values[0]
        out[pid] = float(values[-1] - opening)
    return out


def calculate_scenario_stock_changes(baseline_results, scenario_results, element_name):
    """Net stock change per process (rows) and scenario (columns), one constituent.

    The first value column is the baseline, then one column per scenario in
    the order of ``scenario_results``. A process is listed when any of these
    runs changes its stock by more than 1e-6. No difference to a reference and
    no sum: a reference scenario is a choice of the study, and a sum over
    processes would include the boundary stocks with the opposite sign.
    """
    scenario_results = scenario_results or {}
    base = "Baseline" if "Baseline" not in scenario_results else "Baseline (no scenario)"
    runs = {base: baseline_results, **scenario_results}
    changes = {name: _net_stock_changes(res, element_name) for name, res in runs.items()}
    names = {p.ID: p.Name for p in baseline_results.ProcessList}
    pids = sorted({pid for c in changes.values() for pid in c})
    rows = []
    for pid in pids:
        values = {name: changes[name].get(pid, np.nan) for name in runs}
        if all(np.isnan(v) or abs(v) <= 1e-6 for v in values.values()):
            continue
        rows.append({"Process_ID": pid, "Process_Name": names.get(pid, f"Process_{pid}"),
                     "Element": element_name, **values})
    return pd.DataFrame(rows)


def generate_kpi_dashboard(mfa_results, process_logic_map, output_path):
    """
    Calculates KPIs for all elements, displays a summary, and exports to Excel.

    Enhanced version with:
    - System overview with cumulative totals
    - Stock analysis by process
    - Multi-sheet Excel export
    - Improved console output

    Parameters
    ----------
    mfa_results : odym.MFAsystem
        The solved MFA system object.
    process_logic_map : dict
        A dictionary mapping Process_IDs to their logic.
    output_path : str
        Path to save the output Excel file.
    """
    kpi_df = calculate_system_kpis(mfa_results, process_logic_map)
    if kpi_df.empty:
        return

    unit = mfa_results.Unit or "Mg"

    print("\n" + "=" * 70)
    print("📊 BIODYM KPI DASHBOARD - COMPREHENSIVE SYSTEM OVERVIEW")
    print("=" * 70)

    # Calculate enhanced KPIs
    overview_df = calculate_system_overview(mfa_results, process_logic_map, kpi_df)
    stock_analysis_df = calculate_stock_analysis(mfa_results)

    # Display enhanced console output
    for element_name in mfa_results.Elements:
        element_kpis = kpi_df[kpi_df["Element"] == element_name]
        element_overview = overview_df[overview_df["Element"] == element_name]

        if element_kpis.empty:
            continue

        print(f"\n{'=' * 70}")
        print(f"🌍 ELEMENT: {element_name.upper()}")
        print(f"{'=' * 70}")

        # One wide row per element now — no more Metric_Category filtering.
        row = element_overview.iloc[0]

        print(
            f"\n📦 CUMULATIVE TOTALS (Entire Period: {element_kpis['Year'].iloc[0]}-{element_kpis['Year'].iloc[-1]})"
        )
        print(
            f"  ┌─ Total Material Handled:    {row['Total_Material_Handled']:>15,.0f} {unit}"
        )
        print(
            f"  ├─ Total Input (from system): {row['Total_Input']:>15,.0f} {unit}"
        )
        print(
            f"  ├─ Total Output (to system):  {row['Total_Output']:>15,.0f} {unit}"
        )
        print(
            f"  └─ Net Stock Accumulation:    {row['Net_Stock_Accumulation']:>15,.0f} {unit}"
        )

        print("\n📊 ANNUAL RATES")
        print(
            f"  First Year ({int(row['Year_First'])}):  Input={row['Input_First']:>10,.0f}  Output={row['Output_First']:>10,.0f}  Throughput={row['Throughput_First']:>10,.0f} {unit}/a"
        )
        print(
            f"  Last Year  ({int(row['Year_Last'])}):  Input={row['Input_Last']:>10,.0f}  Output={row['Output_Last']:>10,.0f}  Throughput={row['Throughput_Last']:>10,.0f} {unit}/a"
        )

        print("\n📈 PEAK VALUES")
        print(
            f"  ┌─ Peak Throughput: {row['Throughput_Peak']:>15,.0f} {unit}/a (Year {int(row['Throughput_Peak_Year'])})"
        )
        print(
            f"  └─ Peak Stock:      {row['Stock_Peak']:>15,.0f} {unit}   (Year {int(row['Stock_Peak_Year'])})"
        )

        print("\n📉 AVERAGES")
        print(
            f"  ┌─ Average Annual Throughput: {row['Throughput_Average']:>15,.0f} {unit}/a"
        )
        print(
            f"  ├─ Average Stock Level:       {row['Stock_Average']:>15,.0f} {unit}"
        )
        print(
            f"  └─ Average Residence Time:    {row['Residence_Time_Years']:>15,.1f} years"
        )

        print("\n📈 GROWTH RATES (First → Last Year)")
        print(f"  ┌─ Input Growth:      {row['Input_Growth_Percent']:>8,.1f}%")
        print(f"  ├─ Output Growth:     {row['Output_Growth_Percent']:>8,.1f}%")
        print(
            f"  └─ Throughput Growth: {row['Throughput_Growth_Percent']:>8,.1f}%"
        )

        print("\n📦 CURRENT STOCK (End of Period)")
        print(f"  └─ Total Stock: {row['Current_Stock']:>15,.0f} {unit}")

    # Display stock analysis summary
    if not stock_analysis_df.empty:
        print(f"\n{'=' * 70}")
        print("📦 STOCK ANALYSIS BY PROCESS")
        print(f"{'=' * 70}")
        for element_name in mfa_results.Elements:
            element_stocks = stock_analysis_df[
                stock_analysis_df["Element"] == element_name
            ]
            if element_stocks.empty:
                continue
            print(f"\n🧪 Element: {element_name.upper()}")
            for _, row in element_stocks.iterrows():
                print(f"  Process: {row['Process_Name']}")
                print(f"    ├─ Initial:  {row['Initial_Stock']:>12,.0f} {unit}")
                print(f"    ├─ Final:    {row['Final_Stock']:>12,.0f} {unit}")
                print(
                    f"    ├─ Peak:     {row['Peak_Stock']:>12,.0f} {unit} (Year {int(row['Peak_Year'])})"
                )
                print(f"    ├─ Average:  {row['Average_Stock']:>12,.0f} {unit}")
                print(f"    └─ Res.Time: {row['Residence_Time_Years']:>12,.1f} years")

    # --- Export to Excel (Multi-sheet) ---
    try:
        output_dir = os.path.dirname(output_path)
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir)

        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            # Sheet 1: System Overview (NEW!)
            overview_df.to_excel(writer, sheet_name="System_Overview", index=False)

            # Sheet 2: Stock Analysis (NEW!)
            if not stock_analysis_df.empty:
                stock_analysis_df.to_excel(
                    writer, sheet_name="Stock_Analysis", index=False
                )

            # Sheet 3: Timeseries - All Elements (original detailed data)
            kpi_df.to_excel(writer, sheet_name="Timeseries_All_Elements", index=False)

            # Sheet 4-7: Element-specific timeseries (NEW!)
            _used_kpi_sheets: set = set(writer.sheets)
            for element_name in mfa_results.Elements:
                element_data = kpi_df[kpi_df["Element"] == element_name].copy()
                if not element_data.empty:
                    sheet_name = safe_sheet_name(
                        f"Timeseries_{element_name}", _used_kpi_sheets
                    )
                    element_data.to_excel(writer, sheet_name=sheet_name, index=False)

        print(f"\n{'=' * 70}")
        print("✅ KPI DASHBOARD EXPORTED SUCCESSFULLY")
        print(f"{'=' * 70}")
        print(f"📁 Location: {output_path}")
        print("📊 Sheets created:")
        print("   1. System_Overview      - Cumulative totals & key metrics")
        print("   2. Stock_Analysis       - Per-process stock details")
        print("   3. Timeseries_All_Elements - Year-by-year all elements")
        for i, element_name in enumerate(mfa_results.Elements, start=4):
            print(
                f"   {i}. Timeseries_{element_name:<10} - Year-by-year {element_name}"
            )
        print(f"{'=' * 70}")

    except Exception as e:
        print(f"\n⚠️ Could not export KPI data: {e}")
        import traceback

        traceback.print_exc()


# ==============================================================================
# DISPLAY FORMATTING (dashboard tables; the Excel export keeps raw numbers)
# ==============================================================================

# Columns that are not masses: never scaled to the display unit.
_NON_MASS_COLUMNS = {"Year", "Process_ID", "Process_Name", "Element", "Unit"}


def _is_year_column(name) -> bool:
    n = str(name)
    return n == "Year" or n.endswith("_Year") or n.startswith("Year_")


def _is_integer_column(name) -> bool:
    """Years and IDs: shown without decimals or thousands separators."""
    return _is_year_column(name) or str(name).endswith("_ID")


# Below this magnitude a value is floating-point residue (a stock decayed to
# 1e-60, say), shown as 0. Mass-balance errors of 1e-13 stay visible.
_RESIDUE = 1e-15


def _is_mass_column(name) -> bool:
    n = str(name)
    return not (
        n in _NON_MASS_COLUMNS or _is_year_column(n)
        or "Percent" in n or "(%)" in n or "Years" in n
    )


def _format_value(v, decimals="auto"):
    """One cell: thousands separators, sensible precision, exact zero as 0."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    if not isinstance(v, (int, float, np.integer, np.floating)):
        return str(v)
    a = abs(float(v))
    if a < _RESIDUE:
        return "0"
    if decimals != "auto":
        return f"{v:,.{int(decimals)}f}"
    if a < 0.01:
        return f"{v:.2e}"
    if a < 1:
        return f"{v:.3f}"
    return f"{v:,.2f}"


def kpi_table_style(df, decimals="auto", scale=1.0, unit=None, caption=None):
    """Styler for a KPI table as shown in the dashboard.

    Mass columns are multiplied by ``scale`` (the plots' display unit, from
    ``plotting.get_mass_display()``) and a ``Unit`` column is relabelled to
    ``unit``; years and IDs stay integers. ``decimals`` is ``"auto"``
    (thousands separators, two decimals from 1 upward, three below 1,
    scientific below 0.01) or a fixed number of decimals; values below 1e-15
    (floating-point residue) are shown as 0 either way. "Element" columns are
    headed "Constituent", as in the rest of the interface.
    """
    shown = df.copy()
    numeric = [c for c in shown.columns if pd.api.types.is_numeric_dtype(shown[c])]
    mass_cols = [c for c in numeric if _is_mass_column(c)]
    if scale != 1.0 and mass_cols:
        shown[mass_cols] = shown[mass_cols] * scale
    if unit and "Unit" in shown.columns:
        shown["Unit"] = unit
    fmt = {c: (lambda v, d=decimals: _format_value(v, d))
           for c in numeric if not _is_integer_column(c)}
    fmt.update({c: "{:.0f}" for c in numeric if _is_integer_column(c)})
    styler = shown.style.format(fmt).hide(axis="index")
    styler = styler.relabel_index(
        ["Constituent" if c == "Element" else c for c in shown.columns], axis="columns")
    if caption:
        styler = styler.set_caption(caption + (f" [{unit}]" if unit else ""))
    return styler
