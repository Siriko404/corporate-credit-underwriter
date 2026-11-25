import sys
import unittest
from unittest.mock import patch

from tests import _pipe, _pricing

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit
import finish
import render_review


class FinishCliTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def test_kop_end_to_end(self):
        code, out, err = self.pipe.full()
        self.assertEqual(code, 0, (out, err))
        review = self.pipe.run / "review_KOP.md"
        term = self.pipe.run / "termsheet_KOP.md"
        self.assertTrue(review.is_file())
        self.assertTrue(term.is_file())
        self.assertIn("verdict: renew (rule line 5)", review.read_text(encoding="utf-8").splitlines())
        self.assertIn("verdict: renew (rule line 5)", out)
        self.assertTrue(list((self.pipe.project / "credit-review" / "runs").iterdir()))
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertEqual(lines[0], "verdict: renew (rule line 5)")
        self.assertIn("kept rows: 9; set aside: 0", lines)
        self.assertTrue(any(line.startswith("review: ") for line in lines))
        self.assertTrue(any(line.startswith("termsheet: ") for line in lines))
        self.assertTrue(any(line.startswith("archive: ") for line in lines))
        self.assertFalse((self.pipe.run / "FAILED.md").exists())

    def test_cli_bad_values(self):
        self.pipe.do_fetch()
        self.pipe.copy_rows()
        self.assertEqual(self.pipe.do_check()[0], 0)
        cases = (
            ["--amount", "0"], ["--amount", "-5"], ["--term-years", "2.5"],
            ["--term-years", "5Y"], ["--deposits", "-1"], ["--grade", "ZZ"],
        )
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, _ = self.pipe.do_finish(argv)
                self.assertEqual(code, 2, out)
                self.assertFalse((self.pipe.run / "FAILED.md").exists())
                self.assertEqual(self.pipe.output_count(), 0)

    def test_generated_pricing_citations(self):
        for argv in ((), ("--deposits", "10M", "--fees", "0.2M", "--grade", "BB-")):
            with self.subTest(argv=argv):
                self.pipe.do_fetch()
                self.pipe.copy_rows()
                self.assertEqual(self.pipe.do_check()[0], 0)
                code, out, err = self.pipe.do_finish(argv)
                self.assertEqual(code, 0, (out, err))
                ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
                review, term, sources, term_sources = finish.render_documents(ctx)
                self.assertEqual(audit.check(review, sources), [])
                self.assertEqual(audit.check(term, term_sources), [])

        original = finish.load_data

        def filled():
            data = original()
            data["pd_table"] = _pricing.FILLED_PD
            return data

        flags = ("--grade", "BB-")
        with patch.object(finish, "load_data", side_effect=filled):
            code, out, err = self.pipe.do_finish(flags)
            self.assertEqual(code, 0, (out, err))
            args, error = finish.parse_args(list(flags))
            self.assertIsNone(error)
            ctx = finish.build_context(self.pipe.project, args, self.pipe.env, self.pipe.now)
            review, term, sources, term_sources = finish.render_documents(ctx)
        self.assertIn("- LGD: 45.00% [desk assumption]", review.splitlines())
        self.assertEqual(audit.check(review, sources), [])
        self.assertEqual(audit.check(term, term_sources), [])
        tampered = review.replace("LGD: 45.00% [desk assumption]", "LGD: 45.00%")
        self.assertNotEqual(tampered, review)
        problems = audit.check(tampered, sources)
        self.assertTrue(any("uncited number" in problem for problem in problems))

    def test_audit_failure_exit1(self):
        self.pipe.do_fetch()
        self.pipe.copy_rows()
        self.assertEqual(self.pipe.do_check()[0], 0)
        self.pipe.stale_outputs()

        def broken(ctx, led):
            return render_review.render(ctx, led) + "\nuncited 99 figure\n"

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        failed = (self.pipe.run / "FAILED.md").read_text(encoding="utf-8")
        self.assertEqual(failed.splitlines()[0], "step: finish")
        self.assertEqual(self.pipe.output_count(), 0)
        runs = self.pipe.project / "credit-review" / "runs"
        self.assertFalse(runs.exists() and list(runs.iterdir()))

    def test_prior_going_concern_no_rule1(self):
        checked = self.pipe.read_json_rows_fixture()
        event = {
            "passage_id": "P58", "kind": "event",
            "quote": "We are currently in compliance with all covenants governing the Credit Facility.",
            "event_type": "going_concern",
        }
        checked.append(event)
        self.pipe.do_fetch()
        self.pipe.copy_rows({"rows": checked})
        self.assertEqual(self.pipe.do_check()[0], 0)
        data = self.pipe.read_json("checked.json")
        self.assertTrue(any(item["kind"] == "event" for item in data["set_aside"]))
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertNotIn("verdict: exit or refer to workout (rule line 1)", out)


if __name__ == "__main__":
    unittest.main()
