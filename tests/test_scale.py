import json
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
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

    def test_moodys_case(self):
        self.assertEqual(scale.notch("Moody's", "ba3"), 13)

    def test_sp_grade_range(self):
        self.assertEqual(scale.sp_grade(13), "BB-")
        with self.assertRaises(ValueError):
            scale.sp_grade(0)
        with self.assertRaises(ValueError):
            scale.sp_grade(22)

    def test_scale_json_schema(self):
        data = json.loads(
            (_ROOT / "skills" / "credit-review" / "data" / "scale.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(set(data), {"categories", "sp_fitch", "moodys"})
        self.assertEqual(len(data["categories"]), 7)
        self.assertEqual(len(data["sp_fitch"]), 21)
        self.assertEqual(len(data["moodys"]), 21)
        self.assertEqual(sorted(data["sp_fitch"].values()), list(range(1, 22)))
        self.assertEqual(sorted(data["moodys"].values()), list(range(1, 22)))


if __name__ == "__main__":
    unittest.main()
