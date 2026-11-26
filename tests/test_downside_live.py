"""G203 (Item 2 DOWNSIDE-LIVE): InterestIncomeExpenseNet, ConvertibleDebtNoncurrent, fallback ratio, and stated omission."""
import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import downside  # noqa: E402
import ratios  # noqa: E402
import spread  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402

_RULES = json.loads((_ROOT / "skills" / "credit-review" / "data" / "tag_rules.json").read_text(encoding="utf-8"))
_DEFS = json.loads((_ROOT / "skills" / "credit-review" / "data" / "ratio_defs.json").read_text(encoding="utf-8"))


def _fact(val, start=None, end="2025-12-31"):
    row = {"end": end, "val": val, "accn": "0000000001-26-000001", "filed": "2026-02-20"}
    if start is not None:
        row["start"] = start
    return row


class DownsideLiveTest(unittest.TestCase):
    def test_net_interest_expense_mapped_and_ebit_coverage_fallback_used(self):
        cf = {
            "us-gaap": {
                "OperatingIncomeLoss": {"units": {"USD": [_fact(857500000, "2025-01-01")]}},
                "InterestIncomeExpenseNet": {"units": {"USD": [_fact(-69400000, "2025-01-01")]}},
            }
        }
        sp = spread.build(cf, date(2025, 12, 31), "0000000001-26-000001", _RULES)
        ie = [r for r in sp["rows"] if r["line"] == "interest_expense"]
        self.assertEqual(len(ie), 1)
        self.assertEqual(ie[0]["value"], 69400000)

        per_year = ratios.build(sp, _DEFS)
        cur = {k: v.get(2025) for k, v in per_year.items()}
        self.assertIsNone(cur["ebitda_to_interest"])
        self.assertIsNotNone(cur["ebit_to_interest"])

        kept = [{
            "kind": "covenant",
            "name": "EBITDA to consolidated interest expense",
            "type": "minimum",
            "basis": "earnings",
            "level": 3.0,
            "unit": "ratio",
            "filing": "latest",
        }]
        rows = downside.table(kept, cur)
        self.assertEqual(rows[0]["falls"]["-10%"], "11.12x")
        self.assertEqual(skill_test.downside_problems(kept, cur, rows=rows), [])

    def test_convertible_noncurrent_debt_mapped_for_leverage_downside(self):
        cf = {
            "us-gaap": {
                "OperatingIncomeLoss": {"units": {"USD": [_fact(-39058, "2025-01-01")]}},
                "DepreciationAndAmortization": {"units": {"USD": [_fact(2354585, "2025-01-01")]}},
                "LongTermDebtCurrent": {"units": {"USD": [_fact(1813760)]}},
                "ConvertibleDebtNoncurrent": {"units": {"USD": [_fact(17512914)]}},
            }
        }
        sp = spread.build(cf, date(2025, 12, 31), "0000000001-26-000001", _RULES)
        per_year = ratios.build(sp, _DEFS)
        cur = {k: v.get(2025) for k, v in per_year.items()}
        self.assertIsNotNone(cur["debt_to_ebitda"])
        kept = [{
            "kind": "covenant",
            "name": "Maximum funded debt/EBITDA ratio",
            "type": "maximum",
            "basis": "earnings",
            "level": 3.0,
            "unit": "ratio",
            "filing": "latest",
        }]
        rows = downside.table(kept, cur)
        self.assertFalse(rows[0]["falls"]["-10%"].startswith("not computed"))
        self.assertEqual(skill_test.downside_problems(kept, cur, rows=rows), [])

    def test_truly_absent_input_gets_stated_reason_and_generic_still_fails(self):
        kept = [{
            "kind": "covenant",
            "name": "EBITDA leverage",
            "type": "maximum",
            "basis": "earnings",
            "level": 4.0,
            "unit": "ratio",
            "filing": "latest",
        }]
        rows_omitted = downside.table(kept, {}, missing_inputs={"dep_amort"})
        self.assertEqual(rows_omitted[0]["falls"]["-10%"], "not computed (filing omits dep_amort)")
        self.assertEqual(skill_test.downside_problems(kept, {}, rows=rows_omitted), [])

        rows_generic = downside.table(kept, {})
        self.assertTrue(skill_test.downside_problems(kept, {}, rows=rows_generic))


if __name__ == "__main__":
    unittest.main()
