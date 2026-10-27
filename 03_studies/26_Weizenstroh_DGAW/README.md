# Case Study: Weizenstroh (Wheat Straw) — DGAW 2026

This folder contains the input data and output figures for the wheat straw cascading case study presented at the **Deutsche Gesellschaft für Abfallwirtschaft (DGAW)** conference.

## Citation

If you use this case study or its results, please cite:

> Scholz, J. (2026). BioDYM: Material Flow Analysis of Wheat Straw Cascading Systems.
> *Proceedings of the DGAW Annual Conference.*
> DOI: [10.15203/99106-187-8](https://doi.org/10.15203/99106-187-8)

A machine-readable citation is provided in [CITATION.bib](CITATION.bib).

## Folder Structure

```
26_Weizenstroh_DGAW/
├── input/
│   └── 260218_bioDYM_Systemmanager_template_DGAW_Weizenstroh_final.xlsm   # BioDYM input file
├── output/
│   ├── 260215_CC_DSM.png        # Carbon content — Dynamic Stock Model results
│   ├── 260215_CC_FOMP.png       # Carbon content — First-Order Mineralization Process results
│   ├── 260215_CC_Stock.png      # Carbon content — Stock evolution
│   ├── 260216_MC_500.png        # Monte Carlo uncertainty analysis (500 iterations)
│   └── Weizenstroh_DGAW.png     # Summary figure for DGAW presentation
├── CITATION.bib                  # Bibliographic reference (BibTeX)
├── LICENSE                       # CC BY 4.0 — data and figures
└── README.md                     # This file
```

## Reproducing the Results

**Made with bioDYM v1.0.0** (Zenodo: [10.5281/zenodo.18759081](https://doi.org/10.5281/zenodo.18759081)).
Use that version to reproduce the published figures exactly:

1. Check out or download bioDYM v1.0.0.
2. In the workflow notebook (`00_BioDYM_Workflow.ipynb`), set `input_file` to
   `03_studies/26_Weizenstroh_DGAW/input/260218_bioDYM_Systemmanager_template_DGAW_Weizenstroh_final.xlsm`.
3. Run all cells from the repository root.

**Status under bioDYM v1.6.0** (checked 2026-10-24): the Excel input still loads, with
the deprecation warning for Excel input (removed in v1.7.0), and the deterministic
model runs. The Monte Carlo step stops at the input validation added since v1.0.0,
which rejects 7 rows of the sheet `4_1_Uncertainty_Parameters`: three uniform ranges
with min > max (`P07_Inflow_fraction_f (Recalcitrant pool)`,
`P08_Inflow_fraction_f (Labile pool)`, `P08_decay_k1 (Labile pool)`), two rows that
sample the recalcitrant inflow fraction (fixed at 1 − labile fraction by the FOMP
engine, so the draw was discarded), and one normal distribution without mean and
standard deviation (`TC_E3_09_07`). The input file is kept as published.

## License

The figures and data in this folder are licensed under **Creative Commons Attribution 4.0 International (CC BY 4.0)**.
See [LICENSE](LICENSE) for the full license text.

The BioDYM software itself is licensed under the **MIT License** (see repository root).
