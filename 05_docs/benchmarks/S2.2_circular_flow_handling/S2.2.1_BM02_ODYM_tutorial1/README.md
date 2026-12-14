# Test S2.2.1: BM02 vs ODYM 1.0 tutorial 1 / flodym 1.0 example 1 (recycling loop)

- Benchmark: ODYM 1.0 tutorial 1 (MIT licence, commit 9792c23) and flodym 1.0 example 1 solve the loop by hand
  with the closed formula b = D / (1 - alpha); c = (1 - alpha) b, d = alpha b. `benchmark_results.csv` holds flows
  a to d from this formula with the tutorial's inflow D and recycling share alpha (0.06 to 0.94).
- bioDYM: fixed-point solver, tolerance 10^-12 (411 passes); with the default tolerance 10^-5: 1.5 x 10^-4 of the
  largest flow after 145 passes (Table 1, footnote b).
- Compared: flows a to d, 1980 to 2010; relative difference = |bioDYM - benchmark| / max |benchmark| of the series.
- Figure S2.3: data_from_figure_S2-3.csv.
- Original files (not redistributed, MIT licence, see links): ODYM tutorial 1, https://github.com/IndEcol/ODYM/blob/9792c23/docs/tutorials/tutorial_1.ipynb ;
  flodym example 1, https://github.com/pik-piam/flodym/blob/v1.0.0/examples/example1.py .
