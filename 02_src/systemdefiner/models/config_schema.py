from __future__ import annotations

import math
from enum import Enum
from uuid import uuid4
from typing import Dict, Literal, Optional

from pydantic import BaseModel, field_validator, model_validator


#: How many scenarios a study may select for a comparison run.
#:
#: The scenario engine has always looped ``range(1, 10)``, so this was never an
#: engine limit -- it was hardcoded literals here, in the padding validator and
#: in the SystemDefiner form, and a fifth selected scenario was silently
#: truncated at save time with no warning.
MAX_SELECTED_SCENARIOS = 6


class _Referenced(BaseModel):
    """Mixin for parameters that can cite one or more references by cite_key.

    ``refs`` is the current multi-value field; ``ref`` is the legacy single-value
    field, kept and synced for backward compatibility so old configs (and any
    code still reading ``ref``) keep working.
    """

    ref: str = ""  # legacy single cite key
    refs: list[str] = []  # current: list of cite keys (literature and/or assumptions)

    @model_validator(mode="after")
    def _sync_refs(self):
        if not self.refs and self.ref:
            self.refs = [self.ref]
        elif self.refs and not self.ref:
            self.ref = self.refs[0]
        return self


class ProcessLogic(str, Enum):
    input = "Input"
    output = "Output"
    splitter = "Splitter"
    transformer = "Transformer"
    dsm = "DSM"
    dsm_component = "DSM_Component"
    fomp = "FOMP"
    lfg = "LFG"
    bom_assembler = "BOM_Assembler"
    pass_through = "Pass-through"
    flowcap = "FlowCap"
    input_substitution = "Input_Substitution"
    splitter_input_specific = "Splitter_InputSpecific"
    transformer_input_specific = "Transformer_InputSpecific"
    transformer_remainder = "Transformer_Remainder"
    #: Pinned to engine.flow_roles.SPLITTER_REMAINDER_LOGIC by a test (the
    #: SystemDefiner does not import the engine).
    splitter_remainder = "Splitter_Remainder"


#: Lifetime distributions the DSM engine knows (lower case; keep in step with
#: engine.dsm_model._DSM_LIFETIME_TYPES, which the SystemDefiner cannot import).
DSM_LIFETIME_TYPES = frozenset({"fixed", "normal", "foldednormal", "lognormal", "weibull"})

#: Logics whose outflows are driven by transfer coefficients.
#:
#: This set was copy-pasted into routers/tcs.py, health.py, scenario_params.py
#: and consistency.py, and a partial update is the classic way to ship a
#: half-enabled process logic (the TC page appears but the checker ignores it,
#: or the reverse). Import it; do not re-spell it.
TC_ELIGIBLE_LOGICS = frozenset(
    {
        ProcessLogic.splitter,
        ProcessLogic.transformer,
        ProcessLogic.dsm,
        ProcessLogic.dsm_component,
        ProcessLogic.splitter_input_specific,
        ProcessLogic.transformer_input_specific,
        ProcessLogic.transformer_remainder,
        ProcessLogic.splitter_remainder,
    }
)

#: Logics whose outflows carry flow roles (pure / remainder, see
#: engine/flow_roles.py): outflows defined by a rule on the inflow composition
#: rather than by fixed per-element coefficients alone.
FLOW_ROLE_LOGICS = frozenset(
    {ProcessLogic.transformer_remainder, ProcessLogic.splitter_remainder}
)

#: TC-driven logics that route *material* and carry composition along, as
#: opposed to the Transformer family which applies a coefficient per element.
#: Decides which elements a sum-to-1 check validates (material only, vs. every
#: element but material).
SPLITTERISH_LOGICS = frozenset(
    {
        ProcessLogic.splitter,
        ProcessLogic.dsm,
        ProcessLogic.dsm_component,
        ProcessLogic.splitter_input_specific,
        ProcessLogic.splitter_remainder,
    }
)

#: Logics where a single flow-role choice is offered: share or the one
#: remainder (no pure flows) — material is the only coefficient.
SPLITTER_ROLE_LOGICS = frozenset({ProcessLogic.splitter_remainder})

#: Logics whose transfer coefficients are given per (inflow, outflow) pair
#: rather than per outflow: ``outflow_o = SUM_i inflow_i * TC[i][o]``, with
#: each inflow's row summing to 1. See 02_src/engine/solver.py.
INPUT_SPECIFIC_LOGICS = frozenset(
    {
        ProcessLogic.splitter_input_specific,
        ProcessLogic.transformer_input_specific,
    }
)


class StockConfig(str, Enum):
    stock = "Stock"
    no_stock = "No_Stock"
    initial_stock_cohort = "Stock_with_InitialStock_Cohort"
    initial_stock_decay = "Stock_with_InitialStock_Decay"


class TCConfig(str, Enum):
    no_tc = "No TC"
    static = "Static"
    dynamic = "Dynamic"


class FompParams(_Referenced):
    f_labile: float = 0.5
    k_labile: float = 1.0
    k_recalcitrant: float = 0.01
    outflow_id: str = ""
    outflow_id_2: Optional[str] = None
    # When a year's inflow enters the pools (engine/fomp_model._inflow_retention):
    # "start" = 1 January (default; RothC, AM-Tool-04), "middle" = 1 July,
    # "uniform" = spread over the year (IPCC 2006 Vol. 4 Eq. 12.1).
    inflow_timing: Literal["start", "middle", "uniform"] = "start"


class DsmCategory(BaseModel):
    name: str = "Default"
    inflow_split: float = 1.0
    lifetime_type: str = "Normal"
    lifetime_mean: Optional[float] = None
    lifetime_std: Optional[float] = None
    lifetime_shape: Optional[float] = None
    lifetime_scale: Optional[float] = None
    component_lifetimes: dict[str, float] = {}  # {element_name: mean_lifetime_yr} per category


class DsmComponentItem(BaseModel):
    """One replaceable component tracked by the DSM_Component logic."""
    element: str
    mean_lifetime: float
    sparepart_outflow: str  # flow ID: worn parts → WEEE / recycling
    sparepart_inflow: str   # flow ID: new parts ← storage
    # Component lifetime distribution; Exponential (memoryless) = constant rate 1/mean.
    lifetime_type: Literal["Exponential", "Fixed", "Normal", "LogNormal", "Weibull"] = "Exponential"
    lifetime_std: Optional[float] = None  # needed by Normal / LogNormal / Weibull


class DsmParams(_Referenced):
    categories: list[DsmCategory] = []
    components: list[DsmComponentItem] = []  # only used for DSM_Component logic


class LfgFraction(BaseModel):
    name: str = ""
    k_j: float = 0.1  # decay constant (1/yr)
    doc_j: float = 0.5  # degradable organic carbon fraction
    f_input_j: float = 1.0  # fraction of inflow in this waste category
    f_ash_j: float = 0.05  # ash / inert fraction


class LfgParams(_Referenced):
    mcf: float = 1.0
    doc_f: float = 0.5
    f_ch4: float = 0.5
    ox: float = 0.1
    phi: float = 1.0
    f_capture: float = 0.0
    outflow_ch4_id: str = ""
    outflow_co2_id: str = ""
    outflow_leachate_id: str = ""
    fractions: list[LfgFraction] = []


class FlowCapParams(_Referenced):
    capped_flow_id: str = ""  # flow that receives routed output (up to cap)
    overflow_flow_id: str = ""  # flow that receives excess above cap
    cap_series: dict[int, float] = {}  # {year: cap_value_Mg_per_yr}
    cap_tc_id: str = ""  # optional ParameterDict key for scenario switching


class InputSubstitutionParams(_Referenced):
    # The fixed total-demand target is NOT stored here: it comes from a normal
    # flow_data entry on the process's own boundary/residual outflow, exactly
    # like a plain Input process — Input_Substitution is a drop-in variant of
    # Input, not a separate species with its own demand-series mechanism.
    supply_flow_ids: list[str] = []  # secondary/recycled inflows, summed (same-material)
    consumed_flow_id: str = ""  # substituted amount, routed to the same to_process as the boundary outflow
    surplus_flow_id: str = ""  # optional: secondary supply beyond target
    residual_flow_id: str = ""  # the boundary/residual outflow itself; auto-derived if blank (back-compat)
    lag_years: int = 0  # years before returning supply counts toward demand (0 = same year)


class FlowDataEntry(_Referenced):
    flow_id: str
    element: str = "material"
    values: dict[int, float] = {}  # {year: value_Mg_per_yr}, sparse — gets interpolated


class BomAssemblyFlow(BaseModel):
    flow_id: str
    output_flow_type: str = ""  # "target_Product", "waste_flow", …
    fractions: dict[str, float] = {}  # element -> fraction (target_Product only)


class BomAssemblyEntry(_Referenced):
    process_id: int
    flows: list[BomAssemblyFlow] = []


class InitialStockEntry(_Referenced):
    """Pre-existing stock present at t=0 for a process whose StockConfig is one
    of the InitialStock variants. Element fractions are absolute (of material),
    matching the engine: stock[element] = material_quantity × fraction."""

    process_id: int
    material_quantity: float = 0.0  # Basic_Material_Quantity[UoM]
    composition: dict[str, float] = {}  # element -> absolute fraction (0–1)
    # Cohort / decay parameters (Stock_with_InitialStock_Cohort / _Decay)
    cohort_age_distribution_type: str = "Normal"
    cohort_mean_age: Optional[float] = None
    cohort_std_age: Optional[float] = None
    cohort_max_age: Optional[int] = None
    cohort_decay_constant: Optional[float] = None
    # FOMP only: share of the initial stock in the labile pool (0 = all
    # recalcitrant, the usual reading of old soil carbon).
    labile_share: float = 0.0


class Process(BaseModel):
    id: int
    name: str
    logic: ProcessLogic = ProcessLogic.splitter
    stock: StockConfig = StockConfig.no_stock
    tc_config: TCConfig = TCConfig.no_tc
    fomp: Optional[FompParams] = None
    dsm: Optional[DsmParams] = None
    lfg: Optional[LfgParams] = None
    flowcap: Optional[FlowCapParams] = None
    input_substitution: Optional[InputSubstitutionParams] = None
    expected_inflow_composition: Optional[Dict[str, float]] = None


class Flow(BaseModel):
    id: str
    name: str
    from_process: int
    to_process: int


class DynamicTCPoint(BaseModel):
    """One time point in a dynamic TC: a year with element-fraction values."""

    year: int
    values: dict[str, float]  # element_name -> fraction (0.0–1.0)


class TransferCoefficient(_Referenced):
    """A transfer coefficient on one outflow of one process.

    ``time_series`` values are **linearly interpolated between breakpoints**,
    not step-held, and held flat outside the first and last breakpoint — see
    ``data_loader.py`` (~line 902), which reindexes onto the full time vector
    and calls ``interpolate(method="linear", limit_direction="both")``.
    A TC given at 2030 (0.3752) and 2035 (0.3678) is 0.37076 in 2033, not
    0.37520. Use ``systemdefiner.consistency.evaluate_tc_at_year()`` rather than
    reading a breakpoint value and assuming it holds.

    ``inflow_id`` is blank for the ordinary case: one coefficient per outflow,
    applied to the process's summed inflow. On a process with an input-specific
    logic (see ``INPUT_SPECIFIC_LOGICS``) it names the *inflow* this coefficient
    applies to, so the process carries one row per (inflow, outflow) pair and
    each inflow's row sums to 1.

    ``scope`` / ``pure_elements`` / ``amount`` are the flow role (Transformer
    only, see ``engine/flow_roles.py``). The default — scope ``all``, amount
    ``share`` — is an ordinary coefficient row. A *pure* flow carries only the
    named elements and everything below them; a *remainder* flow takes what the
    other outflows leave, so it has no coefficients of its own. A pure-share
    flow keeps one coefficient per pure element in ``values``.
    """

    process_id: int
    flow_id: str
    tc_type: str = "static"  # "static" or "dynamic"
    values: dict[str, float] = {}  # static: element -> fraction
    time_series: list[DynamicTCPoint] = []  # dynamic: linearly interpolated
    inflow_id: str = ""  # blank => aggregate TC over all inflows
    scope: Literal["all", "pure"] = "all"  # flow role: which elements
    pure_elements: list[str] = []  # scope "pure": the element set S
    amount: Literal["share", "remainder"] = "share"  # flow role: how much


#: Plot layouts and display units offered by the editor (plan 261006 D1/D2).
#: Keep DISPLAY_UNITS in step with plotting.themes.MASS_UNITS.
PLOT_THEMES = ("exploratory", "jie")
DISPLAY_UNITS = ("auto", "g", "kg", "t", "Mg", "kt", "Gg", "Mt", "Tg")


class ModelSettings(BaseModel):
    start_year: int = 2025
    end_year: int = 2125
    elements: list[str] = ["material", "WC", "DM", "TC"]
    unit_of_measurement: str = "Mg"
    # Title shown on the Sankey diagram. Blank → the study name is used.
    sankey_title: str = ""
    # ── Plots (plan 261006) ──────────────────────────────────────────────
    # Layout of every figure: "exploratory" (wide, titled) or "jie" (174 mm
    # column, no title). Exports always use the JIE spec regardless.
    plot_theme: str = "exploratory"
    # Unit the axes show: "auto" (= unit_of_measurement) or a mass unit the
    # data is converted to (kg, t, Mg, kt, Gg, Mt, Tg).
    display_unit: str = "auto"
    # Readable element names for axis labels, keyed by element code, e.g.
    # {"material": "Wet biomass"}. Missing entries use the built-in names.
    element_labels: dict[str, str] = {}
    # Year of every single-year plot (stock bars, MC histograms). None → end year.
    reference_year: Optional[int] = None
    # Time-axis window [from, to] for line plots. Empty → the whole study.
    plot_x_range: list[int] = []
    # Column names of the hierarchy editor and the composition tables. New studies
    # start neutral ("Level 1" …) and name the levels themselves; studies that
    # stored names keep them.
    hierarchy_level_names: list[str] = ["Level 1", "Level 2", "Level 3", "Level 4"]

    @field_validator("hierarchy_level_names", mode="before")
    @classmethod
    def pad_level_names(cls, v):
        # Hierarchy depth is user-extensible: the number of levels ("columns"
        # in the editor) is not capped. We only guarantee a sane minimum so the
        # matrix editor always has at least a root + one child level to render.
        MIN_LEVELS = 2
        if not isinstance(v, list):
            v = []
        # Strip blanks but preserve user order and any additional levels.
        names = [str(n).strip() for n in v if str(n).strip()]
        # Backfill with neutral "Level N" labels.
        while len(names) < MIN_LEVELS:
            names.append(f"Level {len(names) + 1}")
        return names

    input_file: str = ""
    output_file: str = ""
    run_dsm_calculation: bool = True
    run_fomp_calculation: bool = True
    # Read by config.load_config_from_yaml (default on); the engine runs LFG
    # only when this is on AND LFG processes exist (solver.py).
    run_lfg_calculation: bool = True
    run_monte_carlo: bool = False
    mc_iterations: int = 1000
    # Monte Carlo RNG seed — an integer for reproducible runs, or "random"
    # for a fresh (non-reproducible) seed each run. Stored as a string so
    # both forms round-trip through the YAML/form cleanly.
    mc_seed: str = "42"
    # Record every flow per element in every MC iteration, as
    # "Q_<flow_id>_<element>" result columns. Off by default: a flow-based key
    # figure (cascade factor, resource efficiency, material quota) gets an
    # uncertainty band no other way, but the result frame grows with
    # flows x elements x years x iterations.
    mc_record_flows: bool = False
    # Solver controls
    solver_strict: bool = False
    solver_max_iterations: int = 500  # = engine.convergence.DEFAULT_MAX_ITERATIONS
    # Fixed-point convergence tolerance (numpy.allclose semantics): converged
    # when no flow/stock moved by more than atol + rtol * |value| in a pass.
    # Defaults are numpy's; tighten for large recycle loops or benchmarks.
    solver_rtol: float = 1e-5
    solver_atol: float = 1e-8
    run_scenario_analysis: bool = False
    selected_scenarios: list[str] = [""] * MAX_SELECTED_SCENARIOS

    @field_validator("solver_rtol", "solver_atol")
    @classmethod
    def check_tolerance(cls, v):
        if not math.isfinite(v) or v < 0:
            raise ValueError("solver tolerance must be finite and >= 0")
        return v

    @field_validator("mc_seed", mode="before")
    @classmethod
    def normalize_seed(cls, v):
        if v is None:
            return "random"
        return str(v).strip() or "42"

    @field_validator("elements", mode="before")
    @classmethod
    def parse_elements(cls, v):
        if isinstance(v, str):
            return [e.strip() for e in v.split(",") if e.strip()]
        return v

    @field_validator("plot_theme", mode="before")
    @classmethod
    def normalize_plot_theme(cls, v):
        v = str(v or "").strip().lower()
        return v if v in PLOT_THEMES else "exploratory"

    @field_validator("display_unit", mode="before")
    @classmethod
    def normalize_display_unit(cls, v):
        v = str(v or "").strip()
        return v if v in DISPLAY_UNITS else "auto"

    @field_validator("element_labels", mode="before")
    @classmethod
    def clean_element_labels(cls, v):
        if not isinstance(v, dict):
            return {}
        return {str(k).strip(): str(t).strip() for k, t in v.items()
                if str(k).strip() and t is not None and str(t).strip()}

    @field_validator("plot_x_range", mode="before")
    @classmethod
    def check_x_range(cls, v):
        # Two years, ascending; anything else means "the whole study".
        try:
            lo, hi = (int(x) for x in (v or []))
        except (TypeError, ValueError):
            return []
        return [lo, hi] if lo < hi else []

    @field_validator("selected_scenarios", mode="before")
    @classmethod
    def pad_scenarios(cls, v):
        if not isinstance(v, list):
            v = []
        return (v + [""] * MAX_SELECTED_SCENARIOS)[:MAX_SELECTED_SCENARIOS]


class ElementHierarchyRule(BaseModel):
    parent: str
    children: list[str]


class FlowComposition(_Referenced):
    flow_id: str
    values: dict[str, float] = {}  # element_name -> fraction (0.0–1.0)


class McDistribution(BaseModel):
    """An uncertainty distribution attached to a scenario modification.

    This is the *lever* half of the two-kinds-of-uncertainty split:

    * **Background** uncertainty lives in ``CaseStudyConfig.mc_parameters`` and
      applies identically to the baseline and to every scenario, so it pairs
      exactly and cancels in a scenario-minus-baseline difference.
    * **Lever** uncertainty is this: uncertainty about *the intervention
      itself* ("cascading raises recovery to 89% ± 5%"). It has no baseline
      counterpart by construction, which is why it is declared on the
      modification rather than patched into the global MC list from outside.

    ``group`` makes two rows share one draw — the generalisation of
    ``McParameter.flow_group``. Two scenarios whose levers are keyed to the same
    uncertain quantity should carry the same ``group`` so a scenario-vs-scenario
    comparison pairs on it too.
    """

    distribution: str = "normal"  # uniform | normal | triangular | lognormal
    mean: Optional[float] = None
    std: Optional[float] = None
    min: Optional[float] = None
    max: Optional[float] = None
    mode: Optional[float] = None
    group: Optional[str] = None  # shared draw key


class ScenarioModification(_Referenced):
    # Stable row identifier, back-filled on load (see ScenarioDefinition).
    #
    # The editor renders a modification and its uncertainty in two SEPARATE
    # tables, and the second holds rows for only *some* modifications — so
    # positional indices cannot address them: modification 3 may be uncertainty
    # row 1. Form fields are named `mod_{uid}_…` / `unc_{uid}_…` instead, which
    # also means deleting a row needs no renumbering pass at all. That retires
    # the row-dropping trap that positional reindexing kept re-creating.
    uid: str = ""
    parameter_name: str = ""
    parameter_type: str = ""  # "Flow","TC","DSM","FOMP","IS", or "" for auto-detect
    operation: str = (
        "replace"  # scenario engine vocabulary: "replace", "multiply", "add"
    )
    new_value: float = 0.0  # the fixed value; used when `uncertainty` is None
    start_year: Optional[int] = None
    end_year: Optional[int] = None
    # None → deterministic, exactly the pre-existing behaviour. Set → this row's
    # value is drawn per Monte Carlo iteration instead of using `new_value`.
    uncertainty: Optional[McDistribution] = None


class ScenarioDefinition(BaseModel):
    name: str
    modifications: list[ScenarioModification] = []
    # Per-scenario Monte Carlo switch. Lives on the definition rather than
    # positionally in ModelSettings.selected_scenarios so it survives
    # reordering and is visible wherever a scenario is listed. Defaults False,
    # so every existing study keeps today's behaviour (MC runs on the baseline
    # only) with no migration.
    run_mc: bool = False

    @model_validator(mode="after")
    def _assign_modification_uids(self):
        """Give every modification a stable uid, unique within the scenario.

        Back-filled rather than required, so configs written before uids
        existed load unchanged. Duplicates are reassigned too: a uid that
        addresses two rows would let one silently overwrite the other on save.
        """
        seen: set[str] = set()
        for mod in self.modifications:
            if not mod.uid or mod.uid in seen:
                mod.uid = uuid4().hex[:8]
                while mod.uid in seen:
                    mod.uid = uuid4().hex[:8]
            seen.add(mod.uid)
        return self


class McParameter(_Referenced):
    parameter_id: str = ""
    enabled: bool = True  # MC_Parameter_Selection toggle
    distribution: str = "normal"  # uniform | normal | triangular | lognormal
    mean: Optional[float] = None  # normal / lognormal
    std: Optional[float] = None  # normal / lognormal (StdDev)
    min: Optional[float] = None  # uniform / triangular / optional bound
    max: Optional[float] = None  # uniform / triangular / optional bound
    mode: Optional[float] = None  # triangular
    # set | multiply | add. Left out, it follows the parameter kind: flows
    # (F_…) multiply, everything else is set (mc_validation.default_operation).
    operation: Optional[str] = None
    start_year: Optional[int] = None
    end_year: Optional[int] = None
    flow_group: Optional[str] = None  # MC_Flow_Group (optional)
    # Reference member of a normalized group for the sensitivity analysis: this
    # row is left out of the PRCC, and the other members of its group read as a
    # shift of mass from it. Lives on the row (not as an ID list elsewhere) so a
    # process renumbering that renames parameter_id carries it along. Edited on
    # the Sensitivity page; the MC page preserves it on save.
    sensitivity_reference: bool = False

    @model_validator(mode="after")
    def _default_operation(self):
        if not (self.operation or "").strip():
            # Same rule as mc_validation.default_operation (kept import-free).
            pid = (self.parameter_id or "").strip()
            self.operation = "multiply" if pid.startswith("F_") else "set"
        return self


class SensitivitySettings(BaseModel):
    """Relevance rule and fit warning of the PRCC sensitivity analysis.

    Read by ``analysis.sensitivity.sensitivity_options`` (workflow, dashboard).
    """

    min_abs: float = 0.2  # |PRCC| needed to count as relevant
    alpha: float = 0.05  # Bonferroni-corrected p-value threshold
    r2_threshold: float = 0.7  # warn when R² of the rank regression is lower


class ReferenceEntry(BaseModel):
    cite_key: str  # BibTeX cite key from Zotero
    title: str = ""
    authors: str = ""  # formatted author string, e.g. "Bai et al. (2019)"
    year: str = ""
    item_type: str = ""  # article-journal, book, report, …
    doi: str = ""
    note: str = ""  # free-text: which value/table this reference supports


class CaseStudyConfig(BaseModel):
    schema_version: str = "1.0"
    name: str
    description: str = ""  # free-text notes about the study (e.g. tutorial context)
    group: str = ""  # optional display grouping on the case-study index page
    # Tutorials and test fixtures ship read-only: every save is refused unless
    # BIODYM_EDIT_TUTORIALS=1 is set; readers duplicate them to experiment.
    readonly: bool = False
    model: ModelSettings = ModelSettings()
    processes: list[Process] = []
    flows: list[Flow] = []
    transfer_coefficients: list[TransferCoefficient] = []
    element_hierarchy: list[ElementHierarchyRule] = []
    flow_compositions: list[FlowComposition] = []
    flow_data: list[FlowDataEntry] = []
    bom_assembly: list[BomAssemblyEntry] = []
    scenarios: list[ScenarioDefinition] = []
    mc_parameters: list[McParameter] = []
    sensitivity: SensitivitySettings = SensitivitySettings()
    initial_stocks: list[InitialStockEntry] = []
    references: list[ReferenceEntry] = []
