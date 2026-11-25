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
import common
import finish
import render_review

_AI_ROWS = _pipe._FIX / "KOP_ai" / "rows.json"

_FACILITY_PASSAGE = {
    "id": "P201",
    "filing": "latest",
    "form": "10-K",
    "filed": "2026-02-26",
    "line_start": 1,
    "line_end": 1,
    "text": (
        "In August 2025, we entered into a new 364-day facility. "
        "The 364-day facility of $800.0 million expires in August 2026."
    ),
}
_RATING_PASSAGE = {
    "id": "P200",
    "filing": "latest",
    "form": "10-K",
    "filed": "2026-02-26",
    "line_start": 1,
    "line_end": 1,
    "text": (
        "Moody's assigned a B2 corporate credit rating. "
        "B2 senior unsecured credit rating. B3 to notes."
    ),
}


class FinishA04RowsTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def _add_passage(self, passage):
        data = self.pipe.read_json("passages.json")
        data["passages"].append(passage)
        common.write_json(self.pipe.run / "passages.json", data)
        self.pipe.refresh_manifest()

    def _facility_rows(self):
        rows = json.loads(_AI_ROWS.read_text(encoding="utf-8"))
        row = next(
            item for item in rows["rows"]
            if item.get("kind") == "facility" and item.get("passage_id") == "P125"
        )
        row["passage_id"] = _FACILITY_PASSAGE["id"]
        row["quote"] = _FACILITY_PASSAGE["text"]
        row["name"] = "364-day facility"
        row["commitment"] = 800.0
        row["rate_text"] = None
        row["maturity_date"] = None
        return rows

    def _rating_rows(self):
        rows = json.loads(_AI_ROWS.read_text(encoding="utf-8"))
        text = _RATING_PASSAGE["text"]
        quotes = (
            "Moody's assigned a B2 corporate credit rating",
            "B2 senior unsecured credit rating",
            "B3 to notes",
        )
        grades = ("B2", "B2", "B3")
        whats = ("corporate credit", "senior unsecured credit rating", "notes")
        for quote, grade, what in zip(quotes, grades, whats):
            self.assertIn(quote, text)
            rows["rows"].append({
                "passage_id": _RATING_PASSAGE["id"],
                "kind": "rating",
                "quote": quote,
                "agency": "Moody's",
                "grade": grade,
                "what_is_rated": what,
                "date": None,
            })
        return rows

    def _covenant_rows(self):
        rows = json.loads(_AI_ROWS.read_text(encoding="utf-8"))
        row = next(
            item for item in rows["rows"]
            if item.get("kind") == "covenant" and item.get("filing") == "latest"
        )
        text = row["quote"] + " The 4.0x leverage covenant effective 2027 applies."
        passage = {
            "id": "P202",
            "filing": "latest",
            "form": "10-K",
            "filed": "2026-02-26",
            "line_start": 1,
            "line_end": 1,
            "text": text,
        }
        row["passage_id"] = passage["id"]
        row["quote"] = text
        row["name"] = "4.0x leverage covenant (2027)"
        return rows, passage

    def _prepare(self, rows, passage):
        code, out, err = self.pipe.do_fetch()
        self.assertEqual(code, 0, (out, err))
        self._add_passage(passage)
        self.pipe.copy_rows(rows=rows)
        code, out, err = self.pipe.do_check()
        self.assertEqual(code, 0, (out, err))

    def _assert_clean(self):
        ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
        review, term, review_sources, term_sources = finish.render_documents(ctx)
        self.assertEqual(audit.check(review, review_sources), [])
        self.assertEqual(audit.check(term, term_sources), [])
        return review, term

    def test_facility_name_figure_is_cited(self):
        rows = self._facility_rows()
        self._prepare(rows, _FACILITY_PASSAGE)
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertFalse((self.pipe.run / "FAILED.md").exists())
        review, term = self._assert_clean()
        kept = self.pipe.read_json("checked.json")["kept"]
        facility = next(
            item for item in kept
            if item.get("passage_id") == _FACILITY_PASSAGE["id"]
            and item.get("name") == "364-day facility"
        )
        marker = "[R" + str(facility["id"]).lstrip("R") + "]"
        review_line = next(line for line in review.splitlines() if "day facility" in line)
        term_line = next(line for line in term.splitlines() if "day facility" in line)
        self.assertIn(f"364 {marker}-day facility", review_line)
        self.assertIn(f"364 {marker}-day facility", term_line)
        self.assertRegex(review_line, re.escape("800.0") + r"[^\n]*" + re.escape(marker))
        self.assertRegex(term_line, re.escape("800.0") + r"[^\n]*" + re.escape(marker))

    def test_rating_grade_digits_are_not_figures(self):
        self._prepare(self._rating_rows(), _RATING_PASSAGE)
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertFalse((self.pipe.run / "FAILED.md").exists())
        review, term = self._assert_clean()
        self.assertRegex(review, r"- Moody's: B2 \(corporate credit")
        self.assertRegex(review, r"- Moody's: B3 \(notes")
        self.assertIn("Notes/bonds/facility ratings listed, not used: B3 (notes)", review)

    def test_planted_uncited_figure_still_fails(self):
        rows = self._facility_rows()
        self._prepare(rows, _FACILITY_PASSAGE)
        original = render_review.render

        def broken(ctx, led):
            return original(ctx, led) + "\nuncited 999.9 figure\n"

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        reason = next(
            line for line in (self.pipe.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("reason: ")
        )
        self.assertIn("citation audit failed", reason)
        self.assertIn("999.9", reason)
        self.assertIn("999.9", out)
        self.assertEqual(self.pipe.output_count(), 0)

    def test_covenant_name_figure_is_cited(self):
        rows, passage = self._covenant_rows()
        self._prepare(rows, passage)
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertFalse((self.pipe.run / "FAILED.md").exists())
        review, term = self._assert_clean()
        kept = self.pipe.read_json("checked.json")["kept"]
        row = next(
            item for item in kept
            if item.get("name") == "4.0x leverage covenant (2027)"
        )
        marker = "[R" + str(row["id"]).lstrip("R") + "]"
        cited = f"4.0x {marker} leverage covenant (2027 {marker})"
        self.assertIn(cited, review)
        self.assertIn(cited, term)
        ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
        led = finish.Ledger()
        finish.render_review.render(ctx, led)
        self.assertTrue(any(entry[0] == marker and entry[1] == "4.0" for entry in led.entries))
        self.assertTrue(any(entry[0] == marker and entry[1] == "2,027" for entry in led.entries))

    def test_word_glued_planted_figure_still_fails(self):
        rows = self._facility_rows()
        self._prepare(rows, _FACILITY_PASSAGE)
        original = render_review.render

        def broken(ctx, led):
            return original(ctx, led) + "\nX999 figure\n"

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        reason = next(
            line for line in (self.pipe.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("reason: ")
        )
        self.assertIn("citation audit failed", reason)
        self.assertIn("999", reason)
        self.assertIn("999", out)
        self.assertEqual(self.pipe.output_count(), 0)

    def test_markers_are_not_figures(self):
        self._prepare(self._rating_rows(), _RATING_PASSAGE)
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        review, term = self._assert_clean()
        rating_lines = [line for line in review.splitlines() if line.startswith("- Moody's:")]
        self.assertTrue(rating_lines)
        for line in rating_lines:
            self.assertIn("[R", line)
            self.assertEqual(audit.check(line, {}), [])
        self.assertEqual(audit.check("X999 figure", {}), ["uncited number '999'"])

    def test_removing_marker_from_real_figure_fails(self):
        rows = self._facility_rows()
        self._prepare(rows, _FACILITY_PASSAGE)
        original = render_review.render

        def broken(ctx, led):
            text = original(ctx, led)
            return re.sub(r"(800\.0)[^\n]*?(\[[^\]\n]+\])", r"\1", text, count=1)

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        reason = next(
            line for line in (self.pipe.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("reason: ")
        )
        self.assertIn("citation audit failed", reason)
        self.assertIn("review_KOP.md", reason)
        self.assertIn("800.0", reason)
        self.assertIn("800.0", out)
        self.assertEqual(self.pipe.output_count(), 0)


if __name__ == "__main__":
    unittest.main()
