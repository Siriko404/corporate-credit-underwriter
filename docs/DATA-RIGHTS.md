# Data rights and provenance

## Quoted third-party terms

Loughran-McDonald (SRAF): "All software and data are provided on an 'as is' basis, without warranties, for non-commercial purposes".

- URL: sraf.nd.edu
- Date checked: 2026-11-24
- Status: ALLOWED

The URL is copied verbatim from the quote source; no scheme is given there. Status ALLOWED means the cited terms permit this non-commercial use: no Loughran-McDonald software or data is shipped here, only this citation.

## What ships in this repository

This repository ships zero 17g-7 filings or panels, zero licensed data (CRSP, WRDS, Compustat, CUSIP, permno, gvkey), and zero trained weights. The rating model stays on the owner's machine and is never committed in any branch or tag. Source packages and the full literature record are kept in the private design folder, not here.

The whole git history is scanned for forbidden data and artifacts by the repository gate; see `tests/test_repo_clean.py`.
