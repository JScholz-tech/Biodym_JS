# Test S2.2.3: BM06 (deterministic, D = 100 Mt, alpha = 0.8) vs STAN 2.7, case U1 (static loop)

- Benchmark: STAN 2.7 model of the tutorial 1 system for one year, built in STAN's graphical interface by the
  authors (`original_files/U1.zmfa`); flows read from the .zmfa file. STAN solves the static loop from the balance.
- bioDYM: study BM06 without Monte Carlo (mean values); the Monte Carlo comparison of U1, U2a and U2b is card S2.6.
- Compared: flows b, c and d; relative difference = |bioDYM - STAN| / STAN.
