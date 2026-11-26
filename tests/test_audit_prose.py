"""G101 (Item 1 AUDIT-PROSE): enumerators, dates and years inside quoted text never fail audit."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
import render_review  # noqa: E402
from ledger import Ledger, cited_text  # noqa: E402


class AuditProseTest(unittest.TestCase):
    def test_enumerators_dates_and_years_pass_audit(self):
        led = Ledger()
        quote = (
            "(1) In December 2024, our Board authorized $100 million under the 2024 plan, "
            "expiring July 14, 2027, with $128.0 million remaining as of September 26, 2026."
        )
        rendered = "- " + cited_text(led, quote, "[R1]")
        self.assertNotIn("(1 [R1])", rendered)
        self.assertIn("December 2024", rendered)
        self.assertIn("July 14, 2027", rendered)
        self.assertNotIn("July 14, [R1]", rendered)
        sources = {"kept": {"R1": {"id": "R1", "text": quote}}, "ledger": led.entries}
        self.assertEqual(audit.check(rendered, sources), [])

    def test_rate_text_enumerators_pass_audit(self):
        led = Ledger()
        rate = "the sum of (1) the greater of (x) 4% and (y) Term SOFR and (2) 8.5%"
        rendered = "| Note | " + render_review._rate_text_fig(led, rate, "[R1]") + " |"
        self.assertNotIn("(1 [R1])", rendered)
        self.assertNotIn("(2 [R1])", rendered)
        sources = {"kept": {"R1": {"id": "R1", "rate_text": rate}}, "ledger": led.entries}
        self.assertEqual(audit.check(rendered, sources), [])

    def test_fabricated_figure_still_fails(self):
        led = Ledger()
        rendered = "- Authorized " + led.fig(Decimal("999"), 0, "[R1]", "num") + " million."
        sources = {"kept": {"R1": {"id": "R1", "text": "Authorized $100 million."}}, "ledger": led.entries}
        problems = audit.check(rendered, sources)
        self.assertTrue(any("does not match source" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
