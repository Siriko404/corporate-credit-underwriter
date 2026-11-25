import json
import re
import sys
import unittest
from unittest.mock import patch

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit
import finish
import render_review

_AI_ROWS = _pipe._FIX / "KOP_ai" / "rows.json"


class FinishAiRowsTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def _prepare(self):
        code, out, err = self.pipe.do_fetch()
        self.assertEqual(code, 0, (out, err))
        self.pipe.copy_rows(path=_AI_ROWS)
        code, out, err = self.pipe.do_check()
        self.assertEqual(code, 0, (out, err))

    def test_ai_rows_finish_passes(self):
        self._prepare()
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        review_path = self.pipe.run / "review_KOP.md"
        term_path = self.pipe.run / "termsheet_KOP.md"
        self.assertTrue(review_path.is_file())
        self.assertTrue(term_path.is_file())
        self.assertFalse((self.pipe.run / "FAILED.md").exists())
        ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
        review, term, review_sources, term_sources = finish.render_documents(ctx)
        self.assertEqual(audit.check(review, review_sources), [])
        self.assertEqual(audit.check(term, term_sources), [])
        checked = self.pipe.read_json("checked.json")
        self.assertEqual(len(checked["kept"]), 17)
        self.assertTrue(any(
            row.get("kind") == "covenant"
            and row.get("name") == "total net leverage ratio"
            and row.get("level") == 4.75
            and row.get("filing") == "latest"
            for row in checked["kept"]
        ))
        review_text = review_path.read_text(encoding="utf-8")
        self.assertIn("total net leverage ratio", review_text)
        self.assertIn("4.75x", review_text)

    def test_planted_uncited_figure_fails(self):
        self._prepare()

        original = render_review.render

        def broken(ctx, led):
            return original(ctx, led) + "\nuncited 999.9 figure\n"

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        failed = (self.pipe.run / "FAILED.md").read_text(encoding="utf-8")
        reason = next(line for line in failed.splitlines() if line.startswith("reason: "))
        self.assertIn("citation audit failed", reason)
        self.assertIn("figure(s)", reason)
        self.assertIn("review_KOP.md", reason)
        self.assertIn("999.9", reason)
        self.assertIn("999.9", out)
        self.assertEqual(self.pipe.output_count(), 0)

    def test_planted_line_number_is_exact(self):
        self._prepare()
        original = render_review.render
        broken_text = []

        def broken(ctx, led):
            text = original(ctx, led) + "\nuncited 2030 figure\n"
            broken_text.append(text)
            return text

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        planted_line = len(broken_text[0].splitlines())
        failed = (self.pipe.run / "FAILED.md").read_text(encoding="utf-8")
        reason = next(line for line in failed.splitlines() if line.startswith("reason: "))
        self.assertIn(f"review_KOP.md:{planted_line}", reason)
        self.assertNotIn("review_KOP.md:17", reason)

    def test_dates_print_as_written(self):
        self._prepare()
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        term = (self.pipe.run / "termsheet_KOP.md").read_text(encoding="utf-8")
        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        self.assertNotIn("2,030", term)
        self.assertNotIn("2,030", review)
        plain_term = re.sub(r"\s*\[[^\]\n]+\]", "", term)
        self.assertIn("January 9, 2030", plain_term)
        self.assertIn("2030-04-10", term)
        self.assertIn("2030-04-10", review)

    def test_risk_text_figures_are_cited(self):
        rows = json.loads(_AI_ROWS.read_text(encoding="utf-8"))
        for row in rows["rows"]:
            if row.get("kind") == "risk" and row.get("passage_id") == "P9":
                row["text"] = (
                    "Our debt of $928.3 million and availability of $344.8 million "
                    "under the Credit Facility"
                )
        self.pipe.do_fetch()
        self.pipe.copy_rows(rows=rows)
        code, out, err = self.pipe.do_check()
        self.assertEqual(code, 0, (out, err))
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        risk_line = next(line for line in review.splitlines() if "Our debt of" in line)
        self.assertIn("928.3 [R", risk_line)
        self.assertIn("344.8 [R", risk_line)
        self.assertEqual(len(re.findall(r"\[R\d+\]", risk_line)), 2)


if __name__ == "__main__":
    unittest.main()
