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
                cov(name="max", ctype="maximum", level="4.75", reported="3.30", unit="ratio"),
                cov(name="min", ctype="minimum", level="1.10", reported="2.00", unit="ratio"),
                cov(name="bs", basis="balance sheet", unit="ratio"),
                cov(name="breached", level="3.00", reported="3.30", unit="ratio"),
            ],
            {},
        )
        by_name = {row["name"]: row for row in rows}

        self.assertEqual(
            by_name["max"]["falls"],
            {"-10%": "3.67x", "-20%": "4.12x", "-30%": "4.71x"},
        )
        self.assertEqual(
            by_name["min"]["falls"],
            {"-10%": "1.80x", "-20%": "1.60x", "-30%": "1.40x"},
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
            {"-10%": "3.67x", "-20%": "4.12x", "-30%": "4.71x"},
        )
        self.assertEqual(
            by_name["EBIT/Interest"]["falls"],
            {"-10%": "1.80x", "-20%": "1.60x", "-30%": "1.40x"},
        )


class DownsideUnitTest(unittest.TestCase):
    def test_downside_x_suffix(self):
        ratio = downside.table(
            [cov(name="lev", ctype="maximum", level="4.75", reported="3.30", unit="ratio")],
            {},
        )[0]
        self.assertEqual(
            ratio["falls"],
            {"-10%": "3.67x", "-20%": "4.12x", "-30%": "4.71x"},
        )

        missing = downside.table([], {"debt_to_ebitda": None})[0]
        self.assertEqual(missing["label"], "not computed (missing input)")

        ebitda = downside.table(
            [cov(name="EBITDA", ctype="minimum", level="150", reported="150",
                 unit="millions", basis="earnings")],
            {},
        )[0]
        self.assertEqual(
            ebitda["falls"],
            {
                "-10%": "135.00 millions",
                "-20%": "120.00 millions",
                "-30%": "105.00 millions",
            },
        )

    def test_negative_max_breach(self):
        row = downside.table(
            [cov(name="lev", ctype="maximum", level="4.75", reported="-2.0", unit="ratio")],
            {},
        )[0]
        self.assertEqual(row["label"], "in breach at 0%")


if __name__ == "__main__":
    unittest.main()
