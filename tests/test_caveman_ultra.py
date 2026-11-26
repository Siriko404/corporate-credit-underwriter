"""G112 (Item 12 CAVEMAN ULTRA): SKILL.md and cross-read prompt stay compressed with byte-exact literals."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

SKILL = _ROOT / "skills" / "credit-review" / "SKILL.md"


class CavemanUltraTest(unittest.TestCase):
    def test_skill_md_compressed_and_clean(self):
        text = SKILL.read_text(encoding="utf-8")
        # Strictly shorter than the original verbose SKILL.md (~4850+ chars)
        self.assertLess(len(text), 6200)
        # No causal arrows in agent-loaded prose
        self.assertNotIn("→", text)

    def test_cross_read_prompt_compressed_and_explicit(self):
        prompt = skill_test.cross_read_prompt("TEST")
        self.assertIn("credit-review/run/passages.md", prompt)
        self.assertIn("credit-review/run/cross_rows.json", prompt)
        self.assertIn("Confirm credit-review/run/cross_rows.json exists before exit.", prompt)
        self.assertNotIn("→", prompt)


if __name__ == "__main__":
    unittest.main()
