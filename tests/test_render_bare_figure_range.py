"""L605: a two-number range cell is quote text, not one bare figure (closes the test gap for render_review._is_bare_figure)."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import render_review  # noqa: E402


class RenderBareFigureRangeTest(unittest.TestCase):
    def test_range_is_not_a_bare_figure(self):
        self.assertFalse(render_review._is_bare_figure("4.70-5.75%"))
        self.assertFalse(render_review._is_bare_figure("1.50% - 2.00%"))

    def test_single_figure_is_bare(self):
        self.assertTrue(render_review._is_bare_figure("5.75%"))
        self.assertTrue(render_review._is_bare_figure("$100.0 million"))


if __name__ == "__main__":
    unittest.main()
