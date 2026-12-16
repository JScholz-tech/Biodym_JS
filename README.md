# bioDYM - Biogenic Dynamic Material Systems Model

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![CI](https://github.com/JScholz-tech/Biodym_JS/actions/workflows/ci.yml/badge.svg)](https://github.com/JScholz-tech/Biodym_JS/actions/workflows/ci.yml)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.20825809.svg)](https://doi.org/10.5281/zenodo.20825809)

bioDYM is open-source software for dynamic material flow analysis (MFA) of biogenic carbon.
It is built on the [ODYM framework](https://github.com/IndEcol/ODYM). You define processes,
flows and stocks in a web interface without programming, then check and explore the results
in a dashboard. It follows carbon from biomass through processing, use, storage and decay, for
example in carbon dioxide removal methods.

![bioDYM dashboard showing the Sankey diagram of total carbon in 2075 for tutorial T30](05_docs/img/dashboard_sankey_t30.png)

*Dashboard view of tutorial T30: total carbon in 2075. Collected residues go to long-lived material
use or to a landfill, where they decay (FOMP) and the mineralized carbon goes to the atmosphere.*

What sets bioDYM apart:

1. **Loops solved within each year.** A fixed-point solver resolves recycling loops inside each
   time step, including loops that run through dynamic stocks.
2. **Constituent hierarchy.** Total mass, water, dry matter and carbon are tracked together in
   every flow and in every stock cohort.
3. **Decay inside the mass balance.** First-order decay of organic matter (FOMP), for example
   straw carbon in soil, is a process of the system, so the carbon it releases stays in the balance.

Monte Carlo uncertainty, global sensitivity and paired scenario comparison come out of the same run.

## ⚡ Quick Start

### 1. Install

With [uv](https://docs.astral.sh/uv/) (recommended):

```bash
git clone https://github.com/JScholz-tech/Biodym_JS.git
cd Biodym_JS
uv sync
```

If you do not have uv yet, install it first. On macOS/Linux:
`curl -LsSf https://astral.sh/uv/install.sh | sh`. On Windows:
`powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`.

With Anaconda instead of uv:

```bash
conda env create -f environment.yml
conda activate biodym_env
```

### 2. Start bioDYM

```bash
uv run biodym
```

This starts the **System Definer** and the **Dashboard** together and opens the System Definer in
your browser (Ctrl+C stops both). On Windows you can double-click **`Start_BioDYM.cmd`** instead.
The tutorial and benchmark studies are pre-loaded, each a complete, runnable example. Create a new
study or copy a tutorial. Everything you enter is saved to
`01_data/01_input/case_studies/<study>/config.yaml`.

Each app also starts on its own: `uv run python -m systemdefiner` (port 8001) and
`uv run voila 01_BioDYM_Dashboard.ipynb` (port 8866).

> **Excel workbooks** from earlier versions still load in v1.6 but are deprecated
> (removed in v1.7.0). Import a workbook once in the System Definer to get a `config.yaml`.

### 3. Run the analysis

- **Dashboard** *(no code)*: *Study ▾ → Open in Dashboard* in the System Definer, or
  `uv run voila 01_BioDYM_Dashboard.ipynb` on its own. Pick a study and click Run. Exports go to
  `01_data/02_output/<study>/`, together with `run_info.yaml` (configuration fingerprint, bioDYM
  version, seed).
- **Notebook** *(full control)*: `uv run jupyter lab` (Anaconda: `jupyter lab`), open
  `00_BioDYM_Workflow.ipynb` and set `input_file` in Section 1.2 to your study's `config.yaml`
  (default: tutorial T01).

> New to bioDYM? Read [GETTING_STARTED_FROM_ZERO.md](GETTING_STARTED_FROM_ZERO.md) first.
> Need help? See [Getting Help](#-getting-help) below.

## 🎯 Key Features

### Core analysis
- **Dynamic MFA (dMFA)**: flows and stocks in annual steps, with a mass balance check per process, constituent and year
- **Multi-level constituent hierarchy**: constituents and the depth of their tree are defined freely, in the shipped studies total mass, water, dry matter and carbon. A child never exceeds its parent, and the part of a parent not covered by its children stays an unspecified remainder. Nutrients such as nitrogen can be added as constituents
- **Fixed-point system solver**: combines all process logics and resolves recycling loops within each year, also through dynamic stocks, without hand-derived solutions or a one-year lag
- **Dynamic stock modeling (DSM)**: ODYM's DSM as a process logic, with product categories, annual age cohorts and five lifetime distributions (fixed, normal, folded normal, lognormal, Weibull). Each cohort keeps the composition it had when it entered
- **First-order mineralization process (FOMP)**: two-pool first-order decay (labile and recalcitrant) of organic matter, for example straw or biochar in soil. Decayed carbon and non-carbon dry matter leave as separate outflows, water passes through

### System definition
- **bioDYM System Definer**: web app that guides you through six sections (system configuration, calculation settings, processes, flows, scenarios and uncertainty, references), with a health check while you define the system. `uv run biodym` starts it together with the dashboard
- **One model file**: the whole study is one `config.yaml`, which the engine reads directly
- **Process logics**: Splitter, Transformer (both also with a remainder flow for Monte Carlo), DSM, FOMP, LFG, BOM_Assembler, FlowCap, Input_Substitution and more
- **Initial stocks**: with an age structure (DSM) or a pool split (FOMP)
- **Reference Manager**: every parameter can cite its source (Zotero cite keys)
- **Excel input (deprecated)**: Excel Systemmanager workbooks still load in v1.6 with a warning and are removed in v1.7.0. Import a workbook once in the System Definer

### Uncertainty, sensitivity and scenarios
- **Monte Carlo simulation**: TCs, flows, DSM and FOMP parameters with normal, lognormal, uniform or triangular distributions, optionally within time windows and grouped to share one draw. Every run solves the full system and checks its mass balance
- **Global sensitivity**: PRCC from the same runs, Spearman as a cross-check, Bonferroni-corrected p-values and rank R²
- **Scenario Manager**: replace, multiply or add to most parameters, optionally within a time window. Each scenario is one continuous run, compared deterministically or with paired Monte Carlo (the same draws for baseline and scenario)

### Results
- **bioDYM Dashboard**: browser app with a system flow chart, mass balance and constituent checks, more than 20 interactive plots and a Sankey diagram of every constituent for any year
- **Workflow notebook**: the same functions in Jupyter, with detailed diagnostics
- **Reproducible exports**: structured Excel files, and every export folder records the configuration, the bioDYM version and the Monte Carlo seed

### Quality assurance
- **Benchmarks**: ten studies, BM01 to BM10, compared with STAN, ODYM, flodym, the R package sensitivity, SALib, analytical solutions and published methods (IPCC harvested wood products, Urban Mine Platform, aiphoria). Results are identical to a relative difference below 1e-10, Monte Carlo agrees within the sampling error. The studies are in [`01_data/01_input/case_studies/`](01_data/01_input/case_studies/), the comparisons in [`04_tests/benchmarks/`](04_tests/benchmarks/)
- **22 tutorials** with reference results, from a first MFA to paired Monte Carlo
- **Test suite**: unit, integration and golden regression tests in [`04_tests/`](04_tests/)

## 📖 Getting Started

### The System Definer Sections

A study is defined in six numbered sections of the System Definer, stored together in
its `config.yaml`:

1. **General System Configuration** - time range, unit, elements and their hierarchy
2. **Calculation Settings** - modules (DSM, FOMP, LFG), scenario runs, Monte Carlo, solver
3. **Process Definition** - processes, their logic types and transfer coefficients
4. **Flow Definition** - flows, flow compositions and input data
5. **Scenario, Uncertainty & Sensitivity Management** - scenarios, MC parameters, sensitivity
6. **Reference Manager** - literature references and assumptions

The Excel Systemmanager sheets (`0_Configuration`, `1_1_Definition_Flows`, …) are the
deprecated predecessor of these sections; see `01_data/01_input/README.md`.


### Running Your First Analysis

1. **Open the Notebook**: Start Jupyter Lab and open `00_BioDYM_Workflow.ipynb`
2. **Set Your Input File**: Set `input_file` to your study's `config.yaml` (default: tutorial T01)
3. **Run All Cells**: Execute the notebook cells in order (Kernel → Restart & Run All)
4. **Explore Results**: Interactive visualizations will appear automatically
5. **Export Data**: Results are saved to Excel files in `01_data/02_output/<study>/`

## 🔧 Project Structure

The BioDYM project follows a clean, organized structure. Top-level folders are
**number-prefixed to suggest a reading/workflow order** (`01_data` → `02_src` →
… → `06_framework`); the prefixes are organisational only. Because a digit-prefixed
folder can't be a Python import package, `uv sync` installs the packages inside
`02_src/` in editable mode, and the workflow notebook and the test harness also add
`02_src/` and the ODYM framework folder to `sys.path` at runtime — so run BioDYM
from the repository root.

### Core Application
- **`02_src/`** - Core application source code
  - `engine/` - MFA calculation engine, DSM, FOMP, LFG, Monte Carlo
  - `plotting/` - Visualization modules and interactive charts
  - `reporting/` - KPI dashboards and reports
  - `systemdefiner/` - bioDYM System Definer web app
- **`06_framework/`** - Vendored copy of the ODYM framework (MIT; `LICENSE` and `PROVENANCE.md` inside)
- **`04_tests/`** - Test suite: unit and integration tests, golden regression references, analytical benchmarks

### Data & Configuration
- **`01_data/`** - Input/output data and examples
  - `01_input/template/` - Excel Systemmanager template (deprecated input, removed in v1.7.0)
  - `01_input/case_studies/` - Tutorial studies `T01`–`T34` and benchmark studies `BM01`–`BM10` (pre-loaded in the System Definer); your own studies are saved here too
  - `02_output/<study>/` - Results and exports, one folder per study (layout in `02_output/README.md`)
- **`03_studies/`** - Published case studies with input, figures and citation (see `03_studies/README.md`)

### Documentation & Notebooks
- **`05_docs/`** - User manual (PDF), data-structure diagram and documentation index
- **`00_BioDYM_Workflow.ipynb`** - Main analysis notebook
- **`01_BioDYM_Dashboard.ipynb`** - Voilà dashboard
- **`GETTING_STARTED_FROM_ZERO.md`** - Step-by-step onboarding guide
- **`environment.yml`** - Anaconda environment specification
- **`pyproject.toml`** - UV/pip dependencies and project metadata

## 📊 Example Studies

### Tutorial Studies

Tutorial studies T01–T17 and T30–T34 (plus variants such as T02b–T02e, T03b, T05b) are included in `01_data/01_input/case_studies/` and open automatically in the bioDYM System Definer. They cover all major process types, from a simple first MFA (T01, the workflow notebook's default input) to Input_Substitution (T17), Monte Carlo inside scenarios (T30), input-specific TCs (T31), circular flows (T32), Transformer flow roles (T33) and Splitter_Remainder (T34). Numbers T18–T29 are reserved for tutorials that are not released yet. The benchmark studies `BM01`–`BM10` (group "Benchmarks") rebuild published ODYM tutorials, the IPCC harvested-wood-products spreadsheet, STAN uncertainty cases, Urban Mine Platform composition data and the aiphoria sawnwood example, and are compared with those references.

### Published Case Study

- **Wheat Straw Cascading (DGAW 2026)** — `03_studies/26_Weizenstroh_DGAW/` — Complete wheat straw system with Monte Carlo analysis. See the study [README](03_studies/26_Weizenstroh_DGAW/README.md) and [CITATION.bib](03_studies/26_Weizenstroh_DGAW/CITATION.bib).

### Generated Outputs

The workflow and the dashboard write each study's results to its own folder,
`01_data/02_output/<study>/` (the case-study folder name; for a legacy Excel input, the file name):

| Folder / file | Content |
|---------------|---------|
| `run_info.yaml` | Which run produced the files: configuration SHA-256, bioDYM version, solver result, Monte Carlo seed |
| `results/` | Baseline MFA results and parameter overview (Excel) |
| `composition/` | Flow composition data (Excel) |
| `kpi/` | System KPI dashboard (Excel) |
| `mc/` | Monte Carlo results and sensitivity (Excel) |
| `scenarios/` | Scenario results (Excel) |
| `sankey/` | Sankey exports (HTML, JSON, SankeyMATIC, xlsx) |
| `figures/` | Figures written by the central figure export (`plotting.export_figures`, dashboard export panel) |

## 💡 Common Use Cases

- **Waste Management** - Track organic waste through treatment systems
- **Circular Economy** - Analyze material recycling and cascading use
- **Carbon Accounting** - Follow carbon through biogenic systems
- **Resource Planning** - Optimize biomass utilization pathways

## 🛠️ System Requirements

- Python 3.12 or higher
- 4GB RAM minimum (8GB recommended for Monte Carlo)
- Windows, macOS, or Linux

## 📦 Dependency Management

### UV Users

- Install and sync dependencies (creates `.venv` if missing):
  ```bash
  uv sync
  ```

- Add a runtime dependency:
  ```bash
  uv add <package>
  ```

- Add a dev-only dependency (testing, linting, etc.):
  ```bash
  uv add --dev <package>
  ```

- Run commands in the project environment:
  ```bash
  uv run pytest
  uv run jupyter lab
  uv run biodym
  ```

### Anaconda Users

- Update environment from environment.yml:
  ```bash
  conda env update -f environment.yml --prune
  ```

- Install additional packages:
  ```bash
  conda activate biodym_env
  conda install <package>
  ```

- Run commands (after activating environment):
  ```bash
  pytest
  jupyter lab
  python 02_src/systemdefiner/launch.py
  ```

## 📈 Workflow Overview

```mermaid
graph LR
    B[System Definer + config.yaml] --> C[BioDYM Engine]
    C --> D[Mass Balance]
    C --> E[Flow & Stock Dynamics]
    C --> F[Monte Carlo / Scenarios]
    D --> G[Results & Visualizations]
    E --> G
    F --> G
    G --> H[Excel / Figure Export]
```

## 🧪 Testing

Run the test suite:

```bash
# UV users:
uv run pytest

# Anaconda users:
pytest

# Run with verbose output:
pytest -v

# Run specific test file:
pytest 04_tests/test_solver.py
```

**Master Integration Test**: The main workflow notebook `00_BioDYM_Workflow.ipynb` serves as an integration test. It should run successfully from start to finish after any code changes (Kernel → Restart & Run All).

## 📑 Cite This Software

If you use BioDYM in your research, please cite:

> Scholz, J. (2026). *BioDYM: Material Flow Analysis for Bio-based Systems* (v1.6.2).
> Zenodo. https://doi.org/10.5281/zenodo.20825809

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.20825809.svg)](https://doi.org/10.5281/zenodo.20825809)

This concept DOI always resolves to the latest release. Versions 1.0.0 and 1.2.1
were archived under an earlier concept DOI,
[10.5281/zenodo.18759080](https://doi.org/10.5281/zenodo.18759080).

> For a machine-readable citation and the full list of version DOIs, see [CITATION.cff](CITATION.cff).

## 🤝 Contributing

We welcome contributions! Please see our [GitHub Issues](https://github.com/JScholz-tech/Biodym_JS/issues) for bug reports and feature requests.

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🙏 Acknowledgments

- [ODYM Framework](https://github.com/IndEcol/ODYM) - The foundation for MFA calculations
- TU Berlin - Chair of Circular Economy and Recycling Technology
- All contributors and users who have helped improve BioDYM

## 📬 Getting Help

- **Issues**: Report bugs or request features on [GitHub Issues](https://github.com/JScholz-tech/Biodym_JS/issues)
- **Discussions**: Join our [GitHub Discussions](https://github.com/JScholz-tech/Biodym_JS/discussions)
- **Examples**: Start with the template in `01_data/01_input/template/`

---

*Last updated: December 2026 | Version: 1.6.2*
