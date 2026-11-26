"""G108 (Item 8 CROSS-MISSING): cross_agent.log saved in evidence and one retry when cross_rows.json missing."""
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


class CrossMissingTest(unittest.TestCase):
    def test_cross_read_retries_once_and_saves_log(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "proj"
            out = Path(td) / "out"
            run = common.run_dir(project)
            run.mkdir(parents=True)
            (run / "passages.md").write_text("P1 passage\n", encoding="utf-8")
            common.write_json(run / "checked.json", {"kept": []})

            calls = []

            def spawn(argv, *, cwd, env=None, timeout=None):
                calls.append(argv)
                if len(calls) == 1:
                    return {"exit": 0, "stdout": "first attempt forgot file", "stderr": ""}
                common.write_json(run / "cross_rows.json", {"rows": []})
                return {"exit": 0, "stdout": "second attempt wrote file", "stderr": ""}

            res = skill_test.cross_read(project, "TEST", "m", spawn)
            self.assertEqual(len(calls), 2)
            self.assertTrue(res["pass"], res)
            log_path = run / "cross_agent.log"
            self.assertTrue(log_path.is_file())
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("first attempt forgot file", log_text)
            self.assertIn("second attempt wrote file", log_text)

            ev = skill_test.write_evidence(out, {"input": "TEST"}, {"exit": 0, "stdout": "", "stderr": ""}, project)
            self.assertTrue((ev / "cross_agent.log").is_file())


if __name__ == "__main__":
    unittest.main()
