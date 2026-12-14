# Test S2.7.2: BM07 through the whole Monte Carlo run vs the analytical solution

- bioDYM: study BM07, Monte Carlo with 5,000 runs (seed of the study), sensitivity computed by bioDYM.
- Benchmark: analytical solution for the linear model Y = 5 sum a_i m_i with independent normal inputs
  (a = 100, 80, 40, 60; sigma = 0.10, 0.15, 0.20, 0.12): Spearman = (6 / pi) arcsin(rho / 2), PRCC from the
  Spearman matrix. `benchmark_results.csv` = these values.
- `comparison.csv`: bioDYM vs analytical with z = difference / approximate standard error of a correlation;
  expected ranking B > A > C.
