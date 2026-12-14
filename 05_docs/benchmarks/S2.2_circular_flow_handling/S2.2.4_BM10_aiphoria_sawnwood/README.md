# Test S2.2.4: BM10 vs aiphoria 1.1.1 (sawnwood chain with a second use cycle)

- Benchmark: aiphoria 1.1.1 (Orfanidou and Järvikylä, 2026, JOSS 11(126) 11039, doi:10.21105/joss.11039; MIT
  licence), illustrative example `example_scenario.xlsx`, run unchanged with `aiphoria.example.run_example()` on
  2026-12-14. `benchmark_results.csv` holds aiphoria's results (sheets `<scenario>_dynamic_stocks.xlsx`
  Total_stock and Total_stock_outflow, `combined_scenario_data.xlsx` Flows), baseline and the scenario "Reduce
  sawmilling residues by 50%", 2021 to 2030, material (Mm3 SWE) and carbon (Mt C).
- System: roundwood 60 Mm3/yr to sawmilling, sawnwood to construction (DSM, Normal 10 ± 1 yr) and furniture
  (DSM, Normal 5 ± 1 yr); 40% of retired construction wood returns to the sawmill (wood cascade), the rest and
  retired furniture go to incineration. Carbon is the child constituent TC with 0.225 Mt C per Mm3.
- Compared: 13 series (stocks, stock outflows, recycled flow, incineration inflow, residues; material and carbon)
  x 10 years x 2 scenarios; relative difference = |bioDYM - aiphoria| / max |aiphoria| of the series. Largest:
  1.1 x 10^-15. The rounded carbon stocks of aiphoria's paper (construction 53.2, furniture 20.0 Mt C in 2030) are
  reproduced.
- Automated test: `04_tests/benchmarks/test_b_aiphoria.py` (also the variant without a stock in the loop and the
  entry-year outflow convention).
- Original files (not redistributed, MIT licence): aiphoria v1.1.1,
  https://github.com/EuropeanForestInstitute/aiphoria/tree/v1.1.1 , input file
  `src/aiphoria/data/example_scenario.xlsx`.
