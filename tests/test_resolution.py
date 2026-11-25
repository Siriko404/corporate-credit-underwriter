import json
import sys
import unittest
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import resolve
from tests import _evidence

_FIX = _ROOT / "tests" / "fixtures"


def _tickers() -> dict:
    return json.loads((_FIX / "tickers.json").read_text(encoding="utf-8"))


def _submissions(name: str) -> dict:
    return json.loads((_FIX / "submissions" / (name + ".json")).read_text(encoding="utf-8"))


class ResolutionTest(unittest.TestCase):
    def test_unknown(self):
        with self.assertRaises(resolve.Stop) as caught:
            resolve.pick("ZZZZZZ999", _tickers())
        self.assertEqual(str(caught.exception), "No SEC filer matches ZZZZZZ999.")

    def test_ambiguous(self):
        with self.assertRaises(resolve.Stop) as caught:
            resolve.pick("Liberty", _tickers())
        self.assertEqual(
            str(caught.exception),
            "  LBC  CIK 1000004  Liberty Bell Manufacturing (NYSE)\n"
            "  LCS  CIK 1000005  Liberty Cove Systems (NASDAQ)\n"
            "  LFG  CIK 1000006  Liberty Fields Group (NASDAQ)",
        )

    def test_sj_prints_firm(self):
        entry = resolve.pick("SJ", _tickers())
        self.assertEqual(entry["cik"], 1000001)
        self.assertEqual(
            resolve.firm_line("SJ", entry),
            "firm: SJ = Sylvan Junction Corp., CIK 1000001",
        )

    def test_sec_raw_row_shape(self):
        tickers = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [[1000009, "Raw Shape Corp.", "RSH", "NYSE"]],
        }
        self.assertEqual(resolve.pick("RSH", tickers), {
            "cik": 1000009,
            "ticker": "RSH",
            "name": "Raw Shape Corp.",
            "exchange": "NYSE",
        })

    def test_punctuation_name(self):
        tickers = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [
                [1000010, "MCDONALDS CORP", "MCD", "NYSE"],
                [1000011, "OREILLY AUTOMOTIVE INC", "ORLY", "NASDAQ"],
            ],
        }
        self.assertEqual(resolve.pick("McDonald's Corporation", tickers)["ticker"], "MCD")
        self.assertEqual(resolve.pick("O'Reilly Automotive", tickers)["ticker"], "ORLY")

    def test_resolve_punctuation(self):
        tickers = _tickers()
        for query in ("AT&T", "at&t inc", "BRK.B", "BRK-B"):
            with self.subTest(query=query):
                self.assertEqual(len(resolve.match(query, tickers)), 1)

    def test_pinned_cik(self):
        entry = resolve.pick("SJ=1000001", _tickers())
        self.assertEqual(entry["ticker"], "SJ")
        self.assertEqual(entry["cik"], 1000001)

    def test_exact_cik(self):
        self.assertEqual(resolve.pick("1000001", _tickers())["ticker"], "SJ")

    def test_name_suffixes(self):
        tickers = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [[123, "ACME HOLDINGS INC", "ACME", "NYSE"]],
        }
        for query in ("Acme Holdings, Inc.", "ACME HOLDINGS", "The Acme Co."):
            with self.subTest(query=query):
                self.assertEqual(
                    resolve.pick(query, tickers)["name"],
                    "ACME HOLDINGS INC",
                )
        smiths = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [[124, "Smith Sons", "SMTH", "NYSE"]],
        }
        self.assertEqual(resolve.match("Smith & Sons", smiths), [])

    def test_dual_class_one_match(self):
        tickers = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [
                [123, "ACME HOLDINGS INC", "ACME", "NYSE"],
                [123, "ACME HOLDINGS INC", "ACME.WS", "NYSE"],
            ],
        }
        self.assertEqual(resolve.pick("Acme Holdings, Inc.", tickers)["ticker"], "ACME")

    def test_ticker_cik_mismatch(self):
        tickers = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [[123, "ACME HOLDINGS INC", "ACME", "NYSE"]],
        }
        with self.assertRaises(resolve.Stop) as caught:
            resolve.pick("ACME=999", tickers)
        observed = str(caught.exception)
        self.assertEqual(observed, "No SEC filer matches ACME=999.")
        _evidence.write("oos02_non_sec_ambiguous.json", {
            "ticker_cik_mismatch_message": observed,
        })


class FilingsTest(unittest.TestCase):
    def setUp(self):
        self.submissions = _submissions("sj")
        self.as_of = date(2026, 3, 1)

    def test_no_10k(self):
        with self.assertRaises(resolve.Stop) as caught:
            resolve.latest_10k(_submissions("no10k"), self.as_of)
        self.assertEqual(
            str(caught.exception),
            "No 10-K found; only US 10-K filers are supported",
        )

    def test_annual_filings(self):
        rows = resolve.annual_filings(self.submissions, self.as_of)
        self.assertEqual([row["filed"] for row in rows], ["2026-02-15", "2025-02-10"])
        self.assertEqual(rows[0], {
            "accn": "0001000001-26-000002",
            "filed": "2026-02-15",
            "fy_end": "2025-12-31",
            "primary_doc": "sj-20251231.htm",
        })

    def test_amendments(self):
        selected = resolve.latest_10k(self.submissions, self.as_of)
        rows = resolve.amendments(self.submissions, self.as_of, selected)
        self.assertEqual([row["filed"] for row in rows], ["2026-02-20"])
        self.assertEqual(rows[0]["accn"], "0001000001-26-000003")

    def test_amendments_same_period(self):
        submissions = _submissions("amendments")
        selected = resolve.latest_10k(submissions, self.as_of)
        rows = resolve.amendments(submissions, self.as_of, selected)
        self.assertEqual([row["accn"] for row in rows], ["0001000123-26-000002"])
        self.assertEqual(rows[0]["fy_end"], selected["fy_end"])

    def test_as_of_filters_future(self):
        rows = resolve.annual_filings(self.submissions, date(2026, 2, 1))
        self.assertEqual([row["filed"] for row in rows], ["2025-02-10"])


if __name__ == "__main__":
    unittest.main()
