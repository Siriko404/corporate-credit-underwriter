"""G105 (Item 5 SCOPE): shared scope predicate rejects no-USD-revenue filers in both draw and FETCH."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import resolve  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)


def _sub(sic, filed="2026-03-01", report="2025-12-31"):
    return {
        "sic": str(sic),
        "filings": {
            "recent": {
                "accessionNumber": ["0000000001-26-000001"],
                "form": ["10-K"],
                "filingDate": [filed],
                "reportDate": [report],
                "primaryDocument": ["doc.htm"],
            }
        },
    }


def _cf(has_usd_rev=True):
    if not has_usd_rev:
        return {"facts": {"us-gaap": {}}}
    return {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [{"start": "2025-01-01", "end": "2025-12-31", "val": 1000000}]
                    }
                }
            }
        }
    }


class SharedScopeTest(unittest.TestCase):
    def test_draw_and_fetch_agree_on_no_usd_revenue(self):
        rules = json.loads((_ROOT / "skills/credit-review/data/tag_rules.json").read_text(encoding="utf-8"))
        sub = _sub(2836)
        cf_empty = _cf(False)
        ok, reason = resolve.check_scope(sub, NOW.date(), companyfacts=cf_empty, rules=rules)
        self.assertFalse(ok)
        self.assertEqual(reason, "no USD revenue facts")

        ok_draw, reason_draw = skill_test.in_scope(
            sub["sic"], sub["filings"]["recent"], NOW, companyfacts=cf_empty, rules=rules,
        )
        self.assertFalse(ok_draw)
        self.assertEqual(reason_draw, "no USD revenue facts")

        with self.assertRaises(resolve.Stop):
            resolve.scope(sub, resolve.revenue_units(cf_empty, NOW.date(), rules))

    def test_draw_records_exclusion_counts(self):
        tickers = {
            "fields": ["cik", "name", "ticker", "exchange"],
            "data": [
                [1001, "NoRev Co", "NREV", "NASDAQ"],
                [1002, "Good Co", "GOOD", "NYSE"],
            ],
        }
        subs = {1001: _sub(2836), 1002: _sub(7370)}
        cfs = {1001: _cf(False), 1002: _cf(True)}

        def fetch(url):
            if url == skill_test.TICKER_URL:
                return tickers
            for cik in (1001, 1002):
                if url == skill_test.SUBMISSIONS_URL.format(cik=cik):
                    return subs[cik]
                if url == skill_test.FACTS_URL.format(cik=cik):
                    return cfs[cik]
            raise AssertionError(url)

        with tempfile.TemporaryDirectory() as td:
            res = skill_test.draw(1, 5, Path(td), fetch, now=NOW)
            self.assertEqual([f["ticker"] for f in res["firms"]], ["GOOD"])
            self.assertEqual(res["exclusion_counts"], {"no USD revenue facts": 1})
            saved = json.loads((Path(td) / "draw.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["exclusion_counts"], {"no USD revenue facts": 1})


if __name__ == "__main__":
    unittest.main()
