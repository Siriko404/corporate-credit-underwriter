"""L601: the runner's downside check covers every current earnings-basis covenant, not only names with "EBITDA"."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import downside  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402


def _cov(name, basis, filing="latest", **extra):
    row = {"kind": "covenant", "name": name, "type": "maximum", "basis": basis,
           "level": 3.5, "unit": "ratio", "filing": filing}
    row.update(extra)
    return row


class EarningsBasisDownsideTest(unittest.TestCase):
    def test_earnings_basis_without_ebitda_name_needs_downside_row(self):
        kept = [_cov("Total net leverage ratio", "earnings")]
        self.assertEqual(skill_test.downside_problems(kept, {}, rows=[]),
                         ["Total net leverage ratio: no downside row"])

    def test_earnings_basis_generic_not_computed_fails(self):
        kept = [_cov("Total net leverage ratio", "earnings")]
        rows = downside.table(kept, {})
        self.assertTrue(skill_test.downside_problems(kept, {}, rows=rows))

    def test_earnings_basis_computed_passes(self):
        kept = [_cov("Total net leverage ratio", "earnings", reported=2.0)]
        rows = downside.table(kept, {})
        self.assertEqual(skill_test.downside_problems(kept, {}, rows=rows), [])

    def test_earnings_basis_stated_omission_passes(self):
        kept = [_cov("Total net leverage ratio", "earnings")]
        rows = downside.table(kept, {}, missing_inputs={"dep_amort"})
        self.assertEqual(skill_test.downside_problems(kept, {}, rows=rows), [])

    def test_balance_sheet_and_prior_rows_not_required(self):
        kept = [_cov("Minimum tangible net worth", "balance_sheet"),
                _cov("Total net leverage ratio", "earnings", filing="prior")]
        self.assertEqual(skill_test.downside_problems(kept, {}, rows=[]), [])

    def test_ebitda_name_still_checked(self):
        kept = [_cov("Net debt to EBITDA ratio", "other")]
        self.assertEqual(skill_test.downside_problems(kept, {}, rows=[]),
                         ["Net debt to EBITDA ratio: no downside row"])


if __name__ == "__main__":
    unittest.main()
