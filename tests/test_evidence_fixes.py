"""G110 (Item 10 EVIDENCE): FETCH exit code recorded for junk inputs and stale FAILED.md removed on FINISH pass."""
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
from tests import _pipe  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402


class EvidenceFixesTest(unittest.TestCase):
    def test_junk_records_fetch_exit_2(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td) / "proj"
            out = Path(td) / "out"
            run = common.run_dir(project)
            run.mkdir(parents=True)
            log = "No SEC filer matches ZZZZQX.\n"
            res = skill_test.junk_result(
                {"input": "ZZZZQX", "kind": "unknown", "review_files": 0},
                exit_code=0, run=run, log=log,
            )
            self.assertTrue(res["pass"])
            self.assertEqual(res["fetch_exit"], 2)
            ev = skill_test.write_evidence(out, {"input": "ZZZZQX"}, {"exit": 0, "stdout": log, "stderr": ""}, project)
            self.assertEqual((ev / "fetch_exit_code.txt").read_text(encoding="utf-8").strip(), "2")

    def test_finish_removes_stale_failed_md_on_success(self):
        with _pipe.Pipeline() as pipe:
            code, out, err = pipe.do_fetch()
            self.assertEqual(code, 0, (out, err))
            pipe.copy_rows()
            self.assertEqual(pipe.do_check()[0], 0)
            stale = pipe.run / "FAILED.md"
            stale.write_text("step: finish\nreason: old failure\n", encoding="utf-8")
            code, out, err = pipe.do_finish()
            self.assertEqual(code, 0, (out, err))
            self.assertFalse(stale.exists())


if __name__ == "__main__":
    unittest.main()
