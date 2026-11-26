"""G302 (Items 1 CROSS-SCHEMA & 2 OFFLINE-FLAG): isolated cross-read skill/schema, web deny, invalid-row rejection, and FETCH-stop failure class."""
from __future__ import annotations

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


class CrossSchemaAndOfflineTest(unittest.TestCase):
    def test_cross_read_gets_skill_and_schema_while_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "proj"
            run = common.run_dir(project)
            run.mkdir(parents=True)
            (run / "passages.md").write_text("P1 sample passage\n", encoding="utf-8")
            common.write_json(run / "rows.json", {"rows": []})
            common.write_json(run / "checked.json", {"kept": []})

            seen = {}

            def spawn(argv, *, cwd, env=None, timeout=None):
                cdir = Path(cwd)
                seen["skill_md"] = (cdir / ".agents" / "skills" / "credit-review" / "SKILL.md").is_file()
                seen["passages"] = (cdir / "credit-review" / "run" / "passages.md").is_file()
                seen["rows_json"] = (cdir / "credit-review" / "run" / "rows.json").exists()
                seen["checked_json"] = (cdir / "credit-review" / "run" / "checked.json").exists()
                seen["tools_dir"] = (cdir / ".agents" / "skills" / "credit-review" / "tools").exists()
                seen["prompt"] = argv[-1]
                common.write_json(cdir / "credit-review" / "run" / "cross_rows.json", {"rows": []})
                return {"exit": 0, "stdout": "", "stderr": ""}

            res = skill_test.cross_read(project, "TEST", "m", spawn)
            self.assertTrue(res["pass"], res)
            self.assertTrue(seen["skill_md"])
            self.assertTrue(seen["passages"])
            self.assertFalse(seen["rows_json"])
            self.assertFalse(seen["checked_json"])
            self.assertFalse(seen["tools_dir"])
            self.assertIn('"kind":"covenant"', seen["prompt"])
            self.assertIn('"filing":"latest"|"prior"', seen["prompt"])

    def test_both_permission_configs_deny_webfetch_and_websearch(self):
        for cross_only in (False, True):
            cfg = skill_test.opencode_permission_config(cross_only=cross_only)
            perm = cfg["permission"]
            self.assertEqual(perm.get("webfetch"), "deny")
            self.assertEqual(perm.get("websearch"), "deny")

    def test_invalid_cross_row_fails_with_schema_reason_even_when_kept_empty(self):
        bad_cross = [{
            "passage_id": "P14",
            "version": "latest",
            "covenant_type": "financial maintenance",
            "covenant": "maximum leverage ratio",
            "level": "debt must be less than or equal to 3.75 times EBITDA",
        }]
        res = skill_test.cross_compare([], bad_cross)
        self.assertFalse(res["pass"])
        self.assertIn("invalid cross row schema", res["reason"])
        self.assertEqual(len(res["invalid_rows"]), 1)

    def test_skill_md_forbids_adding_offline_flag(self):
        text = (_ROOT / "skills" / "credit-review" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Pass only flags in user input; never add `--offline` or `--as-of`.", text)

    def test_in_scope_fetch_stop_gets_fetch_exit_failure_class(self):
        def fake_install(argv, home, env):
            return 0

        def fake_spawn(argv, *, cwd, env=None, timeout=None):
            return {
                "exit": 0,
                "stdout": "UTZ is not cached for offline use (available: CAT, KOP, KSS). Rerun without `--offline`.\n",
                "stderr": "",
            }

        res = skill_test.run_input(
            {"input": "UTZ", "kind": "in_scope"},
            model="m", cross_model="cm", spawn=fake_spawn, install_fn=fake_install,
        )
        self.assertFalse(res["pass"])
        self.assertEqual(res["fetch_exit"], 2)
        self.assertEqual(res["failure_class"], "fetch_exit_2")


if __name__ == "__main__":
    unittest.main()
