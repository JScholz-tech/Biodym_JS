# Test S2.2.2: BM03 vs ODYM 1.0 tutorial 6 (MaTrace steel, scenarios BAU and Efficient)

- Benchmark: ODYM 1.0 tutorial 6 (MIT licence, commit 9792c23), run unchanged with ODYM's own code and input files;
  the fabrication-scrap loop is solved by hand with a matrix equation per year. `benchmark_results.csv` holds the
  ODYM results summed over ODYM's dimensions (36 series per scenario: every flow and the stock).
- bioDYM: 20 processes (one per good, scrap type and steel grade), scenario Efficient with 23 parameter changes in
  the Scenario Manager; tolerance 10^-12.
- Compared: 36 series x 282 years x 2 scenarios; relative difference = |bioDYM - ODYM| / max |ODYM| of the series.
- Figure S2.5: data_from_figure_S2-5.csv; Figure S2.4 (Sankey) has no data file.
- Original files (not redistributed, MIT licence, see links): ODYM tutorial 6, https://github.com/IndEcol/ODYM/blob/9792c23/docs/tutorials/tutorial_6.ipynb ,
  and its Excel files in https://github.com/IndEcol/ODYM/blob/9792c23/docs/_files/ (ODYM_Config_Tutorial6.xlsx, ODYM_Classifications_Master_Tutorial6_MaTrace.xlsx,
  ODYM_Tutorial6_*_V1.0.xlsx, six parameter files).
