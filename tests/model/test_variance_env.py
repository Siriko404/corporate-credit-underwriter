"""G306 (Item 10 VARIANCE-ENV): scale-aware zero-variance check independent of numpy/float build."""
from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import features  # noqa: E402


def _make_prices(market_returns, stock_returns):
    start = dt.date(2023, 1, 2)
    stock = []
    index = []
    for i, (mr, sr) in enumerate(zip(market_returns, stock_returns)):
        day = (start + dt.timedelta(days=i)).isoformat()
        stock.append((day, sr, 50.0, 1000.0))
        index.append((day, mr))
    return {"cpi": {2023: 300.0}, "stocks": {"S1": stock}, "index": index}


class VarianceEnvTest(unittest.TestCase):
    def test_near_constant_large_scale_market_returns_yield_none_beta(self):
        # Tiny rounding perturbation (1e-13 relative) around scale 1e3 must be treated as zero variance
        # in every Python/numpy environment; base copy (var_y <= 0) returns a spurious beta.
        n = 220
        m_rets = [1000.0 + (1e-10 if i % 2 == 0 else -1e-10) for i in range(n)]
        s_rets = [0.01 * ((i % 5) - 2) for i in range(n)]
        row = {"stock_key": "S1", "fy": 2023, "fy_end": "2023-12-31", "revenue": 100.0,
               "operating_income": 20.0, "interest_expense": 5.0, "total_assets": 200.0}
        out = features.set1([row], _make_prices(m_rets, s_rets))
        self.assertIsNotNone(out["size"])
        self.assertIsNone(out["beta"])
        self.assertIsNone(out["se"])

    def test_real_market_variance_computes_beta(self):
        n = 220
        m_rets = [0.01 if i % 2 == 0 else -0.01 for i in range(n)]
        s_rets = [0.015 if i % 2 == 0 else -0.015 for i in range(n)]
        row = {"stock_key": "S1", "fy": 2023, "fy_end": "2023-12-31", "revenue": 100.0,
               "operating_income": 20.0, "interest_expense": 5.0, "total_assets": 200.0}
        out = features.set1([row], _make_prices(m_rets, s_rets))
        self.assertIsNotNone(out["beta"])
        self.assertAlmostEqual(out["beta"], 1.5, places=6)


if __name__ == "__main__":
    unittest.main()
