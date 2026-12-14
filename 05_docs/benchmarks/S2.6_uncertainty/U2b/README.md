# Test S2.6.1: BM06 variant U2b vs STAN 2.7 (recycling share ~ N(0.8, 0.03); the study as shipped)

- bioDYM: `bioDYM_study.yaml` = BM06 with the recycling share of this variant (BM06 as shipped is U2b); waste
  management is a Splitter_Remainder (alpha drawn alone, output c is the remainder). Monte Carlo: 5,000 runs,
  seed 42; `monte_carlo_runs.csv` holds every run (D, alpha, b, c, d in Mt).
- Benchmark: STAN 2.7, first-order Gaussian error propagation; model built in STAN's graphical interface by the
  authors (`original_files/U2b.zmfa`). `benchmark_results.csv`: value, standard deviation and 95 % range
  (mean +- 1.96 SD) of flows b, c and d as read from the .zmfa file.
- `comparison.csv`: STAN value and SD, the first-order formula (Gauss value, Gauss sd), STAN 95 % range, and the
  Monte Carlo mean, SD and 2.5 / 97.5 % percentiles of bioDYM.
