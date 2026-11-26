import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test


class D1DrawUniqueCikTest(unittest.TestCase):
    def _mock_fetch(self, tickers, subs, facts):
        def fetch(url):
            if url == skill_test.TICKER_URL:
                return tickers
            for cik, sub in subs.items():
                if cik in url and "submissions" in url:
                    return sub
            for cik, cf in facts.items():
                if cik in url and "companyfacts" in url:
                    return cf
            raise KeyError(url)
        return fetch

    def test_draw_deduplicates_by_cik_and_excludes_by_cik(self):
        tickers = {
            "0": {"cik_str": 732717, "ticker": "T-PC", "title": "Firm One"},
            "1": {"cik_str": 732717, "ticker": "T", "title": "Firm One"},
            "2": {"cik_str": 732717, "ticker": "T-PA", "title": "Firm One"},
            "3": {"cik_str": 1000001, "ticker": "AAA", "title": "Firm Two"},
            "4": {"cik_str": 1000002, "ticker": "BBB", "title": "Firm Three"},
        }
        valid_sub = {
            "sic": "3571",
            "filings": {"recent": {
                "form": ["10-K"],
                "filingDate": ["2026-02-15"],
                "reportDate": ["2025-12-31"],
                "accessionNumber": ["0000000001-26-000001"],
                "primaryDocument": ["doc.htm"],
            }},
        }
        valid_cf = {
            "facts": {"us-gaap": {
                "Revenues": {"units": {"USD": [
                    {"start": "2025-01-01", "end": "2025-12-31", "val": 500000000,
                     "form": "10-K", "filed": "2026-02-15", "accn": "0000000001-26-000001"}
                ]}}
            }}
        }
        subs = {
            "0000732717": valid_sub,
            "0001000001": valid_sub,
            "0001000002": valid_sub,
        }
        facts = {k: valid_cf for k in subs}
        fetch = self._mock_fetch(tickers, subs, facts)
        now = datetime(2026, 11, 26, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            res = skill_test.draw(42, 5, Path(tmp) / "out1", fetch, now=now)
            ciks = [f["cik"] for f in res["firms"]]
            tickers_drawn = [f["ticker"] for f in res["firms"]]
            self.assertEqual(len(ciks), len(set(ciks)))
            self.assertEqual(len(ciks), 3)
            self.assertIn("T", tickers_drawn)
            self.assertNotIn("T-PA", tickers_drawn)
            self.assertNotIn("T-PC", tickers_drawn)

            # Exclude by unpadded CIK string
            res2 = skill_test.draw(42, 5, Path(tmp) / "out2", fetch, now=now, exclude_ids=["732717"])
            self.assertNotIn(732717, [f["cik"] for f in res2["firms"]])
            self.assertEqual(len(res2["firms"]), 2)


if __name__ == "__main__":
    unittest.main()
