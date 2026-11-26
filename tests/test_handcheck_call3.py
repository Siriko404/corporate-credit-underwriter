"""G308 (Item 13 HAND-CHECK): bare single-figure rate_text gets ledger entry; multi-covenant & springing-trigger direction matching."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
import check  # noqa: E402
import render_review  # noqa: E402
from ledger import Ledger  # noqa: E402


class HandcheckCall3Test(unittest.TestCase):
    def test_bare_single_figure_rate_text_records_ledger_and_passes_audit(self):
        row = {
            "id": "R5",
            "kind": "facility",
            "name": "5.800% Senior Unsecured Notes due 2036",
            "rate_text": "5.800%",
            "quote": "The Company issued $300.0 million of 5.800% Senior Unsecured Notes due 2036.",
        }
        led = Ledger()
        cell = render_review._rate_text_fig(led, row["rate_text"], "[R5]", row)
        self.assertEqual(len(led.entries), 1)
        line = f"| Notes | {cell} |"
        sources = {"kept": {"R5": row}, "ledger": led.entries}
        self.assertEqual(audit.check(line, sources), [])

    def test_multi_covenant_closest_phrase_and_cannot_be_greater_than(self):
        # KEQU-shaped: both 'not more than' and 'at least' within 80 chars of 1.20
        q_kequ = (
            "The principal financial covenants require that (1) the Company maintain on a consolidated basis "
            "a ratio of senior funded indebtedness to EBITDA of not more than 2.50 to 1.00 and "
            "(2) a fixed charge coverage ratio of at least 1.20 to 1.00."
        )
        r_min = {"kind": "covenant", "name": "Fixed charge coverage ratio", "type": "minimum", "level": 1.2}
        r_max = {"kind": "covenant", "name": "Senior funded indebtedness to EBITDA", "type": "maximum", "level": 2.5}
        self.assertEqual(check._direction_for_row(r_min, q_kequ), "minimum")
        self.assertEqual(check._direction_for_row(r_max, q_kequ), "maximum")

        # TENB-shaped: springing trigger 'if at least 35%' before 'cannot be greater than 5.50'
        q_tenb = (
            "Additionally, if at least 35% of the Revolving Credit Facility is drawn on the last day of the quarter, "
            "the total net leverage ratio cannot be greater than 5.50 to 1.00."
        )
        r_tenb = {"kind": "covenant", "name": "Total net leverage ratio", "type": "maximum", "level": 5.5}
        self.assertEqual(check._direction_for_row(r_tenb, q_tenb), "maximum")

    def test_control_wrong_direction_still_rejected(self):
        q = "Maintain a fixed charge coverage ratio of at least 1.20 to 1.00."
        r_wrong = {"kind": "covenant", "name": "Fixed charge coverage ratio", "type": "maximum", "level": 1.2}
        self.assertEqual(check._direction_for_row(r_wrong, q), "minimum")


if __name__ == "__main__":
    unittest.main()
