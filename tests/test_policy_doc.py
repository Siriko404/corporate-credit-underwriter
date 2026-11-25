import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "docs" / "POLICY.md"

POLICY_ITEMS = (
    "Not for credit approval.",
    "Not an agency credit rating.",
    "Not validated for private borrowers, financials, utilities, or non-SEC filers.",
    "Only US non-financial, non-utility 10-K filers are supported.",
    "The rating model is trained on licensed data, never leaves the private project VM.",
    "Every printed figure carries a citation marker.",
    "Loan pricing uses labelled desk assumptions, Basel/OSFI standardised risk weights, "
    "and a published one-year default table, not a bank's pricing model.",
    "No borrower-specific text, tickers, CIKs, or accessions appear in code or data.",
)

STATUS_TEXTS = (
    "Model grades: not available on this device",
    "Model grades: not computed (no licensed price data for <date>)",
    "Model grades: not graded (missing: <names>)",
)


class PolicyDocTest(unittest.TestCase):
    def test_policy_doc(self):
        text = POLICY.read_text(encoding="utf-8")
        for item in POLICY_ITEMS:
            with self.subTest(item=item):
                self.assertIn(item, text)
        for status in STATUS_TEXTS:
            with self.subTest(status=status):
                self.assertIn(status, text)


if __name__ == "__main__":
    unittest.main()
