# BioDYM — Claude Code Project Instructions

## Commands
- **Run anything**: always prefix with `uv run` (e.g. `uv run python`, `uv run jupyter`)
- **Sync notebook**: `uv run jupytext --to notebook <file>.py`
- **Launch SystemDefiner + dashboard together**: `uv run biodym` (entry point `systemdefiner/launch.py`; picks free ports, `--only`, `--no-browser`)
- **Launch dashboard (Voilà — primary)**: `uv run voila 01_BioDYM_Dashboard.ipynb`
- **Launch bioDYM SystemDefiner**: `uv run python -m systemdefiner` → opens at http://localhost:8001
- **Execute notebook**: `uv run jupyter nbconvert --to notebook --execute <file>.ipynb`
- **Launch dashboard (Marimo — WIP, local-only)**: `uv run marimo run tools/marimo_dashboard.py`
- **Edit Marimo dashboard**: `uv run marimo edit tools/marimo_dashboard.py`
- **Run explorer tools (local-only)**: `uv run marimo run tools/buf_explorer.py` (or `cuf_explorer.py`)
- **NOTE**: `tools/` is gitignored (WIP/experimental, not part of the shipped package). The files exist locally but are not tracked — do NOT rely on them in `02_src/` code.

## Notebook workflow (Jupytext)
- The `.py` file is the **source of truth** — always edit `.py`, never `.ipynb` directly
- Light format (not percent): section markers are `# +` / `# -`, not `# %%`
- **After every edit to a `.py` notebook**, sync it: `uv run jupytext --to notebook <file>.py`
- The workflow notebook enables `%autoreload 2`, so edited `02_src/` modules reload on the next cell run. The Voilà dashboard does not — restart its kernel. Restart the kernel too after changing class definitions or module-level state
- Notebooks: `00_BioDYM_Workflow.py` (main analysis)
- **IMPORTANT**: `tools/marimo_dashboard.py` uses `@app.cell` decorators (Marimo format) — it is NOT a Jupytext file. Do NOT run `jupytext` on it.

## Project structure
```
01_BioDYM_Dashboard.ipynb — Voilà dashboard (primary); launch with `uv run voila 01_BioDYM_Dashboard.ipynb`
tools/                   — WIP/experimental, gitignored (local-only): marimo_dashboard.py, buf_explorer.py, cuf_explorer.py
02_src/
  bootstrap.py         — setup_paths() (sys.path for 02_src + ODYM), init_widgets()
  config.py            — load_configuration() + extract_workflow_dimensions() + study_label/output_dir/output_file
  constants.py, element_names.py — shared constants / element display names
  data_loader.py       — load_*_parameters() + load_*_from_yaml() + yaml_to_excel_dataframes() (YAML-only mode)
  mc_validation.py     — MC parameter rules (which uncertainty rows are usable), in one place
  study_catalog.py     — study list for the dashboard picker + recently used (config_path())
  system_setup.py      — define_model_scope / initialize_mfa_system / load_and_define_processes /
                         define_flows_and_parameters / apply_scenario
  utils.py             — result export, BOUNDARY_PROCESS_LOGICS, misc helpers
  systemdefiner/       — bioDYM SystemDefiner FastAPI web app (`uv run python -m systemdefiner`, port 8001)
    launch.py          — `uv run biodym` entry point (SystemDefiner + dashboard)
    models/config_schema.py — pydantic config schema (ProcessLogic enum, all YAML sections)
    main.py            — app factory + router includes ONLY (routes live in routers/); include order is
                         pinned by 04_tests/app/test_route_inventory.py — update it when adding routes
    routers/           — one APIRouter per domain: studies, processes, flows (+flow_data), tcs, elements,
                         scenarios (+mc_parameters), references, compositions (+bom/initial_stock), io
    consistency.py     — check_config_consistency() (cross-ref invariants, merged into health report) +
                         iter_flow_pointers() registry — NEW flow-ID pointer fields in models/config_schema.py
                         MUST be registered there; cascades and validator iterate it
    cascades.py        — _rename_flow_id / _purge_flow_references / _delete_process_cascade /
                         _compact_process_ids — route every ID change through these
    forms.py           — form parsing; health.py — _model_health; scenario_params.py — parameter catalog
    storage.py         — case-study persistence; save normalizes (processes sorted by ID, orphan BOM/IS
                         pruned); folder name overrides the YAML-internal name on load
    yaml_schema.py     — model_to_yaml(): Excel workbook → YAML config converter (used by Excel import)
    nav.py, overview.py, deps.py, tutorials.py, tc_names.py, terms.py, sensitivity_groups.py — UI helpers
  analysis/
    cuf.py             — CUF (Carbon Utilization Factor) post-processing (under development)
    sensitivity.py     — global sensitivity on MC results (PRCC, rank R²)
  engine/
    solver.py          — run_mfa_calculation() → (mfa_system, dsm_details, solver_info)
    fomp_model.py      — two-pool first-order decay (labile / recalcitrant)
    lfg_model.py       — N-pool FOD, UNFCCC AM-Tool-04
    dsm_model.py       — dynamic stock model with cohort-matrix element tracking
    age_cohort_utils.py — initial-stock age-cohort distributions
    initial_stock_engine.py — opening stocks (_opening_stocks register)
    bom_assembler.py, flow_cap.py, input_substitution.py — BOM_Assembler / FlowCap / Input_Substitution logics
    element_utils.py   — element hierarchy, composition checks, BOUNDARY_LOGICS
    convergence.py     — fixed-point convergence diagnostics + process_balance_bound() (residual the stop rule allows)
    mc_simulation.py   — Monte Carlo sampling + run_mc_simulation()
    scenario_engine.py — scenarios + paired MC × scenario (run_paired_mc_analysis)
  plotting/
    __init__.py        — public plot functions (except plot_flow_composition)
    registry.py        — display()/tab() figure registry + export_figures()
    themes.py          — themes, palettes (series_colors), units/labels
    composition.py     — plot_flow_composition() (NOT in __init__, import directly)
    sankey.py          — Sankey plots + export_sankey_batch() for batch exports
    dynamics.py, monte_carlo.py, scenario.py, validation.py, graphviz_flow_charts.py — plot families
    dynamic_colors.py, sankey_config.py, export_publication.py, composition_export.py — helpers
  reporting/
    validation_summary.py — display_system_summary() for workflow 2.2 section; mass_balance_table() = dashboard mass-balance verdict
    kpi_dashboard.py   — KPI calculation functions
    mc_dashboard.py, mc_views.py — MC result display
    parameter_export.py — parameter overview workbook
    run_manifest.py    — run_info.yaml per study output folder
```

## Element system
- **Hierarchy**: `material = WC + DM`, `DM = TC + Ash_content`, `TC = TOC + TIC`
- **TC/CC fallback** (always use this pattern):
  ```python
  _tc_name = next((e for e in ("TC", "CC") if e in mfa_system.Elements), None)
  ```
- Legacy input files may use `CC` instead of `TC` — never hardcode either
- Indices: `material_idx`, `dm_idx`, `wc_idx`, `cc_idx` (= TC index)

## Solver & MFA system
- `solver.run_mfa_calculation(mfa_system_setup, dsm_params, fomp_params, config, flow_tc_map=None, process_logic_map=None, tc_updates=None, flow_updates=None, lfg_params=None, bom_params=None, flow_cap_params=None, substitution_params=None)` → **3-tuple** `(mfa_system, dsm_details, solver_info)` — always unpack all three; pass everything after `config` **by keyword**
- Process 0 is the system boundary (environment), labeled `"Input"` in `process_logic_map`
- Boundary logics are `"Input"` and `"Output"` (`engine.element_utils.BOUNDARY_LOGICS`); KPI/balance/MC code also treats `"Input_Substitution"` as boundary (`utils.BOUNDARY_PROCESS_LOGICS`) — check which set a function needs
- `process_logic_map` keys come from `.to_dict()` (no stripping/type conversion)

## Module guard patterns
- FOMP: check `cfg.RUN_FOMP_CALCULATION` before calling FOMP (DSM likewise reads `RUN_DSM_CALCULATION` directly)
- LFG: `getattr(config, 'RUN_LFG_CALCULATION', True)` (attribute may not exist)
- DSM/FOMP/LFG params are dicts keyed by process ID; empty dict `{}` means disabled

## Adding a new plot function
1. Write the function in the appropriate `02_src/plotting/<module>.py`
2. Export it from `02_src/plotting/__init__.py` (both import line AND `__all__` list)
3. Show figures through `plotting.registry.display()` (not IPython's) so `export_figures()` picks them up
4. Add it to the matching tab of `01_BioDYM_Dashboard.ipynb`, inside `with plotting.registry.tab("<Tab>", keep=True):`
5. Add it to `00_BioDYM_Workflow.py` in the matching section, then sync: `uv run jupytext --to notebook 00_BioDYM_Workflow.py`
6. Run the `/plot-check` skill (or `04_tests/test_plot_rendering.py`) — the plot rules apply

## Adding a new engine module
1. Create `02_src/engine/<module>.py`
2. Add a `load_<module>_parameters()` function in `data_loader.py`
3. Add a `RUN_<MODULE>_CALCULATION` flag to the `model:` section of the YAML schema (`models/config_schema.py`) and the Excel `0_Configuration` sheet
4. Add the module call in `solver.py` at the right point in the fixed-point loop
5. Expose results in `plotting/dynamics.py` and add to dashboard

## Git conventions
- Branch names: `feat/<topic>`, `fix/<topic>`, `chore/<topic>`
- Commit format: `type(scope): short description` (e.g. `feat(lfg): add N-pool FOD model`)
- Never commit `.xlsm` user data files from `01_data/01_input/` — they are gitignored (exception: `01_data/01_input/template/` and `03_studies/` published case study inputs ARE tracked)
- Always commit `.py` and `.ipynb` together for `00_BioDYM_Workflow.py` changes
- Voilà dashboard: `01_BioDYM_Dashboard.ipynb` is the primary dashboard — commit standalone (no paired `.py`)
- Marimo dashboard: `tools/marimo_dashboard.py` is WIP — commit standalone (no `.ipynb` counterpart)

## Mathematical Notation Convention

All equations in BioDYM documentation and code comments follow these rules.
Full formula reference: `Writing project/Monographie/bioDYM_mathematical_formulas.md`

### Position convention (Rule 3)
In any physical quantity symbol, the **superscript** always identifies *what substance* (the element), and the **subscript** always identifies *where or which* (process, flow, pool, fraction, category). Time is always a function argument `(t)`, never a sub- or superscript.

Example: `D_L^DM(t)` — subscript `L` = labile pool (which pool), superscript `DM` = dry matter (what element), `(t)` = time-varying.

### Quantity notation
- **Flows**: `F_f^e(t)` — subscript = flow ID `f`, superscript = element `e`; shorthand `F_f(t) := F_f^mat(t)`
- **Stocks**: `S_p^e(t)` — subscript = process `p`, superscript = element `e`; shorthand `S_p(t) := S_p^mat(t)`
- Rule applies to all physical quantities: `F`, `S`, `I`, `O`, `D`, `G`
- `(t)` marks a time-varying quantity — omit for constants (e.g. `φ_f^e`, `k_L`, `α_L`)

### Reserved symbols — do not reassign
| Symbol | Reserved for |
|--------|-------------|
| `f` (subscript) | Flow identifier only — never a fraction prefix |
| `φ_f^e` | Static parent-relative content fraction; `p(e)` = parent element of `e` |
| `ψ` | UNFCCC correction factor (LFG only) — avoids collision with `φ` |
| `α` | Dimensionless split fractions: `α_L` (FOMP labile), `α_i` (DSM category) |
| `k` (subscripted) | First-order decay constants [yr⁻¹]: `k_L`, `k_R`, `k_j` |
| `κ` | Weibull shape parameter — avoids collision with `k` |
| `i` | General numbering index — DSM lifetime categories, process outflows (TC routing, MC normalisation), neighbouring processes in mass balance sums; local context defines what is counted |
| `j` | LFG waste fraction index |
| `c` | DSM_Component component type index |

### Element superscript abbreviations
`mat` (material), `WC` (water content), `DM` (dry matter), `TC` (total carbon), `TOC`, `TIC`, `Ash`

### Known exception
LFG gas outputs `G_CH4(t)` and `G_CO2(t)` embed the chemical species in the subscript. Element TC is implied by the unit [Mg C yr⁻¹] — no superscript applied here.

### Code↔paper bridge
Each engine module must contain a notation table in its module or function docstring:
```python
# Mathematical notation (see bioDYM_mathematical_formulas.md §<N>):
#   Paper symbol    Code variable
#   α_L          ←→  f_labile
#   k_L          ←→  k_labile
#   r_TC(t)      ←→  cc_dm_series
```

## Common pitfalls
- `plot_flow_composition` is in `plotting.composition`, not `plotting` — import separately
- `w.HTML(...)` (ipywidgets) for widget layouts in Voilà only; `IPython.display.HTML` for standalone display
- FOMP StockDict key: `f"S_{process_id}"` — must exist in system before writing
- Sankey export functions live in `02_src/plotting/sankey.py` — see its module docstring
- `export_sankey_batch()` is in `02_src/plotting/sankey.py` — use this instead of the inline loop
- `extract_workflow_dimensions()` is in `02_src/config.py` — the workflow uses it; the dashboard still re-implements it (known duplication)
- `display_system_summary()` is in `02_src/reporting/validation_summary.py`
- Marimo dashboard (`tools/marimo_dashboard.py`): uses `mo.state()` for result persistence; `mo.capture()` captures IPython `display()` calls for tab content
