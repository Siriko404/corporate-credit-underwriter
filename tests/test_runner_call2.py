"""G205 (Items 3, 4, 5, 6b, 7, 8, 9, 10, 11): skill_test runner fixes and controls."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402


class RunnerCall2Test(unittest.TestCase):
    def test_item3_cross_definition_excludes_unleveled_and_reports_set_aside(self):
        # Negative covenants without numeric levels are excluded from both sides
        kept = [{"kind": "covenant", "name": "Liquidity", "level": None, "filing": "latest"}]
        cross = [
            {"kind": "covenant", "name": "Additional debt", "level": None, "filing": "latest"},
            {"kind": "covenant", "name": "Liens", "level": None, "filing": "latest"},
            {"kind": "covenant", "name": "Liquidity", "level": None, "filing": "latest"},
        ]
        res = skill_test.cross_compare(kept, cross)
        self.assertTrue(res["pass"], res)

        # Cross row matching a CHECK set-aside candidate is reported with its reason
        kept2 = [{"kind": "covenant", "name": "Senior debt to EBITDA", "level": 2.5, "filing": "latest"}]
        set_aside = [{
            "kind": "covenant",
            "passage_id": "P10",
            "quote": "maintain a fixed charge coverage ratio of not less than 1.2 to 1.0",
            "reason": "covenant type does not match quote wording",
        }]
        cross2 = [
            {"kind": "covenant", "name": "Senior debt to EBITDA", "level": 2.5, "filing": "latest"},
            {
                "kind": "covenant",
                "passage_id": "P10",
                "name": "Fixed charge coverage ratio",
                "level": 1.2,
                "quote": "maintain a fixed charge coverage ratio of not less than 1.2 to 1.0",
                "filing": "latest",
            },
        ]
        res2 = skill_test.cross_compare(kept2, cross2, set_aside=set_aside)
        self.assertTrue(res2["pass"], res2)
        self.assertEqual(len(res2["set_aside_matches"]), 1)
        self.assertEqual(res2["set_aside_matches"][0]["reason"], "covenant type does not match quote wording")

        # Control: real disagreement (unexplained extra covenant with level) STILL fails
        res3 = skill_test.cross_compare(kept2, cross2, set_aside=[])
        self.assertFalse(res3["pass"], res3)

    def test_item4_cross_isolation_fresh_project_and_permissions(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "proj"
            run = common.run_dir(project)
            run.mkdir(parents=True)
            (run / "passages.md").write_text("P1 passage\n", encoding="utf-8")
            common.write_json(run / "rows.json", {"rows": [{"secret": 1}]})
            common.write_json(run / "checked.json", {"kept": [], "set_aside": []})

            seen = {}

            def spawn(argv, *, cwd, env=None, timeout=None):
                seen["cwd"] = Path(cwd)
                seen["env"] = dict(env or {})
                iso_run = common.run_dir(Path(cwd))
                seen["files"] = sorted(p.name for p in iso_run.iterdir())
                common.write_json(iso_run / "cross_rows.json", {"rows": []})
                return {"exit": 0, "stdout": "ok", "stderr": ""}

            res = skill_test.cross_read(project, "TEST", "m", spawn)
            self.assertTrue(res["pass"], res)
            self.assertNotEqual(seen["cwd"].resolve(), project.resolve())
            self.assertEqual(seen["files"], ["passages.md"])
            perm = json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])["permission"]
            self.assertEqual(perm["external_directory"], "deny")
            self.assertEqual(perm["bash"]["*"], "deny")

    def test_item5_transient_retry_and_no_retry_on_real_skill_failure(self):
        calls = []
        sleeps = []

        def spawn_transient(argv, *, cwd, env=None, timeout=None):
            calls.append(Path(cwd))
            return {"exit": 1, "stdout": "Error: The inference service is overloaded. Please try again later.\n", "stderr": ""}

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            res = skill_test.run_input(
                {"kind": "in_scope", "input": "ADTN"}, model="m", cross_model="c",
                spawn=spawn_transient, install_fn=lambda *a, **k: 0, out=out,
                max_retries=3, backoff=(1.0, 2.0), sleep=sleeps.append,
            )
            self.assertEqual(len(calls), 3)
            self.assertEqual(len(set(calls)), 3, "each retry must use a fresh project")
            self.assertEqual(sleeps, [1.0, 2.0])
            self.assertEqual(res["failure_class"], "provider_transient")
            self.assertTrue((out / "runs" / "ADTN" / "attempt_1.log").is_file())
            self.assertTrue((out / "runs" / "ADTN" / "attempt_3.log").is_file())

        # Control: real skill failure (FAILED.md exists) is NOT retried and NOT labeled agent_error (Item 10)
        calls2 = []

        def spawn_real_fail(argv, *, cwd, env=None, timeout=None):
            calls2.append(cwd)
            run = common.run_dir(Path(cwd))
            run.mkdir(parents=True, exist_ok=True)
            (run / "FAILED.md").write_text("step: finish\nreason: citation audit failed: 14 figure(s)\n", encoding="utf-8")
            return {"exit": 0, "stdout": "Error: The inference service is overloaded.\n", "stderr": ""}

        res2 = skill_test.run_input(
            {"kind": "in_scope", "input": "DPZ"}, model="m", cross_model="c",
            spawn=spawn_real_fail, install_fn=lambda *a, **k: 0,
            max_retries=3, backoff=(1.0, 2.0), sleep=lambda _: None,
        )
        self.assertEqual(len(calls2), 1)
        self.assertEqual(res2["failure_class"], "finish_exit")

    def test_item6b_no_rows_failure_class(self):
        def spawn_no_rows(argv, *, cwd, env=None, timeout=None):
            run = common.run_dir(Path(cwd))
            run.mkdir(parents=True, exist_ok=True)
            (run / "passages.md").write_text("P1 test\n", encoding="utf-8")
            return {"exit": 0, "stdout": "exited without writing rows.json\n", "stderr": ""}

        res = skill_test.run_input(
            {"kind": "in_scope", "input": "TENB"}, model="m", cross_model="c",
            spawn=spawn_no_rows, install_fn=lambda *a, **k: 0,
        )
        self.assertFalse(res["pass"])
        self.assertEqual(res["failure_class"], "no_rows")

    def test_item7_draw_file_sha256_and_merge_rejects_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            draw1 = root / "draw1.json"
            draw1.write_text(json.dumps({"seed": 1, "firms": [{"ticker": "AAA", "cik": "1"}, {"ticker": "BBB", "cik": "2"}]}), encoding="utf-8")
            sha1 = hashlib.sha256(draw1.read_bytes()).hexdigest()

            def fake_runner(case, **kw):
                return {"input": case["input"], "kind": case["kind"], "pass": True, "exit": 0, "failure_class": "ok"}

            def fail_fetch(*a, **k):
                raise AssertionError("SEC fetch must not be called with --draw-file")

            sh1, sh2 = root / "sh1", root / "sh2"
            rc1 = skill_test.main(["--draw-file", str(draw1), "--shard", "1/2", "--out", str(sh1)], fetch=fail_fetch, runner=fake_runner, warmup=False)
            rc2 = skill_test.main(["--draw-file", str(draw1), "--shard", "2/2", "--out", str(sh2)], fetch=fail_fetch, runner=fake_runner, warmup=False)
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            r1 = json.loads((sh1 / "results.json").read_text(encoding="utf-8"))
            self.assertTrue(all(row.get("draw_sha256") == sha1 for row in r1))

            # Item 9: shard summary uses shard's own junk denominator, not hardcoded 5
            s1_txt = (sh1 / "summary.md").read_text(encoding="utf-8")
            s2_txt = (sh2 / "summary.md").read_text(encoding="utf-8")
            self.assertIn("junk pass 3/3", s1_txt)
            self.assertIn("junk pass 2/2", s2_txt)
            # Item 8: pre-revenue INAB counted separately in summary
            self.assertIn("pre-revenue pass", s1_txt + s2_txt)

            # Merge matching shards succeeds
            merged_dir = root / "merged"
            rc_m = skill_test.main(["--merge", str(sh1), str(sh2), "--out", str(merged_dir)])
            self.assertEqual(rc_m, 0)

            # Merge mismatched draws fails
            draw2 = root / "draw2.json"
            draw2.write_text(json.dumps({"seed": 2, "firms": [{"ticker": "CCC", "cik": "3"}]}), encoding="utf-8")
            sh_bad = root / "sh_bad"
            skill_test.main(["--draw-file", str(draw2), "--out", str(sh_bad)], fetch=fail_fetch, runner=fake_runner, warmup=False)
            rc_bad = skill_test.main(["--merge", str(sh1), str(sh_bad), "--out", str(root / "bad_merge")])
            self.assertNotEqual(rc_bad, 0)

    def test_item8_inab_out_of_scope_present(self):
        extra = skill_test.load_out_of_scope()
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0]["input"], "INAB")
        self.assertEqual(extra[0]["exit"], 2)
        self.assertEqual(extra[0]["review_files"], 0)
        # Original 5 junk inputs unchanged
        self.assertEqual(len(skill_test.load_junk()), 5)


if __name__ == "__main__":
    unittest.main()
