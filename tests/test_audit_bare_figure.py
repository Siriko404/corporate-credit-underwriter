"""L402: a bare figure cell is always audited against the ledger, even when the figure appears in the cited quote."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
from ledger import Ledger  # noqa: E402

QUOTE = "The 2025 Revolving Facility has a commitment of $100.0 million, of which $40.0 million was drawn."


class AuditBareFigureTest(unittest.TestCase):
    def _sources(self):
        row = {"id": "R3", "kind": "facility", "name": "2025 Revolving Facility", "quote": QUOTE}
        return {"kept": {"R3": row}, "ledger": Ledger().entries}

    def test_bare_figure_in_quote_without_ledger_entry_fails(self):
        for cell in ("100.0", "$100.0", "(40.0)"):
            with self.subTest(cell=cell):
                self.assertTrue(audit.check(f"| Drawn | {cell} [R3] |", self._sources()))

    def test_verbatim_name_cell_still_passes(self):
        self.assertEqual(audit.check("| Facility | 2025 Revolving Facility [R3] |", self._sources()), [])


if __name__ == "__main__":
    unittest.main()
