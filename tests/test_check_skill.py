import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common
import rows_schema
from check import main

ROUND_CAP = "check.py already ran twice. Rows are final; checked.json is unchanged. Go to step 4."
PRIOR_REASON = "prior 10-K: only covenant rows allowed"
ACCN = "0000000001-26-000001"


def make_row(kind, **overrides):
    base = {
        "covenant": {"kind": "covenant", "passage_id": "P1", "quote": "shall not exceed 4.75",
                     "type": "maximum", "unit": "x", "value": 4.75},
        "facility": {"kind": "facility", "passage_id": "P1", "quote": "revolving facility of $800.0 million",
                     "unit": "usd", "scale": 1000000, "value": 800000000},
        "rating": {"kind": "rating", "passage_id": "P1", "quote": "S&P rated the company BB+",
                   "agency": "S&P", "grade": "BB+"},
        "event": {"kind": "event", "passage_id": "P1", "quote": "substantial doubt about going concern",
                  "event": "going_concern"},
        "risk": {"kind": "risk", "passage_id": "P1", "quote": "Risk: raw material prices",
                 "label": "raw material prices"},
        "compliance": {"kind": "compliance", "passage_id": "P1", "quote": "the company was in compliance",
                       "status": "compliant"},
        "spread": {"kind": "spread", "passage_id": "P1", "quote": "Net sales $ 1,879.3",
                   "unit": "usd", "value": 1879.3},
        "ratio": {"kind": "ratio", "passage_id": "P1", "quote": "gross margin was 30.0",
                  "unit": "pct", "value": 30.0},
        "fact": {"kind": "fact", "passage_id": "P1", "quote": "Assets 1886800000",
                 "unit": "usd", "value": 1886800000},
        "note": {"kind": "note", "passage_id": "P1", "quote": "See note 12 to the financial statements",
                 "text": "See note 12 to the financial statements"},
    }
    row = dict(base[kind])
    row.update(overrides)
    return row


ALL_KINDS = ["covenant", "facility", "rating", "event", "risk", "compliance",
             "spread", "ratio", "fact", "note"]

PASSAGE_TEXTS = [
    "The leverage covenant shall not exceed 4.75.",
    "The reported ratio was 3.20 at year end.",
    "The revolving facility of $800.0 million matures in 2030.",
    "S&P rated the company BB+.",
    "There is substantial doubt about going concern.",
    "Risk: raw material prices may rise.",
    "As of year end the company was in compliance with all covenants.",
    "Net sales $ 1,879.3 for the year.",
    "The gross margin was 30.0 percent.",
    "Assets 1886800000 at year end.",
    "See note 12 to the financial statements.",
]


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name)
        self.run = common.run_dir(self.project)
        self.run.mkdir(parents=True)
        (self.run / "facts.json").write_text('{"facts": {}}', encoding="utf-8")
        (self.run / "meta.json").write_text(json.dumps({"latest_accn": ACCN}), encoding="utf-8")
        self.set_passages([])

    def tearDown(self):
        self.tmp.cleanup()

    def set_passages(self, passages):
        common.write_json(self.run / "passages.json", {"passages": passages})
        common.write_manifest(self.run, {}, ACCN)

    def base_passages(self):
        return [{"id": "P1", "text": " ".join(PASSAGE_TEXTS), "kind": "text",
                 "filed": "2026-03-01", "period_end": "2025-12-31", "prior": False}]

    def write_rows(self, rows, crlf=False):
        text = json.dumps({"rows": rows})
        if crlf:
            text = text.replace("\n", "\r\n")
        (self.run / "rows.json").write_text(text, encoding="utf-8", newline="\n")

    def run_check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(self.project)
        return code, out.getvalue()

    def checked(self):
        return json.loads((self.run / "checked.json").read_text(encoding="utf-8"))

    def test_valid_kept(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row(kind) for kind in ALL_KINDS])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual([r["id"] for r in data["kept"]], [f"R{k}" for k in range(1, 11)])
        self.assertEqual(data["set_aside"], [])

    def test_altered_quote(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", quote="shall not exceed 9.99")])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_swapped_number(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", value=5.0)])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_flipped_max_min(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", type="minimum")])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_missing_unit(self):
        self.set_passages(self.base_passages())
        row = make_row("covenant")
        del row["unit"]
        self.write_rows([row])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_invalid_grade(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("rating", quote="S&P rated the company BB+-", grade="BB+-")])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])
        self.assertIsNone(rows_schema.validate(make_row("rating", grade="BB+-")))

    def test_null_not_empty(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", quote="")])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_risk_cap(self):
        passages = self.base_passages()
        passages[0]["text"] += " " + " ".join(f"Risk: factor {k}." for k in range(1, 8))
        self.set_passages(passages)
        self.write_rows([make_row("risk", quote=f"Risk: factor {k}", label=f"factor {k}")
                         for k in range(1, 8)])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 6)
        self.assertEqual(len(data["set_aside"]), 1)
        self.assertEqual(data["set_aside"][0]["reason"], "exceeds 6-risk cap")

    def test_uncovered_lists(self):
        text = ("The leverage covenant shall not exceed 4.75. "
                "S&P rated the company BB+. "
                "There is substantial doubt about going concern.")
        self.set_passages([{"id": "P1", "text": text, "kind": "text",
                            "filed": "2026-03-01", "prior": False}])
        self.write_rows([])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertTrue(data["uncovered_covenants"])
        self.assertTrue(data["uncovered_ratings"])
        self.assertTrue(data["uncovered_events"])

    def test_round_cap(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant")])
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(self.run_check()[0], 0)
        before = (self.run / "checked.json").read_bytes()
        code, printed = self.run_check()
        self.assertEqual(code, 2)
        self.assertIn(ROUND_CAP, printed)
        self.assertEqual((self.run / "checked.json").read_bytes(), before)

    def test_missing_rows(self):
        self.set_passages(self.base_passages())
        code, _ = self.run_check()
        self.assertEqual(code, 1)
        lines = (self.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "step: check")

    def test_input_changed(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant")])
        (self.run / "passages.json").write_text(
            (self.run / "passages.json").read_text(encoding="utf-8") + " ", encoding="utf-8"
        )
        code, _ = self.run_check()
        self.assertEqual(code, 1)
        lines = (self.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[1], "reason: input changed after FETCH")

    def test_second_quote(self):
        self.set_passages(self.base_passages())
        row = make_row("covenant", reported_quote="The reported ratio was 3.20",
                       reported_value=3.20)
        self.write_rows([row])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.checked()["kept"]), 1)
        row2 = make_row("covenant", reported_quote="The reported ratio was 9.99",
                        reported_value=3.20)
        self.write_rows([row2])
        (self.run / "checked.json").unlink()
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_prior_going_concern_rejected(self):
        passages = self.base_passages()
        passages.append({"id": "P9", "text": "A prior year going concern warning.",
                         "kind": "text", "filed": "2025-03-01", "prior": True})
        self.set_passages(passages)
        self.write_rows([make_row("event", passage_id="P9",
                                  quote="prior year going concern warning",
                                  event="going_concern")])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertEqual(data["set_aside"][0]["reason"], PRIOR_REASON)

    def test_planted_covenant_set_aside(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", quote="a covenant never seen in any filing")])
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        data = self.checked()
        self.assertEqual([r for r in data["kept"] if r["kind"] == "covenant"], [])
        self.assertEqual(len(data["set_aside"]), 1)

    def test_number_forms(self):
        self.assertEqual(list(map(str, common.numbers_in("(12.3)"))), ["-12.3"])
        self.assertEqual(list(map(str, common.numbers_in("4.75 to 1.00"))), ["4.75"])
        self.assertEqual(list(map(str, common.numbers_in("1,879.3"))), ["1879.3"])
        passages = self.base_passages()
        passages[0]["text"] += " change (12.3) in the ratio. The ratio is 4.75 to 1.00."
        self.set_passages(passages)
        rows = [
            make_row("ratio", quote="change (12.3) in the ratio", value=-12.3),
            make_row("ratio", quote="The ratio is 4.75 to 1.00", value=4.75),
            make_row("spread", quote="Net sales $ 1,879.3", value=1879.3),
        ]
        self.write_rows(rows)
        code, _ = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.checked()["kept"]), 3)

    def test_crlf_rows(self):
        self.set_passages(self.base_passages())
        rows = [make_row(kind) for kind in ALL_KINDS]
        self.write_rows(rows, crlf=False)
        self.assertEqual(self.run_check()[0], 0)
        lf = (self.run / "checked.json").read_bytes()
        (self.run / "checked.json").unlink()
        self.write_rows(rows, crlf=True)
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual((self.run / "checked.json").read_bytes(), lf)


if __name__ == "__main__":
    unittest.main()
