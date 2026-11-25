# Policy (Project A)

This note records the operating policy of the `/credit-review` skill. It is a description of scope and limits, not advice, and it contains no licensed data, fitted weights, or borrower-specific material.

## Policy items

- Not for credit approval.
- Not an agency credit rating.
- Not validated for private borrowers, financials, utilities, or non-SEC filers.
- Only US non-financial, non-utility 10-K filers are supported.
- The rating model is trained on licensed data, never leaves the private project VM.
- Every printed figure carries a citation marker.
- Loan pricing uses labelled desk assumptions, Basel/OSFI standardised risk weights, and a published one-year default table, not a bank's pricing model.
- No borrower-specific text, tickers, CIKs, or accessions appear in code or data.

## Model status texts

When the optional rating model cannot be used, the skill states one of these texts verbatim:

- Model grades: not available on this device
- Model grades: not computed (no licensed price data for <date>)
- Model grades: not graded (missing: <names>)

The model is never shipped outside the private project VM, and only an aggregate test-score summary against a naive baseline is published.
