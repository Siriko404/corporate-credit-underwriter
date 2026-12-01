"""Synthetic regression tests for A804 audit & downside resilience."""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "credit-review" / "tools"))
sys.path.insert(0, str(ROOT / "tests" / "acceptance"))

import audit
import finish
import render_review
import skill_test
from ledger import Ledger


class A804AuditAndDownsideResilienceTest(unittest.TestCase):
    def test_borrower_name_with_digits_exempted_in_termsheet_only(self):
        ctx = {
            "meta": {"name": "Example360, Inc.", "ticker": "EXMP"},
            "facts": {},
            "checked": {"kept": []},
            "data": {},
            "args": {},
            "pricing": {},
        }
        led = Ledger()
        sources = finish.build_sources(ctx, led, "")
        self.assertEqual(audit.check("- Borrower: Example360, Inc.\n", sources), [])
        # Negative control: uncited number on another line still fails
        self.assertTrue(audit.check("- Facility: 360 millions\n", sources))

    def test_rate_range_to_one_point_x_and_colon_ratio_audit_cleanly(self):
        row = {
            "id": "R2",
            "kind": "facility",
            "name": "Revolver",
            "quote": "Term SOFR plus 1.25 to 1.75% per year, step down at 2.90:1.00 leverage",
            "rate_text": "Term SOFR plus 1.25 to 1.75% per year, step down at 2.90:1.00 leverage",
        }
        led = Ledger()
        rendered = render_review._rate_text_fig(led, row["rate_text"], "[R2]", None)
        sources = {
            "facts": {},
            "kept": {"R2": row},
            "derived": {},
            "data": {},
            "ledger": led.entries,
            "labels": {},
            "literals": [],
        }
        self.assertEqual(audit.check(f"| Revolver | {rendered} |\n", sources), [])
        # Negative control: fabricated rate fails
        self.assertTrue(audit.check("| Revolver | Term SOFR plus 9.99% |\n", sources))

    def test_reported_quote_verbatim_span_accepted(self):
        row = {
            "id": "R3",
            "kind": "facility",
            "quote": "Commitment of $300 million.",
            "reported_quote": "Advances bear interest at Term SOFR plus 1.25 to 1.75% per year.",
            "rate_text": "Term SOFR plus 1.25 to 1.75% per year",
        }
        led = Ledger()
        rendered = render_review._rate_text_fig(led, row["rate_text"], "[R3]", row)
        self.assertEqual(rendered, "Term SOFR plus 1.25 to 1.75% per year [R3]")
        sources = {
            "facts": {},
            "kept": {"R3": row},
            "derived": {},
            "data": {},
            "ledger": led.entries,
            "labels": {},
            "literals": [],
        }
        self.assertEqual(audit.check(f"| Revolver | {rendered} |\n", sources), [])

    def test_parenthesized_legal_prose_percentage_matches_source(self):
        row = {
            "id": "R11",
            "kind": "amendment",
            "quote": "accrue interest at ten percent (10%) per annum",
            "change": "Amended to accrue interest at ten percent (10%) per annum.",
        }
        led = Ledger()
        shown = led.fig(Decimal("10"), 0, "[R11]", "num")
        sources = {
            "facts": {},
            "kept": {"R11": row},
            "derived": {},
            "data": {},
            "ledger": led.entries,
            "labels": {},
            "literals": [],
        }
        self.assertEqual(audit.check(f"- Rate {shown}%\n", sources), [])

    def test_downside_problems_skips_prior_only_covenants(self):
        kept = [{
            "id": "R1",
            "kind": "covenant",
            "name": "Total Leverage Ratio",
            "type": "maximum",
            "basis": "earnings",
            "level": 3.5,
            "reported": None,
            "unit": "ratio",
            "filing": "prior",
        }]
        self.assertEqual(skill_test.downside_problems(kept, {}, []), [])
        # Negative control: latest-filing earnings covenant still requires a downside row
        kept[0]["filing"] = "latest"
        self.assertEqual(
            skill_test.downside_problems(kept, {}, []),
            ["Total Leverage Ratio: no downside row"],
        )


if __name__ == "__main__":
    unittest.main()
