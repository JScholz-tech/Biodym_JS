# -*- coding: utf-8 -*-
"""
Scenario Analysis Engine for BioDYM MFA Model.

This module provides functions for running scenario analysis, comparing different
parameter configurations, and generating comparative visualizations.
"""

import re
import copy
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Tuple

from . import solver
import data_loader
import system_setup
from utils import BOUNDARY_PROCESS_LOGICS


def run_scenario_analysis(
    config_obj,
    mfa_system_configured,
    all_excel_data,
    dsm_params,
    fomp_params,
    flow_tc_map,
    process_logic_map,
    initial_stock_configs=None,
    lfg_params=None,
    bom_params=None,
    flow_cap_params=None,
    substitution_params=None,
    scenario_definitions=None,
) -> Tuple[Dict, Dict]:
    """Orchestrates the entire scenario analysis process.

    This function checks if scenario analysis is enabled in the configuration,
    loads the scenario definitions from the Excel file, and then calls a helper
    function to run each selected scenario in a loop.

    Parameters
    ----------
    config_obj : object
        The main configuration object with global settings.
    mfa_system_configured : odym.MFAsystem
        A fully configured but unsolved MFA system to use as a baseline.
    all_excel_data : dict
        A dictionary of DataFrames for each sheet in the Excel file.
    dsm_params : dict
        Configuration dictionary for DSM processes.
    fomp_params : dict
        Configuration dictionary for FOMP processes.
    flow_tc_map : dict
        A map from Flow_IDs to their TC_IDs.
    process_logic_map : dict
        A map from Process_IDs to their logic string.

    Returns
    -------
    tuple
        A tuple containing:
        - all_scenario_results (dict): A dictionary of solved MFA system objects for each scenario.
        - scenario_definitions (dict): The raw scenario definition rules from Excel.
    """
    print("\n" + "=" * 60)
    print("🎭 SCENARIO ANALYSIS ENGINE")
    print("=" * 60)

    # Check if scenario analysis is enabled
    if not getattr(config_obj, "Run_Scenario_Analysis", False):
        print("ℹ️ Scenario analysis is disabled in configuration.")
        return {}, {}

    # Find all scenarios defined in the config object
    scenario_names_to_run = _extract_scenario_names(config_obj)

    if not scenario_names_to_run:
        print(
            "⚠️ Scenario Analysis is enabled, but no scenarios are selected in the configuration."
        )
        return {}, {}

    print(
        f"Found {len(scenario_names_to_run)} scenarios to run: {scenario_names_to_run}"
    )

    # Load scenario definitions — from pre-loaded dict (YAML) or Excel
    if scenario_definitions is None:
        scenario_definitions = data_loader.load_scenario_definitions(all_excel_data)

    # Run each scenario
    all_scenario_results = {}
    for scenario_name in scenario_names_to_run:
        scenario_result = _run_single_scenario(
            scenario_name=scenario_name,
            scenario_definitions=scenario_definitions,
            mfa_system_configured=mfa_system_configured,
            config_obj=config_obj,
            dsm_params=dsm_params,
            fomp_params=fomp_params,
            flow_tc_map=flow_tc_map,
            process_logic_map=process_logic_map,
            initial_stock_configs=initial_stock_configs,
            lfg_params=lfg_params,
            bom_params=bom_params,
            flow_cap_params=flow_cap_params,
            substitution_params=substitution_params,
        )

        if scenario_result is not None:
            all_scenario_results[scenario_name] = scenario_result

    print(
        f"\n✅ Scenario analysis completed: {len(all_scenario_results)} scenarios processed"
    )
    return all_scenario_results, scenario_definitions


def run_paired_mc_analysis(
    config_obj,
    mfa_system_configured,
    all_excel_data,
    dsm_params,
    fomp_params,
    flow_tc_map,
    process_logic_map,
    initial_stock_configs=None,
    lfg_params=None,
    bom_params=None,
    flow_cap_params=None,
    substitution_params=None,
    scenario_definitions=None,
) -> Dict[str, pd.DataFrame]:
    """Monte Carlo on the baseline and on every ``run_mc`` scenario, paired.

    One iteration loop over N+1 systems: each iteration draws its parameters
    once and solves the baseline and every participating scenario against those
    same values. Pairing is therefore structural — see the note at the top of
    ``mc_simulation`` for why sharing a seeded generator is not enough.

    This is a **separate entry point** from :func:`run_scenario_analysis`, which
    is left exactly as it was. Deterministic scenario results keep their shape
    and every existing consumer (``generate_scenario_comparison_visualizations``,
    ``golden_utils.collect_full_results``) is untouched.

    Returns
    -------
    dict
        ``{"baseline": DataFrame, "<scenario>": DataFrame, ...}``, one row per
        successful iteration. Empty when no scenario has ``run_mc`` set — which
        is the default, so this is a no-op for every existing study. Pass the
        result to ``reporting.mc_dashboard.compute_paired_scenario_stats``.

    Raises
    ------
    ValueError
        If a scenario requests MC while the configured seed is unresolvable
        ("random" / blank). Unseeded draws cannot pair, and an unpaired
        difference distribution is not the quantity anyone wants — failing is
        better than silently reporting a meaningless spread.
    """
    from .mc_simulation import (
        _resolve_mc_record_flows,
        _resolve_mc_seed,
        _run_single_mc_iteration,
    )
    from . import mc_simulation as _mc

    if not getattr(config_obj, "Run_Scenario_Analysis", False):
        return {}

    scenario_names = _extract_scenario_names(config_obj)
    if scenario_definitions is None:
        scenario_definitions = data_loader.load_scenario_definitions(all_excel_data)

    participating = scenarios_with_mc(scenario_names, scenario_definitions)
    if not participating:
        return {}

    seed = _resolve_mc_seed(config_obj)
    if seed is None:
        raise ValueError(
            "Monte Carlo inside scenarios requires a fixed seed: baseline and "
            "scenario must draw identical values for the paired difference to "
            "mean anything, and an unseeded generator cannot do that. Set "
            "'MC_Seed' to an integer (it is 42 by default; 'random' or a blank "
            f"disables it). Scenarios requesting MC: {', '.join(participating)}."
        )

    uncertainty_params = data_loader.load_uncertainty_definitions(all_excel_data)
    if not uncertainty_params:
        print(
            "[MC×Scenario] No background uncertainty parameters defined; only "
            "scenario lever uncertainty (if any) will vary."
        )
        uncertainty_params = {}
    else:
        # Same model-aware checks as run_mc_simulation: raise before the
        # first iteration rather than failing (or silently mis-applying) in it.
        _mc.preflight_validate(
            uncertainty_params,
            mfa_system_configured,
            dsm_params,
            fomp_params,
            process_logic_map,
        )

    n_iterations = getattr(config_obj, "MC_ITERATIONS", 100)

    print("\n" + "=" * 60)
    print("🎲 MONTE CARLO × SCENARIOS (paired)")
    print("=" * 60)
    print(f"  seed        : {seed}")
    print(f"  iterations  : {n_iterations}")
    print(f"  systems     : baseline + {len(participating)} scenario(s)")
    print(f"  scenarios   : {', '.join(participating)}")

    # Background parameters a scenario overrides must not be re-applied on top
    # of it; resolved once, not per iteration.
    suppressed = {
        name: _suppressed_background_params(
            uncertainty_params, scenario_definitions[name]
        )
        for name in participating
    }
    for name, names in suppressed.items():
        if names:
            print(
                f"  '{name}': {len(names)} background MC parameter(s) superseded "
                f"by its own modifications ({', '.join(sorted(names))})"
            )

    # Same resolution as _run_single_scenario: callers rarely pass the
    # initial-stock configs; the configured system carries them.
    if initial_stock_configs is None:
        initial_stock_configs = getattr(
            mfa_system_configured, "_process_initial_stock_configs", None
        )

    systems = ["baseline"] + participating
    rows: Dict[str, list] = {key: [] for key in systems}
    failures: Dict[str, list] = {key: [] for key in systems}

    progress_interval = max(1, n_iterations // 20)

    for i in range(1, n_iterations + 1):
        if i % progress_interval == 0 or i == n_iterations:
            print(f"  ... iteration {i}/{n_iterations}")

        for key in systems:
            try:
                if key == "baseline":
                    system = mfa_system_configured
                    params = uncertainty_params
                    dsm_i, fomp_i = dsm_params, fomp_params
                else:
                    draws = _scenario_lever_draws(
                        key, scenario_definitions[key], seed, i
                    )
                    defs = _definitions_with_lever_draws(
                        scenario_definitions, key, draws
                    )
                    system = copy.deepcopy(mfa_system_configured)
                    if flow_cap_params:
                        from engine import flow_cap as _fc

                        _fc.register_cap_parameters(system, flow_cap_params)
                    system, dsm_i, fomp_i, is_i = system_setup.apply_scenario(
                        system,
                        defs,
                        key,
                        dsm_params=dsm_params,
                        fomp_params=fomp_params,
                        initial_stock_configs=initial_stock_configs,
                    )
                    # Register the scenario's initial stocks, as the
                    # deterministic path does — otherwise an 'IS' modification
                    # is computed and dropped, and the scenario keeps the
                    # baseline opening stock.
                    if is_i:
                        from . import initial_stock_engine as _ise

                        _ise.apply_initial_stock_values(system, is_i)
                    params = {
                        n: d
                        for n, d in uncertainty_params.items()
                        if n not in suppressed[key]
                    }

                result = _run_single_mc_iteration(
                    i,
                    system,
                    params,
                    dsm_i,
                    fomp_i,
                    config_obj,
                    flow_tc_map,
                    process_logic_map,
                    lfg_params=lfg_params,
                    bom_params=bom_params,
                    flow_cap_params=flow_cap_params,
                    substitution_params=substitution_params,
                    paired_seed=seed,
                    system_key=key,
                )
            except Exception as exc:
                # A failure in ONE system breaks the pairing for that iteration,
                # so drop the whole iteration rather than leaving a row that
                # would be differenced against a missing counterpart.
                failures[key].append({"iteration": i, "error": repr(exc)})
                for other in systems:
                    if rows[other] and rows[other][-1].get("_iteration") == i:
                        rows[other].pop()
                break
            result["_iteration"] = i
            rows[key].append(result)

    out: Dict[str, pd.DataFrame] = {}
    for key in systems:
        df = pd.DataFrame(rows[key])
        n_fallbacks, n_clamps = _mc.report_sampling_fallbacks(
            rows[key], label=f"[MC×Scenario] '{key}':"
        )
        df.attrs["mc_summary"] = {
            "n_iterations": n_iterations,
            "n_success": len(rows[key]),
            "n_failed": len(failures[key]),
            "n_tc_rejection_fallbacks": n_fallbacks,
            "n_physical_bound_clamps": n_clamps,
            "failed_runs": failures[key],
            "seed": seed,
            "paired": True,
            "system": key,
            # Recording happens inside _run_single_mc_iteration, which this
            # runner calls directly, so the flag describes these frames too.
            "flows_recorded": _resolve_mc_record_flows(config_obj),
        }
        out[key] = df

    n_paired = len(out["baseline"])
    print(
        f"\n[MC×Scenario] {n_paired}/{n_iterations} iterations completed for all "
        f"{len(systems)} systems."
    )

    # Mass balance per iteration, reported here rather than left in a results
    # column. The solver validates each solve and prints "balance validation
    # passed", but a scenario lever on one TC of a splitter breaks the split
    # stochastically — the fixed values sum to 1 while the drawn ones do not —
    # and that shows up only as a nonzero per-iteration residual. Silence on a
    # run that is quietly inventing mass is the worst outcome here.
    for key in systems:
        df = out[key]
        if df.empty or "mass_balance_error_rel" not in df.columns:
            continue
        worst = float(pd.to_numeric(df["mass_balance_error_rel"], errors="coerce").max())
        if worst > 1e-6:
            print(
                f"[MC×Scenario] WARNING: '{key}' mass balance error reaches "
                f"{worst:.2%} of throughput across iterations. A scenario lever "
                f"on one transfer coefficient of a splitter does this — the "
                f"siblings no longer sum to 1 once the value is drawn. Sample "
                f"the split with an MC parameter instead; those are renormalised."
            )
    dropped = n_iterations - n_paired
    if dropped:
        print(
            f"[MC×Scenario] {dropped} iteration(s) dropped: a failure in any one "
            f"system invalidates that iteration's pairing."
        )
    return out


def scenarios_with_mc(scenario_names, scenario_definitions) -> List[str]:
    """The selected scenarios whose ``run_mc`` flag is set, in selection order."""
    out = []
    for name in scenario_names:
        records = scenario_definitions.get(name)
        if not records:
            continue
        if data_loader.scenario_run_mc_from_records(name, records):
            out.append(name)
    return out


def _scenario_lever_draws(scenario_name, records, seed, iteration) -> Dict[int, float]:
    """Draw this scenario's own uncertain lever values for one iteration.

    Returns ``{record_index: value}``. Keys are scoped to the scenario
    (``scen::<name>::<param>::<window>``) so two scenarios' independent
    assumptions do not accidentally share a draw — unless the author gives them
    the same ``Unc_Group``, which is exactly how you say "these two scenarios
    are keyed to the same uncertain quantity" and get them paired.

    Lever draws are *not* expected to cancel in a scenario-minus-baseline
    difference: they have no baseline counterpart, and their spread is genuine
    uncertainty about how large the intervention's effect is.
    """
    from .mc_simulation import _param_rng, _enforce_physical_bounds_one
    from utils import sample_parameters

    draws: Dict[int, float] = {}
    for idx, record in enumerate(records):
        unc = data_loader.scenario_uncertainty_from_record(record)
        if unc is None:
            continue
        group = unc.get("group")
        if group:
            key = f"group::{group}"
        else:
            key = (
                f"scen::{scenario_name}::{record.get('Parameter_Name')}"
                f"::{record.get('start_year')}::{record.get('end_year')}"
            )
        name = str(record.get("Parameter_Name", f"lever_{idx}"))
        rng = _param_rng(seed, iteration, key)
        value = sample_parameters({name: unc}, rng=rng)[name]
        draws[idx] = _enforce_physical_bounds_one(name, unc, value, rng)
    return draws


def _definitions_with_lever_draws(scenario_definitions, scenario_name, draws) -> Dict:
    """A copy of the definitions with this iteration's lever values substituted.

    Only the named scenario's records are rebuilt; every other scenario is
    passed through unchanged.
    """
    if not draws:
        return scenario_definitions
    patched = dict(scenario_definitions)
    records = []
    for idx, record in enumerate(scenario_definitions[scenario_name]):
        if idx in draws:
            record = dict(record)
            record["New_Value"] = draws[idx]
        records.append(record)
    patched[scenario_name] = records
    return patched


def _suppressed_background_params(uncertainty_params, records):
    """Background MC parameters this scenario overrides, and so must not apply.

    When a scenario modification and a background MC parameter drive the same
    parameter over overlapping years, the scenario's declaration wins: MC draws
    are applied on top of scenario changes, so a background ``set`` would
    otherwise overwrite the scenario value outright (the SystemDefiner
    consistency checker reports that combination). Suppressing it here is what
    makes "hold this parameter at the scenario's value" and "re-specify its
    spread for this scenario" expressible with the modification rows alone,
    without a separate override list.
    """
    def _window(start, end):
        return (
            -(10**9) if start is None else int(start),
            10**9 if end is None else int(end),
        )

    targeted = [
        (str(r.get("Parameter_Name", "")).strip(),
         _window(r.get("start_year"), r.get("end_year")))
        for r in records
        if str(r.get("Parameter_Name", "")).strip()
    ]

    suppressed = set()
    for name, defn in uncertainty_params.items():
        base = defn.get("tc_id") or defn.get("flow_id") or name
        base = str(base).split("::")[0]
        pw = _window(defn.get("start_year"), defn.get("end_year"))
        for mod_name, mw in targeted:
            if mod_name == base and mw[0] <= pw[1] and pw[0] <= mw[1]:
                suppressed.add(name)
                break
    return suppressed


def _extract_scenario_names(config_obj) -> List[str]:
    """Extracts the list of scenarios to run from the configuration object.

    This function checks for attributes like `Selected_Scenario_Name_1`,
    `Selected_Scenario_Name_2`, etc., in the configuration object to build
    the list of scenarios that the user has chosen to run.

    Parameters
    ----------
    config_obj : object
        The main configuration object loaded from Excel.

    Returns
    -------
    list of str
        A list of scenario names to be executed.
    """
    # Every numbered attribute counts, however many there are. This used to be a fixed
    # `range(1, 10)`: a tenth selected scenario was dropped without any warning, while
    # config.py passes on all of them. Gaps (empty or NaN slots from an Excel sheet) are
    # still skipped.
    pattern = re.compile(r"^Selected[_ ]Scenario[_ ]Name[_ ](\d+)$")
    indexed = []
    for attr_name in dir(config_obj):
        match = pattern.match(attr_name)
        if match:
            indexed.append((int(match.group(1)), attr_name))

    scenario_names_to_run = []
    seen_index = set()
    for i, attr_name in sorted(indexed):
        if i in seen_index:  # the same slot spelled two ways — take it once
            continue
        candidate = getattr(config_obj, attr_name)
        # NaN (empty Excel cell) is truthy — must be checked explicitly
        if candidate and not pd.isna(candidate):
            scenario_names_to_run.append(candidate)
            seen_index.add(i)

    return scenario_names_to_run


def _run_single_scenario(
    scenario_name: str,
    scenario_definitions: Dict,
    mfa_system_configured,
    config_obj,
    dsm_params: Dict,
    fomp_params: Dict,
    flow_tc_map: Dict,
    process_logic_map: Dict,
    initial_stock_configs: Optional[Dict] = None,
    lfg_params: Optional[Dict] = None,
    bom_params: Optional[Dict] = None,
    flow_cap_params: Optional[Dict] = None,
    substitution_params: Optional[Dict] = None,
) -> Optional[object]:
    """Runs the MFA calculation for a single, specified scenario.

    This function creates a deep copy of the baseline MFA system, applies the
    specific parameter modifications for the given scenario, and then runs
    the iterative solver.

    Parameters
    ----------
    scenario_name : str
        The name of the scenario to run.
    scenario_definitions : dict
        A dictionary containing the rules for all available scenarios.
    mfa_system_configured : odym.MFAsystem
        The baseline, configured MFA system to use as a template.
    config_obj : object
        The main configuration object.
    dsm_params : dict
        Configuration dictionary for DSM processes.
    fomp_params : dict
        Configuration dictionary for FOMP processes.
    flow_tc_map : dict
        A map from Flow_IDs to their TC_IDs.
    process_logic_map : dict
        A map from Process_IDs to their logic string.

    Returns
    -------
    odym.MFAsystem or None
        The solved MFA system object for the scenario, or None if the
        scenario calculation fails.
    """
    print("\n" + "=" * 60)
    print(f"🎭 RUNNING SCENARIO: '{scenario_name}'")
    print("=" * 60)

    if scenario_name not in scenario_definitions:
        print(
            f"⚠️ WARNING: Scenario '{scenario_name}' not found in '5_1_Scenario_Manager' sheet! Skipping."
        )
        return None

    # Create a deep copy of the configured system for this scenario
    mfa_system_scenario = copy.deepcopy(mfa_system_configured)

    # Re-register FlowCap cap parameters on the copied system.
    # deepcopy may or may not preserve _CapParam objects depending on the Python
    # version and ODYM internals.  Calling register_cap_parameters is idempotent:
    # if the key already exists in ParameterDict it is a no-op; if it was lost
    # during copy it restores a fresh baseline array that apply_scenario then
    # modifies with the scenario values.
    if flow_cap_params:
        from engine import flow_cap as _fc

        _fc.register_cap_parameters(mfa_system_scenario, flow_cap_params)

    # Callers rarely pass the initial-stock configs; the configured system
    # carries them (initial_stock_engine.apply_initial_stock_values).
    if initial_stock_configs is None:
        initial_stock_configs = getattr(
            mfa_system_configured, "_process_initial_stock_configs", None
        )

    # Apply scenario modifications (now returns modified parameters too)
    (
        mfa_system_scenario,
        dsm_params_scenario,
        fomp_params_scenario,
        initial_stock_configs_scenario,
    ) = system_setup.apply_scenario(
        mfa_system_scenario,
        scenario_definitions,
        scenario_name,
        dsm_params=dsm_params,
        fomp_params=fomp_params,
        initial_stock_configs=initial_stock_configs,
    )
    # Register the scenario's initial stocks on its system. Without this an
    # 'IS' modification was computed and then dropped: the solver kept the
    # baseline initial stock.
    if initial_stock_configs_scenario:
        from . import initial_stock_engine as _ise

        _ise.apply_initial_stock_values(
            mfa_system_scenario, initial_stock_configs_scenario
        )

    # Create scenario-specific config
    # Note: We keep RUN_MONTE_CARLO setting to allow both scenario and MC analysis
    # to run in the same workflow (they operate independently on different systems)
    scenario_config_obj = copy.deepcopy(config_obj)
    # Disable MC for individual scenario runs to avoid nested MC-in-scenario calculations
    # MC will run separately on the baseline system if enabled
    scenario_config_obj.RUN_MONTE_CARLO = False

    # Run the calculation for this scenario (using scenario-modified parameters)
    try:
        mfa_results_scenario, _, _ = solver.run_mfa_calculation(
            mfa_system_scenario,
            dsm_params_scenario,
            fomp_params_scenario,
            scenario_config_obj,
            flow_tc_map=flow_tc_map,
            process_logic_map=process_logic_map,
            lfg_params=lfg_params or {},
            bom_params=bom_params or {},
            flow_cap_params=flow_cap_params or {},
            substitution_params=substitution_params or {},
        )

        print(f"✅ Scenario '{scenario_name}' calculation completed successfully!")
        check_mass_balance(
            mfa_results_scenario,
            label=scenario_name,
            process_logic_map=process_logic_map,
        )
        return mfa_results_scenario

    except Exception as e:
        print(f"❌ ERROR: Scenario '{scenario_name}' calculation failed: {e}")
        return None


def generate_scenario_comparison_visualizations(
    baseline_results, all_scenario_results: Dict, scenario_definitions: Dict
) -> None:
    """Generates and displays a suite of comparative scenario visualizations.

    This function calls various plotting functions from the `plotting` module
    to create charts that compare the baseline results against all calculated
    scenarios.

    Parameters
    ----------
    baseline_results : odym.MFAsystem
        The solved MFA system object for the baseline run.
    all_scenario_results : dict
        A dictionary of solved MFA system objects for each scenario.
    scenario_definitions : dict
        A dictionary containing the rules for all available scenarios.
    """
    if not all_scenario_results:
        print("ℹ️ No scenario results available for visualization.")
        return

    print("\n" + "=" * 60)
    print("📊 SCENARIO COMPARISON VISUALIZATIONS")
    print("=" * 60)

    # Import plotting module dynamically to avoid circular imports
    try:
        import plotting
        import importlib

        importlib.reload(plotting)

        # Generate multi-scenario comparison plot
        print("📈 Generating multi-scenario comparison plot...")
        plotting.plot_multi_scenario_comparison(
            baseline_results=baseline_results,
            all_scenario_results=all_scenario_results,
            scenario_definitions=scenario_definitions,
        )

        # Generate scenario flow dynamics plot
        print("📈 Generating scenario flow dynamics plot...")
        plotting.plot_scenario_flow_dynamics(
            baseline_results=baseline_results,
            all_scenario_results=all_scenario_results,
            scenario_definitions=scenario_definitions,
        )

        # Generate scenario stock dynamics plot
        print("📈 Generating scenario stock dynamics plot...")
        plotting.plot_scenario_stock_dynamics(
            baseline_results=baseline_results,
            all_scenario_results=all_scenario_results,
            scenario_definitions=scenario_definitions,
        )

        print("✅ Scenario comparison visualizations completed!")

    except ImportError as e:
        print(f"❌ ERROR: Could not import plotting module: {e}")
    except Exception as e:
        print(f"❌ ERROR: Visualization generation failed: {e}")


def export_scenario_results(
    all_scenario_results: Dict,
    scenario_definitions: Dict,
    output_dir: str = "01_data/02_output/scenarios",
) -> None:
    """Exports the results of each scenario to a separate Excel file.

    Parameters
    ----------
    all_scenario_results : dict
        A dictionary of solved MFA system objects for each scenario.
    scenario_definitions : dict
        A dictionary containing the rules for all available scenarios.
    output_dir : str, optional
        The directory where the result files will be saved.
        Default is "01_data/02_output/scenario_output".
    """
    if not all_scenario_results:
        print("ℹ️ No scenario results to export.")
        return

    print(f"\n📁 Exporting scenario results to {output_dir}...")

    try:
        import os

        # Create output directory if it doesn't exist
        os.makedirs(output_dir, exist_ok=True)

        # Export each scenario result (overwrites existing files)
        for scenario_name, scenario_result in all_scenario_results.items():
            filename = f"{output_dir}/scenario_{scenario_name}.xlsx"

            # Use the existing export function
            from utils import export_results_to_excel

            export_results_to_excel(
                mfa_system_results=scenario_result,
                output_path=filename,
                input_file_path=f"Scenario: {scenario_name}",
            )

        print("✅ Scenario results exported successfully!")

    except Exception as e:
        print(f"❌ ERROR: Scenario export failed: {e}")


def check_mass_balance(
    mfa_system_results, label: str = "System", process_logic_map=None
) -> pd.DataFrame:
    """Checks mass balance for a solved MFA system and returns error summary.

    Computes (inflows - outflows - dS) for each process and element over all
    years, excluding system boundary processes. Returns a DataFrame with the
    maximum absolute error per element.

    Boundary processes are those whose logic is in
    ``utils.BOUNDARY_PROCESS_LOGICS`` (Input, Output, Input_Substitution --
    the same rule the MC, KPI and export code use), plus any process that
    looks like a pure source or sink.

    Parameters
    ----------
    mfa_system_results : odym.MFAsystem
        The solved MFA system object.
    label : str, optional
        Label for this check (e.g. scenario name). Defaults to "System".
    process_logic_map : dict, optional
        ``{process_id: logic}``. Defaults to the map stored on the system at
        setup (``mfa_system._process_logic_map``); without either, only the
        source/sink heuristic applies.

    Returns
    -------
    pd.DataFrame
        Summary with columns: Element, Max_Abs_Error, Sum_Abs_Error, Status.
    """
    unit = getattr(mfa_system_results, "Unit", "Mg")
    element_items = [e.lower() for e in mfa_system_results.Elements]
    num_processes = len(mfa_system_results.ProcessList)
    num_elements = len(element_items)
    num_years = len(mfa_system_results.IndexTable.Classification["Time"].Items)

    # Build inflow/outflow/dS matrices. All three arrays are indexed by process
    # ID (matching flow.P_Start/P_End and the dS_<ID> stock keys), NOT by
    # ProcessList position — a study whose process list is not in ascending-ID
    # order would otherwise line up a process's flows with a different
    # process's stock. Size to cover the highest process ID so an ID gap never
    # silently drops a flow from the balance (same fix as
    # plotting/validation.py).
    id_capacity = max(
        num_processes,
        max((p.ID for p in mfa_system_results.ProcessList), default=-1) + 1,
        max(
            (
                max(f.P_Start, f.P_End) + 1
                for f in mfa_system_results.FlowDict.values()
            ),
            default=0,
        ),
    )
    total_inflows = np.zeros((num_years, id_capacity, num_elements))
    total_outflows = np.zeros((num_years, id_capacity, num_elements))

    for flow in mfa_system_results.FlowDict.values():
        total_inflows[:, flow.P_End, :] += flow.Values
        total_outflows[:, flow.P_Start, :] += flow.Values

    total_ds = np.zeros((num_years, id_capacity, num_elements))
    for p in mfa_system_results.ProcessList:
        ds_stock = mfa_system_results.StockDict.get(f"dS_{p.ID}")
        if ds_stock is not None:
            total_ds[:, p.ID, :] = ds_stock.Values

    balance_matrix = total_inflows - total_outflows - total_ds

    # Identify boundary processes (and ID gaps, which have no data) to exclude
    if process_logic_map is None:
        process_logic_map = getattr(mfa_system_results, "_process_logic_map", None)
    boundary_by_logic = {
        pid
        for pid, logic in (process_logic_map or {}).items()
        if logic in BOUNDARY_PROCESS_LOGICS
    }
    boundary_mask = np.zeros(id_capacity, dtype=bool)
    existing_ids = {p.ID for p in mfa_system_results.ProcessList}
    for p_idx in range(id_capacity):
        if p_idx not in existing_ids or p_idx in boundary_by_logic:
            boundary_mask[p_idx] = True
            continue
        avg_in = np.mean(total_inflows[:, p_idx, :])
        avg_out = np.mean(total_outflows[:, p_idx, :])
        avg_ds = np.mean(total_ds[:, p_idx, :])
        is_boundary = ((avg_in == 0) and (avg_out > 0) and (abs(avg_ds) < 1e-10)) or (
            (avg_in > 0) and (avg_out == 0) and (abs(avg_ds) < 1e-10)
        )
        boundary_mask[p_idx] = is_boundary

    # Compute errors excluding boundary processes
    internal_balance = balance_matrix[:, ~boundary_mask, :]

    summary_rows = []
    all_pass = True
    for e_idx, element in enumerate(element_items):
        errors = internal_balance[:, :, e_idx]
        # errors is empty when every process is a boundary (e.g. T11: Input ->
        # Output only) — nothing internal to balance, which is a pass.
        max_abs = float(np.max(np.abs(errors))) if errors.size else 0.0
        sum_abs = float(np.sum(np.abs(errors)))
        # Tolerance: error < 1e-6 Mg is considered negligible
        status = "PASS" if max_abs < 1e-6 else "WARN"
        if status == "WARN":
            all_pass = False
        summary_rows.append(
            {
                "Element": element.upper(),
                "Max_Abs_Error_Mg": max_abs,
                "Sum_Abs_Error_Mg": sum_abs,
                "Status": status,
            }
        )

    df = pd.DataFrame(summary_rows)

    # Print summary
    if all_pass:
        print(
            f"   ✅ Mass balance check [{label}]: PASSED (all elements < 1e-6 {unit})"
        )
    else:
        print(f"   ⚠️ Mass balance check [{label}]:")
        for _, row in df.iterrows():
            marker = "✅" if row["Status"] == "PASS" else "⚠️"
            print(
                f"      {marker} {row['Element']}: max error = {row['Max_Abs_Error_Mg']:.2e} {unit}"
            )

    return df


def get_scenario_summary(
    all_scenario_results: Dict, scenario_definitions: Dict
) -> pd.DataFrame:
    """Generates a summary DataFrame comparing key metrics across scenarios.

    Parameters
    ----------
    all_scenario_results : dict
        A dictionary of solved MFA system objects for each scenario.
    scenario_definitions : dict
        A dictionary containing the rules for all available scenarios.

    Returns
    -------
    pd.DataFrame
        A DataFrame where each row summarizes a scenario with key metrics.
    """
    if not all_scenario_results:
        return pd.DataFrame()

    summary_data = []

    for scenario_name, scenario_result in all_scenario_results.items():
        # Extract key metrics (customize based on your needs)
        scenario_summary = {
            "Scenario": scenario_name,
            "Total_Stocks": len(scenario_result.StockDict),
            "Total_Flows": len(scenario_result.FlowDict),
            "Elements": ", ".join(scenario_result.Elements),
            "Time_Period": f"{scenario_result.IndexTable.Classification['Time'].Items[0]}-{scenario_result.IndexTable.Classification['Time'].Items[-1]}",
        }

        # Add scenario-specific metrics
        scenario_def = scenario_definitions.get(scenario_name, [])
        scenario_summary["Parameter_Changes"] = len(scenario_def)

        summary_data.append(scenario_summary)

    return pd.DataFrame(summary_data)
