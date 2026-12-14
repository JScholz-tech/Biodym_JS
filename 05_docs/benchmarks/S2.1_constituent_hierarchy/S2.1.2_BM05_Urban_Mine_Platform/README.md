# Test S2.1.2: BM05 vs the Urban Mine Platform (product composition, WEEE category 6, BAU, 2025)

- Benchmark: Urban Mine Platform (FutuRaM), consolidated composition v14.2 (CC BY 4.0; ProSUM data model, Huisman
  et al., 2017): ppm of the product at every level (component, material, element). `benchmark_results.csv` holds
  the 144 nodes of category 6 (BAU, 2025).
- bioDYM: one flow of 10^6 units (= the ppm basis) with the composition as parent-relative shares; one constituent
  per tree node (component, component__material, component__material__element).
- Compared: every node; relative difference = |bioDYM - UMP| / UMP. This tests the conversion of parent-relative
  shares and the mapping of the data model, not an independent flow model.
- Table S2.1 (the same data as ODYM arrays: 9 x 6 x 23 = 1,242 cells, 119 filled) is computed from this file.
- Original file (not redistributed, 8 MB, CC BY 4.0): `consolidated composition v14.2.csv`, complete platform file,
  all categories, download from the Urban Mine Platform, https://www.urbanmineplatform.eu/ .
