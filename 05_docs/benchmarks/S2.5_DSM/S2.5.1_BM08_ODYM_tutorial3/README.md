# Test S2.5.1: BM08 vs ODYM 1.0 tutorial 3 and flodym 1.0 example 3 (steel stocks in use, nine countries)

- Benchmark: ODYM 1.0 `DynamicStockModel` (upstream source, not bioDYM's copy; MIT) with the tutorial's input files,
  and flodym 1.0 `InflowDrivenDSM` (independent code) with `inflow_at="end"`; Normal lifetimes, mean tau per
  country, sigma = 0.3 tau. `benchmark_results.csv`: stock and end-of-life outflow per country and year (kt).
- Compared: stock and end-of-life outflow, 9 countries x 109 years; relative difference = |bioDYM - benchmark| /
  max |benchmark| of the series. flodym example 3 as shipped uses inflow_at="middle" (stock 1.7 %, end-of-life flow
  7.6 % off; time convention, Table 1, footnote e).
- Figure S2.9: data_from_figure_S2-9.csv (bioDYM Dashboard, stocks per process).
- Original files (not redistributed, MIT licence, see links): ODYM tutorial 3, https://github.com/IndEcol/ODYM/blob/9792c23/docs/tutorials/tutorial_3.ipynb , with
  https://github.com/IndEcol/ODYM/blob/9792c23/docs/_files/Steel_Consumption_Final_9Countries.xlsx and https://github.com/IndEcol/ODYM/blob/9792c23/docs/_files/Steel_Lifetime_9Countries.xlsx ; flodym example 3,
  https://github.com/pik-piam/flodym/blob/v1.0.0/examples/example3.py with https://github.com/pik-piam/flodym/blob/v1.0.0/examples/input_data/example3_steel_consumption.xlsx .
