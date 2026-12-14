# bioDYM benchmark data (Supporting Information SI2)

Data, comparisons and scripts of the benchmark tests documented in SI2 of Scholz et al. (JIE), shipped with
bioDYM from v1.6.2.

One folder per test of SI2 (S2.1 to S2.9), named after the test and the benchmark study (BM01 to BM10, T04).
Each test folder holds:

- `bioDYM_study.yaml`: the bioDYM study that computes the test case (also shipped with bioDYM as BM study).
- `benchmark_results.csv`: the reference values from the benchmark (software, analytical solution or published
  method).
- `comparison.csv`: bioDYM against the benchmark, with the relative difference per series.
- `data_from_figure_S2-x.csv`: the data behind the SI2 figure.
- `README.md`: benchmark, version, compared quantities and files.
- Scripts where the benchmark is computed outside bioDYM (`open_in_SALib.py`, `open_in_R.R`).

Files of third parties (ODYM tutorials, flodym examples and the aiphoria example, MIT licence; Urban Mine Platform composition file,
CC BY 4.0; IPCC HWP spreadsheet, CC BY-NC-SA 3.0 IGO) are not redistributed. The README of each test links to the
exact version used (ODYM commit 9792c23, flodym v1.0.0, aiphoria v1.1.1). STAN models (.zmfa) and the R reference script were made
by the authors and are included.
