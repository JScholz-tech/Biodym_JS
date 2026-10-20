# -*- coding: utf-8 -*-
"""
Utility functions for the BioDYM MFA Model.

This file contains helper functions for data processing, parameter sampling,
and result export functionality.
"""

import numpy as np
import pandas as pd
import os
import re
import shutil
import tempfile
from datetime import datetime
from scipy.special import ndtr, ndtri
from scipy.stats import truncnorm
from pathlib import Path


def create_temp_excel_copy(excel_path, silent=False):
    """Create a temporary copy of an Excel file to avoid file locking issues.

    When Python reads an Excel file, it can create file locks that conflict
    with Excel when the user tries to save the original file. This function
    creates a temporary copy that Python can safely read without locking the original.

    Parameters
    ----------
    excel_path : str or Path
        Path to the original Excel file
    silent : bool, optional
        If True, suppresses print messages. Default is False.

    Returns
    -------
    str
        Path to the temporary copy of the Excel file

    Notes
    -----
    The temporary file will be automatically cleaned up when Python exits.
    The original file remains unlocked and can be edited/saved freely.

    Examples
    --------
    >>> temp_path = create_temp_excel_copy("my_analysis.xlsx")
    >>> df = pd.read_excel(temp_path)  # Reads from temp copy
    # Original file can be edited/saved in Excel without conflicts
    """
    excel_path = Path(excel_path)

    # Create a temporary file with the same extension
    suffix = excel_path.suffix  # .xlsx or .xlsm
    temp_fd, temp_path = tempfile.mkstemp(suffix=suffix, prefix="BioDYM_temp_")

    # Close the file descriptor (we just need the path)
    os.close(temp_fd)

    # Copy the Excel file to the temp location
    shutil.copy2(excel_path, temp_path)

    return temp_path


def safe_read_excel(excel_path, **kwargs):
    """Read Excel file from a temporary copy to avoid file locking issues.

    This is a drop-in replacement for pd.read_excel() that automatically
    creates a temporary copy of the Excel file before reading. This prevents
    file locking conflicts when the user tries to edit/save the original file.

    Parameters
    ----------
    excel_path : str or Path
        Path to the Excel file to read
    **kwargs
        All other arguments are passed directly to pd.read_excel()

    Returns
    -------
    DataFrame or dict of DataFrames
        Same return type as pd.read_excel()

    Examples
    --------
    >>> df = safe_read_excel("data.xlsx", sheet_name="Sheet1")
    >>> all_sheets = safe_read_excel("data.xlsx", sheet_name=None)
    """
    excel_path = Path(excel_path)

    # Create temp copy (show message on first call)
    temp_path = create_temp_excel_copy(excel_path, silent=False)

    # Read from temp copy
    try:
        result = pd.read_excel(temp_path, **kwargs)
        return result
    finally:
        # Clean up temp file immediately after reading
        try:
            os.unlink(temp_path)
            print(f"   🗑️  Temp file cleaned up: {temp_path}")
        except Exception as e:
            print(f"   ⚠️  Could not delete temp file (will be auto-cleaned): {e}")
            pass  # Temp file will be cleaned up on exit anyway


def sample_parameters(uncertainty_params, rng=None):
    """
    Samples parameter values from their defined uncertainty distributions.

    This function iterates through a dictionary of parameter definitions,
    each specifying a distribution type (e.g., normal, uniform, triangular,
    lognormal) and its associated parameters (mean, std, min, max, mode).
    It generates a random sample for each parameter based on its distribution.
    Bounds (min/max) are applied if specified.

    Parameters
    ----------
    rng : numpy.random.Generator, optional
        Random number generator to draw from. Pass a seeded generator
        (``np.random.default_rng(seed)``) for reproducible sampling; when
        omitted, a fresh unseeded generator is used (non-reproducible).
    uncertainty_params : dict
        A dictionary where keys are parameter names (str) and values are
        dictionaries defining the uncertainty distribution for each parameter.
        Each parameter definition dictionary should contain:
        - 'distribution' (str): Type of distribution ('normal', 'uniform',
          'triangular', 'lognormal').
        - 'mean' (float, optional): Mean for normal; for lognormal, mu of ln(x)
          (log space, median = exp(mu)).
        - 'std' (float, optional): Standard deviation for normal; for lognormal,
          sigma of ln(x).
        - 'min' (float, optional): Minimum value for uniform/triangular distributions
          and lower bound for all distributions.
        - 'max' (float, optional): Maximum value for uniform/triangular distributions
          and upper bound for all distributions.
        - 'mode' (float, optional): Mode for triangular distribution.

    Returns
    -------
    dict
        A dictionary with parameter names as keys and their corresponding
        sampled float values.

    Raises
    ------
    ValueError
        If an unknown distribution type is encountered.

    Examples
    --------
    >>> params = {
    ...     "param_a": {"distribution": "normal", "mean": 10, "std": 2, "min": 0},
    ...     "param_b": {"distribution": "uniform", "min": 5, "max": 15}
    ... }
    >>> sampled = sample_parameters(params)
    >>> isinstance(sampled["param_a"], float)
    True
    >>> 0 <= sampled["param_a"]
    True
    >>> 5 <= sampled["param_b"] <= 15
    True
    """
    sampled_values = {}
    if rng is None:
        rng = np.random.default_rng()

    for param_name, param_def in uncertainty_params.items():
        distribution = param_def.get("distribution", "normal")
        mean = param_def.get("mean", 0)
        std = param_def.get("std", 1)
        min_val = param_def.get("min", None)
        max_val = param_def.get("max", None)

        if distribution == "normal":
            if std == 0:
                # A zero-width normal is a constant draw, not a distribution —
                # truncnorm's bound formula divides by std and rng.normal
                # rejects std<0, both wrong for the structural-zero case.
                value = mean
            elif min_val is not None or max_val is not None:
                # Proper truncated normal — smooth distribution within bounds
                a = (min_val - mean) / std if min_val is not None else -np.inf
                b = (max_val - mean) / std if max_val is not None else np.inf
                value = truncnorm.rvs(a, b, loc=mean, scale=std, random_state=rng)
            else:
                value = rng.normal(mean, std)
        elif distribution == "uniform":
            value = rng.uniform(min_val, max_val)
        elif distribution == "triangular":
            mode = param_def.get("mode", (min_val + max_val) / 2)
            value = rng.triangular(min_val, mode, max_val)
        elif distribution == "lognormal":
            # 'mean'/'std' are mu and sigma of ln(x) (log space): the median of
            # the draw is exp(mu). Bounds TRUNCATE, like the normal: x is the
            # exp of a normal truncated in log space, sampled by inverse CDF
            # with exactly one uniform per draw (paired-safe, no rejection).
            # Clipping instead put the tail mass on the bounds (up to 29.5 %
            # of the draws of one Wood_BB_STAN TC sat exactly at 1.0).
            lo = min_val if min_val is not None and min_val > 0 else None
            hi = max_val
            if lo is None and hi is None:
                value = rng.lognormal(mean, std)
            else:
                lo_c = lo if lo is not None else 0.0
                hi_c = hi if hi is not None else np.inf
                f_lo = ndtr((np.log(lo) - mean) / std) if lo is not None and std > 0 else 0.0
                f_hi = (
                    ndtr((np.log(hi) - mean) / std) if hi is not None and hi > 0 and std > 0
                    else (0.0 if hi is not None and hi <= 0 else 1.0)
                )
                if std <= 0 or f_hi - f_lo <= 0:
                    # Zero width, or no probability mass between the bounds
                    # (a misspecified row): the median, moved into the bounds.
                    value = float(np.clip(np.exp(mean), lo_c, hi_c))
                else:
                    u = rng.uniform(f_lo, f_hi)
                    # Clip only guards round-off at the bounds.
                    value = float(np.clip(np.exp(mean + std * ndtri(u)), lo_c, hi_c))
        else:
            raise ValueError(f"Unknown distribution type: {distribution}")

        sampled_values[param_name] = value

    return sampled_values


#: Process logics that act as the system boundary — flows FROM them are system
#: inputs, flows TO them are system outputs, and they are excluded from
#: per-process mass-balance checks. ``Input_Substitution`` belongs here: it is a
#: drop-in variant of ``Input`` (see systemdefiner.models.config_schema), so a
#: boundary test that only looks for "Input"/"Output" silently reports zero
#: system input for every study that uses it — which makes every
#: input-normalised KPI and every relative mass-balance error meaningless.
BOUNDARY_PROCESS_LOGICS = ("Input", "Output", "Input_Substitution")


def safe_sheet_name(name, used_names=None):
    """Return an Excel-safe worksheet name.

    Excel limits worksheet names to 31 characters and forbids the characters
    ``[]:*?/\\``. Names derived from user data (e.g. element or scenario names)
    can violate these rules and make ``xlsxwriter`` raise ``InvalidWorksheetName``.
    This truncates to 31 chars, replaces invalid characters, and (when a
    ``used_names`` set is supplied) de-duplicates so collisions can't occur.

    Parameters
    ----------
    name : str
        Desired sheet name.
    used_names : set, optional
        Set of already-used sheet names; updated in place when provided.

    Returns
    -------
    str
        A valid, unique-within-``used_names`` worksheet name.
    """
    safe = re.sub(r"[\[\]:*?/\\]", "_", str(name)).strip() or "Sheet"
    safe = safe[:31]
    if used_names is not None:
        base, i = safe, 1
        while safe in used_names:
            suffix = f"_{i}"
            safe = base[: 31 - len(suffix)] + suffix
            i += 1
        used_names.add(safe)
    return safe


def export_results_to_excel(
    mfa_system_results, output_path, input_file_path="Not specified"
):
    """
    Exports MFA system results to a professionally formatted Excel file.

    This function takes the solved MFA system results and exports them into
    an Excel file with multiple sheets for clarity and ease of analysis.
    It includes metadata, long-format data for programmatic use, and wide-format
    (crosstab) data for direct Excel analysis.

    Parameters
    ----------
    mfa_system_results : odym.MFAsystem
        The solved MFA system object containing flow and stock results.
    output_path : str
        The absolute or relative path where the Excel file should be saved.
    input_file_path : str, optional
        The path of the input file used for the analysis. Defaults to "Not specified".

    Returns
    -------
    None

    Notes
    -----
    The Excel file will contain the following sheets:
    - 'Export_Info': Metadata about the export, including input file, date,
      time range, elements, and counts of processes, flows, and stocks.
    - 'Flows_long': All flow data in a long (tidy) format, suitable for further
      data processing.
    - 'Stocks_long': All stock data in a long (tidy) format.
    - 'Flows_wide_<element>': For each element, a crosstab of flows (rows) by years (columns).
    - 'Stocks_wide_<element>': For each element, a crosstab of stocks (rows) by years (columns).

    Automatic column width adjustment and bold headers are applied for readability.
    If `mfa_system_results` is None, the export is skipped with a message.
    """
    if mfa_system_results is None:
        print("Export skipped: No results to export.")
        return

    print(f"--> Exporting results to '{output_path}'...")

    try:
        time_index = mfa_system_results.IndexTable.Classification["Time"].Items
        elements = mfa_system_results.Elements
    except AttributeError as e:
        print(f"Export skipped: Error: {e}")
        return

    with pd.ExcelWriter(output_path, engine="xlsxwriter") as writer:
        workbook = writer.book
        header_format = workbook.add_format(
            {"bold": True, "bottom": 2, "bg_color": "#F0F0F0"}
        )

        # --- 1. Export Info Sheet ---
        meta_df = pd.DataFrame(
            [
                ["Input File", input_file_path],
                ["Export Date", datetime.now().strftime("%Y-%m-%d %H:%M:%S")],
                ["Time Range", f"{time_index[0]} - {time_index[-1]}"],
                ["Elements", ", ".join(elements)],
                ["Total Processes", len(mfa_system_results.ProcessList)],
                ["Total Flows", len(mfa_system_results.FlowDict)],
                [
                    "Total Stocks",
                    len(
                        [s for s in mfa_system_results.StockDict if s.startswith("S_")]
                    ),
                ],
            ],
            columns=["Attribute", "Value"],
        )
        meta_df.to_excel(writer, sheet_name="Export_Info", index=False)
        worksheet = writer.sheets["Export_Info"]
        worksheet.set_column("A:A", 20)  # Set width for Attribute column
        worksheet.set_column("B:B", 80)  # Set width for Value column

        # --- 2. Long-Format Data (for programmatic use) ---
        flow_data_rows = []
        for name, flow_obj in mfa_system_results.FlowDict.items():
            for year_idx, year in enumerate(time_index):
                row = {"Flow": name, "Year": year}
                for elem_idx, element in enumerate(elements):
                    row[element] = flow_obj.Values[year_idx, elem_idx]
                flow_data_rows.append(row)
        flow_df_long = pd.DataFrame(flow_data_rows)
        flow_df_long.to_excel(writer, sheet_name="Flows_long", index=False)
        worksheet = writer.sheets["Flows_long"]
        for col_num, value in enumerate(flow_df_long.columns.values):
            worksheet.write(0, col_num, value, header_format)
            worksheet.set_column(col_num, col_num, len(value) + 2)

        stock_data_rows = []
        for name, stock_obj in mfa_system_results.StockDict.items():
            for year_idx, year in enumerate(time_index):
                row = {"Stock": name, "Year": year}
                for elem_idx, element in enumerate(elements):
                    row[element] = stock_obj.Values[year_idx, elem_idx]
                stock_data_rows.append(row)
        stock_df_long = pd.DataFrame(stock_data_rows)
        stock_df_long.to_excel(writer, sheet_name="Stocks_long", index=False)
        worksheet = writer.sheets["Stocks_long"]
        for col_num, value in enumerate(stock_df_long.columns.values):
            worksheet.write(0, col_num, value, header_format)
            worksheet.set_column(col_num, col_num, len(value) + 2)

        # --- 3. Wide-Format Data (for easy analysis in Excel) ---
        _used_sheets: set = set(writer.sheets)
        for element in elements:
            # Flows Wide
            if not flow_df_long.empty and element in flow_df_long.columns:
                flow_df_wide = flow_df_long.pivot_table(
                    index="Flow", columns="Year", values=element
                )
                sheet_name = safe_sheet_name(f"Flows_wide_{element}", _used_sheets)
                flow_df_wide.to_excel(writer, sheet_name=sheet_name)
                worksheet = writer.sheets[sheet_name]
                worksheet.write(0, 0, "Flow", header_format)
                for col_num, value in enumerate(flow_df_wide.columns.values):
                    worksheet.write(0, col_num + 1, value, header_format)
                worksheet.set_column(0, 0, 30)  # Width for flow names

            # Stocks Wide
            if not stock_df_long.empty and element in stock_df_long.columns:
                stock_df_wide = stock_df_long.pivot_table(
                    index="Stock", columns="Year", values=element
                )
                sheet_name = safe_sheet_name(f"Stocks_wide_{element}", _used_sheets)
                stock_df_wide.to_excel(writer, sheet_name=sheet_name)
                worksheet = writer.sheets[sheet_name]
                worksheet.write(0, 0, "Stock", header_format)
                for col_num, value in enumerate(stock_df_wide.columns.values):
                    worksheet.write(0, col_num + 1, value, header_format)
                worksheet.set_column(0, 0, 30)  # Width for stock names

    print(f"✅ Results successfully exported to {output_path}")


def validate_configuration(config):
    """
    Validates the provided analysis configuration object and collects validation messages.

    This function performs a series of checks on the configuration object,
    including file path existence, time range validity, element definitions,
    Monte Carlo settings, and output directory status. It returns a boolean
    indicating overall validity and a list of messages detailing each check's result.

    Parameters
    ----------
    config : object
        The configuration object (e.g., an instance of the `Config` class)
        to be validated.

    Returns
    -------
    tuple
        A tuple containing:
        - is_valid (bool): True if the configuration passes all critical validations,
          False otherwise.
        - messages (list of str): A list of strings, each representing a validation
          message (e.g., "✅ Input file found", "❌ Missing start_year").

    Notes
    -----
    Warnings (e.g., for large time ranges or low Monte Carlo iterations) are
    included in the messages but do not necessarily make the configuration invalid.
    """
    messages = []
    is_valid = True

    # Check file paths
    if not hasattr(config, "excel_file_path"):
        messages.append("❌ Missing excel_file_path in configuration")
        is_valid = False
    elif not os.path.exists(config.excel_file_path):
        messages.append(f"❌ Input file not found: {config.excel_file_path}")
        is_valid = False
    else:
        messages.append(f"✅ Input file found: {config.excel_file_path}")

    # Check time range
    if hasattr(config, "start_year") and hasattr(config, "end_year"):
        if config.start_year >= config.end_year:
            messages.append("❌ start_year must be less than end_year")
            is_valid = False
        elif config.end_year - config.start_year > 100:
            messages.append(
                "⚠️  Large time range detected (>100 years). This may take a long time to calculate."
            )
        else:
            messages.append(f"✅ Time range: {config.start_year} - {config.end_year}")
    else:
        messages.append("❌ Missing start_year or end_year in configuration")
        is_valid = False

    # Check elements
    if hasattr(config, "elements") and config.elements:
        messages.append(f"✅ Elements: {', '.join(config.elements)}")
    else:
        messages.append("❌ No elements defined in configuration")
        is_valid = False

    # Check Monte Carlo settings
    if hasattr(config, "run_monte_carlo") and config.run_monte_carlo:
        if hasattr(config, "mc_iterations"):
            if config.mc_iterations < 10:
                messages.append(
                    "⚠️  Low number of Monte Carlo iterations (<10). Results may be unreliable."
                )
            elif config.mc_iterations > 1000:
                messages.append(
                    "⚠️  High number of Monte Carlo iterations (>1000). This may take a very long time."
                )
            else:
                messages.append(f"✅ Monte Carlo iterations: {config.mc_iterations}")
        else:
            messages.append("❌ Monte Carlo enabled but mc_iterations not set")
            is_valid = False

    # Check model components
    if hasattr(config, "RUN_DSM_CALCULATION"):
        messages.append(
            f"✅ DSM calculation: {'Enabled' if config.RUN_DSM_CALCULATION else 'Disabled'}"
        )
    if hasattr(config, "RUN_FOMP_CALCULATION"):
        messages.append(
            f"✅ FOMP calculation: {'Enabled' if config.RUN_FOMP_CALCULATION else 'Disabled'}"
        )

    # Check output path
    if hasattr(config, "output_path"):
        output_dir = os.path.dirname(config.output_path)
        if not os.path.exists(output_dir):
            messages.append(f"⚠️  Output directory does not exist: {output_dir}")
            messages.append("   (Will be created automatically)")
        else:
            messages.append(f"✅ Output directory: {output_dir}")

    return is_valid, messages


def print_configuration_summary(config):
    """
    Prints a user-friendly summary of the current configuration and its validation status.

    This function calls `validate_configuration` to get a list of validation
    messages and then prints them to the console, along with an overall status
    indicating whether the configuration is valid or has issues.

    Parameters
    ----------
    config : object
        The configuration object (e.g., an instance of the `Config` class)
        whose summary is to be printed.

    Returns
    -------
    bool
        True if the configuration is valid, False otherwise.

    See Also
    --------
    validate_configuration : Used internally to perform the actual validation checks.
    """
    print("📋 Configuration Summary")
    print("=" * 50)

    is_valid, messages = validate_configuration(config)

    for message in messages:
        print(f"   {message}")

    print("\n" + "=" * 50)

    if is_valid:
        print("✅ Configuration is valid and ready for analysis!")
    else:
        print("❌ Configuration has issues. Please fix them before proceeding.")

    return is_valid


def create_progress_tracker(total_steps, description="Progress"):
    """
    Creates a closure that provides a simple, console-based progress tracker.

    This function returns an `update_progress` function that, when called,
    updates and prints a progress bar to the console. It's useful for visualizing
    the progress of long-running operations.

    Parameters
    ----------
    total_steps : int
        The total number of steps required to complete the operation.
    description : str, optional
        A brief description of the task being tracked. Defaults to "Progress".

    Returns
    -------
    function
        A nested function `update_progress(step_increment=1, custom_message=None)`
        that can be called to advance and display the progress.

    Notes
    -----
    The progress bar uses block characters and percentage to indicate completion.
    It overwrites the current line in the console, providing a dynamic update.

    Examples
    --------
    >>> tracker = create_progress_tracker(10, "Processing Data")
    >>> for i in range(10):
    ...     # Simulate work
    ...     import time; time.sleep(0.1)
    ...     tracker()
    Processing Data: [████████████████████] 100.0% (10/10)
    """
    current_step = 0

    def update_progress(step_increment=1, custom_message=None):
        nonlocal current_step
        current_step += step_increment

        percentage = (current_step / total_steps) * 100
        progress_bar = "█" * int(percentage / 5) + "░" * (20 - int(percentage / 5))

        message = custom_message or f"{description}"
        print(
            f"\r{message}: [{progress_bar}] {percentage:.1f}% ({current_step}/{total_steps})",
            end="",
        )

        if current_step >= total_steps:
            print()  # New line when complete

    return update_progress
