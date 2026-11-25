import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import pricing

from tests import _pricing

_TOL = Decimal("0.0001")
_UNFILLED_SCHEMA = {
    "filled": False,
    "study_title": None,
    "study_url": None,
    "published_date": None,
    "table_ref": None,
    "categories": {
        "AAA-AA": None,
        "A": None,
        "BBB": None,
        "BB": None,
        "B": None,
        "CCC": None,
        "CC-C": None,
    },
}


def _unfilled_pd_table():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "pd_table.json"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(_UNFILLED_SCHEMA, fh)
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)


class PricingEdgesTest(unittest.TestCase):
    def setUp(self):
        self.data = _pricing.data()

    def _price(self, kept, args=None, data=None):
        return pricing.price(kept, None, args or {}, data or self.data)

    def _rated(self, args=None):
        kept = [_pricing.facility(), _pricing.rating("BB")]
        return self._price(kept, args)

    def assertRate(self, actual, expected):
        self.assertIsNotNone(actual)
        self.assertLessEqual(abs(actual - Decimal(str(expected))), _TOL)

    def test_no_facility_no_amount(self):
        result = self._price([_pricing.rating("BB")])
        self.assertIn("not computed (no amount)", result["messages"])
        self.assertIsNone(result["amount"])

    def test_no_grade(self):
        result = self._price([_pricing.facility()])
        self.assertIn("not computed (no grade)", result["messages"])

    def test_zero_deposits_fees(self):
        result = self._rated({"deposits": "0", "fees": "0"})
        self.assertEqual(result["deposits"], Decimal("0"))
        self.assertEqual(result["fees"], Decimal("0"))
        self.assertEqual(result["deposits_label"], "[user input]")
        self.assertEqual(result["fees_label"], "[user input]")

    def test_floating_rate(self):
        for text in ("SOFR + 1.75%", "SOFR + 175 bps"):
            with self.subTest(text=text):
                result = self._price(
                    [_pricing.facility(rate_text=text), _pricing.rating("BB")]
                )
                self.assertRate(result["current_rate"], "0.06")
                self.assertEqual(result["current_rate_text"], text)
                self.assertIn("floating spread over desk base rate", result["messages"])

    def test_undrawn_revolver(self):
        result = self._price(
            [_pricing.facility(drawn=0), _pricing.rating("BB")]
        )
        self.assertEqual(result["amount"], Decimal("480300000"))
        self.assertIn("priced on full commitment; no CCF applied", result["messages"])

    def test_rate_floor(self):
        result = self._rated({"deposits": "5B"})
        self.assertRate(result["wc_required_rate"], result["rate_floor"])
        self.assertTrue(result["wc_floored"])

    def test_negative_deposits(self):
        with self.assertRaises(ValueError):
            self._rated({"deposits": "-10M"})

    def test_model_grade_worst_passing(self):
        grades = [
            {"agency": "S&P", "grade": "A", "passed": True},
            {"agency": "S&P", "grade": "BB", "passed": True},
            {"agency": "S&P", "grade": "CCC", "passed": False},
        ]
        result = pricing.price([_pricing.facility()], grades, {}, self.data)
        self.assertEqual(result["grade"], "BB")
        self.assertEqual(result["grade_label"], "model grade (approximation to agency default table)")
        self.assertEqual(result["category"], "BB")
        self.assertRate(result["pd"], "0.02")

    def test_model_grade_moody(self):
        grades = [
            {"agency": "Moody's", "grade": "Baa2", "passed": True},
            {"agency": "S&P", "grade": "CCC", "passed": False},
        ]
        result = pricing.price([_pricing.facility()], grades, {}, self.data)
        self.assertEqual(result["grade"], "Baa2")
        self.assertEqual(result["category"], "BBB")
        self.assertRate(result["pd"], "0.004")

    def test_moody_issuer_grade(self):
        result = self._price([_pricing.facility(), _pricing.rating("Baa2", agency="Moody's")])
        self.assertEqual(result["category"], "BBB")
        self.assertRate(result["pd"], "0.004")
        self.assertEqual(result["grade_label"], "10-K stated rating")

    def test_unparseable_grade(self):
        with self.assertRaises(ValueError):
            self._price([_pricing.facility()], {"grade": "XYZ"})

    def test_zero_amount(self):
        result = self._price([_pricing.facility()], {"amount": "0"})
        self.assertIn("not computed (no amount)", result["messages"])

    def test_grade_fallback_bbminus(self):
        result = self._price([_pricing.facility()], {"grade": "BB-"})
        self.assertEqual(result["grade"], "BB-")
        self.assertEqual(result["grade_label"], "user-stated")
        self.assertEqual(result["category"], "BB")

    def test_defaulted_rating(self):
        result = self._price([_pricing.facility(), _pricing.rating("SD")])
        self.assertIn("not computed (defaulted rating)", result["messages"])

    def test_bond_rating_only(self):
        kept = [_pricing.facility(), _pricing.rating("CCC", what="senior notes")]
        with_grade = self._price(kept, {"grade": "BB"})
        self.assertEqual(with_grade["category"], "BB")
        no_grade = self._price(kept)
        self.assertIn("not computed (no grade)", no_grade["messages"])

    def test_pd_not_filled(self):
        result = self._price(
            [_pricing.facility(), _pricing.rating("BB")],
            data=_pricing.data(_unfilled_pd_table()),
        )
        self.assertIn("not computed (PD table not filled)", result["messages"])

    def test_rate_grammar(self):
        single = ("SOFR + 1.75%", "Term SOFR + 175 bps", "6.22%")
        for text in single:
            with self.subTest(text=text):
                result = self._price(
                    [_pricing.facility(rate_text=text), _pricing.rating("BB")]
                )
                self.assertIsNotNone(result["current_rate"])
                self.assertNotIn(
                    "ROE at current rate: not computed (no single current rate)",
                    result["messages"],
                )
        ambiguous = ("SOFR + 1.50% to 2.25%", "Prime + 1% / SOFR + 2%", "see pricing grid")
        for text in ambiguous:
            with self.subTest(text=text):
                result = self._price(
                    [_pricing.facility(rate_text=text), _pricing.rating("BB")]
                )
                self.assertIsNone(result["current_rate"])
                self.assertIn(
                    "ROE at current rate: not computed (no single current rate)",
                    result["messages"],
                )
                self.assertIn("not computed (no single current rate)", result["messages"])
                self.assertIsNone(result["roe_at_current"])
                self.assertIsNone(result["wc_roe"])

    def test_issuer_rule(self):
        cases = [
            ("Acme Holdings", True),
            ("corporate credit rating", True),
            ("senior unsecured notes", False),
            ("the Company", True),
            ("term loan facility", False),
        ]
        for what, used in cases:
            with self.subTest(what=what):
                kept = [_pricing.facility(), _pricing.rating("BB", what=what)]
                result = pricing.price(
                    kept, None, {}, self.data, filer_name="Acme Holdings Inc"
                )
                if used:
                    self.assertEqual(result["grade"], "BB")
                    self.assertEqual(result["grade_label"], "10-K stated rating")
                else:
                    self.assertIsNone(result["grade"])
                    self.assertIn("not computed (no grade)", result["messages"])

    def test_pd_table_schema(self):
        shipped = _unfilled_pd_table()
        self.assertEqual(
            set(shipped),
            {"filled", "study_title", "study_url", "published_date", "table_ref", "categories"},
        )
        self.assertFalse(shipped["filled"])
        self.assertIsNone(shipped["study_title"])
        self.assertIsNone(shipped["study_url"])
        self.assertIsNone(shipped["published_date"])
        self.assertIsNone(shipped["table_ref"])
        self.assertEqual(
            set(shipped["categories"]),
            {"AAA-AA", "A", "BBB", "BB", "B", "CCC", "CC-C"},
        )
        self.assertTrue(all(value is None for value in shipped["categories"].values()))

    def test_message_order(self):
        result = pricing.price([], None, {}, _pricing.data(_unfilled_pd_table()))
        blockers = [
            "not computed (PD table not filled)",
            "not computed (no amount)",
            "not computed (no grade)",
        ]
        self.assertEqual(result["messages"][:3], blockers)


if __name__ == "__main__":
    unittest.main()
