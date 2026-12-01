"""A803: Passage exhibit/duplicate bloat pruning and fail-fast API usage-limit detection."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import passages  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402

_META = {
    "latest_accn": "0000000001-26-000001",
    "latest_filed": "2026-03-01",
}


class A803PassageAndQuotaResilienceTest(unittest.TestCase):
    def test_exhibit_index_table_pruned_while_debt_table_kept(self):
        exhibit_html = (
            "<html><body>"
            "<table>"
            "<tr><th>Exhibit No.</th><th>Exhibit</th><th>Incorporation by Reference</th></tr>"
            "<tr><td>10.1</td><td>Amendment No. 2 to Credit Agreement</td><td>Form 8-K</td></tr>"
            "</table>"
            "<table>"
            "<tr><th>Facility</th><th>Maturity</th><th>Commitment</th></tr>"
            "<tr><td>Revolving Credit Facility</td><td>2029</td><td>$500 million</td></tr>"
            "</table>"
            "</body></html>"
        )
        res = passages.cut([exhibit_html], None, _META)
        self.assertIn("[OMITTED: exhibit index table]", res["md"])
        self.assertIn("Revolving Credit Facility", res["md"])
        self.assertNotIn("Exhibit No.", res["md"])
        self.assertNotIn("Amendment No. 2 to Credit Agreement", res["md"])

    def test_duplicate_boilerplate_blocks_deduplicated(self):
        dup_html = (
            "<html><body>"
            "<p>The company must maintain a maximum leverage ratio of 3.50 to 1.00.</p>"
            "<p>The company must maintain a maximum leverage ratio of 3.50 to 1.00.</p>"
            "<p>The company must maintain a minimum interest coverage ratio of 2.50 to 1.00.</p>"
            "</body></html>"
        )
        res = passages.cut([dup_html], None, _META)
        self.assertEqual(len(res["json"]["passages"]), 2)
        self.assertIn("3.50", res["md"])
        self.assertIn("2.50", res["md"])

    def test_usage_limit_detection(self):
        for msg in (
            "Error: You have exceeded your current quota",
            "API usage limit reached for this billing period",
            "billing hard limit has been reached",
            "credit balance is too low to access the API",
            "insufficient_quota: upgrade plan",
        ):
            with self.subTest(msg=msg):
                self.assertTrue(skill_test.is_usage_limit_error(msg))
        self.assertFalse(skill_test.is_usage_limit_error("Step 4 FINISH completed cleanly."))

    def test_watchdog_kills_immediately_on_usage_limit(self):
        t0 = time.monotonic()
        res = skill_test._spawn_with_watchdog(
            [
                sys.executable, "-c",
                "import sys, time; sys.stderr.write('Error: API usage limit reached\\n'); sys.stderr.flush(); time.sleep(10)",
            ],
            cwd=None, env=None, timeout=15, stall_timeout=10,
        )
        elapsed = time.monotonic() - t0
        self.assertTrue(res["usage_limit"])
        self.assertEqual(res["exit"], -2)
        self.assertLess(elapsed, 4.0)

    def test_run_input_fails_fast_without_retry_on_usage_limit(self):
        calls = []

        def fake_spawn(argv, *, cwd, env=None, timeout=60):
            calls.append(argv)
            return {"exit": 1, "stdout": "", "stderr": "Error: quota exceeded for this account"}

        def fake_install(argv, home, env):
            return 0

        res = skill_test.run_input(
            {"input": "SYNTH", "kind": "in_scope"},
            model="test-model",
            cross_model="cross-model",
            spawn=fake_spawn,
            install_fn=fake_install,
            max_retries=3,
            backoff=(0.0, 0.0),
        )
        self.assertEqual(len(calls), 1)
        self.assertFalse(res["pass"])
        self.assertEqual(res["failure_class"], "usage_limit")
        self.assertEqual(res["attempts"], 1)

    def test_cross_read_fails_fast_without_retry_on_usage_limit(self):
        calls = []

        def fake_spawn(argv, *, cwd, env=None, timeout=60):
            calls.append(argv)
            return {"exit": 1, "stdout": "", "stderr": "billing hard limit reached"}

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            run = project / "credit-review" / "run"
            run.mkdir(parents=True)
            (run / "passages.md").write_text("P1 | latest | 10-K A1 filed 2026-03-01 | lines 1-2\nCovenant text.\n", encoding="utf-8")
            (run / "checked.json").write_text(json.dumps({"kept": [], "set_aside": []}), encoding="utf-8")
            res = skill_test.cross_read(project, "SYNTH", "cross-model", fake_spawn)
        self.assertEqual(len(calls), 1)
        self.assertFalse(res["pass"])
        self.assertEqual(res["reason"], "usage_limit")

    def test_main_aborts_remaining_cases_after_usage_limit(self):
        executed = []

        def fake_runner(case, **kwargs):
            executed.append(case["input"])
            return {
                "input": case["input"],
                "kind": case["kind"],
                "exit": -2,
                "pass": False,
                "failure_class": "usage_limit",
            }

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            draw_path = t / "draw.json"
            draw_path.write_text(json.dumps({
                "seed": 1,
                "n": 3,
                "firms": [
                    {"ticker": "AAA", "cik": 1, "name": "A"},
                    {"ticker": "BBB", "cik": 2, "name": "B"},
                    {"ticker": "CCC", "cik": 3, "name": "C"},
                ],
            }), encoding="utf-8")
            out_dir = t / "out"
            rc = skill_test.main(
                ["--draw-file", str(draw_path), "--out", str(out_dir), "--parallel", "1", "--no-warmup"],
                runner=fake_runner,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(executed, ["AAA"])
            results = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
            self.assertTrue(all(r["failure_class"] == "usage_limit" for r in results))


if __name__ == "__main__":
    unittest.main()
