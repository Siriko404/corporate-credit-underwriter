"""A final AF2: model_grade_check under Amendment 2 (a listed filer with no grade fails; only the
no-licensed-data reason passes without a grade; grade lines must match verbatim)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for p in (str(_ROOT), str(_ROOT / "skills" / "credit-review" / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from tests.acceptance import skill_test  # noqa: E402

GRADED_LINE = ("Model grades: S&P predicted BB+ as of FY2024 (licensed market data ends 2024-12-30) "
               "(notch 11, category BB) [data:model_grades.json#S&P.notch]")


def _boundary(tmp, payload):
    script = Path(tmp) / "boundary.py"
    script.write_text("import json\nprint(json.dumps(" + repr(payload) + "))\n", encoding="utf-8")
    return {"CREDIT_REVIEW_GRADE_CMD": f"{sys.executable} {script}"}


def _run(root, sec6):
    run = Path(root) / "credit-review" / "run"
    run.mkdir(parents=True)
    (run / "review_TST.md").write_text("## 6. Ratings & Model Grades\n\n" + sec6 + "\n\n## 7. Loan Pricing\n", encoding="utf-8")
    (run / "meta.json").write_text(json.dumps({"cik": "0000000001", "latest_fy_end": "2025-12-31"}), encoding="utf-8")
    (run / "facts.json").write_text(json.dumps({"fy_end": "2025-12-31", "rows": []}), encoding="utf-8")
    return Path(root)


class ModelGradeCheckTest(unittest.TestCase):
    GRADED = {"state": "graded", "grades": [{"agency": "S&P", "notch": 11, "grade": "BB+", "category": "BB"}],
              "reason": "", "lines": [GRADED_LINE]}

    def test_graded_exact_line_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _boundary(tmp, self.GRADED)
            r = skill_test.model_grade_check(_run(Path(tmp) / "p", GRADED_LINE), "TST", env=env)
            self.assertTrue(r["pass"], r)

    def test_graded_prefix_grade_fails(self):
        wrong = GRADED_LINE.replace("BB+ as of", "BB as of")
        with tempfile.TemporaryDirectory() as tmp:
            env = _boundary(tmp, self.GRADED)
            r = skill_test.model_grade_check(_run(Path(tmp) / "p", wrong), "TST", env=env)
            self.assertFalse(r["pass"], r)

    def test_no_price_passes_only_with_no_licensed_data_reason(self):
        good = {"state": "no price", "grades": [], "date": "2025-12-31",
                "reason": "no licensed market data for any fiscal year to 2024", "lines": []}
        stale = dict(good, reason="last price 2024-12-30 exceeds 14-day max gap for 2025-12-31")
        line_good = ("Model grades: not computed for FY end 2025-12-31 "
                     "(no licensed market data for any fiscal year to 2024)")
        line_stale = ("Model grades: not computed for FY end 2025-12-31 "
                      "(last price 2024-12-30 exceeds 14-day max gap for 2025-12-31)")
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "a", line_good), "TST", env=_boundary(tmp, good))
            self.assertTrue(r["pass"], r)
            self.assertTrue(r["no_licensed_data"])
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "b", line_stale), "TST", env=_boundary(tmp, stale))
            self.assertFalse(r["pass"], r)

    def test_not_graded_and_not_available_fail(self):
        ng = {"state": "not graded", "grades": [], "reason": "", "missing": ["interest_expense"],
              "lines": ["Model grades: not graded (missing: interest_expense)"]}
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "a", ng["lines"][0]), "TST", env=_boundary(tmp, ng))
            self.assertFalse(r["pass"], r)
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "b", "Model grades: not available on this device"),
                                             "TST", env={"CREDIT_REVIEW_REQUIRE_GRADE": "1"})
            self.assertFalse(r["pass"], r)


class BoundaryFilesReadableTest(unittest.TestCase):
    def test_boundary_gets_world_readable_public_files(self):
        import model_gate
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "modes.py"
            script.write_text(
                "import json, os, stat, sys\n"
                "f = sys.argv[sys.argv.index('--facts') + 1]\n"
                "ok = all(os.stat(p).st_mode & stat.S_IROTH for p in (f, os.path.dirname(f)))\n"
                "ok = ok and bool(os.stat(os.path.dirname(f)).st_mode & stat.S_IXOTH)\n"
                "print(json.dumps({'state': 'no price', 'grades': [], 'date': '2025-12-31', 'lines': [],\n"
                "                  'reason': 'readable' if ok else 'not readable'}))\n", encoding="utf-8")
            out = model_gate.grades({"fy_end": "2025-12-31", "rows": []}, {"cik": "1"},
                                    {"CREDIT_REVIEW_GRADE_CMD": f"{sys.executable} {script}"})
            self.assertIn("(readable)", out["lines"][0])


if __name__ == "__main__":
    unittest.main()
