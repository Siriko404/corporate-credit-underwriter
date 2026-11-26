import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

import joblib
import model_gate
import spread
from crmodel import infer, models, results
from tests import _evidence

_ACCN = "0000000001-26-000001"
_FY_END = "2025-12-31"
_CIK = "0000001000"
_FLOW_LINES = {
    "revenue", "operating_income", "dep_amort", "net_income",
    "interest_expense", "cfo",
}
_VALUES = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", 1000),
    "operating_income": ("OperatingIncomeLoss", 130),
    "dep_amort": ("DepreciationAndAmortization", 70),
    "net_income": ("NetIncomeLoss", 80),
    "interest_expense": ("InterestExpense", 20),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities", 160),
    "cash": ("CashAndCashEquivalentsAtCarryingValue", 50),
    "current_assets": ("AssetsCurrent", 300),
    "current_liabilities": ("LiabilitiesCurrent", 150),
    "total_assets": ("Assets", 1000),
    "total_equity": ("StockholdersEquity", 400),
    "debt_current": ("LongTermDebtCurrent", 150),
    "debt_noncurrent": ("LongTermDebtNoncurrent", 200),
    "short_term_borrowings": ("ShortTermBorrowings", 50),
    "retained_earnings": ("RetainedEarningsAccumulatedDeficit", 250),
    "ppe_net": ("PropertyPlantAndEquipmentNet", 500),
    "goodwill": ("Goodwill", 0),
    "intangibles": ("FiniteLivedIntangibleAssetsNet", 100),
}
_SET2_FEATURES = (
    "Debt/EBITDA", "FFO/Total Debt", "EBITDA/Interest", "FFO/Interest",
    "CFO/Debt", "FFO/Net Profit", "NWC/Revenue",
    "Current Assets/Current Liabilities", "(FFO + Cash)/Current Liabilities",
    "EBITDA/Revenues", "Cash/Total Debt", "Total Debt/Tangible Net Worth",
    "Total Debt/Revenue", "Debt/Capital", "Cash/Asset",
    "Total Fixed Capital/Total Fixed Assets", "Equity/Asset", "NWC/Total Assets",
    "Retained Earnings/Total Assets",
)
_SET1_FEATURES = (
    "coverage_1", "coverage_2", "coverage_3", "coverage_4", "op_margin",
    "ltd_ta", "td_ta", "size", "beta", "se",
)


def _companyfacts(omit=(), interest=20):
    taxonomy = {}
    for line, (tag, value) in _VALUES.items():
        if line in omit:
            continue
        fact = {
            "end": _FY_END,
            "val": interest if line == "interest_expense" else value,
            "accn": _ACCN,
            "filed": "2026-02-26",
        }
        if line in _FLOW_LINES:
            fact["start"] = "2025-01-01"
        taxonomy[tag] = {"units": {"USD": [fact]}}
    return {"us-gaap": taxonomy}


def _facts(omit=(), interest=20):
    rules = json.loads(
        (_ROOT / "skills/credit-review/data/tag_rules.json").read_text(encoding="utf-8")
    )
    return spread.build(
        _companyfacts(omit, interest), date.fromisoformat(_FY_END), _ACCN, rules
    )


def _meta():
    return {"cik": _CIK, "fy": 2025, "fy_end": _FY_END}


def _write_json(path, payload):
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _model_dir(root, input_set="set2", ranges=None, test_window="2020-2024",
               agencies=("S&P",)):
    model_dir = root / "model"
    (model_dir / "models").mkdir(parents=True)
    names = _SET2_FEATURES if input_set == "set2" else _SET1_FEATURES
    x = np.zeros((6, len(names)))
    y = np.array([9, 9, 9, 12, 12, 12])
    fitted = models.BaggedTrees.fit(
        x, y, seed=0, params={"n_estimators": 1, "max_depth": 1}
    )
    for agency in agencies:
        artifact = model_dir / "models" / f"{agency}_bagged_trees_{input_set}.joblib"
        joblib.dump({"model": fitted, "features": list(names)}, artifact)
    _write_json(
        model_dir / "train_medians.json", {name: 0.25 for name in names}
    )
    _write_json(
        model_dir / "ranges.json",
        ranges or {name: [-100.0, 100.0] for name in names},
    )
    _write_json(model_dir / "cik_permno.json", {_CIK: 10001})
    score = {
        "F0": 0.75, "DC": 0.1, "ADC": 1.2, "stdY": 2.0,
        "cat_exact": 0.8, "cat_w1": 0.9, "off2plus": 0.1,
        "log_loss7": 0.2, "ece10": 0.1, "ccc_ratio": 1.0,
    }
    baseline = {
        "F0": 0.25, "cat_exact": 0.3, "cat_w1": 0.4,
        "ADC": 4.5, "off2plus": 0.5,
    }
    all_scores = {}
    for agency in agencies:
        all_scores[(agency, "bagged_trees", input_set)] = {
            "scores": score,
            "baseline": baseline,
            "train_window": "2015-2019",
            "test_window": test_window,
            "build_date": "2026-01-15",
        }
        all_scores[(agency, "baseline", input_set)] = {
            "scores": baseline,
            "train_window": "2015-2019",
            "test_window": test_window,
            "build_date": "2026-01-15",
        }
    results.export(
        all_scores, ("bagged_trees", input_set),
        model_dir / "results_a.json", root / "docs" / "RESULTS-A.md",
    )
    return model_dir


def _write_prices(root, stocks, days=100, end=_FY_END):
    price_dir = root / "prices"
    price_dir.mkdir()
    last = date.fromisoformat(end)
    dates = [last - timedelta(days=days - index) for index in range(days)]
    payload = {
        "stocks": stocks or {
            10001: [[day.isoformat(), 0.01, 10.0, 100.0] for day in dates]
        },
        "index": [
            [day.isoformat(), 0.004 if index % 2 else 0.006]
            for index, day in enumerate(dates)
        ],
        "cpi": {int(end[:4]): 250.0},
    }
    _write_json(price_dir / "prices.json", payload)
    return price_dir


class MissingInputsTest(unittest.TestCase):
    evidence = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.model_dir = _model_dir(self.root)
        self.env = {"CREDIT_REVIEW_MODEL_DIR": str(self.model_dir)}

    def _grade(self, facts=None, meta=None, env=None):
        return infer.grade(
            facts if facts is not None else _facts(),
            meta if meta is not None else _meta(),
            self.model_dir,
            env if env is not None else self.env,
        )

    def _record(self, name, result):
        self.evidence[name] = {
            "state": result["state"],
            "grades": len(result["grades"]),
            "lines": result["lines"],
        }

    def test_absent_interest_expense(self):
        result = self._grade(_facts(omit=("interest_expense",)))
        self.assertEqual(result["state"], "not graded")
        self.assertEqual(result["grades"], [])
        self.assertEqual(
            result["lines"],
            ["Model grades: not graded (missing: interest_expense)"],
        )
        self.assertNotIn("0.0", "\n".join(result["lines"]))
        self._record("absent_interest_expense", result)

    def test_zero_interest(self):
        result = self._grade(_facts(interest=0))
        self.assertEqual(result["state"], "not graded")
        self.assertEqual(result["grades"], [])
        self.assertEqual(
            result["lines"],
            ["Model grades: not graded (missing: interest_expense)"],
        )
        self._record("zero_interest", result)

    def test_missing_each_critical(self):
        cases = {
            "total_debt": ("debt_current", "debt_noncurrent", "short_term_borrowings"),
            "operating_income": ("operating_income",),
            "total_assets": ("total_assets",),
        }
        for name, omitted in cases.items():
            with self.subTest(input=name):
                result = self._grade(_facts(omit=omitted))
                self.assertEqual(result["state"], "not graded")
                self.assertEqual(result["grades"], [])
                self.assertEqual(
                    result["lines"],
                    [f"Model grades: not graded (missing: {name})"],
                )
                self._record("missing_" + name, result)

    def test_one_missing_imputed(self):
        result = self._grade(_facts(omit=("retained_earnings",)))
        self.assertEqual(result["state"], "graded")
        self.assertEqual(len(result["grades"]), 1)
        self.assertTrue(any(
            "imputed Retained Earnings/Total Assets with training median 0.25" in line
            for line in result["lines"]
        ))
        self._record("one_missing_imputed", result)

    def test_two_missing_refused(self):
        result = self._grade(_facts(omit=("cfo", "retained_earnings")))
        self.assertEqual(result["state"], "not graded")
        self.assertEqual(result["grades"], [])
        self.assertEqual(
            result["lines"],
            ["Model grades: not graded (missing: CFO/Debt, Retained Earnings/Total Assets)"],
        )
        self._record("two_missing_refused", result)

    def test_missing_market_inputs(self):
        model_dir = _model_dir(self.root / "set1", input_set="set1")
        price_dir = _write_prices(self.root / "set1", None, days=100)
        env = {
            "CREDIT_REVIEW_MODEL_DIR": str(model_dir),
            "CREDIT_REVIEW_PRICE_DIR": str(price_dir),
        }
        result = infer.grade(_facts(), _meta(), model_dir, env)
        self.assertEqual(result["state"], "not graded")
        self.assertEqual(result["grades"], [])
        self.assertIn("beta", result["lines"][0])
        self._record("missing_market_inputs", result)

    def test_set1_no_price_row(self):
        model_dir = _model_dir(self.root / "set1", input_set="set1")
        price_dir = _write_prices(self.root / "set1", {99901: []})
        env = {
            "CREDIT_REVIEW_MODEL_DIR": str(model_dir),
            "CREDIT_REVIEW_PRICE_DIR": str(price_dir),
        }
        result = infer.grade(_facts(), _meta(), model_dir, env)
        # Amendment 2 (owner, 2026-11-26): the stated reason names the licensed data end year.
        expected = ("Model grades: not computed for FY end 2025-12-31 "
                    "(no licensed market data for any fiscal year to 2025)")
        self.assertEqual(result["state"], "no price")
        self.assertEqual(result["lines"], [expected])
        self.assertEqual(result["grades"], [])
        gated = model_gate.grades(_facts(), _meta(), env)
        self.assertEqual(gated["state"], "no price")
        self.assertEqual(gated["lines"], [expected])
        self.assertEqual(gated["grades"], [])
        self._record("set1_no_price_row", result)
        self.evidence["set1_no_price_row"]["t13_gate_state"] = gated["state"]
        self.evidence["set1_no_price_row"]["t13_gate_exit_path"] = 0

    @classmethod
    def tearDownClass(cls):
        _evidence.write("mod08_missing_inputs.json", cls.evidence)


if __name__ == "__main__":
    unittest.main()
