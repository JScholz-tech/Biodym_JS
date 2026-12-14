# Test S2.5.2: tutorial T04 (five lifetime distributions) vs the ODYM 1.0 and flodym 1.0 stock models

- Benchmark: ODYM 1.0 `DynamicStockModel` (upstream source) and flodym 1.0 `InflowDrivenDSM` with
  `inflow_at="end"`; Fixed, Normal, LogNormal, Weibull and FoldedNormal lifetimes, mean 20 a; LogNormal given to ODYM
  in ODYM's own convention (StdDev' = mean^2 / std), so that ODYM computes the textbook distribution.
- Two inflows: the tutorial's pulse (100 Mg in 2025) and a constant 100 Mg per year; each category gets 20 %.
- Compared: stock of each category per year; relative difference = |bioDYM - benchmark| / max |benchmark|.
- Figure S2.10: data_from_figure_S2-10.csv (incl. LogNormal passed to ODYM unconverted: 68 % off).
