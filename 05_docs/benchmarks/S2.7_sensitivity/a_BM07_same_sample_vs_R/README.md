# Test S2.7.1: BM07, one Monte Carlo sample, bioDYM vs the R package sensitivity

- bioDYM: study BM07 (four normal inflow multipliers A, B, C, Noise into one sink; the final stock Y is exactly linear
  in the inputs), 5,000 runs; `monte_carlo_sample.csv` holds the sample (inputs and Y).
- Benchmark: R 4.4.1, package sensitivity 1.31.0 (Iooss et al., 2026), `pcc(X, y, rank = TRUE, nboot = 1000)` and
  `cor(method = "spearman")` on the same sample; `benchmark_results.csv` = R output (PRCC with 95 % bootstrap
  interval, Spearman). PRCC is computed over A, B and C (as in bioDYM's run), Spearman for all four inputs.
- `comparison.csv`: bioDYM and R per input, absolute difference (max. 4.4 x 10^-16 PRCC, 2.2 x 10^-16 Spearman).
- `open_in_R.R`: opens the sample in R and shows the R result and plot (see the comments in the file).
- `original_files/s1_r_reference.R`: the R script that produced `benchmark_results.csv`.
- `data_from_figure_S2-14.csv`: data of Figure S2.14.
