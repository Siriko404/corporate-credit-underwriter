import json
import re
import sys
import unittest
from unittest.mock import patch

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import finish
import render_review

_AI_ROWS = _pipe._FIX / "KOP_ai" / "rows.json"
_FIGURES = ("800.0", "344.8", "7.2", "488.0")


class FinishSplitRowsTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def _split_rows(self):
        rows = json.loads(_AI_ROWS.read_text(encoding="utf-8"))
        original = next(
            row for row in rows["rows"]
            if row.get("kind") == "facility" and row.get("passage_id") == "P9"
        )
        first = dict(original)
        first["commitment"] = 800.0
        first["availability"] = None
        first["letters_of_credit"] = None
        first["rate_text"] = "subject to applicable financial covenants"
        first.pop("reported_passage_id", None)
        first.pop("reported_quote", None)

        second = dict(original)
        second["passage_id"] = "P35"
        second["commitment"] = None
        second["availability"] = 344.8
        second["letters_of_credit"] = 7.2
        second["rate_text"] = None
        second.pop("reported_passage_id", None)
        second.pop("reported_quote", None)
        rows["rows"][rows["rows"].index(original)] = first
        rows["rows"].insert(rows["rows"].index(first) + 1, second)
        return rows, second

    def _prepare(self):
        rows, second = self._split_rows()
        code, out, err = self.pipe.do_fetch()
        self.assertEqual(code, 0, (out, err))
        passages = json.loads((self.pipe.run / "passages.json").read_text(encoding="utf-8"))
        by_id = {row.get("id"): row.get("text") or "" for row in passages["passages"]}
        self.assertIn("P35", by_id)
        self.assertIn("344.8", by_id["P35"])
        second["quote"] = by_id["P35"]
        self.pipe.copy_rows(rows=rows)
        code, out, err = self.pipe.do_check()
        self.assertEqual(code, 0, (out, err))

    def _marker_for(self, passage_id):
        kept = self.pipe.read_json("checked.json")["kept"]
        row = next(
            row for row in kept
            if row.get("passage_id") == passage_id and row.get("kind") == "facility"
        )
        return f"[R{row['id'].lstrip('R')}]"

    def test_split_facility_rows_finish_and_citations(self):
        self._prepare()
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        first_marker = self._marker_for("P9")
        second_marker = self._marker_for("P35")
        self.assertNotEqual(first_marker, second_marker)
        for name in ("review_KOP.md", "termsheet_KOP.md"):
            text = (self.pipe.run / name).read_text(encoding="utf-8")
            for figure in _FIGURES:
                lines = [line for line in text.splitlines() if figure in line]
                self.assertTrue(lines, (name, figure))
                self.assertTrue(
                    any(re.search(rf"{re.escape(figure)}[^\n]*\[R\d+\]", line) for line in lines),
                    (name, figure, lines),
                )
            review_lines = [line for line in text.splitlines() if "800.0" in line]
            self.assertTrue(any(first_marker in line for line in review_lines))
            other_lines = [line for line in text.splitlines() if "344.8" in line or "7.2" in line]
            self.assertTrue(any(second_marker in line for line in other_lines))
        ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
        review, term, review_sources, term_sources = finish.render_documents(ctx)
        self.assertEqual(finish.audit.check(review, review_sources), [])
        self.assertEqual(finish.audit.check(term, term_sources), [])

    def test_audit_still_rejects_planted_uncited_figure(self):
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
        self.assertIn("999.9", reason)
        self.assertIn("999.9", out)
        self.assertEqual(self.pipe.output_count(), 0)


if __name__ == "__main__":
    unittest.main()
