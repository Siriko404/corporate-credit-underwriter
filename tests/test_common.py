import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common


class MoneyTest(unittest.TestCase):
    def test_parse_money(self):
        self.assertEqual(common.parse_money("50M"), 50000000)
        self.assertEqual(common.parse_money("0.4m"), 400000)
        self.assertEqual(common.parse_money("1.5K"), 1500)
        self.assertEqual(common.parse_money("2.5"), 2)
        self.assertEqual(common.parse_money("3.5"), 4)
        self.assertEqual(common.parse_money("1B"), 1000000000)
        with self.assertRaises(ValueError):
            common.parse_money("abc")
        with self.assertRaises(ValueError):
            common.parse_money("5X")

    def test_parse_money_sign(self):
        self.assertEqual(common.parse_money("0"), 0)
        self.assertEqual(common.parse_money("-5"), -5)
        self.assertEqual(common.parse_money("-1.5M"), -1500000)


class DateTest(unittest.TestCase):
    def test_parse_date(self):
        with self.assertRaises(ValueError):
            common.parse_date("2026-02-30")
        self.assertEqual(common.parse_date("2026-03-01"), date(2026, 3, 1))


class NumbersTest(unittest.TestCase):
    def test_numbers_in(self):
        self.assertEqual(common.numbers_in("4.75x"), [Decimal("4.75")])
        self.assertEqual(common.numbers_in("4.75:1"), [Decimal("4.75")])
        self.assertEqual(common.numbers_in("3.30"), [Decimal("3.3")])
        self.assertEqual(common.numbers_in("$1,879.3 million"), [Decimal("1879.3")])
        self.assertEqual(common.numbers_in("(12.3)"), [Decimal("-12.3")])

    def test_numbers_to_ratio(self):
        self.assertEqual(common.numbers_in("4.75 to 1.00"), [Decimal("4.75")])
        self.assertEqual(common.numbers_in("4.75:1"), [Decimal("4.75")])

    def test_year_range(self):
        self.assertEqual(
            common.numbers_in("2025-2026"), [Decimal("2025"), Decimal("2026")]
        )
        self.assertEqual(common.numbers_in("(12.3)"), [Decimal("-12.3")])


class AgencyTest(unittest.TestCase):
    def test_any_agency(self):
        self.assertTrue(common.any_agency("Moody's affirmed"))
        self.assertTrue(common.any_agency("Standard & Poor's"))
        self.assertTrue(common.any_agency("fitch"))
        self.assertFalse(common.any_agency("the company"))
        self.assertEqual(
            common.RATING_WORDS,
            ("rating", "rated", "downgrade", "upgrade", "outlook", "credit watch"),
        )


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = Path(self.tmp.name) / "run"
        (self.run / "src").mkdir(parents=True)
        self.filing = self.run / "src" / "0000000001-26-000001.htm"
        self.filing.write_text("<html>raw filing</html>", encoding="utf-8")
        (self.run / "facts.json").write_text('{"a": 1}', encoding="utf-8")
        (self.run / "passages.json").write_text('{"p": 1}', encoding="utf-8")
        self.meta = self.run / "meta.json"
        self.meta.write_text(json.dumps({"latest_accn": "0000000001-26-000001"}), encoding="utf-8")
        common.write_manifest(self.run, {"src/0000000001-26-000001.htm": self.filing},
                              "0000000001-26-000001")

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_roundtrip(self):
        self.assertIsNone(common.verify_manifest(self.run))
        facts = self.run / "facts.json"
        facts.write_text(facts.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.assertEqual(common.verify_manifest(self.run), "input changed after FETCH")
        facts.write_text('{"a": 1}', encoding="utf-8")
        self.meta.write_text(json.dumps({"latest_accn": "0000000002-26-000002"}), encoding="utf-8")
        self.assertEqual(common.verify_manifest(self.run), "input changed after FETCH")

    def test_manifest_adds_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            (run / "src").mkdir()
            (run / "src" / "a.htm").write_text("raw", encoding="utf-8")
            common.write_manifest(run, {"src/a.htm": run / "src/a.htm"}, "0001")
            manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                set(manifest["files"]), {"src/a.htm", "passages.json", "facts.json"}
            )


class FailTest(unittest.TestCase):
    def test_fail_removes_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            (run / "review_DEMO.md").write_text("review", encoding="utf-8")
            (run / "termsheet_DEMO.md").write_text("termsheet", encoding="utf-8")
            (run / "keep.txt").write_text("keep", encoding="utf-8")
            common.fail(run, "check", "bad row", datetime(2026, 3, 1, 12, 30, 5))
            lines = (run / "FAILED.md").read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines, ["step: check", "reason: bad row", "time: 2026-03-01T12:30:05Z"])
            self.assertEqual(sorted(p.name for p in run.iterdir()), ["FAILED.md", "keep.txt"])


class PathTest(unittest.TestCase):
    def test_run_dir(self):
        self.assertEqual(
            common.run_dir(Path("/proj")), Path("/proj/credit-review/run")
        )


if __name__ == "__main__":
    unittest.main()
