import copy
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE = _ROOT / "tests" / "fixtures" / "KOP" / "companyfacts.json"
_RULES_PATH = _ROOT / "skills" / "credit-review" / "data" / "tag_rules.json"
_CLI = _ROOT / "tests" / "compare_spreads.py"

import spread
from tests import compare_spreads

ACCN = "0001315257-26-000012"
FY_END = date(2025, 12, 31)
FY_END_S = "2025-12-31"


class ComparePlantedTest(unittest.TestCase):
    def setUp(self):
        self.facts = json.loads(_FIXTURE.read_text(encoding="utf-8"))["facts"]
        self.rules = json.loads(_RULES_PATH.read_text(encoding="utf-8"))
        self.truth = spread.build(self.facts, FY_END, ACCN, self.rules)

    def _cli(self, spread_doc, truth_doc):
        with tempfile.TemporaryDirectory() as d:
            sp, tr = Path(d) / "spread.json", Path(d) / "truth.json"
            sp.write_text(json.dumps(spread_doc), encoding="utf-8")
            tr.write_text(json.dumps(truth_doc), encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(_CLI), str(sp), str(tr)],
                capture_output=True, text=True,
            )

    def test_compare_identical(self):
        result = compare_spreads.compare(self.truth, self.truth)
        self.assertEqual(result["pct"], 1.0)
        self.assertEqual(result["missing_debt_current"], 0)
        self.assertEqual(result["bad_dep_amort"], 0)
        self.assertEqual(self._cli(self.truth, self.truth).returncode, 0)

    def test_compare_planted(self):
        facts = copy.deepcopy(self.facts)
        for fact in facts["us-gaap"]["LongTermDebtCurrent"]["units"]["USD"]:
            if fact["accn"] == ACCN and fact["end"] == FY_END_S:
                fact["val"] = 0
        zeroed = spread.build(facts, FY_END, ACCN, self.rules)
        result = compare_spreads.compare(zeroed, self.truth)
        self.assertGreaterEqual(result["missing_debt_current"], 1)
        self.assertEqual(self._cli(zeroed, self.truth).returncode, 1)

        truth = {"rows": [{"line": "dep_amort", "period_end": FY_END_S,
                           "value": 100000000}]}
        partial = {"rows": [{"line": "dep_amort", "period_end": FY_END_S,
                             "value": 60000000 + 30000000}]}
        result = compare_spreads.compare(partial, truth)
        self.assertGreaterEqual(result["bad_dep_amort"], 1)
        self.assertEqual(self._cli(partial, truth).returncode, 1)


if __name__ == "__main__":
    unittest.main()
