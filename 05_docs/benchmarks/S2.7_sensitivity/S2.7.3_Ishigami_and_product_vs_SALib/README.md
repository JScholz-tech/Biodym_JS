# Test S2.7.3: Ishigami function and a monotonic product model, rank correlation vs Sobol indices (SALib)

- bioDYM: its sensitivity function (`analysis.sensitivity.compute_sensitivity`, unchanged) on a random sample of
  20,000 runs per function.
- Benchmark: SALib 1.6.0 (Herman and Usher, 2017; Iwanaga et al., 2022), Saltelli sampling with N = 2^14; for
  Ishigami also the analytical indices (S1 = 0.3139, 0.4424, 0; ST = 0.5576, 0.4424, 0.2437).
- `comparison.csv` (= `benchmark_results.csv`): PRCC and Spearman (bioDYM), Sobol S1 and ST (SALib), exact
  indices. Ishigami x2: 44 % of the variance, PRCC 0.000 (limitation, card S2.12).
- `open_in_SALib.py`: computes and plots the Sobol indices of the Ishigami function with SALib.
- `data_from_figure_S2-15.csv`: data of Figure S2.15.
