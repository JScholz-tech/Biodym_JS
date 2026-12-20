# Changelog

All notable changes to BioDYM will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

## [1.6.2] - 2026-12-20

### Added
- Benchmark study `BM10_aiphoria_Sawnwood`: the illustrative sawnwood example of
  aiphoria 1.1.1 (Orfanidou and Järvikylä 2026, JOSS) with a construction stock
  whose retired wood is partly sawn again (second use cycle). bioDYM matches
  aiphoria to 1e-15 for stocks, stock outflows, the recycled flow and
  incineration, baseline and residue scenario (`04_tests/benchmarks/test_b_aiphoria.py`,
  reference values in `bm10_aiphoria_reference.csv`). The loop through the stock
  costs one solver pass. Variants document where the tools part: a loop without
  a stock (bioDYM solves it within the year, aiphoria stops) and a stock that
  releases wood in its entry year (aiphoria sends that part to a virtual flow).
  Processes carry aiphoria's node names, and the sawnwood import is an Input
  process of its own, so the flow diagram shows the same nodes as aiphoria's.
- Benchmark data `05_docs/benchmarks/`: per test of the article's SI2 the study,
  the reference values, the point-by-point comparison, figure data and the
  scripts for benchmarks computed outside bioDYM (SALib, R). Third-party input
  files are linked, not shipped.
- Dashboard: the Stock Analysis table (Indicators tab, KPI export) has a column
  `Net_Stock_Change` (final minus opening stock, the ΔS of a stock figure), and
  the Scenarios tab a table "Net stock change by scenario" (processes x runs,
  one constituent).
- SystemDefiner start page: "From a file" creates a study from a study YAML
  (validated as it is, saved under the new name) as well as from Excel.

### Changed
- README: a new opening says in a few lines what bioDYM does, with a dashboard
  screenshot (tutorial T30, `05_docs/img/`) and the three main features (loops
  solved within each year, constituent hierarchy, first-order decay inside the mass
  balance). The two Quick Start sections are merged into one. Key Features follow the
  terms of the JIE article (multi-level constituent hierarchy, fixed-point system
  solver, first-order mineralization process) and name the ten benchmark studies
  BM01 to BM10. The README spells the System Definer as in the article.
- Creating a study from an Excel Systemmanager is deprecated (removed in
  v1.7.0); the start page says so.

### Removed
- `analysis/cuf.py` and its exports from `analysis`: an early draft of a carbon
  utilization indicator that no bioDYM code used.

### Fixed
- Flow Compositions and Initial Stocks editors: a child set below the top level may be partial,
  as in the engine (DM -> TC leaves "remaining DM"). A child sum under 100 %
  is shown as "remaining <parent>" instead of an error; only a sum above
  100 % is flagged. Studies with `TC` under `DM` no longer show a false issue
  on water and nutrient inputs.
- Dashboard status line and Checks tab: the constituent hierarchy warns only
  where a complete child set drifts from its parent (as
  `validate_exhaustive_hierarchy`). The remainder of a partial set (DM -> TC,
  "remaining DM") is reported as expected, not as "⚠ ... untracked remainder"
  on almost every flow-year.
- The Transformer ratio check (TC/DM on outflows) uses a Transformer's declared
  expected inflow composition when there is one. Before, an upstream mix of a
  pure-carbon and a carbon-free input made it assume C/DM up to 1.0 and warn
  about a char with more carbon than dry matter.
- SystemDefiner: year and value fields of Input Data and the name, shape and scale fields of
  DSM categories were too narrow and cut off their values ("202…", "67.6…"). The
  MC Parameters page uses up to 1400 px, so parameter names and distributions are
  no longer cut off. The year axis of the Input Data chart shows 2025, not 2,025.
- Dashboard: tab labels take the width of their text, so "Flows & Processes" and
  "Process Models" are no longer cut off.
- Monte Carlo on a `Splitter_Remainder` (or `Transformer_Remainder`) share
  with a year window (`start_year`/`end_year`) no longer trims the sampled
  distribution. The check that the shares of a role process leave a
  non-negative remainder compared the drawn value with every year of the run,
  including years outside the window where the draw never applies; when a
  sibling share was large there (e.g. a landfill share that is non-zero only
  before 2005), every draw above `1 - sibling` was redrawn, so the upper part
  of the range never occurred and the run still reported success (the redraws
  were only visible in the `role_redraws` column). The check now uses the
  drawn value inside its window and the baseline series outside, as the solver
  does. Runs without windows, or with draws that fit in every year, are
  unchanged.
- Tutorial `T14_References`: the FOMP process "Soil (FOMP)" had no stock, so
  the carbon its decay pools retain was booked nowhere and the dashboard
  reported a failed mass balance (633 Mg over 101 years). It now has
  `stock: Stock`; flows are unchanged, the pool stock appears as `S_3`.
- Dashboard Checks tab: a process inside a recycling loop no longer fails the
  mass balance when its residual is the one the fixed-point solver's stop rule
  allows. Such processes show `PASS (solver tolerance)` and the status line
  reads "✓ Mass balance (within solver tolerance)"; a smaller `solver_rtol`
  shrinks the residual. The bound is Σ over years and over the process's flows
  of `atol + rtol·|F|` (`engine.convergence.process_balance_bound`), granted only
  for a converged run; anything above it still fails. Tutorial
  `T32_Circular_Flows` (rtol 1e-5, 17 passes) was affected. The verdict now
  lives in `reporting.validation_summary.mass_balance_table`.
- The parameter overview export named a file outside bioDYM as its notation
  reference. It now says that the § numbers of the Ref. column refer to the
  bioDYM formula reference, which is not yet published.

## [1.6.1] - 2026-11-05

### Fixed
- A scenario modification with a year window (`start_year`/`end_year`) on a
  value that holds one number for the whole run now stops the scenario with a
  `ValueError` naming every such row, instead of printing a warning and applying
  the change to every year. Mostly this hits a TC of a process with
  `tc_config: Static`: a "stop from 2075" scenario changed the result from the
  first year on. DSM/FOMP constants and initial stocks are covered by the same
  rule (SystemDefiner check R8 already reported all of them as errors). The
  fix for a TC is to switch the process to dynamic TCs; elsewhere, remove the
  window. Paired MC × scenario runs check this before the first iteration.
- A `BOM_Assembler` built nothing when the product element sits at the top of
  the element hierarchy with no parent (e.g. `{parent: Laptop, children:
  [Battery, Carcass]}`): its components were scaled from 0, the target flow was
  0 and the whole inflow went to the residue flow, with the mass balance still
  closing. An element without a parent is now a child of `material`, as
  everywhere else in the engine. Studies that declare the product under
  `material` were not affected (#4).

## [1.6.0] - 2026-10-31

### Added
- New process logic **`Splitter_Remainder`** (name provisional; one constant,
  `engine.flow_roles.SPLITTER_REMAINDER_LOGIC`) — a Splitter whose remainder outflow
  takes whatever the others leave. Each outflow is a *share* (one material
  coefficient, applied to all elements alike; composition is inherited) or the
  single *remainder* (inflow minus the shares, every element, no coefficient).
  Why: a plain Splitter has fixed coefficients per outflow, so in Monte Carlo
  drawing only one share (a recycling rate α) leaves its siblings fixed — the
  shares no longer sum to 1 and mass is created, and `normalize_tc_updates` only
  warned; drawing all and normalising distorts the drawn distribution
  (α_eff = α/(α + c)). Here only the shares are drawn, the remainder follows in
  every draw, role processes are not normalised, a draw with shares above 1 is
  redrawn and counted (`role_redraws`), and no MC coverage warning fires. A
  deterministic run with shares above 1 is an error naming the process. Built on
  the flow-role machinery of `Transformer_Remainder` (same YAML
  `amount: remainder`, `2_5_Flow_Roles` sheet); no pure scope. Scenario Manager:
  shares addressable, the remainder is not. TC editor: share / remainder per
  outflow, material column only, shares checked ≤ 100 %. New tutorial
  `T34_Splitter_Remainder` with a closed-form test and golden reference.
- New process logic **`Transformer_Remainder`** — a Transformer
  whose outflows follow a rule on the inflow composition. Use it when a
  coefficient of a regular Transformer would have to be computed from the inflow
  composition (e.g. the DM share of a carbon-only gas). Each outflow gets a
  *scope* — all elements, or *pure* in a set S (the flow carries only S and the
  elements below it; its parents are summed, so a gas pure in TC has DM = TC) —
  and an *amount* — a *share* (coefficient × inflow) or the *remainder* (inflow
  minus every other outflow, no coefficients). Pure and remainder flows are
  derived from the actual inflow in every solver pass, so a rule like "only
  carbon goes to the atmosphere" holds in scenarios, every Monte Carlo draw and
  for any inflow composition — hand-fitted per-element coefficients only matched
  one. The regular `Transformer` is unchanged. YAML: `scope` / `pure_elements` /
  `amount` on a TC row (omitted when default); engine input sheet
  `2_5_Flow_Roles`. Setup rejects roles on any other logic, the logic without
  exactly one all-scope remainder, overlapping pure sets, coefficients on a
  remainder flow and share flows missing an element coefficient. Its share
  coefficients are never renormalised (loader, MC, health checks); an MC draw
  whose shares exceed the inflow is redrawn and counted (`role_redraws`). TC
  editor: role per outflow, derived rows greyed, shares checked ≤ 100 %. New
  tutorial `T33_Transformer_Flow_Roles` (partial drying, pyrolysis with a rising
  inflow C/DM, scenario, MC) with a closed-form test.
- Solver: every solve now checks that no flow carries more of a child element
  than of its parent (e.g. more TC than DM), on **every** node of the element
  hierarchy — including partially tracked ones like DM → {TC}, which the
  existing check skips because "less" is legitimate there. "More" never is, and
  it is what independently set or sampled per-element TCs on one Transformer
  outflow produce. Every element still balances on its own, so the mass-balance
  check could not see it. Raises with `solver_strict`, warns otherwise. Monte
  Carlo never raises (a skipped iteration would bias the results) but records
  `hierarchy_over_flow_years` per iteration and reports how many iterations are
  affected. All tutorials and benchmarks pass the check; MC goldens gain the new
  all-zero column, existing values unchanged.
- Monte Carlo: FOMP and DSM constants can share one draw (`MC_Flow_Group`,
  "Shared draw" column in the SystemDefiner), as flows already could. Use it
  when two processes model the same thing — e.g. two SOC pools of one soil, split
  only to keep straw origins apart: drawn independently, the same soil decayed at
  two rates in one run. Members must be of one kind and, for FOMP/DSM, carry the
  same distribution and parameters; TCs still cannot share a draw (they are
  renormalised across their siblings). The unpaired sampler now resolves a group
  from the same member as the paired one.
- FOMP processes can start with an initial stock: the same Initial Stock tab
  and `initial_stocks` entry as DSM (stock config `Stock_with_InitialStock_Decay`),
  plus a FOMP-only `labile_share` (default 0 = all recalcitrant).
  `fomp_model.equilibrium_stock()` gives the steady state of a constant inflow,
  for a soil pool that is already in equilibrium with current practice.
- Benchmark study `BM07_Sensitivity_Linear`: four normal inflow multipliers
  into one sink, so the final stock is exactly linear and the Spearman and PRCC
  values are known in closed form. Used to verify the sensitivity analysis
  (bioDYM's PRCC/Spearman agree with R `sensitivity::pcc` to 4e-16).
- Benchmark study `BM09_Cohort_Composition`: two product generations with
  different water and carbon content feed one use phase while the mix shifts.
  bioDYM keeps each age cohort's composition and matches the exact solution and
  flodym to 3e-16; a well-mixed stock would misplace the end-of-life carbon by up
  to 39 % in single years.
- Sensitivity analysis diagnostics (`compute_sensitivity`):
  - **Normalized groups of three or more** (TCs of one process, DSM splits) are
    detected from the data and marked in a new `group` column, with a warning:
    each member is nearly fixed by the others, so its PRCC is biased towards zero
    (0.29 instead of 0.76 in a three-way straw split). New `reference_members=`
    leaves one member per group out; the others then read as a shift of mass
    from that reference. The reference changes the meaning and, for some
    outputs, the sign — name it when reporting. Workflow: `SENS_REFERENCE_MEMBERS`.
  - **`r2_rank`**: R² of the rank regression per output — how much a monotonic
    model explains. Warning below `r2_threshold` (default 0.7).
  - **`prcc_p_adj` and `relevant`**: p-values Bonferroni-corrected over every
    test in the table; `relevant` needs |PRCC| ≥ `min_abs` (0.2) and corrected
    p < `alpha` (0.05). With many runs, negligible effects become significant,
    so the effect size is the binding criterion.
  - The tornado fades bars that are not relevant, shows R²_rank in its title and
    marks unresolved group members with ⚠; the Excel export gains a
    `1b_Rank_R2` sheet and the rules in its notes; the dashboard shows badges
    for unresolved groups and poor fits.
- SystemDefiner page **5 · Sensitivity**: lists the normalized groups found in
  the config (TCs that cover every outflow of a process, DSM inflow splits with
  every category sampled; zero-width members do not count) and lets you choose
  one reference member per group, plus the relevance rule (|PRCC|, α, R²_rank
  threshold). The sampled inputs are shown read-only. The choice is stored with
  the study (`sensitivity_reference` on the MC row, a `sensitivity` block) and
  used by the workflow, the dashboard, the tornado and the Excel export
  (`analysis.sensitivity.sensitivity_options`); the workflow's
  `SENS_REFERENCE_MEMBERS` now only overrides it. The health report warns about
  groups of three or more without a reference and errors on two references in
  one group.
- **Plot settings per study** (SystemDefiner · 1 General · Plots): layout
  (exploratory, or JIE at the true 174 mm column), display unit (axes converted
  from the unit of measurement: g … Tg), reference year of single-year plots
  (default: end year), time-axis window, and a readable name per element in the
  element list ("Dry matter", "Total carbon", or your own). The workflow's
  `PLOT_THEME` / `DISPLAY_UNIT` now override the study only when set.
- **Export figures**: one button in the dashboard (a checkbox per tab) and a new
  workflow section 5.4 write every shown figure in the JIE spec (SVG + PNG at
  600 DPI) to `02_output/<study>/figures/`, whatever is on screen;
  `run_info.yaml` records the plot settings and the files. The per-plot export
  buttons are gone.
- Stock plots hide the system boundary by default (a switch shows it); the stock
  overview sums the system without the environment.
- Scenario plots with more than three scenarios draw one panel per flow or stock.
- `04_tests/plot_harness.py` renders every dashboard plot and checks units, IDs,
  palette, legend and MC notes; `plot-check` skill for the visual review.
- Flow roles (share, pure, remainder) can be set in the dynamic TC editor as in
  the static one; a remainder flow has no numbers, shares are checked per year.
- Study overview: one card per SystemDefiner section with its state (ok,
  warnings, errors, empty) and its checks.
- `uv run biodym --open browser|editor|none` (default `$BIODYM_OPEN`, else
  browser); `editor` relies on VS Code opening the localhost link itself.
- ODYM (`06_framework/ODYM-master_20241127/`) ships its upstream MIT licence and a
  `PROVENANCE.md` naming the upstream commit and the local changes (formatting,
  unused imports and debug prints removed).

### Deprecated
- **Excel workbooks as model input** (Excel Systemmanager, `.xlsm`/`.xlsx`). They still
  load in this version, but `config.load_configuration` now raises a `FutureWarning` and
  prints a line naming v1.7.0, which removes Excel input. The SystemDefiner with
  `config.yaml` is the model input; an existing workbook can be imported there once.
  The workflow notebook's default input is now `T01_First_MFA/config.yaml` instead of
  the Excel template; README, GETTING_STARTED and `01_data/01_input/README.md` describe
  the YAML path first. A parity check found no engine input that exists only in Excel.

### Fixed
- Plot axis labels keep the case of the study's own elements: a chemical element such
  as Cu was labelled "CU (kt CU yr⁻¹)", because the plots pass element names in
  upper case and only the built-in names (TC, DM …) were restored. The study's
  element list is now registered with the plot settings.
- **KPI `Initial_Stock` is the opening stock.** `calculate_stock_analysis` reported
  the stock at the end of the first year (ODYM stocks are year-end values), so a
  study without an initial stock showed the first year's inflow there. It is now
  the end-of-first-year stock minus the first year's change, i.e. the defined
  initial stock (0 without one); the old value stays as `First_Year_End_Stock`.
- **Scenario editor: value bounds follow the operation.** A negative `add` delta or
  a `multiply` factor above a TC's maximum could not be saved; `replace` keeps the
  parameter's bounds, `multiply` takes a factor >= 0, `add` any delta.
- **Paired Monte Carlo: an untouched bounded TC group no longer differs between
  baseline and scenarios.** The rejection retry of a bounded TC group
  (`normalize_tc_updates`) and the Σ > 1 redraw of a remainder-role group drew
  from a stream keyed per *system*, so in every iteration whose first draw was
  rejected the baseline and each scenario retried with different numbers —
  although no scenario touched the group (JIE R1 paired run: 86 of 2,000
  iterations). The streams are now keyed per group (element, process, inflow,
  window). Plain MC is unchanged. New result columns `tc_rejection_fallbacks`
  and `physical_bound_clamps` (totals in `mc_summary`) make the two silent
  sampling fallbacks visible; both are 0 in a healthy run.
- Monte Carlo **lognormal with Min/Max is truncated, no longer clipped.** Clipping
  put the tail mass exactly on the bound (up to 29.5 % of the draws of one
  Wood_BB_STAN TC at 1.0). Inverse-CDF sampling in log space, one uniform per
  draw. The glossary said lognormal `mean`/`std` describe the value itself; they
  are μ and σ of ln(x) (median e^μ) — texts corrected, the code always used log
  space. DSM/initial-stock `LogNormal` keeps value-space mean and std.
- Monte Carlo: a row **without an operation** now follows its parameter kind —
  flows `multiply`, everything else `set` — in the SystemDefiner, both YAML
  loader paths and the Excel import, as the engine always did. Before, an `F_`
  row with N(1, 0.1) and no operation set the flow to about 1, and an Excel
  import turned a blank flow operation into `set`. Stored studies name their
  operation and are unchanged.
- Monte Carlo: a TC row whose ID names no transfer coefficient of the model was
  drawn, written to the results as a `_sample` column and **never applied**, with
  no warning — typically the legacy form `TC_02_01` in a model whose TCs are
  element-prefixed (`TC_E1_02_01`). The pre-flight check now stops with an error
  that names the row and suggests the matching ID. Studies that carry such rows
  had no uncertainty on those TCs.
- The sensitivity tornado did not react to its dropdowns under Voilà: it now
  draws a new figure per selection instead of updating a `FigureWidget` in
  place. The heatmap labels flow-group and two-member aliases (`(+1)`) and
  unresolved group members (`⚠`) like the tornado.
- **Static figure exports were always 700 × 500 px**: kaleido ≥ 1 ignores the
  figure's own size. Exports now have the size they ask for (the "unreadable"
  Sankey exports came from this).
- The JIE theme rescaled every axis to Gg, assuming data in Mg — a kg or kt study
  was mislabelled by a factor of 1000, and `set_theme("jie")` silently dropped the
  config unit. LFG, BOM and replacement-rate plots ignored the display unit.
- Two LFG plots (IPCC vs MFA, fraction breakdown) crashed with
  `No module named 'element_utils'` outside the tests.
- Labels: names instead of raw IDs (`Landfill (S_3)`, `Flow F_00_01`,
  `Process 1`); flows carry yr⁻¹, stocks do not; year axes no longer read
  "2,030"; two flows on one route no longer share one legend name.
- Monte Carlo plots say "95 % interval" (and "50 %" for the inner band of the
  time paths) instead of "confidence", and show "n = … iterations, seed …".
- **FOMP counted `Ash_content` and `TIC` twice.** Both are inert in FOMP, but the
  pools were fed the full DM and TC inflow, so ash and TIC also decayed into the
  outflows (TIC labelled as TOC) while the stock added them on top: the process
  lost its mass balance whenever either element existed. The pools now receive
  DM − Ash − TIC and TC − TIC. FOMP also runs without WC. No shipped study
  combines FOMP with ash or TIC.
- **DSM cohort initial stock used only the first lifetime category**; further
  categories and their `inflow_split` were ignored. It now uses every category
  with the same split and lifetimes as the inflow. In a year where every DSM
  outflow TC is 0 the outflow vanished while the stock still dropped; such years
  now fall back to an equal split, with a warning.
- **BOM_Assembler with several target products** sized each target against the
  full inflow, so two targets could claim the same mass (output up to twice the
  inflow). Targets are now filled in configuration order from what the earlier
  ones left. A parent with BOM fraction 0 no longer makes its children read
  their parent-relative fraction as a fraction of material. No shipped study has
  more than one target.
- **Input_Substitution passenger elements** listed before their parent (TOC
  before TC) read a parent that was still zero and were never consumed; they are
  now computed parents first.
- **A `Pass-through` with two or more outflows** copied the whole inflow onto
  each of them and created mass; the solver now stops and points to `Splitter`.
  A TC-driven process whose inflow is zero kept the outflows of the previous
  pass (stale mass after an MC or scenario `set 0`); zero inflow now gives zero
  outflow.
- Monte Carlo `add`/`set` flow updates in a year where the flow had no material
  gave material > 0 with all constituents 0; such years now take the flow's
  content fractions (else its mean composition, else a warning).
- Paired MC × scenario dropped a scenario's initial-stock modification and solved
  with the baseline opening stock.
- LFG warns when the carbon derived from DOC exceeds the TC entering the landfill
  (more carbon could leave as gas than entered; the TC stock went negative
  silently).
- Exported Sankeys of a constituent other than material had material-coloured
  links (colour lookup was case-sensitive).
- SystemDefiner: saving an `Input_Substitution` process that is not process 0
  deleted the demand series on its residual outflow and the compositions of its
  outflows.
- SystemDefiner: MC and scenario number inputs rejected values finer than the
  catalog step and blocked the whole form without a message (deleting a row was
  silently lost too); all steps are now `any`.
- Excel import lost the flow roles and the `inflow_id` of input-specific TC rows.
- `Stock_with_InitialStock_Decay` with inflows: the initial stock was re-read
  from the solved year-0 stock on every solver iteration and grew by one
  inflow cohort each time (1,000 Mg became 6,200 Mg after 52 iterations in a
  test case). It is now registered once (`initial_stock_engine.opening_stock`).
- `Stock_with_InitialStock_Cohort` mirrored the age distribution: ages were
  handed to ODYM in age order, which ODYM reads in birth order, so a young stock
  retired as if old (mean age 2 of 12 → 67 % gone in year 1). Symmetric
  distributions such as T07's hid it.
- Scenario modifications of an initial stock (`P##_IS_*`) were computed and then
  dropped — the scenario ran with the baseline initial stock.
- FOMP TC pools started at 0 even when a DM initial stock was given.
- Importing a YAML study dropped the references of its initial stocks.
- **Scenario year windows that cannot apply are reported.** A window on a DSM or
  FOMP constant or an initial stock was ignored without a message (the change
  applied to every year); on a static TC only a log line said so. The
  SystemDefiner now reports each such row as an error, and the engine prints a
  warning; results are unchanged. Year windows work on flows and dynamic TCs.
- **Monte Carlo and scenario rows that never reach the result are reported.**
  Rows that were drawn (or written) and then had no effect now stop the MC
  pre-flight check, and the SystemDefiner reports them: a change on a flow the
  solver recomputes (any outflow of a process that is not a boundary process,
  a DSM_Component spare-part flow, an Input_Substitution consumed or surplus
  flow; scenarios get a warning in the engine), a year window on a static TC
  (the draw was dropped), a DSM or FOMP name the logic does not read or a
  process without those settings, a flow content fraction, an initial stock,
  and a name that matches no parameter (before: a warning). A draw without a
  year window on a time-varying dynamic TC, which replaces its whole series
  with one constant, and a Weibull or standard-deviation draw the category's
  lifetime type does not use are warnings. A FOMP process without a stock is a
  health warning: its pool was not booked.
- **A FlowCap cap without a `cap_tc_id` can be changed.** The SystemDefiner
  offered it as `TC_Cap_<process>`, but the engine registered a cap only with an
  explicit ID, so scenario and MC changes were dropped. The cap now registers
  under that default ID; results without such changes are unchanged.
- **An unknown DSM lifetime type stops the run.** ODYM matched no distribution
  for a misspelt type and the category's survival dropped to zero without a
  message (-20 % stock on T04); the engine now raises and the health check
  reports an error. Transfer coefficients on a process with TC configuration
  "No TC" are ignored as before, but the health check now warns and the loader
  says so outside debug mode.

### Changed
- **SystemDefiner sections numbered by position, registered by key.** The public
  SystemDefiner has six sections; the Indicator Frameworks section is gone and
  References is section 6. Private tracks add a section with
  `nav.register_section(..., before="references")` and sub-pages with
  `nav.register_subtab(<section key>, ...)`; health issues and the overview refer
  to sections by key. Section 5 is "Scenario, Uncertainty & Sensitivity
  Management"; the System KPI description moved to 2 · Calculation Settings.
- **Process-logic menu grouped**: Boundary, Routing, Flow splitting, Flow
  transformation, Stocks and decay, Special, in the same order in the Glossary.
  Dropdowns show the bare name; the short description is the tooltip and leads
  the help line. The input-specific logics can be chosen for new processes again
  (created with static TCs; time-varying per-inflow shares stay YAML-only).
  Logic names are unchanged.
- **Wording.** Nodes of the composition tree are called constituents in the
  SystemDefiner, dashboard and plot labels (YAML keys and code names unchanged);
  visible texts and plot titles no longer use the long dash as punctuation or
  separator; new studies start with neutral hierarchy level names ("Level 1" ...).
- **Dashboard KPI tables** are formatted (display unit of the plots, thousands
  separators, sensible precision, residue below 1e-15 as 0) with a Decimals
  selector; the Excel export keeps raw numbers.
- **Initial stock page**: the quantity is entered in a selectable unit and the
  FOMP labile share in %, both stored unchanged unless edited;
  `Stock_with_InitialStock_Decay` is explained per logic (DSM: one cohort of age
  0; FOMP: decay in the pools).
- Dashboard: the paired scenario comparison (levels and per-iteration effects)
  moved to Uncertainty → Scenarios; the separate "Scenario effects" tab is gone.
- `01_data/02_output/` ships one README describing the per-study layout and
  `run_info.yaml` instead of six empty folders of the old flat layout.
- **Benchmark studies renamed BX → BM and completed** (group "Benchmarks",
  read-only; numbered in the order of Table 2 of the JIE article, details in its
  Supporting Information S2): `BM01_IPCC_HWP_Italy` (IPCC HWP spreadsheet,
  Italy, approaches A and B; replaces `BX07`), `BM02_ODYM_T1_Recycling_Loop`
  (was `BX01`), `BM03_ODYM_T6_MaTrace_Steel` (ODYM tutorial 6 with scenario
  Efficient; replaces `BX06`), `BM04_ODYM_T2_Alloying_Elements` (was `BX02`),
  `BM05_UMP_WEEE_Composition` (Urban Mine Platform product composition, four
  levels), `BM06_Uncertainty_STAN` (Monte Carlo vs STAN error propagation, with
  `Splitter_Remainder`), `BM07_Sensitivity_Linear` (was `BX08`),
  `BM08_ODYM_T3_Steel_Stocks` (was `BX03`), `BM09_Cohort_Composition` (was
  `BX09`). Studies saved under a `BX` name are no longer tracked; the reference
  scripts stay outside the repository.
- **DSM_Component: component replacement per product cohort (renewal process)
  instead of a stationary rate. Results of every DSM_Component study change.**
  Before, a component was replaced at the rate stock / mean lifetime from the
  first year on. A benchmark against the exact renewal process showed that this
  overestimates replacements also in a stable stock — the first component comes
  with the product and the last one is not replaced: +10–25 % for cartridge-type
  parts, +36–70 % for parts that live half as long as the product or longer.
  Now every product cohort carries its own renewal: no replacement in the
  purchase year, replacements follow the component's lifetime distribution and
  stop when the product leaves. New per-component fields `lifetime_type`
  (Exponential — the default —, Fixed, Normal, LogNormal, Weibull) and
  `lifetime_std` (SystemDefiner: "Distribution" and "Std" columns in the
  component table). Exponential keeps the former constant rate, but applies it to
  the products in use during the year: in T15 the replacements start one year
  later (5 × min(n, 10) Mg/yr instead of 5 × min(n+1, 10)) and reach the same
  50 Mg/yr; with a Fixed 2-year cartridge 40 Mg/yr (4 per printer). A replacement
  keeps the composition of its own product cohort. A pre-existing (initial) stock
  keeps the stationary rate (its age structure is unknown). Tutorial T15 text and
  golden updated.
- **Solver: default cap 500 passes instead of 30.** Strong recycling loops
  (above ~80 % recycled) did not converge within 30 passes and bioDYM only
  warned — a benchmark on 300 random loop networks found errors up to 26 %. Every
  converging study stops long before the cap, so their results and run times are
  unchanged. Configs store the cap explicitly: the tutorials are updated; **for
  your own studies, set "Max iterations" to 500** on the Calculation Settings page
  (the model checks now warn below 100).
- Solver: a run whose largest change per pass stops shrinking (a loop without
  enough outflow, an oscillating FlowCap/BOM/Input_Substitution process) is
  stopped after 50 passes with a clear message instead of running to the cap.
- The dashboard's status line and Checks tab report whether the solver
  converged.
- **Initial stocks follow ODYM's convention for every process logic**: stocks at
  the end of a year, flows during the year, and the initial stock is the stock
  at the end of the year *before* the first simulation year (ODYM,
  `compute_stock_driven_model_initialstock`). It therefore already releases in
  the first year, and inflow − outflow = ΔS holds in every year, the first one
  included — for DSM it was off by the whole initial stock in year 0. DSM
  results with an initial stock shift by one year (T07, T14 goldens
  regenerated). The Monte Carlo mass-balance check now covers year 0 as well.
- Initial Stock tab: the Decay variant no longer shows a "decay constant" — the
  engine never used it (the stock leaves along the process's own DSM lifetime or
  FOMP pools). The Cohort variant offers the distributions the engine supports
  (Normal, LogNormal, Uniform, Exponential with its age scale); Weibull was
  offered but failed with an error.
- **Plots look different**: one colour-blind-safe palette (Okabe-Ito, then Paul
  Tol muted) with fixed element colours, theme fonts and grid on every subplot
  axis, black text, legends below the plot. The Time Paths band is now the 50 %
  interval (was 75 %). Figures made for the paper should be exported again.

### Removed
- The public Indicator Frameworks section of the SystemDefiner (page
  `/<study>/indicators`); its System KPI text is a card on Calculation Settings.
- `06_framework/bioDYM_add-on/` (never imported) and its `sys.path` entries.
- `05_docs/GETTING_STARTED_FROM_ZERO.pdf` (the Markdown file is maintained) and
  `05_docs/biodym_manual.pdf` (out of date; a rewritten manual follows, the old
  one stays in the v1.5.1 archive). Start with `GETTING_STARTED_FROM_ZERO.md`,
  the in-app tutorials and the SystemDefiner Glossary.
- Dead or broken code without a caller: `02_src/main.py`, `02_src/main_cli.py`
  (crashed on every input; use `uv run biodym`), `utils_dynamic_tc_preview.py`,
  `plotting/enhanced_sankey.py` and `visualization_loader.py`,
  `plot_system_efficiency_metrics`, `utils.ScenarioManager` and its helpers,
  `build_tc_info_map` (always empty, so the step it fed never changed a result),
  `enhanced_input_validation`, `scenario_engine.generate_scenario_comparison_visualizations`
  and `get_scenario_summary`, `utils.validate_configuration`,
  `print_configuration_summary`, `create_progress_tracker`,
  `system_setup.create_dynamic_tc_parameters_from_2_4_format`.

---

## [1.5.1] - 2026-10-04

Verification release. Adds the cross-tool benchmark studies and the FOMP inflow
timing, and **fixes defects that change results** (see *Fixed*): studies with
LogNormal DSM lifetimes, with an LFG landfill, or using tutorial T15 should re-run.
Studies without these features are unchanged (all other tutorial goldens are
byte-identical).

### Added
- `uv run biodym` starts the SystemDefiner and the dashboard together on every
  platform: free ports are chosen automatically, each app is told where the other
  runs, the browser opens on the SystemDefiner, and Ctrl+C stops both.
- SystemDefiner: two-level tab bar with the numbered study sections, a study menu
  (Open in Dashboard, Download config.yaml, Copy config path, Duplicate, Replace
  config), the bioDYM logo and a favicon.
- SystemDefiner: every save returns to the same page with a "Saved" confirmation;
  long forms keep the save button in view and warn before leaving with unsaved
  changes.
- SystemDefiner: the study overview is a read-only summary — one status line per
  section, the diagram, the description and the model checks. New pages:
  General System Configuration, Calculation Settings (module switches incl. LFG,
  which scenarios run and with paired Monte Carlo, Monte Carlo and solver
  settings) and Indicator Frameworks. Per-process pages share one header with
  their inflows, outflows and tabs (Parameters, Transfer Coefficients, BOM,
  Initial Stock).
- SystemDefiner: tutorials and test fixtures ship read-only. Saving is refused;
  "Duplicate as my study" creates an editable `My_<tutorial>` copy. Maintainers
  unlock them with `BIODYM_EDIT_TUTORIALS=1`. Names starting with `T` and two
  digits are reserved for tutorials.
- SystemDefiner: the start page welcomes new users with the tutorials as cards,
  grouped by topic; process logic, stock and TC dropdowns explain each option,
  and the Glossary is generated from the same term catalogue
  (`systemdefiner/content/terms.yaml`).

- SystemDefiner: every model check names the section it belongs to and links
  to the page that fixes it. The overview lists the checks under their section
  (long lists collapsed), and the tab bar marks sections with errors.

- Dashboard: a study picker (recently used, own studies, tutorials by topic, or any
  Excel/YAML file) replaces the path field; the SystemDefiner's "Open in
  Dashboard" preselects the study without running it. Tabs follow the reader's
  questions: Scenarios (including the paired-MC effect), Uncertainty (Monte Carlo
  run, distributions, time paths, flow spread, output comparison), Sensitivity
  (PRCC), Indicators and Checks; the checks verdict appears in the status line.
  Seed and iterations are taken from the study only.
- Exports from the dashboard and the workflow go to
  `01_data/02_output/<study>/`, with a `run_info.yaml` naming the configuration
  (SHA-256), bioDYM version, solver result and Monte Carlo seed.

- Dashboard: the system flow chart (Graphviz) appears in the Overview tab as soon
  as a study is chosen, before any calculation.
- Dashboard: one year, element and boundary selection drives every Uncertainty and
  Sensitivity view (values are read from the stored series of each iteration, no
  re-run). New summary table (deterministic value, median, 95 % interval, CV, flag
  when the deterministic run lies outside the band); distributions and time paths
  show median, 95 % band and the deterministic run; flow spread ranks by size or
  relative uncertainty; output comparison and paired scenario effects lead with a
  plain-language result; sensitivity tables, heatmap and tornado use readable names
  and grey out non-significant inputs.
- Cross-tool benchmark studies `BX01`–`BX07` (read-only, group "Benchmarks"):
  rebuilds of ODYM tutorials 1, 2, 3 and 6 (also flodym examples 1–3) and of
  the IPCC Tier 2 harvested-wood-products calculation after Pilli et al. (2015)
  with FAOSTAT inflows. Each config carries its sources and the expected results.
- FOMP inflow timing per process (`fomp.inflow_timing`, dropdown in the FOMP
  parameters): `start` (default, unchanged: the year's inflow decays for the
  whole first year, as in RothC and UNFCCC AM-Tool-04), `middle` (inflow on
  1 July, flodym's default) or `uniform` (inflow spread over the year, IPCC 2006
  Vol. 4 Eq. 12.1). With `uniform`, benchmark BX07 reproduces the IPCC
  harvested-wood-products equation exactly.

### Fixed
- **Results change for studies with LogNormal lifetimes.** A LogNormal DSM
  lifetime now has the entered mean and standard deviation. ODYM converts
  Mean/StdDev with the ratio inverted (σ² = ln(1 + Mean²/StdDev²)), and bioDYM
  passed them through unchanged, so "LogNormal 20/5" had a standard deviation
  of 80 years and a median of 4.85 years. bioDYM now hands ODYM
  StdDev' = Mean²/StdDev, which yields the textbook distribution. Affects the
  T04 and T15 tutorials and every study with a LogNormal category or initial
  stock; other lifetime types are unchanged.
- **Results change for studies with an LFG landfill.** (1) Decayed carbon that
  did not leave as methane was lost: methane oxidised in the cover soil (OX),
  carbon decomposed aerobically (1 − MCF) and the share discounted by the model
  correction φ now leave as CO2, so CH4-C + CO2-C equals the decayed carbon
  (CH4 is unchanged). (2) The landfill never held a stock: ash, inert dry matter
  and undecayed carbon were booked nowhere and ODYM's mass balance did not close
  (T13: 369.6 of 1,000 Mg unbooked by 2125). The LFG process now writes its
  stock; T13's landfill is set to `Stock`, and the model checks warn when an LFG
  process has no stock.
- Tutorial T15 "DSM components" was a copy of T04 and never used the
  DSM_Component logic. It now models printers with replaceable cartridges
  (spare parts in, worn parts out, closed-form results in the description), and
  DSM_Component has engine tests. The model checks no longer warn about missing
  flow data for a spare-part inflow, which the engine computes.
- Monte Carlo time paths computed the mean and bands from the 100 drawn paths
  only; they now use every iteration (the median replaces the mean).
- Monte Carlo views opened on DM instead of material (alphabetical element order).
- A tornado with few inputs and a one-row sensitivity heatmap had no plot area
  (invisible bars; plotly "Something went wrong with axis scaling"). The dashboard
  now also explains when a study samples only one uncertain input.
- Sensitivity tables named a parameter sampled in several year windows identically
  in every window; labels now carry the window's years (e.g. "[2070–2090]"). The
  tornado offers only outputs that vary, and control rows wrap when zoomed in.
- Flow spread used a 5–95 % interval while every other view used 95 %
  (2.5–97.5 %); all views now use 95 %.
- SystemDefiner: the scenario list showed the Monte Carlo state under "In
  Selected Scenarios" and vice versa.
- SystemDefiner: a `run_lfg_calculation` set in `config.yaml` was dropped on the
  first save; it is now a schema field with its own switch.

### Removed
- The Windows-only desktop launcher (`BioDYM_Launcher.py`, `Start_BioDYM.vbs`,
  `README_LAUNCHER.txt`) is replaced by `uv run biodym`. `Start_BioDYM.cmd`
  remains as a double-click shortcut for it.

---

## [1.5.0] - 2026-10-01

Robustness release. Adds input-specific transfer coefficients, Monte Carlo
inside scenarios, and input validation that stops invalid Monte Carlo
definitions before a run starts. **Fixes several silent defects** in the solver
and the Monte Carlo engine (see *Fixed*); anyone using FOMP or DSM processes
with downstream processes, `operation: multiply` on DSM lifetimes, or
Input_Substitution in the workflow notebook should re-run.

### Added
- Engine: **input-specific transfer coefficients**, two new process logics
  `Splitter_InputSpecific` and `Transformer_InputSpecific`: one TC per
  (inflow, outflow) pair instead of one per outflow, for pools fed from
  sources of different origin (the STAN capability). SystemDefiner edits them
  as an inflow × outflow matrix, cascades rename/purge them with the flows,
  and Monte Carlo normalises each inflow's TC group separately. Tutorial
  **T31_Input_Specific_TCs** with golden reference.
- Monte Carlo **inside scenarios, paired against the baseline**
  (identity-keyed RNG substreams), so scenario effects carry an uncertainty
  band in which the shared input uncertainty cancels. Per-scenario MC flag and
  lever uncertainty in the schema and the SystemDefiner; Dashboard "Scenario
  Effects" tab; workflow §4.1b. Tutorial **T30_MC_Scenarios**.
- Monte Carlo: **opt-in recording of every flow per element**, switched on with
  `mc_record_flows` (SystemDefiner checkbox "Record Flows in Monte Carlo",
  Configuration-sheet row `MC_Record_Flows`). An MC run previously stored drawn
  parameters, stocks and the mass balance but **no flow at all**, so every key
  figure built from internal flows — cascade factor, resource efficiency,
  material quotas — had no uncertainty band, and no stock could supply one.
  Each iteration now adds `Q_<flow_id>_<element>` (final year) and
  `Q_<flow_id>_<element>_timeseries` (full series), in the same shape as the
  existing stock columns. The prefix is `Q_` because `F_<name>_sample` already
  denotes the drawn *parameter* of a flow. The paired scenario × Monte Carlo
  runner records the same columns for every system, and `attrs["mc_summary"]`
  reports `flows_recorded`.

  Off by default, and the default is load-bearing: the result frame grows with
  flows × elements × years × iterations, and the series are Python lists. A
  76-year study at 1000 iterations reaches gigabytes, so the run warns above
  10 million recorded values. Golden references are unaffected.
- Plotting: `plot_interactive_mc_flow_intervals` — median and P5–P95 band per
  flow from the recorded `Q_` columns, ranked by uncertainty.
- Solver: **configurable convergence tolerance** `solver_rtol` (default 1e-5)
  and `solver_atol` (default 1e-8), in YAML `model:`, the Configuration sheet
  (`Solver_Rtol` / `Solver_Atol`) and the SystemDefiner's new collapsible
  "Advanced solver settings" block (with max iterations and strict mode).
  Every module in the fixed-point loop uses the same values; `solver_info`
  reports them. Defaults equal numpy's previous implicit values, so results are
  unchanged. Tighten them for large recycle loops.
- Monte Carlo **input validation at load time**, one rule set shared by the
  loaders, an engine pre-flight check and the SystemDefiner health report:
  reversed or degenerate uniform, triangular mode outside [min, max], negative
  std, reversed truncation/clip ranges, invalid lognormal parameters, unknown
  distributions, operations a parameter type does not support. All invalid rows
  are reported in one error before the first iteration (previously numpy failed
  mid-run). Warnings for a `set` row whose band excludes the model's baseline
  and for TC groups whose MC rows cover only some outflows (normalisation is
  skipped for those).
- SystemDefiner health check: **implied child/parent ratio on Transformer
  outflows** (e.g. C/DM) — warns above 0.95, errors above 1.0 — catching
  allocations that pass every mass balance.
- Tutorial **T32_Circular_Flows**: a single recycling loop and two coupled
  loops closed within the year by the fixed-point solver, with closed-form
  expected values and a golden reference.
- Global **sensitivity analysis** separate from uncertainty analysis:
  `analysis.sensitivity.compute_sensitivity()` ranks sampled MC inputs per
  output by PRCC, with Spearman ρ as a cross-check, p-values and ranks;
  `pairwise_differences()` and `ranking_probability()` for per-run pathway
  differences and the probability that a ranking holds;
  `export_sensitivity_excel()`. Uses the existing MC draws, no extra runs.
- Dashboard: **"✅ Checks" tab** (mass balance per process and element with a
  pass/fail table, element-hierarchy check, Graphviz system chart, data
  summary), **"💾 Export to Excel" button** (results, parameter overview, KPIs,
  scenario and MC results, optional Sankey files) and an MC summary tab.
- Tests: analytical **benchmark suite** `04_tests/benchmarks/` — FOMP and DSM
  against independent numpy/scipy closed forms, ODYM and ODYM's published known
  results (B1–B5); the solver's loop closure against I/(1−r) and (I − A)⁻¹·u,
  and the one-step-lag workaround's error (B6–B8). Static
  `test_notebook_parity.py` keeps core functions in both notebooks.

### Changed
- `plot_interactive_tornado` plots **signed PRCC** by default instead of
  |Pearson|; Spearman and Pearson remain selectable. New
  `plot_sensitivity_heatmap`.
- Monte Carlo: `operation: multiply` on DSM and FOMP constants now means
  factor × baseline; `add` on them is rejected. `replace` is treated as `set`.
- Scenarios: up to six selected scenarios (was four).
- Workflow notebook gains the Input_Substitution and scenario-comparison plots
  that were Dashboard-only.

### Fixed
- Solver: **processes downstream of a FOMP outflow kept zero values** — FOMP
  output changes never triggered another pass (a Splitter behind T06 lost
  20 Mg C). DSM change detection compared only the first outflow, with the same
  effect behind any other outflow. Both now re-iterate.
- Solver: one all-zero inflow (placeholder, or a scenario/MC setting a flow to
  0) **switched a FOMP or LFG process off entirely**.
- Monte Carlo: `operation: multiply` on `P##_DSM_Lifetime_*` used the factor
  (~1.0) as the lifetime in years; validation printed "ERROR" and the run
  continued. Unknown MC flow IDs, previously printed and ignored, now stop the
  run. Sampling the FOMP recalcitrant fraction (fixed at 1 − f_labile by the
  engine, so the draw was discarded) is now an error.
- Monte Carlo: DSM split samples are recorded as the renormalised values the
  solver used, not the raw draws.
- Workflow notebook: **Input_Substitution parameters were loaded but never
  passed** to the solver, scenario runs or Monte Carlo, so Input_Substitution
  studies ran without their substitution logic in the workflow (the Dashboard
  was correct).
- Scenario mass-balance check treats Input_Substitution processes as system
  boundaries (false ~50 Mg warning in T17); the engine counts Input_Substitution
  as a boundary in the MC/KPI/export boundary tests.
- Scenarios: every selected scenario is read, not only the first nine; a
  scenario lever that breaks a splitter's mass balance is caught.
- SystemDefiner: lognormal MC parameters read in log space in the health
  checks; scenario/MC window-safety consistency rules; the T14 tutorial's broken
  scenario; TC editing on input-specific processes refused rather than hidden;
  a process keeps its own logic on its edit form.
- Plotting: the composition chart no longer merges flows that share a name.

### Documented conventions
- FOMP adds the annual inflow as a start-of-year pulse (the common FOD
  convention): stocks are k/(eᵏ − 1) of the continuous-inflow solution in every
  year (−2.48 % at k = 0.05, −0.125 % at k = 0.0025).
- DSM `LogNormal` follows ODYM's parameterisation, σ² = ln(1 + Mean²/Std²): the
  mean is kept, but the effective standard deviation is Mean²/Std (T04's
  "LogNormal 20/5" has std 80 yr, median 4.85 yr). Pinned by a test.

---

## [1.4.1] - 2026-08-27

Hotfix release. **Anyone running a biomass model on v1.3.5 or v1.4.0 should
upgrade and re-run**: those versions silently deleted the non-carbon share of
dry matter at every `Transformer`, and the results are wrong rather than merely
imprecise.

### Fixed
- Engine: **mass loss at every `Transformer` in models with an untracked
  ash fraction**. `system_setup._infer_exhaustive_elements` marked a parent
  element complete as soon as *one* flow declared its children summing to
  1.0. Biomass models trip this structurally: atmospheric carbon uptake is
  declared as TC/CC = 100% of DM on the boundary flow — that flow really is
  pure carbon — while every other flow carries TC at ~45% of DM with
  `Ash_content` untracked. DM was therefore read as exhaustive, and since
  v1.3.5 the solver derives every exhaustive parent from its children, so
  `DM := TC` on each transformation and the ash fraction was discarded
  (−55% of DM in the affected studies, propagating into `material` and into
  every downstream process). A node is now exhaustive only when the flows
  declaring its children **agree** — some flow sums to 1.0 and none
  contradicts it; inconsistent evidence is reported partial. Affects
  v1.3.5 and v1.4.0 only.

### Removed
- Tutorial **T18_Alloying_Element_Accumulation** and its golden reference are
  no longer shipped. The fix above exposed a defect in its own configuration:
  Recycling retains Cu (1.0) harder than the DM containing it (0.5) and
  `F_05_01` keeps feeding copper in, so Cu accumulates without bound and the
  solve does not converge. The overwrite had been pinning DM to Cu and hiding
  it. The tutorial returns once its transfer coefficients give Cu a sink.

### Notes
- The v1.4.1 stabilization scope planned on 2026-07-29 (parity closeout, Monte
  Carlo coverage gaps, Dashboard↔Workflow parity) moves to **v1.4.2** — this
  number was taken by the hotfix.

---

## [1.4.0] - 2026-08-09

Headline release: **Input_Substitution** process logic promoted from the private
WEEE track to public main — the first application of the TRACKS.md promotion
procedure. A guided full-stack port (engine + SystemDefiner GUI + Dashboard +
tutorials + golden pins), IS-only (recyclability/FutuRaM content excluded).

### Added
- Engine: **Input_Substitution** — a new process-logic type (peer to DSM/FOMP/LFG/BOM).
  A drop-in variant of `Input` whose demand is partly met by secondary/recycled supply
  flows, with the shortfall manufactured as virgin input; three-tier
  driven/derived/passenger element handling, `residual_flow_id` / `lag_years`, and
  boundary-aware stock self-reporting
- SystemDefiner: full GUI support — `Input_Substitution` process logic, parameter form,
  flow-pointer consistency checks, health report, and case-study summary entry
- Plotting: `plot_input_substitution_dynamics` and `plot_input_substitution_rate`;
  mass-balance error plots treat Input_Substitution processes as boundary-like (no
  false-positive imbalance from the virgin/residual portion)
- Dashboard: `substitution_params` wired through the baseline / scenario / Monte Carlo
  paths, plus an Input_Substitution diagnostics section
- Tutorials: **T17_Input_Substitution** and **T18_Alloying_Element_Accumulation**, pinned
  in the golden regression suite
- SystemDefiner: **Zotero connection-status probe** (`/api/zotero/status`) for the
  references editor — reports ready / plugin-missing / not-running, each with install links

### Fixed
- Engine: Input_Substitution stock self-reporting — correct boundary stock accounting
- SystemDefiner: the consistency checker now understands Input_Substitution flow pointers

---

## [1.3.5] - 2026-07-28

Housekeeping release after v1.3.0 — bundles two ready feature branches and the
deferred Dashboard/Workflow parity fix. (`1.4.0` is reserved for the
Input_Substitution headline; the `1.3.5` number is a deliberate
bigger-than-patch signal.)

### Added
- SystemDefiner: study **grouping** — editable `group` field + Group column on the
  case-study index, with group-based collapsible sections
- SystemDefiner: **Tutorials auto-collapse** — shipped `T##` tutorials are detected by
  name and shown in a separate collapsed section from "Your Case Studies"
- SystemDefiner: **glossary page** (`/glossary`) and a copy-config-path navigation button
- Plotting: `plot_component_replacement_rate` (DSM component replacement dynamics) and a
  `print_cuf_summary` helper re-export
- Engine: **element-hierarchy consistency validation** after solve, and exhaustive
  derivation of parent elements from their children in the Transformer
- Tooling: `name-convention` skill for scanning/standardising flow & process name fields
- Tests: `test_yaml_loader_parity.py` — guards that the native YAML loaders and the
  Excel-style loaders agree on every shared key, per tracked study

### Fixed
- Dashboard: load **all** parameter domains (DSM/FOMP/LFG/FlowCap) through
  `load_all_parameters()` in YAML-only mode instead of the Excel-style shim, eliminating
  the two-parallel-parsers divergence class (YAML-only studies previously got Excel-shim
  parameter subsets in the Dashboard; only FOMP had been fixed on main)
- Tests: the tracked-studies round-trip test now scans only shipped `T##` studies, so local
  gitignored studies no longer redden developer runs

### Docs
- Rebuilt the shipped manual PDF with the "New in v1.3" section

---

## [1.3.0] - 2026-07-28

### Added
- Windows desktop launcher (`BioDYM_Launcher.py`): one-click startup, automatic recovery from
  port conflicts, persistent display of running service ports, graceful handling of dashboard
  startup failures
- SystemDefiner: config-consistency validator with a flow-pointer registry
  (`consistency.py::check_config_consistency` / `iter_flow_pointers`) — catches broken
  rename/delete cascades and cross-reference errors as part of the model health report
- SystemDefiner: CSV import + accordion layout for the flow-data editor
- SystemDefiner: user-extensible composition hierarchy depth (no longer fixed to 4 levels)
- SystemDefiner: flow IDs auto-sync when endpoints change on edit
- SystemDefiner: live rule feedback in the Hierarchy Matrix editor
- SystemDefiner: "Compact IDs" and per-domain editor improvements across elements/hierarchy
- Plotting: interactive, Voilà-safe sunburst view of flow composition; new golden tutorial T16
  (6-level composition) demonstrates it
- Monte Carlo: multiple year-windows per dynamic TC parameter
- Data loader: `DSM_Component` entries now load through the native YAML path

### Changed
- SystemDefiner: `main.py` (3,100 lines) split into per-domain routers
  (`studies`/`processes`/`flows`/`tcs`/`elements`/`scenarios`/`references`/`compositions`/`io`) +
  shared helper modules — router include order is now pinned by a route-inventory test
- SystemDefiner: config is normalized on every save (processes sorted by ID, orphan BOM/initial-
  stock entries pruned); folder name is authoritative over the YAML-internal name on load
- Reporting: exports made element-agnostic (previously assumed a fixed element set)
- Docs: `CLAUDE.md` updated for the SystemDefiner module split

### Fixed
- **FOMP**: was routing 100% of decayed DM onto the carbon outflow instead of splitting it with
  the paired environmental flow whenever the TC ratio is time-constant (the common case) —
  every FOMP study's Water & Nutrient Cycle flow was silently getting zero DM
- **FOMP / Dashboard**: the Voilà Dashboard silently used default decay parameters instead of a
  study's configured values for every YAML-only FOMP study, due to a parameter-key mismatch
  between `yaml_to_excel_dataframes()` and `calculate_fomp()` — the Workflow notebook was
  unaffected (different loading path)
- **Scenario engine**: `apply_scenario`'s post-modification composition recalc was material-
  relative instead of parent-relative, corrupting nested element-hierarchy trees on every
  scenario run (depth ≥ 2)
- Engine: static/dynamic material-TC parameter naming harmonized (`TC_E{n}_` convention for
  every element, including material, in both static and dynamic TC sheets)
- Monte Carlo: `sample_parameters` no longer crashes with `ZeroDivisionError` on a structural-
  zero (`std=0`) normal distribution — returns the mean as a constant draw
- Monte Carlo: `normalize_tc_updates` now warns (instead of silently skipping) when an
  uncertainty-parameter group doesn't cover every outgoing flow of a process — this previously
  risked silent mass creation
- Plotting: Monte Carlo dropdowns were truncating nested element names (`Rest_AlAlloy` → `Rest`)
  via a naive column split, making leaf elements unreachable
- Data loader: TCs referencing a missing flow are now skipped instead of exported under a junk
  shared ID that could collide with another dangling TC
- Engine / Plotting: mass-balance checks and error reporting are now indexed by process ID
  instead of list position
- SystemDefiner: numerous cascade-correctness fixes — hierarchy edges render fully (was
  corrupting on save-loop), element rename/reorder/delete cascades through the whole config,
  route-level consistency maintained on rewire/ID change/logic change/import
- Launcher: hardened Windows portability, isolated Jupyter runtime state, handles dashboard
  startup failures, reports killed processes as stopped on Windows

### Tests
- Golden regression: T01/T04 re-pinned after schema-default config normalization; T16 added
- SystemDefiner: route-inventory + full-page round-trip pinned as a guard before the router
  restructuring

---

## [1.2.2] - 2026-07-07

### Added
- SystemDefiner: reference manager rolled out across all parameter editors —
  reusable multi-select widget (shows titles) on transfer coefficients
  (static + dynamic), flow compositions, initial stock, FOMP/DSM, scenarios,
  Monte Carlo, flow data, LFG, FlowCap, and BOM_Assembler; standalone
  assumptions list with custom (non-Zotero) entries
- SystemDefiner: DSM_Component process logic for spare-part renewal, with
  per-category component replacement rates
- SystemDefiner: FoldedNormal DSM distribution option, dynamic TC status
  indicator, `expected_inflow_composition`
- SystemDefiner: MC seed and solver settings exposed in the editor and dashboard
- SystemDefiner: "Compact IDs" button to renumber process-ID gaps
- SystemDefiner: FlowCap cap made addressable in the Scenario Manager and
  Monte Carlo editors
- Reporting: parameter overview export for SystemDefiner-defined systems
- Plotting: interactive Monte Carlo box plot
- Engine: per-node element hierarchy composition validation
- Docs: mathematical notation convention, getting-started guide, notation
  tables, FOMP ignored-parameter warnings
- Tests: golden regression net covering tutorials T01-T15; unit tests for
  five previously-untested engine modules
- Tests: golden regression now also pins scenario-engine and Monte Carlo
  outputs (not just the baseline MFA solve), with a config-hash drift guard
  that fails fast if a tutorial's `config.yaml` changes without regenerating
  its reference

### Changed
- SystemDefiner: composition fractions are now stored parent-relative rather
  than absolute
- SystemDefiner: LFG entries hidden from the scenario/MC parameter dropdown
  (not applicable there)
- Engine: TC/CC fallback and element-index lookups consolidated
- FOMP: hierarchy-consistent carbon outflow composition

### Fixed
- Monte Carlo: LFG/BOM_Assembler/FlowCap module parameters are now forwarded
  into MC iterations (processes no longer go silently inactive during MC runs)
- Monte Carlo: reproducible runs via a seeded numpy Generator (`MC_Seed`);
  runs survive failed solver iterations, with a new `SOLVER_STRICT`
  non-convergence mode
- Dashboard: "no MC params defined" is now distinguished from "all iterations
  failed"
- Solver: process-ID parameters are validated; unphysical MC draws rejected
- Engine: robustness hardening; per-year hierarchical element fractions
  (previously locked to the first year)
- LFG: MCF/OX/phi now apply to the CH4 pathway only; `stable_stock` split by unit
- DSM: initial-stock decay follows the category lifetime distributions; shared
  spare flows accumulate correctly across components; suppressed a spurious
  divide-by-zero warning in the outflow composition calc
- Scenario: Weibull Shape/Scale now supported in the DSM branch of
  `apply_scenario`; NaN scenario names from empty Excel cells are skipped
- SystemDefiner: the 'material' first element is protected from edits

---

## [1.2.1] - 2026-06-25

### Added
- Tutorial studies **T01–T14** ship with the repository — a fresh clone opens
  the bioDYM SystemDefiner with fourteen ready-to-run worked examples, one per
  feature: first MFA, splitting, composition/hierarchy, DSM, dynamic TCs, FOMP,
  initial stock, scenarios, FlowCap, BOM assembly, Monte Carlo (process and
  input-flow group), LFG, and the reference manager
- `GETTING_STARTED_FROM_ZERO.md` — step-by-step onboarding guide for new users
- SystemDefiner: **reference manager** with two labelled lists — Literature
  (numbered) and Assumptions & notes (lettered) — plus an "Add assumption" form
  for self-authored, non-Zotero entries
- SystemDefiner: **multiple references per parameter** — a checkbox-dropdown
  multi-select (showing titles, with hover) on every editor: transfer
  coefficients (static + dynamic), flow compositions, DSM, FOMP, initial stock,
  scenarios, Monte Carlo, flow data, LFG, FlowCap and BOM
- SystemDefiner: study-configurable **Sankey diagram title** (`sankey_title`,
  falling back to the study name); applied in both the notebook and the Voilà dashboard
- SystemDefiner: study **description rendered as Markdown**; "Back to study"
  navigation link on every page
- SystemDefiner: DSM editor UX — distribution-aware fields (Normal/LogNormal/
  Weibull/Fixed), percent inflow split with a live sum-to-100 % check
- SystemDefiner: health checks — incomplete FlowCap/FOMP processes,
  BOM_Assembler requires transfer coefficients, Monte Carlo unit guards
  (TC fractions vs percentages, implausible flow magnitudes)
- SystemDefiner: per-study description displayed under the system diagram
- SystemDefiner: DSM, LFG, Initial Stock, and FlowCap parameters importable
  from an existing Excel Systemmanager
- `01_data/01_input/README.md` — documents both Excel and YAML input formats

### Fixed
- DSM engine: Fixed and LogNormal lifetime types now handled correctly
- DSM engine: exponential-decay initial stock is mass-balanced — removed a
  phantom first-year outflow that created material out of nowhere
- SystemDefiner: 0-based process IDs, displayed as P{id}; adding a process
  reuses the lowest free id, filling gaps left by deletions
- SystemDefiner: initial-stock entries removed when cleared, and pruned when
  orphaned; flagged when attached to a non-DSM process or the boundary
- SystemDefiner: numeric value fields accept arbitrary decimal precision
- SystemDefiner: case-study / diagram deletion tolerates Windows
  read-only / locked files
- SystemDefiner: Transformer TCs correctly use element-level entries
- SystemDefiner: Duplicate (clone) button made reliable
- SystemDefiner: dynamic TC editor aligned with static editor
- SystemDefiner: material TC uses `TC_E1_` convention (matches Excel)
- data_loader: YAML→engine bridge now emits all required sheets
  (LFG, FlowCap, FOMP, DSM, Scenario Manager, empty TC sheets)
- export: Excel sheet names sanitised to ≤31 characters
- DGAW published case study input file restored (mistakenly removed in v1.2.0)
- Tutorial descriptions corrected (some were copies of the T04 description)

### Changed
- References are now multi-valued (`refs` list) on every parameter, with a
  backward-compatible single-`ref` fallback; a parameter can cite both a
  literature source and a self-authored assumption
- Tutorial studies tracked in place via the `case_studies/T[0-9][0-9]_*` whitelist
- Notebook refactored: `sys.path` / widget bootstrap extracted to
  `02_src/bootstrap.py`; MC table styling moved into `mc_dashboard.py`
- Publication plots now honour the configured theme unit + thousands formatting
- CI and first-run environment parity improvements

---

## [1.2.0] - 2026-06-18

### Added
- **bioDYM SystemDefiner** — interactive web app for configuring case studies visually
  (`uv run python -m systemdefiner`, opens at http://localhost:8001)
  - Full YAML-based system definition: processes, flows, TCs, DSM/FOMP/LFG/FlowCap/BOM parameters
  - Scenario and Monte Carlo parameter management with named-parameter dropdowns
  - Zotero reference manager integration (linked to every TC, flow, and parameter)
  - Export to `config.yaml`; import from BioDYM Excel Systemmanager
  - Case studies stored under `01_data/01_input/case_studies/` (gitignored — user-local data)
- **YAML-only workflow** — engine runs entirely from a `config.yaml` without an Excel file
  (`yaml_to_excel_dataframes()` synthesises all DataFrames; `load_config_from_yaml()` builds config)
- **LFG module** (`02_src/engine/lfg_model.py`) — N-pool first-order decay landfill gas model
  (UNFCCC AM-Tool-04); supports CH4 capture fraction, oxidation factor, UNFCCC φ correction
- **BOM Assembler** process logic — product composition tracking through a bill-of-materials
- **FlowCap** process logic — capacity-limited flow routing with year/flow time series
- **Multi-category DSM** — multiple lifetime cohorts per DSM process with per-category
  Inflow Split, Mean/StdDev (Normal/LogNormal) or Shape/Scale (Weibull) parameters
- **Voilà dashboard YAML support** — `01_BioDYM_Dashboard.ipynb` now accepts a `.yaml` path
  in the file input field (YAML-only or YAML + Excel hybrid)
- **MC parameter improvements**: per-category DSM Shape/Scale in dropdown; correct
  "set/multiply/add" operation terminology (separate from scenario "replace/multiply/add")
- Named element columns (`E{n}` format) in TC Excel sheets with legacy fallback
- Initial stock engine improvements: cohort-based age distribution; depletion model

### Changed
- `app/` renamed and relocated → `02_src/systemdefiner/` (all source code in `02_src/`)
- Launch command: `uv run python -m systemdefiner` (was `python -m app`)
- `case_studies/` moved to `01_data/01_input/case_studies/` and gitignored
- Web app branding updated to "bioDYM SystemDefiner" throughout
- `pyproject.toml`: added `[build-system]` (setuptools) so `02_src/` packages are
  installable; added `httpx`, `pydantic`, `jupytext` as explicit dependencies

### Fixed
- DSM Weibull TypeError: `load_dsm_from_yaml()` stored `None` for missing mean/std
  (now defaults to `0.0`); guard added in `_calculate_outflow_from_initial_stock`
- MC parameter dropdown showing "Custom…" for all entries (FOMP naming, TC E-numbering,
  DSM Shape/Scale were missing or mis-keyed)
- `validate_mc_parameters()` and `build_parameter_overview_df()` now accept both
  `MC_Parameter_ID` (new) and `Parameter_Name` (legacy Excel) column names
- `yaml_to_excel_dataframes()` now generates `4_1_Uncertainty_Parameters` sheet
  so the notebook MC condition passes in YAML-only mode
- `recalculate_hierarchical_elements` removed from Splitter/Transformer branches
  (caused double-counting in element mass balance)

---

## [1.1.0] - 2026-05-04

Intermediate development release. Introduced the LFG landfill-gas module,
multi-format Sankey export, DSM vintage cohort tracking, Voilà dashboard,
and a plotting theme system. Not formally announced — superseded by v1.2.0.

---

## [1.0.0] - 2026-02-24

### Added
- Complete Material Flow Analysis (MFA) engine based on ODYM framework
- Dynamic Stock Model (DSM) with multiple lifetime distributions (Fixed, Normal, Lognormal, Weibull)
- First-Order Mineralization Process (FOMP) for two-pool organic matter decomposition (labile/recalcitrant)
- Multi-element tracking system (material, water content, dry matter, carbon content — configurable)
- Monte Carlo uncertainty analysis with configurable distributions
- Scenario manager for comparing multiple analysis configurations
- Interactive Sankey diagram visualization with automatic layout
- Excel-based configuration system (`xlsm` — no programming required for users)
- Stock-outflow transfer coefficients (BioDYM custom extension to ODYM)
- Pass-through process logic for simple flow routing
- Dual-mode initial stock system: exponential decay (`Stock_with_InitialStock_Decay`) and
  mathematically consistent ODYM age-cohort method (`Stock_with_InitialStock_Cohort`)
- Comprehensive test suite — **43/43 tests passing (100%)**
- Published case study: Wheat Straw Cascading System (DGAW 2026, DOI: 10.15203/99106-187-8)
- BioDYM Systemmanager template (`01_data/01_input/template/`)
- User manual (`05_docs/biodym_manual.pdf`, 37 pages)
- CITATION.cff with ORCID and Zenodo DOI placeholder
- Colorblind-safe publication-quality plot palette

### Core Features
- **Element-agnostic architecture**: Any element set supported (biomass, metals, packaging, etc.)
- **ODYM compliance**: Proper initialization methods, zero mass balance errors
- **Flexible process logic**: Input, Splitter, Transformer, DSM, FOMP, Pass-through
- **Composition tracking**: Hierarchical element handling (WC/DM/CC as configurable hierarchy)
- **Time-series analysis**: Dynamic modeling over multiple years with linear interpolation
- **Validation system**: Automatic mass balance checks and consistency warnings
- **Export capabilities**: Results to Excel (results, composition, KPI, MC, scenarios, figures)

### Technical Highlights
- Python 3.12+, UV and Conda installation supported
- NumPy-style docstrings throughout
- Ruff code formatting and linting
- Structured output folders: `results/`, `composition/`, `kpi/`, `mc/`, `figures/`, `scenarios/`

### Documentation
- `README.md` — Quick start guide with installation, template usage, and citation
- `05_docs/biodym_manual.pdf` — 37-page LaTeX user manual
- `CITATION.cff` — Machine-readable citation (ORCID, Zenodo DOI placeholder)
- `03_studies/26_Weizenstroh_DGAW/` — Published case study with input, output, README, LICENSE, CITATION.bib
- Inline docstrings and mass balance documentation throughout `02_src/`

### Reviewer Feedback Addressed (pre-release)
- **Test coverage**: Fixed all import failures; raised from 81.4% → 100% (43/43)
- **DSM fixed lifetime**: Removed `@pytest.mark.skip`, test now passes with exact validation
- **DSM Normal lifetime**: Replaced `rtol=1.0` tolerance with proper mass balance validation
- **DSM mathematical consistency**: Added dual-mode initial stock (decay vs. age-cohort)
- **FOMP limitation documented**: Zero-initial-stock assumption clearly stated in `fomp_model.py`
- **Convergence criterion documented**: `rtol=1e-05, atol=1e-08`, max 30 iterations (solver.py)
- **Dependencies**: `uv.lock` ensures full reproducibility

### Known Limitations
- FOMP initial stocks are fixed at zero (appropriate for fresh-application case studies)
- FOMP uses time-averaged CC/DM ratio as a constant (~2% CC mass balance error — by design)
- No multi-regional MFA support (planned for v2.0)
- Limited Sankey layout customization (planned for v2.1)

### Repository
- Branch: `main` (renamed from `master`)
- GitHub topics: `material-flow-analysis`, `mfa`, `odym`, `bio-based-materials`,
  `circular-economy`, `dynamic-stock-model`, `monte-carlo`, `sustainability`, `python`, `jupyter`
- Auto-delete merged branches enabled
- Draft release `v1.0.0` created on GitHub

---



---

[Unreleased]: https://github.com/JScholz-tech/Biodym_JS/compare/v1.6.2...HEAD
[1.6.2]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.6.2
[1.6.1]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.6.1
[1.6.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.6.0
[1.5.1]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.5.1
[1.5.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.5.0
[1.4.1]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.4.1
[1.4.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.4.0
[1.3.5]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.3.5
[1.3.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.3.0
[1.2.2]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.2.2
[1.2.1]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.2.1
[1.2.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.2.0
[1.1.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.1.0
[1.0.0]: https://github.com/JScholz-tech/Biodym_JS/releases/tag/v1.0.0
