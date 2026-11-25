# Data rights and provenance

## Terms table

Third-party terms are recorded as checked. Status is one of ALLOWED, FORBIDDEN, UNCONFIRMED.

| item | url | date checked | terms quote | status |
| --- | --- | --- | --- | --- |
| Loughran-McDonald SRAF | sraf.nd.edu | 2026-11-24 | All software and data are provided on an 'as is' basis, without warranties, for non-commercial purposes | ALLOWED |

The URL is copied verbatim from the quote source; no scheme is given there. Status ALLOWED means the cited terms permit this non-commercial use: no Loughran-McDonald software or data is shipped here, only this citation.

## What ships in this repository

This repository ships zero 17g-7 filings or panels, zero licensed data (CRSP, WRDS, Compustat, CUSIP, permno, gvkey), zero trained weights, and zero printed agency rating tables from `book/`. The rating model stays on the owner's machine and is never committed in any branch or tag. Source packages and the full literature record are kept in the private design folder, not here.

The whole git history is scanned for forbidden data and artifacts by the repository gate; see `tests/test_repo_clean.py`.
