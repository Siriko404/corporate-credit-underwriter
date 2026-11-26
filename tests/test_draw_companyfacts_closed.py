"""L401 (U2): the draw rejects a filer whose companyfacts cannot be read (fail closed), with a counted reason."""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)
GOOD_CF = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
    {"start": "2025-01-01", "end": "2025-12-31", "val": 1000000}]}}}}}


def _sub():
    return {"sic": "7370", "filings": {"recent": {
        "accessionNumber": ["0000000001-26-000001"], "form": ["10-K"],
        "filingDate": ["2026-03-01"], "reportDate": ["2025-12-31"], "primaryDocument": ["doc.htm"]}}}


class DrawCompanyfactsClosedTest(unittest.TestCase):
    def _draw(self, facts_for):
        tickers = {"fields": ["cik", "name", "ticker", "exchange"], "data": [
            [1001, "Raise Co", "RAISE", "NYSE"], [1002, "Empty Co", "EMPTY", "NYSE"],
            [1003, "Good Co", "GOOD", "NYSE"]]}

        def fetch(url):
            if url == skill_test.TICKER_URL:
                return tickers
            for cik in (1001, 1002, 1003):
                if url == skill_test.SUBMISSIONS_URL.format(cik=cik):
                    return _sub()
                if url == skill_test.FACTS_URL.format(cik=cik):
                    return facts_for(cik)
            raise AssertionError(url)

        with tempfile.TemporaryDirectory() as td:
            return skill_test.draw(1, 5, Path(td), fetch, now=NOW)

    def test_fetch_error_and_missing_facts_are_rejected(self):
        def facts_for(cik):
            if cik == 1001:
                raise OSError("network down")
            if cik == 1002:
                return {"cik": 1002}
            return GOOD_CF

        res = self._draw(facts_for)
        self.assertEqual([f["ticker"] for f in res["firms"]], ["GOOD"])
        reasons = {r["ticker"]: r["reason"] for r in res["rejected"]}
        self.assertEqual(reasons["RAISE"], "companyfacts fetch failed: OSError")
        self.assertEqual(reasons["EMPTY"], "companyfacts has no facts")
        self.assertEqual(res["exclusion_counts"], {
            "companyfacts fetch failed: OSError": 1, "companyfacts has no facts": 1})

    def test_good_companyfacts_accepted(self):
        res = self._draw(lambda cik: GOOD_CF)
        self.assertEqual(sorted(f["ticker"] for f in res["firms"]), ["EMPTY", "GOOD", "RAISE"])
        self.assertEqual(res["exclusion_counts"], {})


if __name__ == "__main__":
    unittest.main()
