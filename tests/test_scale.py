import sys
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import scale


class ScaleTest(unittest.TestCase):
    def test_scale_table(self):
        self.assertEqual(scale.notch("S&P", "BB-"), 13)
        self.assertEqual(scale.notch("Moody's", "Ba3"), 13)
        self.assertEqual(scale.notch("Fitch", "bb-"), 13)
        self.assertEqual(scale.notch("S&P", "C"), 21)
        self.assertEqual(scale.notch("Moody's", "Ca"), 20)
        self.assertEqual(scale.notch("S&P", "AAA"), 1)
        self.assertEqual(scale.category(13), "BB")
        self.assertEqual(scale.category(20), "CC-C")
        self.assertIsNone(scale.notch("S&P", "D"))
        self.assertTrue(scale.is_default("SD"))


if __name__ == "__main__":
    unittest.main()
