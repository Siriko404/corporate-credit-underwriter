"""L406: a verbatim rate range copied from the quote (two numbers) is a quote span; a single bare figure is still audited (L402)."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
from ledger import Ledger  # noqa: E402

QUOTE = ("Row: Other | 1 | 2 | 3 | - | 4.70-5.75% | January 2026-January 2031 "
         "Row: Automotive Asset-backed Notes | 1,492 | 1,745 | 3,249 | - | 2.47-6.57% | October 2026-June 2035")


class AuditRateRangeTest(unittest.TestCase):
    def _sources(self):
        row = {"id": "R6", "kind": "facility", "name": "Other", "quote": QUOTE}
        return {"kept": {"R6": row}, "ledger": Ledger().entries}

    def test_verbatim_rate_range_passes(self):
        self.assertEqual(audit.check("| Other | 4.70-5.75% [R6] |", self._sources()), [])

    def test_single_bare_figure_still_audited(self):
        self.assertTrue(audit.check("| Other | 1,492 [R6] |", self._sources()))

    def test_range_not_in_quote_fails(self):
        self.assertTrue(audit.check("| Other | 4.70-5.95% [R6] |", self._sources()))


if __name__ == "__main__":
    unittest.main()
