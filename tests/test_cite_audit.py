import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "audit"
_CLEAN = (_FIXTURES / "clean.md").read_text(encoding="utf-8")
_FIRST_FIGURE = "Total debt: 925.9 [x:debt_noncurrent:2025-12-31]"


def _sources():
    return {
        "facts": {"debt_noncurrent": {"2025-12-31": 925900000}},
        "kept": {"R1": {"id": "R1", "name": "Revolver", "commitment": 50.0, "unit": "millions"}},
        "derived": {"leverage": Decimal("4.75")},
        "data": {"data.json": {"cash": 38.0}},
        "ledger": [
            ("[x:debt_noncurrent:2025-12-31]", "925.9"),
            ("[f:leverage]", "4.75x"),
            ("[R1]", "50.0"),
            ("[data:data.json#cash]", "38.0"),
            ("[desk assumption]", "0.45"),
            ("[labelled example]", "50.0"),
            ("[user input]", "0.02"),
        ],
        "labels": {
            "LGD": "[desk assumption]",
            "deposits": "[labelled example]",
            "PD": "[user input]",
        },
    }


class CleanTest(unittest.TestCase):
    def test_clean_passes(self):
        self.assertEqual(audit.check(_CLEAN, _sources()), [])


class UncitedTest(unittest.TestCase):
    def test_planted_uncited(self):
        for planted, token in (
            ("999.9", "999.9"),
            ("4.75x", "4.75x"),
            ("-10.2%", "-10.2%"),
            ("225 bps", "225"),
            ("6.46%", "6.46%"),
        ):
            with self.subTest(planted=planted):
                md = _CLEAN.replace(_FIRST_FIGURE, _FIRST_FIGURE + f" extra {planted}", 1)
                self.assertEqual(
                    audit.check(md, _sources()), [f"uncited number {token!r}"]
                )


class TamperTest(unittest.TestCase):
    def test_value_tamper(self):
        for shown, tampered, expected in (
            (
                "925.9", "926.0",
                [
                    "value 926 does not match ledger for [x:debt_noncurrent:2025-12-31]",
                    "value 926 does not match fact [x:debt_noncurrent:2025-12-31]",
                ],
            ),
            (
                "4.75x", "4.85x",
                [
                    "value 4.85 does not match ledger for [f:leverage]",
                    "value 4.85 does not match derived [f:leverage]",
                ],
            ),
            (
                "50.0", "50.1",
                [
                    "value 50.1 does not match ledger for [R1]",
                    "value 50.1 does not match kept row R1",
                ],
            ),
            (
                "38.0", "38.1",
                [
                    "value 38.1 does not match ledger for [data:data.json#cash]",
                    "value 38.1 does not match data [data:data.json#cash]",
                ],
            ),
            (
                "0.45", "0.55",
                ["value 0.55 does not match ledger for [desk assumption]"],
            ),
        ):
            with self.subTest(shown=shown):
                self.assertEqual(
                    audit.check(_CLEAN.replace(shown, tampered, 1), _sources()), expected
                )


class LabelMisuseTest(unittest.TestCase):
    def test_label_misuse(self):
        wrong_lgd = _CLEAN.replace(
            "- LGD: 0.45 [desk assumption]", "- LGD: 0.45 [user input]"
        )
        self.assertEqual(
            audit.check(wrong_lgd, _sources()),
            [
                "value 0.45 does not match ledger for [user input]",
                "label for 'LGD' must be '[desk assumption]', got '[user input]'",
            ],
        )

        default_as_user = _CLEAN.replace(
            "- deposits: $50.0M [labelled example]",
            "- deposits: $50.0M [user input]",
        )
        self.assertEqual(
            audit.check(default_as_user, _sources()),
            [
                "value 50 does not match ledger for [user input]",
                "label for 'deposits' must be '[labelled example]', got '[user input]'",
            ],
        )


class LiteralTest(unittest.TestCase):
    def test_literal_lines_exempt(self):
        literals = (
            "Agency ratings stated in the 10-K: no agency rating stated in the 10-K",
            "No 10-K found; only US 10-K filers are supported",
            "check.py already ran twice. Rows are final; checked.json is unchanged. Go to step 4.",
            "prior 10-K: only covenant rows allowed",
            "exceeds 6-risk cap",
            "in breach at 0%",
            "10-K older than 15 months",
            "later 10-Q and 8-K filings were not read",
            "adjusted EBITDA differs from GAAP EBITDA by >20%",
            "Model grades: not computed (no licensed price data for <date>)",
            "No SEC filer matches <input>.",
            "Model grades: not graded (missing: <names>)",
            "not tested (trigger not met)",
            "INSTALL SUMMARY",
            "input changed after FETCH",
        )
        for literal in literals:
            with self.subTest(literal=literal):
                self.assertEqual(audit.check(literal, {}), [])

    def test_custom_literals_exempt(self):
        line = "No SEC filer matches 42."
        self.assertEqual(audit.check(line, {"literals": [line]}), [])
        self.assertEqual(audit.check(line, {}), ["uncited number '42'"])


class DollarLineTest(unittest.TestCase):
    def test_dollar_amount_not_skipped(self):
        self.assertEqual(
            audit.check("$999.9M uncited here\n", _sources()),
            ["uncited number '$999.9'"],
        )
        self.assertEqual(
            audit.check("$ 999.9M uncited here\n", _sources()),
            ["uncited number '$ 999.9'"],
        )

    def test_cli_line_still_skipped(self):
        self.assertEqual(
            audit.check("$ credit-review check --run 2026-03-01\n", _sources()), []
        )
        self.assertEqual(
            audit.check("$ python3 -m credit_review check --run 2026-03-01\n", _sources()), []
        )


if __name__ == "__main__":
    unittest.main()
