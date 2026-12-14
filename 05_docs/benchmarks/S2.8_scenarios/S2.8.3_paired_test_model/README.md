# Test S2.8.3: paired Monte Carlo test model vs the analytical solution

- bioDYM: `bioDYM_study.yaml` = the test model of `04_tests/test_mc_analytical_benchmark.py` (bioDYM test suite):
  inflow 100 Mg/yr x m, m ~ N(1, 0.15), 2020 to 2035; transfer coefficient to the stock a = 0.6
  (baseline) or 0.8 (scenario "MoreKeep"); 600 runs, seed 42, baseline and scenario on the same draws.
- Benchmark: analytical solution S = a I T, relative effect (a1 - a0) / a0 = 33.3 % in every run.
- `monte_carlo_runs.csv`: stock 2035 per run in baseline and scenario, relative effect per run with paired draws
  and with independent draws (the scenario runs in random order); also the data of Figure S2.17.
- `comparison.csv`: means against the analytical values with the standard error of the mean; spread of the paired
  effect (rounding only).
