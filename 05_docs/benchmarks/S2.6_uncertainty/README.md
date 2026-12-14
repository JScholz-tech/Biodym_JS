# S2.6: uncertainty quantification, BM06 vs STAN 2.7 and a large-sample reference

Test S2.6.1, one folder per variant: U1, U2a, U2b. Card level: data_from_figure_S2-13.csv (95 % ranges of b, STAN vs. Monte
Carlo; Figure S2.13), table_S2-4_and_run_record.csv (moments per variant, closed-form check of every run,
first-order Gaussian values from the drawn input moments) and independent_reference_large_sample.csv (10^7 draws of
the closed form b = D / (1 - alpha) with numpy, without bioDYM, seed 20261028; plus the second-order mean). Figure
S2.12 (Sankey of BM06) has no data file.
