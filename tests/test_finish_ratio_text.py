import json
import re
import sys
import unittest
from decimal import Decimal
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
_COV_TEXT = (
    "At December 31, 2025, the interest coverage ratio was 1.53 to 1. "
    "This was above the 1.15 to 1 minimum ratio."
)
_FAC_TEXT = "The $800.0 million 3.50x revolving facility matures in 2030."


class FinishRatioTextTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def _add_passage(self, passage):
        data = self.pipe.read_json("passages.json")
        data["passages"].append(passage)
        common.write_json(self.pipe.run / "passages.json", data)
        self.pipe.refresh_manifest()

    def _passage(self, pid, text):
        return {
            "id": pid,
            "filing": "latest",
            "form": "10-K",
            "filed": "2026-02-26",
            "line_start": 1,
            "line_end": 1,
            "text": text,
        }

    def _rows_and_passages(self):
        rows = json.loads(_AI_ROWS.read_text(encoding="utf-8"))
        cov = next(
            item for item in rows["rows"]
            if item.get("kind") == "covenant" and item.get("filing") == "latest"
        )
        cov_passage = self._passage("P300", _COV_TEXT)
        cov["passage_id"] = cov_passage["id"]
        cov["quote"] = _COV_TEXT
        cov["name"] = "interest coverage covenant"
        cov["type"] = "minimum"
        cov["level"] = None
        cov["reported"] = 1.53
        cov["not_reported_reason"] = "This was above the 1.15 to 1 minimum ratio"

        fac = next(
            item for item in rows["rows"]
            if item.get("kind") == "facility" and item.get("passage_id") == "P125"
        )
        fac_passage = self._passage("P301", _FAC_TEXT)
        fac["passage_id"] = fac_passage["id"]
        fac["quote"] = _FAC_TEXT
        fac["name"] = "3.50x revolving facility"
        fac["commitment"] = 800.0
        fac["rate_text"] = None
        fac["maturity_date"] = None
        return rows, cov_passage, fac_passage

    def _prepare(self, rows, passages):
        code, out, err = self.pipe.do_fetch()
        self.assertEqual(code, 0, (out, err))
        for passage in passages:
            self._add_passage(passage)
        self.pipe.copy_rows(rows=rows)
        code, out, err = self.pipe.do_check()
        self.assertEqual(code, 0, (out, err))

    def _markers(self):
        kept = self.pipe.read_json("checked.json")["kept"]
        cov = next(item for item in kept if item.get("passage_id") == "P300")
        fac = next(item for item in kept if item.get("passage_id") == "P301")
        return (
            "[R" + str(cov["id"]).lstrip("R") + "]",
            "[R" + str(fac["id"]).lstrip("R") + "]",
        )

    def test_ratio_text_is_cited_verbatim(self):
        rows, cov_passage, fac_passage = self._rows_and_passages()
        self._prepare(rows, (cov_passage, fac_passage))
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertFalse((self.pipe.run / "FAILED.md").exists())
        cov_marker, fac_marker = self._markers()

        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        term = (self.pipe.run / "termsheet_KOP.md").read_text(encoding="utf-8")
        for text in (review, term):
            self.assertIn("1.15 to 1", text)
            self.assertIn("3.50x", text)
            self.assertIn(f"1.15 to 1 {cov_marker}", text)
            self.assertIn(f"3.50x {fac_marker}", text)
            self.assertNotIn(f"1.15 {cov_marker} to 1", text)
            self.assertNotIn(f"3.50 {fac_marker}x", text)

        ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
        clean_review, clean_term, review_sources, term_sources = finish.render_documents(ctx)
        self.assertEqual(audit.check(clean_review, review_sources), [])
        self.assertEqual(audit.check(clean_term, term_sources), [])

    def test_ratio_text_one_ledger_entry_per_occurrence(self):
        rows, cov_passage, fac_passage = self._rows_and_passages()
        self._prepare(rows, (cov_passage, fac_passage))
        cov_marker, fac_marker = self._markers()
        ctx = finish.build_context(self.pipe.project, {}, self.pipe.env, self.pipe.now)
        led = finish.Ledger()
        finish.render_review.render(ctx, led)
        ratios = [entry for entry in led.entries if entry[0] == cov_marker and entry[1] == "1.15"]
        self.assertTrue(ratios)
        self.assertTrue(all(entry[2] == Decimal("1.15") for entry in ratios))
        self.assertFalse(any(entry[0] == cov_marker and entry[1] == "1" for entry in led.entries))
        self.assertTrue(any(entry[0] == fac_marker and entry[1] == "3.50" for entry in led.entries))

    def test_uncited_ratio_still_fails(self):
        rows, cov_passage, fac_passage = self._rows_and_passages()
        self._prepare(rows, (cov_passage, fac_passage))
        original = render_review.render

        def broken(ctx, led):
            text = original(ctx, led)
            return re.sub(r"(1\.15 to 1)\s*\[[^\]\n]+\]", r"\1", text, count=1)

        with patch.object(finish.render_review, "render", side_effect=broken):
            code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 1, (out, err))
        reason = next(
            line for line in (self.pipe.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("reason: ")
        )
        self.assertIn("citation audit failed", reason)
        self.assertIn("1.15 to 1", reason)
        self.assertIn("1.15 to 1", out)
        self.assertEqual(self.pipe.output_count(), 0)


if __name__ == "__main__":
    unittest.main()
