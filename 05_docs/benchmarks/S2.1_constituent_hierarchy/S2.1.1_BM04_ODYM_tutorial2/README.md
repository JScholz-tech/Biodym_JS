# Test S2.1.1: BM04 vs ODYM 1.0 tutorial 2 (alloying elements in steel recycling)

- Benchmark: ODYM 1.0 tutorial 2 (Pauliuk and Heeren, 2020; MIT licence), commit 9792c23. The tutorial computes its
  flows with element-specific yield factors in Python; `benchmark_results.csv` holds these flows, computed with the
  tutorial's equations and parameters (baseline and the two scenarios of the tutorial). flodym 1.0 example 2
  (same system) gives the same 8 flows (difference 0); its slag-pile stock is fed by the shredder-to-remelting flow
  (a slip in the example) and is not compared.
- Compared: 8 flows x 3 elements (Fe, Cu, Mn) x 31 years x 3 scenarios; relative difference = |bioDYM - ODYM| /
  max |ODYM| of the series.
- Original files (not redistributed, MIT licence, see links): ODYM tutorial 2, https://github.com/IndEcol/ODYM/blob/9792c23/docs/tutorials/tutorial_2.ipynb ;
  flodym example 2, https://github.com/pik-piam/flodym/blob/v1.0.0/examples/example2.py with https://github.com/pik-piam/flodym/blob/v1.0.0/examples/input_data/example2_dimensions.xlsx and
  https://github.com/pik-piam/flodym/blob/v1.0.0/examples/input_data/example2_parameters.xlsx.
- Figure S2.1: data_from_figure_S2-1.csv (Cu in secondary steel, bioDYM Dashboard).
