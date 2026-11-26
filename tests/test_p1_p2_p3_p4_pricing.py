import sys
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import check
import pricing


class PricingFixesTest(unittest.TestCase):
    def setUp(self):
        self.data = {
            "pricing_assumptions": {
                "funding_cost": 0.045,
                "LGD": 0.45,
                "capital_ratio": 0.105,
                "ROE_target": 0.12,
                "operating_cost": 0.005,
                "deposit_margin": 0.015,
                "example_deposits": 50000000,
                "example_fees": 500000,
            },
            "risk_weights": {"weights": {"A": 0.5, "BBB": 0.75, "BB": 1.0, "B": 1.5, "unrated": 1.0}},
            "pd_table": {"filled": True, "categories": {"A": 0.0005, "BBB": 0.0016, "BB": 0.006, "B": 0.03}},
        }

    def test_p1_billions_unit_scales_correctly(self):
        fac = {"kind": "facility", "name": "Revolver", "commitment": 3.5, "drawn": 0, "unit": "billions"}
        res = pricing.price([fac], None, {"grade": "BBB"}, self.data)
        self.assertEqual(res["amount"], Decimal("3500000000"))
        self.assertIsNotNone(res["required_rate"])

    def test_p2_single_rate_forms_and_ranges(self):
        fc = Decimal("0.045")
        self.assertEqual(pricing._current_rate("SOFR + 1.1 percent, including a facility fee", fc)[0], Decimal("0.0560000"))
        self.assertEqual(pricing._current_rate("term SOFR plus a 3.00% spread", fc)[0], Decimal("0.0750000"))
        self.assertEqual(pricing._current_rate("one-month Secured Overnight Financing Rate (SOFR), plus a margin of 3.75%", fc)[0], Decimal("0.0825000"))
        self.assertEqual(pricing._current_rate("12% per annum", fc)[0], Decimal("0.1200000"))
        # Ranges and grids remain not computed
        self.assertIsNone(pricing._current_rate("SOFR plus a margin ranging from 1.75% to 2.75%", fc)[0])
        self.assertIsNone(pricing._current_rate("SOFR plus a margin depending on leverage ratio", fc)[0])

    def test_p3_zero_drawn_with_no_borrowings_quote_passes_check(self):
        row = {
            "kind": "facility",
            "commitment": 500,
            "drawn": 0,
            "quote": "The $500 million revolving credit facility had no borrowings outstanding as of year end.",
        }
        self.assertIsNone(check._missing_number(row, [Decimal(500)]))
        # Control: non-zero fabricated drawn still fails
        row_bad = {**row, "drawn": 100}
        self.assertEqual(check._missing_number(row_bad, [Decimal(500)]), "100")

    def test_p4_stated_issuer_rating_takes_priority_over_model_grade(self):
        fac = {"kind": "facility", "name": "Revolver", "commitment": 100, "drawn": 0, "unit": "millions"}
        stated = {"kind": "rating", "agency": "S&P", "grade": "A-", "what_is_rated": "issuer credit rating"}
        model_grades = [{"agency": "S&P", "grade": "B", "passed": True}]
        res = pricing.price([fac, stated], model_grades, {}, self.data, filer_name="Sample Corp")
        self.assertEqual(res["grade"], "A-")
        self.assertEqual(res["grade_label"], "10-K stated rating")
        self.assertEqual(res["category"], "A")


if __name__ == "__main__":
    unittest.main()
