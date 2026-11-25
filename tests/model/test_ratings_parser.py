import csv
import gzip
import sys
import tempfile
import unittest
import zipfile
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


def _esc(value) -> str:
    text = "" if value is None else str(value)
    for old, new in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;")):
        text = text.replace(old, new)
    return text


def _lecture_xml(obligors) -> bytes:
    """Render 17g-7 XML with every lecture parse_xbrl field and namespace attributes."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', '<r:RatingData xmlns:r="urn:credit-review:17g7">']
    for obligor in obligors:
        parts.append('<r:OD contextRef="c1">')
        for tag, key in (("OI", "obligor_id"), ("OBNAME", "obligor_name"),
                         ("LEI", "lei"), ("OSC", "sec_class")):
            parts.append(f'<r:{tag} contextRef="c1">{_esc(obligor.get(key, ""))}</r:{tag}>')
        for rating in obligor["ratings"]:
            parts.append('<r:ORD contextRef="c1">')
            for tag, key in (("R", "rating"), ("RAD", "action_date"), ("RAC", "action_class"),
                             ("RT", "rating_type"), ("RST", "rating_subtype"),
                             ("RTT", "rating_term"), ("ROL", "outlook"), ("WST", "watch"),
                             ("IP", "issuer_paid"), ("OAN", "action_note")):
                parts.append(f'<r:{tag} contextRef="c1">{_esc(rating.get(key, ""))}</r:{tag}>')
            parts.append("</r:ORD>")
        parts.append("</r:OD>")
    parts.append("</r:RatingData>")
    return ("\n".join(parts) + "\n").encode("utf-8")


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

    def test_lecture_columns_and_parse_xbrl_keeps_all_events(self):
        xml = _lecture_xml([{
            "obligor_id": "OB1", "obligor_name": "ACME CORP", "lei": "LEI1",
            "sec_class": "Corporate",
            "ratings": [
                {"rating": "BBB+", "action_date": "2020-01-15", "action_class": "NEW",
                 "rating_type": "Issuer Credit Rating", "rating_subtype": "Local Currency LT",
                 "rating_term": "Long Term", "outlook": "Stable", "watch": "WatchNeg",
                 "issuer_paid": "N", "action_note": "note & more"},
                {"rating": "A-1", "action_date": "2020-02-15", "action_class": "NEW",
                 "rating_type": "Commercial Paper", "rating_subtype": "",
                 "rating_term": "Short Term"},
            ],
        }])
        rows = list(ratings_parser.parse_xbrl("S&P", "2020-11-01", xml))
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual(list(first), ratings_parser.COLUMNS)
        self.assertEqual(first["agency"], "S&P")
        self.assertEqual(first["source_file_date"], "2020-11-01")
        self.assertEqual(first["sec_class"], "Corporate")
        self.assertEqual(first["obligor_name"], "ACME CORP")
        self.assertEqual(first["obligor_id"], "OB1")
        self.assertEqual(first["lei"], "LEI1")
        self.assertEqual(first["rating"], "BBB+")
        self.assertEqual(first["action_date"], "2020-01-15")
        self.assertEqual(first["action_class"], "NEW")
        self.assertEqual(first["rating_type"], "Issuer Credit Rating")
        self.assertEqual(first["outlook"], "Stable")
        self.assertEqual(first["watch"], "WatchNeg")
        self.assertEqual(first["issuer_paid"], "N")
        self.assertEqual(first["action_note"], "note & more")
        self.assertNotIn("cusip", ratings_parser.COLUMNS)
        self.assertEqual(rows[1]["rating"], "A-1")

    def test_parse_archives_lecture_member_selection(self):
        def one(oid, rating_type="Issuer Credit Rating"):
            return _lecture_xml([{
                "obligor_id": oid, "obligor_name": "FIRM " + oid, "sec_class": "Corporate",
                "ratings": [{"rating": "BBB+", "rating_type": rating_type}],
            }])

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archives = root / "data"
            archives.mkdir()
            with zipfile.ZipFile(archives / "SP-Corporate-2026-11-01.zip", "w") as zf:
                zf.writestr("SP-NAME-X--OBLIGOR.xml", one("SP1"))
                zf.writestr("SP-NAME-X--ISSUER.xml", one("SP2"))
            with zipfile.ZipFile(archives / "Fitch_Ratings-2026-11-01.zip", "w") as zf:
                zf.writestr("Fitch_Ratings-Corporate-No_Issuer_Group-NRSRO-1.xml",
                            one("FT1", "Long Term Issuer Default Rating"))
                zf.writestr("Fitch_Ratings-RMBS-No_Issuer_Group-NRSRO-1.xml",
                            one("FT2", "Long Term Issuer Default Rating"))
            with zipfile.ZipFile(archives / "xbrl100-obligor-2026-10-13.zip", "w") as zf:
                zf.writestr("Moodys-NRSRO-1-Obligor-1.xml",
                            one("MD1", "LT Corporate Family Ratings"))
            out = root / "out"
            counts = ratings_parser.parse_archives(archives, out)
            self.assertEqual(counts, {"S&P": 1, "Fitch": 1, "Moody's": 1})
            with gzip.open(out / "events.csv.gz", "rt", newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 3)
            self.assertEqual([r["obligor_id"] for r in rows], ["SP1", "FT1", "MD1"])
            self.assertEqual(list(rows[0]), ratings_parser.COLUMNS)

    def test_series_filter_applied_after_parsing(self):
        events = [
            {"agency": "S&P", "sec_class": "Corporate", "rating_type": "Issuer Credit Rating",
             "rating_subtype": "Local Currency LT", "rating": "BBB+"},
            {"agency": "S&P", "sec_class": "Corporate", "rating_type": "Issuer Credit Rating",
             "rating_subtype": "Short Term", "rating": "A-1"},
            {"agency": "Moody's", "sec_class": "Corporate",
             "rating_type": "LT Corporate Family Ratings", "rating_subtype": "", "rating": "Baa1"},
            {"agency": "Moody's", "sec_class": "Corporate",
             "rating_type": "LT Issuer Rating", "rating_subtype": "", "rating": "Baa2"},
            {"agency": "Fitch", "sec_class": "Corporate",
             "rating_type": "Long Term Issuer Default Rating", "rating_subtype": "", "rating": "BB-"},
        ]
        counts = ratings_parser.series_counts(events)
        self.assertEqual(counts["S&P"]["Issuer Credit Rating"], 1)
        self.assertEqual(counts["Moody's"]["LT Corporate Family Ratings"], 1)
        self.assertEqual(counts["Moody's"]["LT Issuer Rating"], 1)
        self.assertEqual(counts["Fitch"]["Long Term Issuer Default Rating"], 1)


if __name__ == "__main__":
    unittest.main()
