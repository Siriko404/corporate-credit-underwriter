# Literature (Project A, aggregate only)

This note records public references behind the rating and pricing components. It contains no licensed data, no fitted weights, and no borrower-specific material.

## BLM (1998)

Blume, Lim and MacKinlay (1998), "The Declining Credit Quality of U.S. Corporate Debt: Myth or Reality?", Journal of Finance 53(4): evidence on rating migration and the credit-quality of rated issuers. Set 1 inputs are the rating, leverage, coverage and maturity fields recorded with their page references in the design's section 6; those inputs informed the ratio and notch-distance design.

## GFC (2020)

Golbayani, Florescu and Chatterjee (2020), "Credit Rating Prediction Using Machine Learning", North American Journal of Economics and Finance 54, 101251. Table 5 ratios R1-R19 are the published ratio set used to compare model inputs; only the ratio definitions, not any licensed panel, are recorded here.

## Data

CPI: FRED CPIAUCSL, unverified until read. CRSP daily stock files and the CRSP monthly index are held on the owner's Drive; the daily market return is built from DSF. None of these licensed sources ships in this repository. Loughran-McDonald word-list terms are quoted in `docs/DATA-RIGHTS.md`.

## Not used

none yet

Scores from the owner's aggregate test runs against a naive baseline are reported in `docs/RESULTS-A.md` when that file is present; no model artifacts are distributed.
