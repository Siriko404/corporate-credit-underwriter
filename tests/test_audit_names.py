"""G202 (Item 1 AUDIT-NAMES): verbatim quote spans in names, facilities, rate text, and prose."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
import common  # noqa: E402
import render_review  # noqa: E402
from ledger import Ledger  # noqa: E402


class AuditNamesTest(unittest.TestCase):
    def test_hyphenated_identifiers_not_negative(self):
        self.assertEqual(common.numbers_in("Class A-2-I"), [Decimal("2")])
        self.assertEqual(common.numbers_in("Rule 10b5-1 and Rule 10b-18"), [Decimal("10"), Decimal("5"), Decimal("1"), Decimal("10"), Decimal("18")])

    def test_verbatim_facility_name_and_rate_text_not_split(self):
        led = Ledger()
        quote = (
            "The 2025 Five-Year Notes consist of $500.0 million of "
            "4.930% Fixed Rate Senior Secured Notes, Class A-2-I."
        )
        row = {
            "id": "R7",
            "kind": "facility",
            "name": "2025 Five-Year Notes",
            "rate_text": "4.930% Fixed Rate Senior Secured Notes, Class A-2-I",
            "quote": quote,
        }
        name_cell = render_review._name_text(led, row["name"], "[R7]", row)
        rate_cell = render_review._rate_text_fig(led, row["rate_text"], "[R7]", row)
        self.assertEqual(name_cell, "2025 Five-Year Notes [R7]")
        self.assertEqual(rate_cell, "4.930% Fixed Rate Senior Secured Notes, Class A-2-I [R7]")
        line = f"| {name_cell} | {rate_cell} |"
        sources = {"kept": {"R7": row}, "ledger": led.entries}
        self.assertEqual(audit.check(line, sources), [])

    def test_verbatim_covenant_facility_cell_passes(self):
        led = Ledger()
        quote = (
            "Under the 2021 Notes, 2019 Notes, 2018 9.25-Year Notes and 2017 Ten-Year Notes, "
            "the Holdco Leverage Ratio must not exceed 5.00x."
        )
        row = {
            "id": "R3",
            "kind": "covenant",
            "name": "Holdco Leverage Ratio",
            "facility": "2021 Notes, 2019 Notes, 2018 9.25-Year Notes and 2017 Ten-Year Notes",
            "quote": quote,
        }
        fac_cell = render_review._verbatim_cell(led, row["facility"], "[R3]", row)
        self.assertEqual(
            fac_cell,
            "2021 Notes, 2019 Notes, 2018 9.25-Year Notes and 2017 Ten-Year Notes [R3]",
        )
        line = f"| Holdco Leverage Ratio | {fac_cell} | maximum |"
        sources = {"kept": {"R3": row}, "ledger": led.entries}
        self.assertEqual(audit.check(line, sources), [])

    def test_verbatim_risk_prose_with_rule_10b5_1_passes(self):
        led = Ledger()
        quote = (
            "We may effect repurchase transactions in compliance with Rule 10b5-1 "
            "and Rule 10b-18 of the Securities Exchange Act of 1934 up to $111.0 million."
        )
        row = {"id": "R15", "kind": "risk", "text": quote, "quote": quote}
        rendered = "- " + render_review._verbatim_prose(led, row["text"], "[R15]", row)
        self.assertEqual(rendered, f"- {quote} [R15]")
        sources = {"kept": {"R15": row}, "ledger": led.entries}
        self.assertEqual(audit.check(rendered, sources), [])

    def test_altered_figure_in_verbatim_span_still_fails(self):
        led = Ledger()
        quote = "The 2025 Revolving Facility has a commitment of $100.0 million."
        row = {"id": "R3", "kind": "facility", "name": "2025 Revolving Facility", "quote": quote}
        tampered = "| 2029 Revolving Facility [R3] |"
        sources = {"kept": {"R3": row}, "ledger": led.entries}
        problems = audit.check(tampered, sources)
        self.assertTrue(problems, "tampered figure inside name must fail audit")


if __name__ == "__main__":
    unittest.main()
