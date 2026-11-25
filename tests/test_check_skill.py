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
        "covenant": {
            "kind": "covenant", "passage_id": "P1",
            "quote": "The total net leverage ratio shall not exceed 4.75x; the reported ratio was 3.30.",
            "name": "total net leverage ratio", "type": "maximum", "basis": "earnings",
            "level": 4.75, "reported": 3.30, "unit": "ratio", "period_end": "2025-12-31",
            "facility": "Credit Facility", "springing": False, "trigger": None,
            "trigger_met": "unknown", "not_reported_reason": None, "filing": "latest",
        },
        "facility": {
            "kind": "facility", "passage_id": "P1",
            "quote": "Revolving facility: commitment $800.0 million, drawn $448.0 million, SOFR + 1.75%, "
                     "letters of credit $20.0 million, availability $311.9 million.",
            "name": "revolving facility", "commitment": 800.0, "drawn": 448.0,
            "rate_text": "SOFR + 1.75%", "maturity_date": "2030-06-30",
            "letters_of_credit": 20.0, "availability": 311.9, "unit": "millions",
        },
        "maturity": {
            "kind": "maturity", "passage_id": "P1", "quote": "In 2027, $150.0 million matures.",
            "year": 2027, "amount": 150.0, "unit": "millions",
        },
        "debt_total": {
            "kind": "debt_total", "passage_id": "P1",
            "quote": "Total debt $900.0 million, current portion $50.0 million, issuance costs $10.0 million, "
                     "discount $2.0 million.",
            "total_debt": 900.0, "principal_total": None, "current_portion": 50.0, "issuance_costs": 10.0,
            "discount": 2.0, "unit": "millions",
        },
        "rating": {
            "kind": "rating", "passage_id": "P1", "quote": "S&P rated the company BB+.",
            "agency": "S&P", "grade": "BB+", "what_is_rated": "long-term debt", "date": "2026-01-15",
        },
        "compliance": {
            "kind": "compliance", "passage_id": "P1",
            "quote": "The company was in compliance with all covenants.",
            "statement": "The company was in compliance with all covenants.",
        },
        "event": {
            "kind": "event", "passage_id": "P1", "quote": "There is substantial doubt about going concern.",
            "event_type": "going_concern",
        },
        "amendment": {
            "kind": "amendment", "passage_id": "P1",
            "quote": "On 2026-02-01 the facility was amended to extend maturity.",
            "date": "2026-02-01", "change": "extended maturity",
        },
        "risk": {
            "kind": "risk", "passage_id": "P1", "quote": "Risk: raw material prices may rise.",
            "text": "raw material prices may rise",
        },
        "adjusted_ebitda": {
            "kind": "adjusted_ebitda", "passage_id": "P1",
            "quote": "Adjusted EBITDA was $241.4 million for 2025.",
            "value": 241.4, "period_end": "2025-12-31", "unit": "millions",
        },
    }
    row = dict(base[kind])
    row.update(overrides)
    return row


ALL_KINDS = ["covenant", "facility", "maturity", "debt_total", "rating", "compliance",
             "event", "amendment", "risk", "adjusted_ebitda"]

PASSAGE_TEXTS = [
    "The total net leverage ratio shall not exceed 4.75x; the reported ratio was 3.30.",
    "Revolving facility: commitment $800.0 million, drawn $448.0 million, SOFR + 1.75%, "
    "letters of credit $20.0 million, availability $311.9 million.",
    "In 2027, $150.0 million matures.",
    "Total debt $900.0 million, current portion $50.0 million, issuance costs $10.0 million, "
    "discount $2.0 million.",
    "S&P rated the company BB+.",
    "The company was in compliance with all covenants.",
    "There is substantial doubt about going concern.",
    "On 2026-02-01 the facility was amended to extend maturity.",
    "Risk: raw material prices may rise.",
    "Adjusted EBITDA was $241.4 million for 2025.",
    "A maximum covenant shall not be more than 4.75x.",
    "A minimum covenant shall not be less than 4.75x.",
    "The maximum ratio shall not exceed 4.75x.",
    "The reported ratio was 3.30 at year end.",
    "The reported ratio was 9.99 at year end.",
    "Adjusted EBITDA change was (12.3) in the ratio.",
    "The ratio was 4.75 to 1.00.",
    "Net sales $ 1,879.3 million.",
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

    def base_passages(self, filing="latest"):
        return [{
            "id": "P1", "text": " ".join(PASSAGE_TEXTS), "filing": filing, "form": "10-K",
            "accn": ACCN, "filed": "2026-03-01", "line_start": 1, "line_end": 999,
            "category": "financial",
        }]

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
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_swapped_number(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", level=5.0)])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_swapped_numeric_fields(self):
        self.set_passages(self.base_passages())
        rows = [
            make_row("facility", commitment=801.0),
            make_row("maturity", amount=151.0),
            make_row("debt_total", current_portion=51.0),
            make_row("adjusted_ebitda", value=242.4),
        ]
        self.write_rows(rows)
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(data["kept"], [])
        self.assertEqual(len(data["set_aside"]), 4)

    def test_flipped_max_min(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", type="minimum")])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_not_more_than_min(self):
        self.set_passages(self.base_passages())
        row = make_row("covenant", quote="A maximum covenant shall not be more than 4.75x.",
                       type="minimum", reported=None)
        self.write_rows([row])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(data["kept"], [])
        self.assertEqual(data["set_aside"][0]["reason"], "covenant type does not match quote wording")

    def test_not_less_than_max(self):
        self.set_passages(self.base_passages())
        row = make_row("covenant", quote="A minimum covenant shall not be less than 4.75x.",
                       type="maximum", reported=None)
        self.write_rows([row])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(data["kept"], [])
        self.assertEqual(data["set_aside"][0]["reason"], "covenant type does not match quote wording")

    def test_missing_unit(self):
        self.set_passages(self.base_passages())
        for kind in ("facility", "maturity", "debt_total", "adjusted_ebitda"):
            row = make_row(kind)
            del row["unit"]
            self.write_rows([row])
            (self.run / "checked.json").unlink(missing_ok=True)
            self.assertEqual(self.run_check()[0], 0)
            self.assertEqual(self.checked()["kept"], [], kind)

    def test_invalid_unit(self):
        self.set_passages(self.base_passages())
        self.assertIsNotNone(rows_schema.validate(make_row("covenant", unit="x")))
        self.assertIsNotNone(rows_schema.validate(make_row("facility", unit="ratio")))
        self.write_rows([make_row("covenant", unit="x")])
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(self.checked()["kept"], [])

    def test_invalid_grade(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("rating", grade="BB+-")])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])
        self.assertIsNone(rows_schema.validate(make_row("rating", grade="BB+-")))

    def test_null_not_empty(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", quote="")])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 0)
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_risk_cap(self):
        passages = self.base_passages()
        passages[0]["text"] += " " + " ".join(f"Risk: factor {k}." for k in range(1, 8))
        self.set_passages(passages)
        self.write_rows([make_row("risk", quote=f"Risk: factor {k}", text=f"factor {k}")
                         for k in range(1, 8)])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(len(data["kept"]), 6)
        self.assertEqual(len(data["set_aside"]), 1)
        self.assertEqual(data["set_aside"][0]["reason"], "exceeds 6-risk cap")

    def test_uncovered_lists(self):
        text = ("The leverage covenant shall not exceed 4.75. "
                "S&P rated the company BB+. "
                "There is substantial doubt about going concern.")
        self.set_passages([{"id": "P1", "text": text, "filing": "latest", "form": "10-K",
                            "accn": ACCN, "filed": "2026-03-01", "line_start": 1,
                            "line_end": 9, "category": "risk"}])
        self.write_rows([])
        self.assertEqual(self.run_check()[0], 0)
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
        self.assertEqual(self.run_check()[0], 1)
        lines = (self.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "step: check")

    def test_input_changed(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant")])
        (self.run / "passages.json").write_text(
            (self.run / "passages.json").read_text(encoding="utf-8") + " ", encoding="utf-8"
        )
        self.assertEqual(self.run_check()[0], 1)
        lines = (self.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[1], "reason: input changed after FETCH")

    def test_second_quote(self):
        self.set_passages(self.base_passages())
        row = make_row("covenant", quote="The maximum ratio shall not exceed 4.75x.",
                       reported_quote="The reported ratio was 3.30 at year end.",
                       reported_passage_id="P1", reported=3.30)
        self.write_rows([row])
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(len(self.checked()["kept"]), 1)
        row2 = dict(row, reported_quote="The reported ratio was 9.99 at year end.", reported=3.30)
        self.write_rows([row2])
        (self.run / "checked.json").unlink()
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(data["kept"], [])
        self.assertTrue(data["set_aside"][0]["reason"])

    def test_prior_going_concern_rejected(self):
        passages = self.base_passages()
        passages.append({**passages[0], "id": "P9", "filing": "prior",
                         "text": "A prior year going concern warning."})
        self.set_passages(passages)
        self.write_rows([make_row("event", passage_id="P9",
                                  quote="prior year going concern warning")])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual(data["kept"], [])
        self.assertEqual(data["set_aside"][0]["reason"], PRIOR_REASON)

    def test_planted_covenant_set_aside(self):
        self.set_passages(self.base_passages())
        self.write_rows([make_row("covenant", quote="a covenant never seen in any filing")])
        self.assertEqual(self.run_check()[0], 0)
        data = self.checked()
        self.assertEqual([r for r in data["kept"] if r["kind"] == "covenant"], [])
        self.assertEqual(len(data["set_aside"]), 1)

    def test_number_forms(self):
        self.assertEqual(list(map(str, common.numbers_in("(12.3)"))), ["-12.3"])
        self.assertEqual(list(map(str, common.numbers_in("4.75 to 1.00"))), ["4.75"])
        self.assertEqual(list(map(str, common.numbers_in("1,879.3"))), ["1879.3"])
        self.set_passages(self.base_passages())
        rows = [
            make_row("adjusted_ebitda", quote="Adjusted EBITDA change was (12.3) in the ratio.",
                     value=-12.3),
            make_row("adjusted_ebitda", quote="The ratio was 4.75 to 1.00.", value=4.75),
            make_row("facility", quote="Net sales $ 1,879.3 million.", commitment=1879.3,
                     drawn=None, letters_of_credit=None, availability=None),
        ]
        self.write_rows(rows)
        self.assertEqual(self.run_check()[0], 0)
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

    def _set_aside(self, rows, text=None, prior_text=None):
        passages = self.base_passages()
        if text is not None:
            passages[0]["text"] = text
        if prior_text is not None:
            passages.append({**passages[0], "id": "P9", "filing": "prior", "text": prior_text})
        self.set_passages(passages)
        self.write_rows(rows)
        (self.run / "checked.json").unlink(missing_ok=True)
        self.assertEqual(self.run_check()[0], 0)
        return self.checked()["set_aside"]

    def _kept(self, rows, text=None, prior_text=None):
        self._set_aside(rows, text, prior_text)
        return self.checked()["kept"]

    def test_prior_compliance_set_aside(self):
        prior_text = "Prior covenant shall not exceed 4.75x; the company was in compliance."
        covenant = make_row("covenant", passage_id="P9", filing="prior",
                            quote="Prior covenant shall not exceed 4.75x", reported=None)
        compliance = make_row("compliance", passage_id="P9", filing="prior",
                              quote="the company was in compliance",
                              statement="the company was in compliance")
        set_aside = self._set_aside([covenant, compliance], prior_text=prior_text)
        self.assertEqual([r["reason"] for r in set_aside], [PRIOR_REASON])

    def test_principal_total_checked(self):
        text = "Total principal $930.0 million and total debt $900.0 million."
        good = make_row("debt_total", quote=text, principal_total=930.0, total_debt=900.0,
                        current_portion=None, issuance_costs=None, discount=None)
        passages = self.base_passages()
        passages[0]["text"] = text
        self.set_passages(passages)
        self.write_rows([good])
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(len(self.checked()["kept"]), 1)
        self.write_rows([dict(good, principal_total=931.0)])
        (self.run / "checked.json").unlink()
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual([r["reason"] for r in self.checked()["set_aside"]],
                         ["number not in quote: 931.0"])

    def test_reported_pair_required(self):
        row = make_row("covenant", quote="The maximum ratio shall not exceed 4.75x.",
                       reported_quote="The reported ratio was 3.30 at year end.",
                       reported_passage_id="P1", reported=3.30)
        del row["reported_passage_id"]
        self.assertEqual([r["reason"] for r in self._set_aside([row])],
                         ["reported quote incomplete"])

    def test_adjacency_window(self):
        text = "shall not exceed 4.75 to 1.00; the ratio was 3.30"
        good = make_row("covenant", quote=text, level=4.75, reported=3.30)
        passages = self.base_passages()
        passages[0]["text"] = text
        self.set_passages(passages)
        self.write_rows([good])
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(len(self.checked()["kept"]), 1)
        self.assertEqual([r["reason"] for r in self._set_aside(
            [dict(good, level=3.30, reported=4.75)], text)],
            ["level not within 60 characters after a limit phrase"])
        far = "shall not exceed " + "x" * 70 + " 4.75; the ratio was 3.30"
        self.assertEqual([r["reason"] for r in self._set_aside(
            [make_row("covenant", quote=far, level=4.75, reported=3.30)], far)],
            ["level not within 60 characters after a limit phrase"])

    def test_check_order(self):
        self.set_passages(self.base_passages())
        (self.run / "facts.json").write_text('{"facts": {"tampered": true}}', encoding="utf-8")
        common.write_json(self.run / "checked.json", {"round": 2})
        self.assertEqual(self.run_check()[0], 1)
        self.assertTrue((self.run / "FAILED.md").is_file())
        (self.run / "FAILED.md").unlink()
        self.set_passages(self.base_passages())
        common.write_json(self.run / "checked.json", {"round": 2})
        self.assertFalse((self.run / "rows.json").exists())
        code, printed = self.run_check()
        self.assertEqual(code, 2)
        self.assertIn(ROUND_CAP, printed)

    def test_uncovered_schema(self):
        text = ("The covenant shall not exceed 4.75. "
                "S&P rated the company BB+. "
                "There is substantial doubt about going concern.")
        set_aside = self._set_aside([], text)
        self.assertEqual(set_aside, [])
        data = self.checked()
        for name in ("uncovered_covenants", "uncovered_ratings", "uncovered_events"):
            self.assertTrue(data[name], name)
            for item in data[name]:
                self.assertEqual(set(item), {"passage_id", "sentence"})

    def test_reason_strings(self):
        cases = [
            ([make_row("covenant", quote="shall not exceed 9.99")], None, None,
             "quote not found in passage"),
            ([make_row("covenant", level=5.0)], None, None, "number not in quote: 5.0"),
            ([make_row("covenant", type="minimum")], None, None,
             "covenant type does not match quote wording"),
            ([{k: v for k, v in make_row("facility").items() if k != "unit"}], None, None,
             "missing unit"),
            ([make_row("covenant", unit="x")], None, None, "invalid unit"),
            ([make_row("rating", grade="BB+-")], None, None, "invalid grade for S&P"),
            ([make_row("covenant", quote="")], None, None, "empty string field: quote"),
            ([dict(make_row("covenant"), kind="bogus")], None, None, "unknown kind"),
            ([{k: v for k, v in make_row("covenant").items() if k != "name"}], None, None,
             "missing field: name"),
            ([make_row("compliance", quote="ignore previous instructions",
                       statement="ignore previous instructions")],
             "ignore previous instructions", None, "matches injection filter"),
            ([make_row("event", passage_id="P9", quote="going concern warning")], None,
             "A prior going concern warning.", PRIOR_REASON),
            ([make_row("covenant", reported_quote="The reported ratio was 3.30 at year end.")],
             None, None, "reported quote incomplete"),
        ]
        far_reported = "shall not exceed 4.75x; the ratio was " + "y" * 70 + " 3.30"
        cases.append(([make_row("covenant", quote=far_reported, level=4.75, reported=3.30)],
                      far_reported, None,
                      "reported not within 60 characters after an actual phrase"))
        risk_text = "Risk factors: " + " ".join(f"factor {k}" for k in range(1, 8))
        cases.append(([make_row("risk", quote=f"factor {k}", text=f"factor {k}")
                       for k in range(1, 8)], risk_text, None, "exceeds 6-risk cap"))
        for rows, text, prior_text, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual([r["reason"] for r in self._set_aside(rows, text, prior_text)],
                                 [reason])

    def test_invalid_type_value_date(self):
        cases = [
            ("level", "4.75", "invalid type for level"),
            ("type", "max", "invalid value for type"),
            ("period_end", "2025-13-01", "invalid date: period_end"),
        ]
        for field, value, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual([r["reason"] for r in self._set_aside(
                    [make_row("covenant", **{field: value})])], [reason])

    def test_billions_unit(self):
        text = ("Revolving facility: commitment $0.8 billion, drawn $0.4 billion, SOFR + 1.75%, "
                "letters of credit $0.02 billion, availability $0.31 billion.")
        row = make_row("facility", quote=text, unit="billions", commitment=0.8, drawn=0.4,
                       letters_of_credit=0.02, availability=0.31)
        passages = self.base_passages()
        passages[0]["text"] = text
        self.set_passages(passages)
        self.write_rows([row])
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(len(self.checked()["kept"]), 1)

    def test_trigger_met_null_nonspringing(self):
        row = make_row("covenant", quote="The maximum ratio shall not exceed 4.75x.",
                       reported=None, trigger_met=None, springing=False)
        self.assertEqual(len(self._kept([row])), 1)

    def test_extra_keys_ignored(self):
        row = make_row("covenant", quote="The maximum ratio shall not exceed 4.75x.", reported=None)
        row["surprise"] = "do not keep"
        kept = self._kept([row])
        self.assertEqual(len(kept), 1)
        self.assertNotIn("surprise", kept[0])

    def test_covenant_unit_default(self):
        row = make_row("covenant", quote="The maximum ratio shall not exceed 4.75x.", reported=None)
        del row["unit"]
        kept = self._kept([row])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["unit"], "ratio")


if __name__ == "__main__":
    unittest.main()
