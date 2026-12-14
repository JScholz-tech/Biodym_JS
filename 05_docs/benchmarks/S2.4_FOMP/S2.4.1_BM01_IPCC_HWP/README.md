# S2.4: BM01 vs the IPCC spreadsheet for harvested wood products (Italy, 1900 to 2024)

- Benchmark: IPCC HWP spreadsheet (K. Pingoud; IPCC, 2006, Vol. 4, Ch. 12), input sheet of the IPCC Inventory
  Software (category 3.D.1), default data set for Italy (FAOSTAT data, IPCC defaults). `benchmark_results.csv`:
  the values read from the spreadsheet, Gg C per year (inflows, stocks on 1 January, annual stock changes per
  pool, reporting variables 1A and 2A).
- bioDYM: one FOMP process per product category with a single slow pool (alpha_F = 0, k_S = ln 2 / HL),
  inflow_timing uniform; stocks on 31 December, so S_bioDYM(t) = C_IPCC(t + 1).
- Compared: annual stock change per pool and 1A / 2A, 1900 to 2024; relative difference = |bioDYM - IPCC| /
  max |IPCC| of the series.
- Figure S2.7: data_from_figure_S2-7.csv. Added value: ../added_value/.
- Original file (not redistributed, IPCC software with FAOSTAT data, CC BY-NC-SA 3.0 IGO):
  `HWP_upload_InventorySoftwareIPCC.xlsm`, HWP upload sheet of the IPCC Inventory Software,
  https://www.ipcc-nggip.iges.or.jp/software/ .
