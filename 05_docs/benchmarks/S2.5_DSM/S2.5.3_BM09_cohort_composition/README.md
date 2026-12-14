# Test S2.5.3: BM09 (two product generations in one stock) vs the exact solution and flodym 1.0

- Benchmark: exact solution, convolution of each constituent's inflow with the survival function (numpy, built
  from the study's numbers only); flodym 1.0 `InflowDrivenDSM` with a constituent dimension, `inflow_at="end"`.
- Compared: carbon (TC) in the end-of-life flow per year, Mg C; relative difference scaled by the peak of the
  exact solution. `benchmark_results.csv` also holds water (WC) of the exact solution.
- Added value, Figure S2.11 (data_from_figure_S2-11.csv): a well-mixed stock and the composition of the current
  inflow, for comparison with the cohort result.
