# Invitation: review our credit-review prototype

We are inviting you to look at a public-filing credit review prototype that we built. It reads US 10-K filings from SEC public sources, spreads the statements, computes ratios, checks accounting ties, and applies a rule-based verdict. An AI skill pulls quoted loan terms out of the filing text and code verifies them. A rating model is trained on licensed data on the owner's machine only; it never ships and appears only as an aggregate test-score summary. Loan pricing uses labelled desk assumptions, published risk weights, and a public one-year default table. This is not for credit approval, not an agency credit rating, and not validated for private borrowers, financials, utilities, or non-SEC filers.

## What you get

A private repository with the `/credit-review` skill, its install script, the tests, and the aggregate results. The repository contains no licensed data, no trained weights, and no 17g-7 histories; see `docs/DATA-RIGHTS.md`.

## Install and run

Run `python3 install.py` from the repository root, then invoke `/credit-review` in your agent with a ticker or company name. Python 3.10+ and the standard library are enough for the skill. Run the checks with `python3 -m unittest discover -s tests`.

## Agents used in testing

Live-tested agents (each entry is followed by the exact model ID and test date, which the acceptance stage fills in):

- Live-tested agent: Claude Code with Haiku — MODEL-ID-AND-DATE
- Live-tested agent: Claude Code with Sonnet — MODEL-ID-AND-DATE
- Live-tested agent: opencode with DeepSeek — MODEL-ID-AND-DATE

Codex is installed by install.py but not tested live.
Opus is not a tested agent.

If you would like to walk through it, reply with a time that suits you.
