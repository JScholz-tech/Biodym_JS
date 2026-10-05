# -*- coding: utf-8 -*-
"""
Enhanced First-Order Model Process (FOMP) Module for the BioDYM Engine.

This file contains the calculation logic for a two-pool soil carbon decay model,
based on a more precise analytical solution for first-order decay.

Mathematical notation (see bioDYM_mathematical_formulas.md §3.4):
    Paper symbol      Code variable
    α_L           ←→  f_labile        (labile inflow fraction; recalcitrant = 1-α_L)
    k_L           ←→  k_labile        (labile decay constant)
    k_R           ←→  k_recalcitrant  (recalcitrant decay constant)
    r_TC(t)       ←→  cc_dm_series    (time-series carbon-to-DM ratio)
    D_L^e(t)      ←→  decay_labile / tc_decay_labile
    S_L^e(t0)     ←→  initial_stock_labile / initial_tc_labile
    S_R^e(t0)     ←→  initial_stock_recalcitrant / initial_tc_recalcitrant
"""

import numpy as np

try:
    from .element_utils import get_carbon_element_name, get_element_index
except ImportError:  # flat import with 02_src/engine directly on sys.path
    from element_utils import get_carbon_element_name, get_element_index


#: When a year's inflow enters the pool (``fomp.inflow_timing``). The value is
#: the share of that inflow still in the pool at the end of the year.
INFLOW_TIMINGS = ("start", "middle", "uniform")


def _inflow_retention(k, timing):
    """Share of one year's inflow left at year end for decay constant ``k``.

    start    e^-k          whole inflow on 1 January (RothC, UNFCCC AM-Tool-04)
    middle   e^-k/2        whole inflow on 1 July (flodym's default)
    uniform  (1 - e^-k)/k  inflow spread evenly over the year (IPCC 2006
                           Vol. 4 Eq. 12.1, harvested wood products)
    """
    if timing == "start":
        return np.exp(-k)
    if timing == "middle":
        return np.exp(-k / 2.0)
    if timing == "uniform":
        return 1.0 if k == 0 else -np.expm1(-k) / k
    raise ValueError(
        f"FOMP inflow_timing must be one of {INFLOW_TIMINGS}, got {timing!r}"
    )


def _pool_step(stock, inflow, k, timing):
    """One year of first-order decay for one pool -> (end-of-year stock, decay).

    ``start`` keeps the original add-before-decay arithmetic bit for bit, so
    existing results do not move. ``middle``/``uniform``:
    end = stock·e^-k + inflow·g(k), decay = stock + inflow - end.
    """
    if timing == "start":
        pre_decay = stock + inflow
        decay = pre_decay * (1 - np.exp(-k))
        return pre_decay - decay, decay
    end = stock * np.exp(-k) + inflow * _inflow_retention(k, timing)
    return end, stock + inflow - end


def equilibrium_stock(inflow, f_labile, k_labile, k_recalcitrant, timing="start"):
    """Steady-state end-of-year pool stocks for a constant annual inflow.

    Solves S = S·e^-k + I·g(k) per pool, i.e. S* = I·g(k) / (1 - e^-k), with
    g the inflow retention of ``timing`` (see ``_inflow_retention``). A pool
    that starts at S* stays there as long as the inflow stays at ``inflow``,
    which is what "pre-existing stock in equilibrium with current practice"
    means for a FOMP initial stock.

    Works for any mass basis (DM or TC): pass the inflow in that basis.

    Returns
    -------
    tuple (float, float)
        ``(labile, recalcitrant)`` equilibrium stocks.
    """
    def _pool(i, k):
        if k <= 0:
            raise ValueError("equilibrium_stock needs k > 0 (no steady state otherwise)")
        return i * _inflow_retention(k, timing) / -np.expm1(-k)

    return (
        _pool(inflow * f_labile, k_labile),
        _pool(inflow * (1.0 - f_labile), k_recalcitrant),
    )


def _calculate_fomp_series(
    dm_inflow_series,
    params,
    initial_stock_labile,
    initial_stock_recalcitrant,
    initial_tc_labile=0.0,
    initial_tc_recalcitrant=0.0,
):
    """Implements the core two-pool, first-order decay model calculation.

    This is a pure function that takes time-series data and parameters as input
    and returns a dictionary of calculated time-series arrays. It uses the
    analytical solution for first-order decay for each time step:
    `decay = (stock + inflow) * (1 - exp(-k))`.

    By default the model follows the **start-of-period (add-before-decay)
    convention**: inflow at year t is added to the stock before decay is applied,
    so it begins decomposing within the same year. This is consistent with RothC,
    CENTURY, and the UNFCCC AM-Tool-04 landfill FOD model used in the LFG module.
    ``params["inflow_timing"]`` selects ``"middle"`` (inflow on 1 July) or
    ``"uniform"`` (inflow spread over the year, IPCC 2006 Vol. 4 Eq. 12.1)
    instead; see ``_inflow_retention``.

    Carbon (TC) pools are tracked independently from DM pools using the same
    decay constants. This correctly handles time-varying carbon fractions
    (`cc_dm` as a time-series): each year's inflow carries its own CC/DM ratio
    into the pool and retains it through decay, rather than applying the current
    year's ratio to historically-accumulated pool material.

    Parameters
    ----------
    dm_inflow_series : np.ndarray
        Time-series array of total Dry Matter (DM) inflow to the process.
    params : dict
        Dictionary of model parameters, including `f_labile`, `k_labile`,
        `k_recalcitrant`, and `cc_dm`. `cc_dm` may be a scalar or a 1-D
        np.ndarray (one value per simulation year).
    initial_stock_labile : float
        The initial stock of the labile DM pool at the beginning of the simulation.
    initial_stock_recalcitrant : float
        The initial stock of the recalcitrant DM pool.
    initial_tc_labile, initial_tc_recalcitrant : float, optional
        The initial carbon (TC) content of the two pools. Default 0. The TC
        pools are tracked separately from the DM pools, so a DM initial stock
        without a matching TC initial stock is carbon-free.

    Returns
    -------
    dict
        A dictionary of NumPy arrays for the calculated time-series, including
        `stock_labile`, `stock_recalcitrant`, `stock_tc_labile`,
        `stock_tc_recalcitrant`, `outflow_carbon`, and `outflow_environmental`.
    """
    num_years = len(dm_inflow_series)

    # Create result arrays
    stock_labile_series = np.zeros(num_years)
    stock_recalcitrant_series = np.zeros(num_years)
    stock_tc_labile_series = np.zeros(num_years)
    stock_tc_recalcitrant_series = np.zeros(num_years)
    decay_tc_labile_series = np.zeros(num_years)
    decay_tc_recalcitrant_series = np.zeros(num_years)
    outflow_carbon_series = np.zeros(num_years)
    outflow_environmental_series = np.zeros(num_years)

    # Get parameters from dict
    f_labile = params["f_labile"]
    k_labile = params["k_labile"]
    k_recalcitrant = params["k_recalcitrant"]
    cc_dm = params["cc_dm"]  # scalar or np.ndarray
    timing = params.get("inflow_timing") or "start"
    _inflow_retention(k_labile, timing)  # validates the value before the loop

    # Initialize stocks for the loop
    current_stock_labile = initial_stock_labile
    current_stock_recalcitrant = initial_stock_recalcitrant
    current_tc_labile = initial_tc_labile
    current_tc_recalcitrant = initial_tc_recalcitrant

    for t in range(num_years):
        # Extract year-specific cc_dm (handles both scalar and time-series)
        cc_dm_t = cc_dm[t] if isinstance(cc_dm, np.ndarray) else cc_dm

        # a. Split the year's inflow into the pools. With the default "start"
        #    timing (RothC/CENTURY, UNFCCC AM-Tool-04) organic matter deposited in
        #    year t starts decomposing within the same year.
        inflow_labile = dm_inflow_series[t] * f_labile
        inflow_recalcitrant = dm_inflow_series[t] * (1 - f_labile)

        # TC pools follow the same dynamics as DM pools.
        # Tracking TC separately preserves the vintage carbon fraction of each
        # year's inflow as it moves through the pool, avoiding the approximation
        # of applying the current year's cc_dm to all accumulated pool material.
        tc_inflow_labile = dm_inflow_series[t] * cc_dm_t * f_labile
        tc_inflow_recalcitrant = dm_inflow_series[t] * cc_dm_t * (1 - f_labile)

        # b./c. Decay and end-of-year stock of each pool (analytical solution)
        end_of_year_labile, decay_labile = _pool_step(
            current_stock_labile, inflow_labile, k_labile, timing
        )
        end_of_year_recalcitrant, decay_recalcitrant = _pool_step(
            current_stock_recalcitrant, inflow_recalcitrant, k_recalcitrant, timing
        )
        end_tc_labile, tc_decay_labile = _pool_step(
            current_tc_labile, tc_inflow_labile, k_labile, timing
        )
        end_tc_recalcitrant, tc_decay_recalcitrant = _pool_step(
            current_tc_recalcitrant, tc_inflow_recalcitrant, k_recalcitrant, timing
        )

        stock_labile_series[t] = end_of_year_labile
        stock_recalcitrant_series[t] = end_of_year_recalcitrant
        stock_tc_labile_series[t] = end_tc_labile
        stock_tc_recalcitrant_series[t] = end_tc_recalcitrant
        decay_tc_labile_series[t] = tc_decay_labile
        decay_tc_recalcitrant_series[t] = tc_decay_recalcitrant

        # d. Calculate and Store Split Outflows
        # Carbon outflow = total TC that decayed (all organic carbon → all TOC).
        # Environmental outflow = non-carbon fraction of decayed DM
        # (volatilised H, O, N, S etc. that are not CO₂/CH₄-C).
        total_tc_decay = tc_decay_labile + tc_decay_recalcitrant
        total_dm_decay = decay_labile + decay_recalcitrant
        outflow_carbon_series[t] = total_tc_decay
        outflow_environmental_series[t] = total_dm_decay - total_tc_decay

        # Update stocks for the next iteration
        current_stock_labile = end_of_year_labile
        current_stock_recalcitrant = end_of_year_recalcitrant
        current_tc_labile = end_tc_labile
        current_tc_recalcitrant = end_tc_recalcitrant

    results = {
        "stock_labile": stock_labile_series,
        "stock_recalcitrant": stock_recalcitrant_series,
        "stock_tc_labile": stock_tc_labile_series,
        "stock_tc_recalcitrant": stock_tc_recalcitrant_series,
        "decay_tc_labile": decay_tc_labile_series,
        "decay_tc_recalcitrant": decay_tc_recalcitrant_series,
        "outflow_carbon": outflow_carbon_series,
        "outflow_environmental": outflow_environmental_series,
    }
    return results


#: FOMP parameter keys of the initial pool stock (YAML: initial_stock_dm,
#: initial_stock_tc, initial_labile_share).
INITIAL_STOCK_KEYS = (
    "Initial_stock_DM",
    "Initial_stock_TC",
    "Initial_stock_labile_share",
)


def _initial_stock_params(fomp_excel_params, process_id):
    """``(dm, tc, labile_share)`` of the initial pool stock, validated.

    Absent / blank / NaN values mean "no initial stock" (0, 0) and a fully
    recalcitrant split (share 0) — old soil carbon is the slow pool.
    """
    def _num(key, default):
        raw = fomp_excel_params.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return default
        try:
            val = float(raw)
        except (TypeError, ValueError):
            raise ValueError(
                f"FOMP Error (process {process_id}): '{key}' must be a number, got {raw!r}"
            )
        return default if np.isnan(val) else val

    dm = _num(INITIAL_STOCK_KEYS[0], 0.0)
    tc = _num(INITIAL_STOCK_KEYS[1], 0.0)
    share = _num(INITIAL_STOCK_KEYS[2], 0.0)
    if dm < 0 or tc < 0:
        raise ValueError(
            f"FOMP Error (process {process_id}): initial stock must be >= 0 "
            f"(DM={dm}, TC={tc})."
        )
    if tc > dm:
        raise ValueError(
            f"FOMP Error (process {process_id}): initial TC stock ({tc}) exceeds the "
            f"initial DM stock ({dm}) — carbon is part of dry matter."
        )
    if not 0.0 <= share <= 1.0:
        raise ValueError(
            f"FOMP Error (process {process_id}): Initial_stock_labile_share must lie "
            f"in [0, 1], got {share}."
        )
    return dm, tc, share


def calculate_fomp(mfa_system, fomp_params_config, input_flow_composition):
    """Integrates the pure FOMP calculation with the ODYM MFA system.

    This function acts as a wrapper. It extracts the required data (like total
    dry matter inflow) from the `mfa_system` object, calls the pure
    `_calculate_fomp_series` function to get the decay results, and then assigns
    the calculated outflows back to the appropriate flow objects in the system.

    Parameters
    ----------
    mfa_system : odym.MFAsystem
        The MFA system object, which will be modified.
    fomp_params_config : dict
        A dictionary containing the configuration for the FOMP process.
    input_flow_composition : dict
        A dictionary containing the dynamically calculated composition of the
        inflow, including keys like 'DM', 'CC', and 'WC'.

    Returns
    -------
    tuple (odym.MFAsystem, dict)
        The modified MFA system object with FOMP outflows updated, and a dict
        of per-pool time-series arrays with keys: 'stock_labile',
        'stock_recalcitrant', 'stock_tc_labile', 'stock_tc_recalcitrant',
        'outflow_carbon', 'outflow_environmental'.
    """
    time_vector = mfa_system.IndexTable.Classification["Time"].Items
    num_years, num_elements = len(time_vector), len(mfa_system.Elements)

    # --- 1. Extract data and parameters from the MFA System ---
    process_id = list(fomp_params_config.keys())[0]
    fomp_excel_params = fomp_params_config[process_id]

    # A FOMP initial stock is set on the FOMP parameters themselves
    # (Initial_stock_DM / Initial_stock_TC / Initial_stock_labile_share), not in
    # 2_4_Initial_Stock: that sheet has no labile/recalcitrant split. An entry
    # there is still ignored — warn so the mismatch is visible.
    _is_configs = getattr(mfa_system, "_process_initial_stock_configs", {}) or {}
    _is_cfg = _is_configs.get(process_id)
    if _is_cfg:
        _material_qty = (_is_cfg.get("initial_stock_values", {}) or {}).get(
            "Initial_Stock_material", 0.0
        )
        if _material_qty:
            print(
                f"⚠️  FOMP (process {process_id}): an initial stock of "
                f"{_material_qty:.1f} Mg is defined in 2_4_Initial_Stock but FOMP "
                f"ignores that sheet — set the FOMP initial stock parameters "
                f"instead. The 2_4_Initial_Stock entry is IGNORED."
            )

    try:
        material_idx = mfa_system.Elements.index("material")
        dm_idx = mfa_system.Elements.index("DM")
        wc_idx = mfa_system.Elements.index("WC")
    except ValueError as e:
        raise ValueError(
            f"❌ FOMP Error: MFA system is missing a required element: {e}"
        )
    # Accept "TC" (new hierarchy) or "CC" (legacy) as the carbon element
    _tc_name = get_carbon_element_name(mfa_system.Elements)
    if _tc_name is None:
        raise ValueError(
            "❌ FOMP Error: MFA system is missing carbon element (TC or CC)"
        )
    cc_idx = get_element_index(mfa_system.Elements, _tc_name)

    # Get the total Dry Matter (DM) inflow time-series
    inflows = [f.Values for f in mfa_system.FlowDict.values() if f.P_End == process_id]
    total_inflow_values = (
        sum(inflows) if inflows else np.zeros((num_years, num_elements))
    )
    dm_inflow_series = total_inflow_values[:, dm_idx]

    # Compute per-year carbon-to-dry-matter ratio directly from inflow data.
    # Using a time-series (not a time-average) correctly propagates vintage carbon
    # fractions when feedstock composition changes over time — the same motivation
    # as the DSM cohort-matrix weighting fix.
    cc_inflow_series = total_inflow_values[:, cc_idx]
    with np.errstate(divide="ignore", invalid="ignore"):
        cc_dm_series = np.where(
            dm_inflow_series > 0, cc_inflow_series / dm_inflow_series, 0.0
        )

    f_labile = fomp_excel_params.get("Inflow_fraction_f (Labile pool)", 0.7)
    # An absent Excel row arrives as None/NaN/"" -> the default "start" timing
    timing = fomp_excel_params.get("inflow_timing")
    timing = timing.strip().lower() if isinstance(timing, str) and timing.strip() else "start"
    params_for_calc = {
        "f_labile": f_labile,
        "k_labile": fomp_excel_params.get("decay_k1 (Labile pool)", 0.5),
        "k_recalcitrant": fomp_excel_params.get("decay_k2 (Recalcitrant pool)", 0.025),
        "cc_dm": cc_dm_series,
        "inflow_timing": timing,
    }

    # The recalcitrant inflow fraction is hardcoded to (1 - f_labile); any
    # explicit "Recalcitrant pool" inflow-fraction parameter in the Excel sheet
    # is IGNORED. Warn when the user supplied one that contradicts 1 - f_labile,
    # so a silently-ineffective knob does not go unnoticed.
    _recalc_key = next(
        (
            k
            for k in fomp_excel_params
            if "Inflow_fraction" in str(k) and "Recalcitrant" in str(k)
        ),
        None,
    )
    if _recalc_key is not None:
        _recalc_val = fomp_excel_params.get(_recalc_key)
        try:
            if _recalc_val is not None and not np.isclose(
                float(_recalc_val), 1.0 - float(f_labile)
            ):
                print(
                    f"⚠️  FOMP (process {process_id}): '{_recalc_key}'={_recalc_val} "
                    f"is IGNORED — the recalcitrant inflow fraction is fixed at "
                    f"1 - f_labile = {1.0 - float(f_labile):.3f}."
                )
        except (TypeError, ValueError):
            pass

    # Pre-existing pool stock at the start of the first year (default: empty
    # pool). The DM and TC totals are split over the two pools by one share, so
    # the initial stock has a single C/DM ratio. equilibrium_stock() gives the
    # values for a pool in steady state with a known inflow.
    init_dm, init_tc, init_share = _initial_stock_params(fomp_excel_params, process_id)
    initial_stock_labile = init_dm * init_share
    initial_stock_recalcitrant = init_dm * (1.0 - init_share)

    # --- 2. Call the pure calculation function ---
    fomp_results = _calculate_fomp_series(
        dm_inflow_series,
        params_for_calc,
        initial_stock_labile,
        initial_stock_recalcitrant,
        initial_tc_labile=init_tc * init_share,
        initial_tc_recalcitrant=init_tc * (1.0 - init_share),
    )
    # The solver's final balance needs S(t0) to keep dS[0] = S[0] - S(t0);
    # without it the initial stock would read as first-year accumulation.
    init_vector = np.zeros(num_elements)
    init_vector[material_idx] = init_dm
    init_vector[dm_idx] = init_dm
    init_vector[cc_idx] = init_tc
    if "TOC" in mfa_system.Elements:
        init_vector[mfa_system.Elements.index("TOC")] = init_tc
    if not hasattr(mfa_system, "_fomp_initial_stocks"):
        mfa_system._fomp_initial_stocks = {}
    mfa_system._fomp_initial_stocks[process_id] = init_vector

    # --- 3. Assign results back to the MFA System in a physically consistent way ---

    # Normalize outflow IDs: map all absent/null representations → Python None.
    # Excel empty cells arrive as float NaN; users may also type "None" or leave
    # the row out entirely (→ dict.get returns None).
    def _normalize_flow_id(raw):
        if raw is None:
            return None
        if isinstance(raw, float) and np.isnan(raw):
            return None
        if isinstance(raw, str) and raw.strip().lower() in ("none", ""):
            return None
        return raw

    carbon_outflow_id = _normalize_flow_id(fomp_excel_params.get("outflow_id"))
    environmental_outflow_id = _normalize_flow_id(fomp_excel_params.get("outflow_id_2"))

    # Guard: carbon outflow ID is mandatory
    if carbon_outflow_id is None:
        raise ValueError(
            f"FOMP Error (process {process_id}): 'output_carbon_id' is missing or blank "
            f"in the Excel sheet. A carbon outflow flow ID is required."
        )
    if carbon_outflow_id not in mfa_system.FlowDict:
        raise ValueError(
            f"FOMP Error (process {process_id}): Flow '{carbon_outflow_id}' "
            f"(output_carbon_id) not found in the MFA system FlowDict. "
            f"Check that the flow is defined in the Excel flow definition sheet."
        )

    # Create multi-element carbon outflow vector.
    # Pure-carbon-mass convention (matches the LFG module's gas outputs — see
    # bioDYM_mathematical_formulas.md §3.4/§4): material = DM = TC =
    # outflow_carbon_mass. This flow carries only the carbon that actually
    # decayed to gas (CO2/CH4-C), not a diluted parcel of the original
    # feedstock — using r_TC(t) to inflate it to TC/r_TC (as a prior version
    # of this function did) mis-routes the ENTIRE decayed DM onto the carbon
    # flow whenever r_TC is time-constant (the common case), starving the
    # environmental flow of the non-carbon fraction it must receive.
    carbon_outflow_values = np.zeros_like(total_inflow_values)
    outflow_carbon_mass = fomp_results["outflow_carbon"]
    outflow_env_mass = fomp_results["outflow_environmental"]

    carbon_outflow_values[:, material_idx] = outflow_carbon_mass
    carbon_outflow_values[:, dm_idx] = outflow_carbon_mass
    carbon_outflow_values[:, cc_idx] = outflow_carbon_mass

    # Create multi-element environmental outflow vector.
    # Part 1: non-carbon fraction of the decayed dry matter
    #         (H, O, N, S volatilisation — everything decayed that isn't carbon)
    # Part 2: water from the INITIAL INPUT (water bypass — not retained in the pool)
    environmental_outflow_values = np.zeros_like(total_inflow_values)
    environmental_outflow_values[:, material_idx] += outflow_env_mass
    environmental_outflow_values[:, dm_idx] += outflow_env_mass
    input_water_mass = total_inflow_values[:, wc_idx]
    environmental_outflow_values[:, material_idx] += input_water_mass
    environmental_outflow_values[:, wc_idx] += input_water_mass

    # Set TOC sub-element on the carbon outflow.
    # Decomposed organic carbon is entirely from organic oxidation: all emitted TC
    # is TOC (biogenic CO₂). TIC stays at zero — aerobic soil OC decomposition
    # does not release inorganic carbonates to the atmosphere.
    if "TOC" in mfa_system.Elements:
        toc_idx = mfa_system.Elements.index("TOC")
        carbon_outflow_values[:, toc_idx] = outflow_carbon_mass

    # Mode detection: single-flow vs dual-flow output routing.
    # Single-flow: outflow_id_2 absent/None OR same as outflow_id → merge both
    #              output vectors into the single carbon outflow flow.
    # Dual-flow:   both IDs defined and distinct → write each vector separately.
    _env_missing = environmental_outflow_id is None
    _same_id = environmental_outflow_id == carbon_outflow_id
    _single_flow_mode = _env_missing or _same_id

    if _single_flow_mode:
        _reason = (
            "outflow_id_2 is absent/None"
            if _env_missing
            else f"outflow_id_2 == outflow_id ('{carbon_outflow_id}')"
        )
        mfa_system.FlowDict[carbon_outflow_id].Values = (
            carbon_outflow_values + environmental_outflow_values
        )
        print(
            f"   FOMP (process {process_id}): single-flow mode ({_reason}). "
            f"Carbon and environmental outputs merged into '{carbon_outflow_id}'."
        )
    else:
        if environmental_outflow_id not in mfa_system.FlowDict:
            raise ValueError(
                f"FOMP Error (process {process_id}): Flow '{environmental_outflow_id}' "
                f"(output_environmental_id) not found in the MFA system FlowDict. "
                f"Either define this flow or leave output_environmental_id blank to "
                f"use single-flow mode."
            )
        mfa_system.FlowDict[carbon_outflow_id].Values = carbon_outflow_values
        mfa_system.FlowDict[
            environmental_outflow_id
        ].Values = environmental_outflow_values
        print(
            f"   FOMP (process {process_id}): dual-flow mode. "
            f"Carbon → '{carbon_outflow_id}', "
            f"environmental → '{environmental_outflow_id}'."
        )

    # Write FOMP pool stocks to the MFA system StockDict.
    # Without this, accumulated soil carbon is invisible to ODYM: inflow ≠ outflow
    # and Consistency_Check raises a warning every iteration.
    # The pool stock at year t is the end-of-year value from the pool model.
    # TC pool stock uses the independently-tracked TC series (not DM × cc_dm),
    # which correctly reflects the vintage-weighted carbon content of the pool.
    stock_key = f"S_{process_id}"
    if stock_key in mfa_system.StockDict:
        pool_dm_stock = (
            fomp_results["stock_labile"] + fomp_results["stock_recalcitrant"]
        )
        pool_tc_stock = (
            fomp_results["stock_tc_labile"] + fomp_results["stock_tc_recalcitrant"]
        )
        stock_values = np.zeros((num_years, num_elements))
        stock_values[:, material_idx] = pool_dm_stock
        stock_values[:, dm_idx] = pool_dm_stock
        stock_values[:, cc_idx] = pool_tc_stock
        if "TOC" in mfa_system.Elements:
            toc_idx = mfa_system.Elements.index("TOC")
            stock_values[:, toc_idx] = pool_tc_stock

        # Ash_content does not decay — it accumulates permanently in the pool stock.
        # It is excluded from both outflows (it never leaves the FOMP process).
        if "Ash_content" in mfa_system.Elements:
            ash_idx = mfa_system.Elements.index("Ash_content")
            ash_inflow_series = total_inflow_values[:, ash_idx]
            stock_values[:, ash_idx] = np.cumsum(ash_inflow_series)
            # Ash mass is part of DM and material — update totals accordingly
            stock_values[:, dm_idx] += stock_values[:, ash_idx]
            stock_values[:, material_idx] += stock_values[:, ash_idx]

        # TIC (inorganic carbon) is treated as an inert mineral in FOMP — aerobic
        # soil OC decomposition does not mobilise inorganic carbonates. TIC from
        # the inflow accumulates permanently in the stock alongside Ash_content.
        if "TIC" in mfa_system.Elements:
            tic_idx = mfa_system.Elements.index("TIC")
            tic_inflow_series = total_inflow_values[:, tic_idx]
            stock_values[:, tic_idx] = np.cumsum(tic_inflow_series)
            # TIC is part of TC (and DM, material) — update totals accordingly
            stock_values[:, cc_idx] += stock_values[:, tic_idx]
            stock_values[:, dm_idx] += stock_values[:, tic_idx]
            stock_values[:, material_idx] += stock_values[:, tic_idx]

        mfa_system.StockDict[stock_key].Values[:, :] = stock_values

    print(f"   Total carbon output: {np.sum(fomp_results['outflow_carbon']):.2f}")
    print(
        f"   Total environmental output: {np.sum(fomp_results['outflow_environmental']):.2f}"
    )

    # ODYM validation after FOMP calculation
    try:
        mfa_system.Consistency_Check()
        print(f"✅ FOMP validation passed for process {process_id}")
    except Exception as e:
        print(f"⚠️ FOMP validation warning for process {process_id}: {e}")

    return mfa_system, fomp_results
