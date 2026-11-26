"""G204 (Item 6 PASSAGES-GREP): long prose lines in passages.md are wrapped without breaking words or quotes."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common  # noqa: E402
import passages  # noqa: E402

_META = {
    "latest_accn": "0000000001-26-000001",
    "latest_filed": "2026-02-20",
    "latest_form": "10-K",
}


class PassagesGrepTest(unittest.TestCase):
    def test_long_prose_wraps_below_line_width_cap(self):
        long_para = " ".join(
            f"The credit agreement maturity schedule for tranche {i} requires compliance with covenants."
            for i in range(60)
        )
        self.assertGreater(len(long_para), 4000)
        doc = f"<html><body><p>{long_para}</p></body></html>"
        res = passages.cut([doc], None, _META)
        self.assertEqual(len(res["json"]["passages"]), 1)
        md_lines = res["md"].splitlines()
        self.assertGreater(len(md_lines), 3)
        for line in md_lines:
            self.assertLessEqual(len(line), passages.MD_LINE_WIDTH + 100)
        # Whitespace-normalized text still matches the source passage verbatim
        body_norm = common.norm_space(" ".join(md_lines[1:]))
        json_norm = common.norm_space(res["json"]["passages"][0]["text"])
        self.assertEqual(body_norm, json_norm)


if __name__ == "__main__":
    unittest.main()
