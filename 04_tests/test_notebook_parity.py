"""Static parity check: Workflow notebook ↔ Voilà Dashboard.

The paper attributes features to the bioDYM-Dashboard (mass balance checks,
Graphviz system chart, Excel export, MC summary statistics, ...). For a long
time several of them existed only in the workflow notebook, and the dashboard
had plots the workflow lacked. This test parses the code cells of both
notebooks (no execution) and fails when a core public function is referenced
in one notebook but not the other.

Adding a function to CORE_FUNCTIONS is a promise that both front-ends show /
do it. Removing one should be a deliberate decision, not a side effect.
"""

import ast
import re
from pathlib import Path

import nbformat
import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / "00_BioDYM_Workflow.ipynb"
DASHBOARD = ROOT / "01_BioDYM_Dashboard.ipynb"

# name -> why it must appear in BOTH notebooks
CORE_FUNCTIONS = {
    # ── Engine entry points: both front-ends must run the same model ──────
    "load_all_parameters": "single parameter-loading path (YAML and Excel), see test_yaml_loader_parity",
    "run_mfa_calculation": "baseline solve",
    "run_scenario_analysis": "scenario results shown in both",
    "run_mc_simulation": "Monte Carlo baseline run",
    "run_paired_mc_analysis": "paired scenario MC (scenario effects)",
    # ── Checks (paper: mass balance verified, system chart confirms integrity)
    "display_system_summary": "summary of loaded data (workflow §2.2 / Dashboard Checks tab)",
    "plot_total_mass_balance_error": "mass balance per process and element",
    "plot_optimized_mass_balance_error": "mass balance per year",
    "plot_dynamic_process_balance": "inflow/ΔS/outflow residual of dynamic processes",
    "plot_graphviz_flow_chart_sankey_style": "Graphviz system flow chart",
    "validate_flow_compositions": "element hierarchy / composition check",
    # ── Excel export (paper Fig. 1 caption claims it for the Dashboard) ───
    "export_results_to_excel": "baseline results workbook",
    "export_parameter_overview": "parameter overview workbook",
    "export_scenario_results": "scenario results workbooks",
    "export_sankey_batch": "Sankey file export",
    "generate_kpi_dashboard": "KPI workbook",
    # ── Monte Carlo reporting ─────────────────────────────────────────────
    "compute_mc_summary_stats": "MC summary statistics table",
    "compute_mc_mass_balance_report": "mass balance across MC iterations",
    "compute_paired_scenario_stats": "paired scenario effects",
    # ── Sensitivity (§4.3 / Dashboard MC 🌪️ Sensitivity tab) ─────────────
    "plot_interactive_tornado": "PRCC tornado",
    "compute_sensitivity": "PRCC + Spearman table (which inputs drive the spread)",
    "style_sensitivity_table": "same table styling incl. relevance flag (effect size + Bonferroni)",
    "plot_sensitivity_heatmap": "parameters × outputs PRCC heatmap",
    "pairwise_differences": "pathway comparison: per-run differences",
    "ranking_probability": "pathway comparison: probability the ranking holds",
    "export_sensitivity_excel": "sensitivity workbook (mc/sensitivity.xlsx)",
    # ── Results plots that used to be Dashboard-only ─────────────────────
    "plot_input_substitution_dynamics": "Input_Substitution split over time",
    "plot_input_substitution_rate": "Input_Substitution rate per process",
    "plot_multi_scenario_comparison": "scenario key-metric comparison",
    "plot_scenario_flow_dynamics": "scenario flow dynamics",
    "plot_scenario_stock_dynamics": "scenario stock dynamics",
    "plot_interactive_sankey": "Sankey diagram",
}

# Every solve must receive every process-logic parameter set. The workflow once
# loaded substitution_params but never passed them on, so Input_Substitution
# studies silently solved differently from the Dashboard.
SOLVE_CALLS = ("run_mfa_calculation", "run_scenario_analysis", "run_mc_simulation",
               "run_paired_mc_analysis")
REQUIRED_KWARGS = ("lfg_params", "bom_params", "flow_cap_params", "substitution_params")

_MAGIC = re.compile(r"^\s*[%!]")


def _tree(path):
    nb = nbformat.read(path, as_version=4)
    code = "\n".join(
        "\n".join(line for line in c.source.splitlines() if not _MAGIC.match(line))
        for c in nb.cells
        if c.cell_type == "code"
    )
    return ast.parse(code)


def _referenced_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".")[-1])
    return names


def _calls(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            fname = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if fname == name:
                yield node


@pytest.fixture(scope="module")
def trees():
    return {"workflow": _tree(WORKFLOW), "dashboard": _tree(DASHBOARD)}


def test_core_functions_in_both_notebooks(trees):
    missing = {
        nb: sorted(f for f in CORE_FUNCTIONS if f not in _referenced_names(t))
        for nb, t in trees.items()
    }
    missing = {nb: fs for nb, fs in missing.items() if fs}
    assert not missing, (
        "Workflow/Dashboard parity drift — core functions missing: "
        + "; ".join(f"{nb}: {', '.join(fs)}" for nb, fs in missing.items())
    )


@pytest.mark.parametrize("call", SOLVE_CALLS)
def test_solves_receive_all_process_logic_params(trees, call):
    problems = []
    for nb, t in trees.items():
        nodes = list(_calls(t, call))
        if not nodes:
            problems.append(f"{nb}: no call to {call}")
        for node in nodes:
            kw = {k.arg for k in node.keywords}
            lacking = [k for k in REQUIRED_KWARGS if k not in kw]
            if lacking:
                problems.append(f"{nb} line {node.lineno}: {call} lacks {', '.join(lacking)}")
    assert not problems, "\n".join(problems)
