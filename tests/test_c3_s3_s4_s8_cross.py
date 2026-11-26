import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import check
from tests.acceptance import skill_test


class C3S3S4S8CrossTest(unittest.TestCase):
    def test_parenthetical_agreement_qualifier_matches_in_cross_compare(self):
        kept = [{
            "kind": "covenant",
            "name": "Consolidated Total Net Leverage Ratio (2026 Credit Agreement)",
            "level": 2.5,
            "type": "maximum",
            "filing": "latest",
            "quote": "maintain a Consolidated Total Net Leverage Ratio of no greater than 2.50:1.00",
        }]
        cross = [{
            "kind": "covenant",
            "name": "Consolidated Total Net Leverage Ratio",
            "level": 2.5,
            "type": "maximum",
            "filing": "latest",
            "quote": "maintain a Consolidated Total Net Leverage Ratio of no greater than 2.50:1.00",
        }]
        res = skill_test.cross_compare(kept, cross)
        self.assertTrue(res["pass"])
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["extra"], [])

        # Control: real miss still fails
        res_miss = skill_test.cross_compare(kept, [])
        self.assertFalse(res_miss["pass"])
        self.assertEqual(len(res_miss["missing"]), 1)

    def test_prenominal_limit_passes_adjacency(self):
        row = {
            "kind": "covenant",
            "name": "minimum liquidity covenant",
            "type": "minimum",
            "level": 10.0,
            "reported": 35.0,
            "unit": "millions",
            "quote": "a $25.0 million revolving credit facility with a $10.0 million minimum liquidity covenant; total liquidity was $35.0 million.",
        }
        self.assertIsNone(check._adjacency(row, row["quote"]))

    def test_level_less_covenant_with_numeric_level_in_quote_rejected(self):
        row = {
            "kind": "covenant",
            "name": "maximum leverage ratio",
            "type": "maximum",
            "level": None,
            "reported": None,
            "unit": "ratio",
            "quote": "maintain a maximum leverage ratio of not more than 3.50 to 1.00.",
        }
        self.assertEqual(check._adjacency(row, row["quote"]), check.LEVEL_IN_QUOTE)

        # Truly level-less quote still passes
        row_ok = {
            "kind": "covenant",
            "name": "maximum leverage ratio",
            "type": "maximum",
            "level": None,
            "reported": None,
            "unit": "ratio",
            "quote": "The Credit Agreement has a financial covenant for maximum leverage ratio.",
        }
        self.assertIsNone(check._adjacency(row_ok, row_ok["quote"]))

    def test_cross_read_prompt_covers_all_current_covenants_and_skips_repaid(self):
        prompt = skill_test.cross_read_prompt("TEST")
        self.assertIn("EVERY current covenant with numeric level", prompt)
        self.assertIn("repaid/terminated", prompt)

    def test_cross_read_isolation_and_summary_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            run = project / "credit-review" / "run"
            run.mkdir(parents=True)
            (run / "passages.md").write_text("P1 | latest | 10-K | lines 1-1\ntext\n", encoding="utf-8")
            (run / "rows.json").write_text('{"rows": [{"secret": 1}]}', encoding="utf-8")
            (run / "checked.json").write_text('{"kept": [], "set_aside": []}', encoding="utf-8")

            seen_files = {}
            def fake_spawn(argv, cwd, env, timeout):
                seen_files["rows_exists"] = (Path(cwd) / "credit-review" / "run" / "rows.json").exists()
                seen_files["checked_exists"] = (Path(cwd) / "credit-review" / "run" / "checked.json").exists()
                seen_files["passages_exists"] = (Path(cwd) / "credit-review" / "run" / "passages.md").exists()
                cfg = json.loads((Path(cwd) / "opencode.json").read_text(encoding="utf-8"))
                seen_files["perm"] = cfg.get("permission", {})
                (Path(cwd) / "credit-review" / "run" / "cross_rows.json").write_text('{"rows": []}', encoding="utf-8")
                return {"exit": 0, "stdout": "ok", "stderr": ""}

            res = skill_test.cross_read(project, "TEST", "m1", fake_spawn)
            self.assertTrue(res["pass"])
            self.assertTrue(seen_files["passages_exists"])
            self.assertFalse(seen_files["rows_exists"])
            self.assertFalse(seen_files["checked_exists"])
            self.assertEqual(seen_files["perm"].get("webfetch"), "deny")
            self.assertEqual(seen_files["perm"].get("websearch"), "deny")

        text = skill_test.summary_text(
            [{"input": "A", "kind": "in_scope", "pass": True,
              "checks": {"cross_read": {"kept": [("lev", "3")], "uncompared_kept": [{"name": "liq"}]}}}],
            1, junk_n=0, model="m-agent", cross_model="m-cross",
        )
        self.assertIn("models: agent=m-agent; cross_read=m-cross", text)
        self.assertIn("covenants: compared=1; uncompared=1", text)


if __name__ == "__main__":
    unittest.main()
