import sys
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import downside  # noqa: E402


def cov(ctype="maximum", **kw):
    row = {
        "name": "leverage",
        "kind": "covenant",
        "type": ctype,
        "level": "4.75",
        "reported": "3.30",
    }
    row.update(kw)
    return row


class DownsideMathTest(unittest.TestCase):
    def test_downside_math(self):
        rows = downside.table(
            [
                cov(name="max", ctype="maximum", level="4.75", reported="3.30"),
                cov(name="min", ctype="minimum", level="1.10", reported="2.00"),
                cov(name="bs", basis="balance sheet"),
                cov(name="breached", level="3.00", reported="3.30"),
            ],
            {},
        )
        by_name = {row["name"]: row for row in rows}

        self.assertEqual(
            by_name["max"]["falls"],
            {"-10%": "3.67", "-20%": "4.12", "-30%": "4.71"},
        )
        self.assertEqual(
            by_name["min"]["falls"],
            {"-10%": "1.80", "-20%": "1.60", "-30%": "1.40"},
        )
        self.assertEqual(by_name["bs"]["label"], "not earnings-scaled")
        self.assertEqual(by_name["breached"]["label"], "in breach at 0%")

    def test_spec_labels(self):
        rows = downside.table(
            [
                cov(name="other", basis="other"),
                cov(name="nonpos", basis="earnings", level="4.75", reported="0"),
            ],
            {},
        )
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["other"]["label"], "not earnings-scaled")
        self.assertEqual(by_name["nonpos"]["label"], "in breach at 0%")

    def test_covenant_free(self):
        rows = downside.table(
            [],
            {"Debt/EBITDA": "3.30", "EBIT/Interest": "2.00"},
        )
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(set(by_name), {"Debt/EBITDA", "EBIT/Interest"})
        self.assertEqual(by_name["Debt/EBITDA"]["label"], "no limit to compare")
        self.assertEqual(by_name["EBIT/Interest"]["label"], "no limit to compare")
        self.assertEqual(
            by_name["Debt/EBITDA"]["falls"],
            {"-10%": "3.67", "-20%": "4.12", "-30%": "4.71"},
        )
        self.assertEqual(
            by_name["EBIT/Interest"]["falls"],
            {"-10%": "1.80", "-20%": "1.60", "-30%": "1.40"},
        )


if __name__ == "__main__":
    unittest.main()
