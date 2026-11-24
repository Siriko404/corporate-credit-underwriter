import sys
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import pricing

from tests import _pricing

_TOL = Decimal("0.0001")


class PricingMathTest(unittest.TestCase):
    def assertRate(self, actual, expected):
        self.assertIsNotNone(actual)
        self.assertLessEqual(abs(actual - Decimal(str(expected))), _TOL)

    def _price(self, grade, **args):
        rows = [_pricing.facility(), _pricing.rating(grade)]
        return pricing.price(rows, None, args, _pricing.data())

    def test_bb_golden(self):
        result = self._price("BB")
        self.assertEqual(result["amount"], Decimal("480300000"))
        self.assertEqual(result["category"], "BB")
        self.assertEqual(result["grade_label"], "10-K stated rating")
        self.assertRate(result["pd"], "0.02")
        self.assertRate(result["lgd"], "0.45")
        self.assertRate(result["expected_loss"], "0.0090")
        self.assertRate(result["risk_weight"], "1.00")
        self.assertRate(result["capital_per_dollar"], "0.105")
        self.assertRate(result["capital_charge"], "0.0081375")
        self.assertRate(result["rate_floor"], "0.0515")
        self.assertRate(result["required_rate"], "0.0646375")
        self.assertRate(result["current_rate"], "0.0622")
        self.assertRate(result["roe_at_current"], "0.0967857")
        self.assertEqual(result["deposits"], Decimal("50000000"))
        self.assertEqual(result["fees"], Decimal("400000"))
        addon = (Decimal("0.015") * result["deposits"] + result["fees"]) / result["amount"]
        self.assertRate(addon, "0.0023943")
        self.assertRate(result["wc_required_rate"], "0.0622432")
        self.assertRate(result["wc_roe"], "0.1195886")
        self.assertRate(result["wc_income"], "3887710")

    def test_ig_golden(self):
        result = self._price("A")
        self.assertEqual(result["category"], "A")
        self.assertRate(result["pd"], "0.001")
        self.assertRate(result["expected_loss"], "0.00045")
        self.assertRate(result["risk_weight"], "0.50")
        self.assertRate(result["capital_per_dollar"], "0.0525")
        self.assertRate(result["capital_charge"], "0.00406875")
        self.assertRate(result["rate_floor"], "0.04295")
        self.assertRate(result["required_rate"], "0.05201875")

    def test_ccc_golden(self):
        result = self._price("CCC")
        self.assertEqual(result["category"], "CCC")
        self.assertRate(result["pd"], "0.25")
        self.assertRate(result["expected_loss"], "0.1125")
        self.assertRate(result["risk_weight"], "1.50")
        self.assertRate(result["capital_per_dollar"], "0.1575")
        self.assertRate(result["capital_charge"], "0.01220625")
        self.assertRate(result["rate_floor"], "0.155")
        self.assertRate(result["required_rate"], "0.17220625")

    def test_units_thousands_millions(self):
        millions = pricing.price(
            [_pricing.facility(commitment=480.3, unit="millions"), _pricing.rating("BB")],
            None, {}, _pricing.data(),
        )
        thousands = pricing.price(
            [_pricing.facility(commitment=480300, unit="thousands"), _pricing.rating("BB")],
            None, {}, _pricing.data(),
        )
        self.assertEqual(millions["amount"], Decimal("480300000"))
        self.assertEqual(thousands["amount"], millions["amount"])

    def test_deposits_fees_defaults(self):
        both = self._price("BB")
        self.assertEqual(both["deposits"], Decimal("50000000"))
        self.assertEqual(both["fees"], Decimal("400000"))
        self.assertEqual(both["deposits_label"], "[labelled example]")
        self.assertEqual(both["fees_label"], "[labelled example]")

        one = self._price("BB", deposits="10M")
        self.assertEqual(one["deposits"], Decimal("10000000"))
        self.assertEqual(one["deposits_label"], "[user input]")
        self.assertEqual(one["fees"], Decimal("0"))
        self.assertEqual(one["fees_label"], "[user input]")


if __name__ == "__main__":
    unittest.main()
