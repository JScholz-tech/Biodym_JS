# BioDYM Outputs

Everything below this folder is generated and not tracked by git (only this README is).
The workflow notebook and the dashboard write each study's results to its own folder,
named after the study (the case-study folder name; for a legacy Excel input, the file
name). The folders are created on the first export.

```
01_data/02_output/
  <study>/
    run_info.yaml   what produced the files in this folder (see below)
    results/        baseline MFA results and parameter overview (Excel)
    composition/    flow composition data (Excel)
    kpi/            system KPIs (system_kpis.xlsx)
    mc/             Monte Carlo results and sensitivity (Excel, CSV)
    scenarios/      scenario results (Excel)
    sankey/         Sankey exports (HTML, JSON, SankeyMATIC, xlsx)
    figures/        figures from the central figure export (PNG, SVG)
```

## run_info.yaml

Written next to every export, so each figure and table can be traced back to the run
that made it:

| Key | Meaning |
|---|---|
| `study`, `created` | study name and time of the export |
| `biodym_version` | installed bioDYM version |
| `input_file`, `input_sha256` | the model file (`config.yaml`) and the SHA-256 of its bytes |
| `time_horizon` | first and last model year |
| `solver` | whether the fixed-point solver converged, and after how many iterations |
| `scenarios` | the scenarios of this run |
| `monte_carlo` | seed, requested and completed iterations, failed iterations (`null` without MC) |
| `files` | the files written by this export |

With the same `config.yaml` (same SHA-256), the same bioDYM version and the same seed, a
run reproduces the numbers in this folder. The SHA-256 is taken over the file's bytes,
so a line-ending conversion (CRLF on Windows, LF elsewhere) changes it although the
model is the same.
