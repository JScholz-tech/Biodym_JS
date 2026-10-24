# Provenance of this ODYM copy

This folder is a vendored copy of **ODYM** (Open Dynamic Material Systems Model) by
Stefan Pauliuk and contributors, distributed under the MIT License (see `LICENSE`,
taken unchanged from the upstream repository).

- **Source:** https://github.com/IndEcol/ODYM
- **Snapshot:** branch `master` as of 2024-11-27, upstream commit `99c0c44`
  ("Merge pull request #25 from chauenstein/patch_odym-recc_issue_63-easy_updating").
  The upstream history was later restructured (new layout under `src/`, 2025); this copy
  keeps the 2024 layout `odym/modules/`.
- **Included:** `README.md`, `Requirements.txt` (unchanged) and `odym/modules/` with its
  `test/` folder. Not included: compiled `__pycache__` files of the upstream tree.

## Changes made for bioDYM

No change alters a calculation. Compared with the snapshot:

1. All Python files were reformatted with the Black code formatter.
2. `odym/modules/ODYM_Classes.py`: unused imports removed (`os`, `logging`, `pandas`,
   `xlrd`); `xlwt` is kept.
3. `odym/modules/test/ODYM_Classes_test_known_results.py` and
   `odym/modules/test/ODYM_Functions_test_known_results.py`: unused imports removed.

bioDYM imports ODYM from this folder (`02_src/bootstrap.py` puts `odym/modules` on
`sys.path`).
