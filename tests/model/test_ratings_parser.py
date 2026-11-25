import sys
import unittest
from pathlib import Path

try:
    import numpy
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import ratings_parser
from tests.model.synth import ratings_xml


def _row(**overrides) -> dict:
    row = {
        "obligor_id": "OB1",
        "name": "ACME CORP",
        "lei": "LEI123",
        "cik": "0000123456",
        "sec_class": "Corporate",
        "rating_type": "Issuer Credit Rating",
        "rating_subtype": "Local Currency LT",
        "rating_term": "Long Term",
        "action_date": "2020-01-15",
        "grade": "BBB+",
        "action_class": "NEW",
    }
    row.update(overrides)
    return row


class RatingsParserTest(unittest.TestCase):
    def test_sp_filter(self):
        rows = [
            _row(),
            _row(obligor_id="OB2", sec_class="Financial"),
            _row(obligor_id="OB3", rating_type="Issuer Default Rating"),
            _row(obligor_id="OB4", rating_subtype="Foreign Currency LT"),
        ]
        out = ratings_parser.parse(ratings_xml("S&P", rows), "S&P")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0], {
            "obligor_id": "OB1", "name": "ACME CORP", "lei": "LEI123",
            "cik": "0000123456", "action_date": "2020-01-15", "grade": "BBB+",
            "notch": 8, "rating_type": "Issuer Credit Rating",
            "rating_subtype": "Local Currency LT", "sec_class": "Corporate",
        })

    def test_moodys_cfr_fallback(self):
        rows = [
            _row(obligor_id="A", rating_type="LT Corporate Family Ratings",
                 rating_subtype="", grade="Baa1"),
            _row(obligor_id="A", rating_type="LT Issuer Rating",
                 rating_subtype="", grade="Ba1"),
            _row(obligor_id="B", rating_type="LT Issuer Rating",
                 rating_subtype="", grade="Baa2"),
            _row(obligor_id="C", rating_type="LT Issuer Rating",
                 rating_subtype="", grade="Baa2", action_date="2019-01-01"),
            _row(obligor_id="C", rating_type="LT Corporate Family Ratings",
                 rating_subtype="", grade="Baa1", action_date="2020-01-01"),
        ]
        out = ratings_parser.parse(ratings_xml("Moody's", rows), "Moody's")
        self.assertEqual(
            [(r["obligor_id"], r["grade"], r["notch"]) for r in out],
            [("A", "Baa1", 8), ("B", "Baa2", 9), ("C", "Baa2", 9), ("C", "Baa1", 8)],
        )

    def test_fitch_idr(self):
        rows = [
            _row(rating_type="Long Term Issuer Default Rating",
                 rating_subtype="", grade="BB-"),
            _row(obligor_id="OB2", rating_type="Issuer Credit Rating",
                 rating_subtype="", grade="BB-"),
        ]
        out = ratings_parser.parse(ratings_xml("Fitch", rows), "Fitch")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["grade"], "BB-")
        self.assertEqual(out[0]["notch"], 13)

    def test_exclusions(self):
        excluded = ["D", "SD", "RD", "WD", "WE", "WO", "Baa3sf", "BB-(exp)"]
        rows = [
            _row(obligor_id=f"X{i}", rating_type="LT Corporate Family Ratings",
                 rating_subtype="", grade=grade)
            for i, grade in enumerate(excluded)
        ]
        rows.append(_row(obligor_id="KEEP", rating_type="LT Corporate Family Ratings",
                         rating_subtype="", grade="Baa1"))
        rows.append(_row(obligor_id="ST", rating_type="LT Corporate Family Ratings",
                         rating_subtype="", grade="P-2", rating_term="Short Term"))
        rows.append(_row(obligor_id="ST2", rating_type="LT Corporate Family Ratings",
                         rating_subtype="", grade="Baa3", rating_term="Short Term"))
        out = ratings_parser.parse(ratings_xml("Moody's", rows), "Moody's")
        self.assertEqual([r["obligor_id"] for r in out], ["KEEP"])

    def test_excluded_codes(self):
        for code in ("D", "SD", "RD", "WD", "WE", "WO", "Baa3sf", "BB-(exp)"):
            row = {"grade": code, "rating_type": "", "rating_subtype": "", "rating_term": ""}
            self.assertTrue(ratings_parser._excluded(row), code)
        for term in ("Short Term", "Short-Term", "ST"):
            row = {"grade": "Baa3", "rating_type": "", "rating_subtype": "", "rating_term": term}
            self.assertTrue(ratings_parser._excluded(row), term)
        kept = {"grade": "Baa3", "rating_type": "", "rating_subtype": "", "rating_term": "Long Term"}
        self.assertFalse(ratings_parser._excluded(kept))

    def test_empty_identity_not_suppressed(self):
        rows = [
            _row(obligor_id="", lei="", name="", cik="",
                 rating_type="LT Corporate Family Ratings", rating_subtype="", grade="Baa1"),
            _row(obligor_id="", lei="", name="", cik="",
                 rating_type="LT Issuer Rating", rating_subtype="", grade="Baa2"),
        ]
        out = ratings_parser.parse(ratings_xml("Moody's", rows), "Moody's")
        self.assertEqual([r["grade"] for r in out], ["Baa1", "Baa2"])


if __name__ == "__main__":
    unittest.main()
