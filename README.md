# credit-review

## What this is

A reproducible, citation-checked public-filing credit review prototype for US non-financial, non-utility 10-K filers. Code spreads statements, computes ratios, checks accounting ties, and applies the rule-based verdict. An AI skill extracts quoted loan terms that code verifies against the filing text. The rating model is trained on licensed data, never leaves the owner's machine, and appears only in the owner's own demonstration and as an aggregate test-score summary against a naive baseline. Loan pricing uses labelled desk assumptions, Basel/OSFI standardised risk weights, and a published one-year default table, not a bank's pricing model. Not for credit approval, not an agency credit rating, and not validated for private borrowers, financials, utilities, or non-SEC filers.

## Install

Run `python3 install.py` from the repository root. The installer places the `/credit-review` skill into Claude Code, opencode, and Codex agent directories. It needs Python 3.10+ and the standard library only. The optional rating model runs on the owner's machine only, in its own Python 3.12+ virtual environment; install its pinned requirements from `src/crmodel/requirements.txt` there.

Set your SEC contact before fetching filings: export `SEC_CONTACT` or put it on line 1 of `~/.config/credit-review/contact.txt`. A project contact is accepted; SEC may refuse requests. Your contact is used only in the HTTP `User-Agent`; it is never printed, logged, or written to output.

## Run

In an agent session, invoke `/credit-review` and give it a ticker or company name. The skill fetches the latest 10-K from SEC public sources, spreads the statements, computes and checks ratios, extracts quoted loan terms, and writes `review_<ticker>.md` (plus a pricing `termsheet_<ticker>.md` when a model directory is configured) into the run directory. Every printed figure carries a citation marker.

To run the checks locally from the repository root:

```
python3 -m unittest discover -s tests
```

## Agents used in testing

Live-tested agents (each entry is followed by the exact model ID and test date, which the acceptance stage fills in):

- Live-tested agent: Claude Code with Haiku — MODEL-ID-AND-DATE
- Live-tested agent: Claude Code with Sonnet — MODEL-ID-AND-DATE
- Live-tested agent: opencode with DeepSeek — MODEL-ID-AND-DATE

Codex is installed by install.py but not tested live.
Opus is not a tested agent.

## Example outputs

Real, citation-audited outputs from live SEC EDGAR 10-K runs are included under `examples/`:

| Company | Verdict | Credit Review | Term Sheet |
|---|---|---|---|
| **SMG** (Scotts Miracle-Gro) | `renew (rule line 5)` | [review_SMG.md](examples/SMG/review_SMG.md) | [termsheet_SMG.md](examples/SMG/termsheet_SMG.md) |
| **MTD** (Mettler-Toledo) | `renew with conditions (rule line 3)` | [review_MTD.md](examples/MTD/review_MTD.md) | [termsheet_MTD.md](examples/MTD/termsheet_MTD.md) |
| **HALO** (Halozyme Therapeutics) | `incomplete (no recommendation) (rule line 4)` | [review_HALO.md](examples/HALO/review_HALO.md) | [termsheet_HALO.md](examples/HALO/termsheet_HALO.md) |

## Data rights

No licensed data, trained weights, or 17g-7 histories are shipped. See `docs/DATA-RIGHTS.md`.
