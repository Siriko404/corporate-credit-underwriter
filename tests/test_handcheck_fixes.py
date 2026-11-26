"""G120 (Item 18 HAND-CHECK fix): non-positive base with level=None must still flag breach=True, never (no breach)."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import downside  # noqa: E402


class HandcheckFixesTest(unittest.TestCase):
    def test_negative_base_without_level_flags_breach(self):
        cov = {
            "kind": "covenant", "name": "Fixed charge coverage ratio",
            "type": "minimum", "level": None, "reported": "-4.60",
            "basis": "earnings", "unit": "ratio",
        }
        row = downside.table([cov], {})[0]
        self.assertEqual(row["label"], "in breach at 0%")
        self.assertEqual(row["breach"], {"-10%": True, "-20%": True, "-30%": True})


if __name__ == "__main__":
    unittest.main()
