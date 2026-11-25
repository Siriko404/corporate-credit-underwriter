"""Market index tests: hand-computed value-weighted series and monthly reconciliation."""
import sys
import unittest
from datetime import date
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

from crmodel import market_index


def _dsf(day, permno, ret, prc, shrout, shrcd="10"):
    return {
        "date": day, "permno": permno, "ret": ret,
        "prc": prc, "shrout": shrout, "shrcd": shrcd,
    }


def _series():
    """Three common stocks, constant prior-day market caps (1000/1000/500)."""
    return [
        _dsf("2019-12-31", 10001, None, "10", "100"),
        _dsf("2019-12-31", 10002, None, "20", "50"),
        _dsf("2019-12-31", 10003, None, "5", "100"),
        _dsf("2020-01-02", 10001, "0.01", "10", "100"),
        _dsf("2020-01-02", 10002, "0.02", "20", "50"),
        _dsf("2020-01-02", 10003, "-0.01", "5", "100"),
        _dsf("2020-01-03", 10001, "-0.02", "10", "100"),
        _dsf("2020-01-03", 10002, "0.01", "20", "50"),
        _dsf("2020-01-03", 10003, "0.03", "5", "100"),
        _dsf("2020-02-03", 10001, "0.03", "10", "100"),
        _dsf("2020-02-03", 10002, "-0.01", "20", "50"),
        _dsf("2020-02-03", 10003, "0.02", "5", "100"),
        _dsf("2020-02-04", 10001, "0.00", "10", "100"),
        _dsf("2020-02-04", 10002, "0.02", "20", "50"),
        _dsf("2020-02-04", 10003, "-0.02", "5", "100"),
    ]


class MarketIndexTest(unittest.TestCase):
    def test_daily_vw_hand_values(self):
        daily = market_index.daily_vw(_series())
        self.assertEqual(
            [(d.isoformat() if isinstance(d, date) else str(d), v) for d, v in daily],
            [
                ("2020-01-02", Decimal("0.01")),
                ("2020-01-03", Decimal("0.002")),
                ("2020-02-03", Decimal("0.012")),
                ("2020-02-04", Decimal("0.004")),
            ],
        )

    def test_daily_vw_excludes_non_common_and_uses_abs_price(self):
        rows = [
            _dsf("2019-12-31", 1, None, "-10", "100"),
            _dsf("2020-01-02", 1, "0.01", "-10", "100"),
            _dsf("2020-01-02", 2, "0.99", "10", "100", shrcd="20"),
        ]
        by_day = {str(d): v for d, v in market_index.daily_vw(rows)}
        self.assertEqual(by_day["2020-01-02"], Decimal("0.01"))

    def test_monthly_check_clean_and_off_by_002(self):
        daily = market_index.daily_vw(_series())
        msi = [
            {"month": "2020-01", "vwretd": Decimal("0.01202")},
            {"month": "2020-02", "vwretd": Decimal("0.016048")},
        ]
        self.assertEqual(market_index.monthly_check(daily, msi), [])
        bad = [
            {"month": "2020-01", "vwretd": Decimal("0.01202")},
            {"month": "2020-02", "vwretd": Decimal("0.018048")},
        ]
        self.assertEqual(market_index.monthly_check(daily, bad), ["2020-02"])


if __name__ == "__main__":
    unittest.main()
