"""Feature-formula, Set 2 lock, licensed-column and rating-link tests."""
import math
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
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

from crmodel import features, link_obligors


def _facts(values, filed="2017-02-15"):
    return {
        "filed": filed,
        "rows": [
            {"line": line, "value": value, "filed": filed, "accn": "ACC"}
            for line, value in values.items()
        ],
    }


class FeaturesTest(unittest.TestCase):
    def test_size_without_beta_window(self):
        days = [date(2019, 1, 1) + timedelta(days=i) for i in range(100)]
        row = {"fy": 2019, "fy_end": days[-1], "stock_key": 10001}
        prices = {
            "stocks": {10001: [(day, 0.01, 10.0, 100.0) for day in days]},
            "index": [(day, 0.01) for day in days],
            "cpi": {2019: Decimal("250")},
        }
        out = features.set1([row], prices)
        self.assertIsNotNone(out["size"])
        self.assertAlmostEqual(out["size"], math.log(4), places=12)
        self.assertIsNone(out["beta"])
        self.assertIsNone(out["se"])

    def test_size_without_market_variance(self):
        days = [date(2019, 1, 1) + timedelta(days=i) for i in range(252)]
        row = {"fy": 2019, "fy_end": days[-1], "stock_key": 10001}
        prices = {
            "stocks": {10001: [(day, 0.01, 10.0, 100.0) for day in days]},
            "index": [(day, 0.01) for day in days],
            "cpi": {2019: Decimal("250")},
        }
        out = features.set1([row], prices)
        self.assertIsNotNone(out["size"])
        self.assertAlmostEqual(out["size"], math.log(4), places=12)
        self.assertIsNone(out["beta"])
        self.assertIsNone(out["se"])

    def test_feature_formulas(self):
        hist = [
            {"operating_income": 90, "interest_expense": 10, "dep_amort": 10,
             "revenue": 1000, "long_term_debt": 200, "debt_current": 50,
             "short_term_borrowings": 50, "total_assets": 1000, "fy": 2014},
            {"operating_income": 100, "interest_expense": 10, "dep_amort": 20,
             "revenue": 1200, "long_term_debt": 250, "debt_current": 50,
             "short_term_borrowings": 50, "total_assets": 1100, "fy": 2015},
            {"operating_income": 110, "interest_expense": 10, "dep_amort": 30,
             "revenue": 1400, "long_term_debt": 300, "debt_current": 50,
             "short_term_borrowings": 50, "total_assets": 1200, "fy": 2016},
        ]
        out = features.set1(hist, None)
        self.assertEqual(out["n_years"], 3)
        self.assertEqual(out["coverage_pieces"], [5.0, 5.0, 1.0, 0.0])
        self.assertAlmostEqual(out["op_margin"], 0.10, places=6)
        self.assertAlmostEqual(out["ltd_ta"], (0.2 + 250 / 1100 + 0.25) / 3, places=6)
        self.assertIsNotNone(out["td_ta"])
        self.assertAlmostEqual(out["td_ta"], (0.3 + 350 / 1100 + 400 / 1200) / 3, places=6)
        for key in ("size", "beta", "se"):
            self.assertIsNone(out[key])

    def test_total_debt_uses_blm_components(self):
        row = {"operating_income": 100, "interest_expense": 20, "dep_amort": 10,
               "revenue": 1000, "long_term_debt": 200, "debt_current": 50,
               "short_term_borrowings": 50, "total_assets": 1000, "fy": 2016}
        out = features.set1([row], None)
        self.assertIsNotNone(out["td_ta"])
        self.assertAlmostEqual(out["td_ta"], 0.3, places=12)
        row["total_debt"] = 999
        self.assertAlmostEqual(features.set1([row], None)["td_ta"], 0.3, places=12)

    def test_coverage_clamps(self):
        negative = [{"operating_income": -40, "interest_expense": 10, "revenue": 1000,
                     "dep_amort": 0, "long_term_debt": 0, "total_debt": 0, "total_assets": 1000, "fy": 2016}]
        self.assertEqual(features.set1(negative, None)["coverage_pieces"], [0.0, 0.0, 0.0, 0.0])
        huge = [{"operating_income": 1490, "interest_expense": 10, "revenue": 1000,
                 "dep_amort": 0, "long_term_debt": 0, "total_debt": 0, "total_assets": 1000, "fy": 2016}]
        self.assertEqual(features.set1(huge, None)["coverage_pieces"], [5.0, 5.0, 10.0, 80.0])
        self.assertEqual(features.set1(negative, None)["disclosure"], "fewer than 3 years")

    def test_set2_nineteen(self):
        raw = {
            "operating_income": 130, "dep_amort": 70, "net_income": 80,
            "current_assets": 300, "current_liabilities": 150,
            "debt_current": 150, "debt_noncurrent": 200, "short_term_borrowings": 50,
            "total_equity": 400, "goodwill": 0, "intangibles": 100, "ppe_net": 500,
            "revenue": 1000, "interest_expense": 20, "cash": 50, "total_assets": 1000,
            "retained_earnings": 250, "cfo": 160,
        }
        expected = {
            "Debt/EBITDA": 2.0,
            "FFO/Total Debt": 0.375,
            "EBITDA/Interest": 10.0,
            "FFO/Interest": 7.5,
            "CFO/Debt": 0.4,
            "FFO/Net Profit": 1.875,
            "NWC/Revenue": 0.15,
            "Current Assets/Current Liabilities": 2.0,
            "(FFO + Cash)/Current Liabilities": 1.3333,
            "EBITDA/Revenues": 0.2,
            "Cash/Total Debt": 0.125,
            "Total Debt/Tangible Net Worth": 1.3333,
            "Total Debt/Revenue": 0.4,
            "Debt/Capital": 0.5,
            "Cash/Asset": 0.05,
            "Total Fixed Capital/Total Fixed Assets": 1.2,
            "Equity/Asset": 0.4,
            "NWC/Total Assets": 0.15,
            "Retained Earnings/Total Assets": 0.25,
        }
        out = features.set2(_facts(raw))
        self.assertEqual(len(out), 19)
        for name, value in expected.items():
            self.assertAlmostEqual(out[name], value, places=4, msg=name)

    def test_no_licensed_in_repo(self):
        files = subprocess.check_output(["git", "ls-files"], cwd=_ROOT, text=True).splitlines()
        found = features.scan_licensed([_ROOT / name for name in files])
        self.assertEqual(found, [])
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "prices.csv"
            bad.write_text(",".join(["cik", "permno", "fy"]) + "\n1,2,3\n", encoding="utf-8")
            self.assertEqual(len(features.scan_licensed([bad])), 1)

    def test_link_all_agencies(self):
        ratings = [
            {"obligor_id": "SP1", "name": "ACME CORP INC", "agency": "S&P"},
            {"obligor_id": "MD1", "name": "ACME CORPORATION", "agency": "Moody's"},
            {"obligor_id": "FC1", "name": "ACME CORP", "agency": "Fitch"},
            {"obligor_id": "AMB", "name": "GLOBEX INC", "agency": "S&P"},
        ]
        headers = [
            {"cik": "0000000001", "name": "Acme Corp", "filed": "2017-02-15"},
            {"cik": "0000000002", "name": "Globex Corporation", "filed": "2017-02-15"},
            {"cik": "0000000003", "name": "Globex Inc", "filed": "2017-02-15"},
        ]
        links = link_obligors.link(ratings, headers)
        self.assertEqual(links["SP1"], "0000000001")
        self.assertEqual(links["MD1"], "0000000001")
        self.assertEqual(links["FC1"], "0000000001")
        self.assertNotIn("AMB", links)


if __name__ == "__main__":
    unittest.main()
