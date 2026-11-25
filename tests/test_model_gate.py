import contextlib
import copy
import inspect
import io
import sys
import tempfile
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import model_gate  # noqa: E402
import verdict  # noqa: E402


def cov(name="leverage", ctype="maximum", level="4.75", reported="3.30", **kw):
    row = {
        "name": name,
        "kind": "covenant",
        "type": ctype,
        "level": level,
        "reported": reported,
    }
    row.update(kw)
    return row


VERDICT_FIXTURES = [
    [{"kind": "event", "event": "payment_default", "name": "default"}],
    [cov(level="4.75", reported="4.5125")],
    [cov(level="4.75", reported="4.0375")],
    [],
    [cov(level="4.75", reported="3.325")],
]


class _FakeInfer:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def grade(self, facts, meta, model_dir, env=None):
        self.calls.append((facts, meta, model_dir, env))
        if self.error is not None:
            raise self.error
        return self.result


def _importer(infer):
    def importer(name):
        if name != "crmodel.infer":
            raise ImportError(name)
        return infer
    return importer


MODELED_RESULTS = [
    ("AAA graded", {"state": "graded", "grades": [{"agency": "S&P", "grade": "AAA"}]}),
    ("BB graded", {"state": "graded", "grades": [{"agency": "S&P", "grade": "BB"}]}),
    ("C graded", {"state": "graded", "grades": [{"agency": "S&P", "grade": "C"}]}),
    ("not used", {"state": "not used"}),
    ("not graded", {"state": "not graded", "missing": ["interest_expense"]}),
    ("not available", None),
]


class EnvPassedTest(unittest.TestCase):
    def test_env_passed(self):
        infer = _FakeInfer({"state": "not used"})
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp, "CREDIT_REVIEW_PRICE_DIR": "/x"}
            got = model_gate.grades({}, {}, env, importer=_importer(infer))
        self.assertEqual(got["state"], "not used")
        self.assertEqual(len(infer.calls), 1)
        passed_env = infer.calls[0][3]
        self.assertEqual(passed_env["CREDIT_REVIEW_PRICE_DIR"], "/x")
        self.assertIs(passed_env, env)


class NotAvailableTest(unittest.TestCase):
    def test_not_available_default(self):
        got = model_gate.grades({}, {}, {})
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])
        self.assertEqual(got["grades"], [])

    def test_missing_dir_is_not_available(self):
        env = {"CREDIT_REVIEW_MODEL_DIR": "/no/such/model/directory"}
        got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer({"state": "graded"})))
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])

    def test_import_failure_is_not_available(self):
        def bad_importer(name):
            raise ImportError("no crmodel on this device")

        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = model_gate.grades({}, {}, env, importer=bad_importer)
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])
        self.assertEqual(err.getvalue(), "")

    def test_grade_error_is_reported(self):
        infer = _FakeInfer(error=RuntimeError("boom at /secret/path with traceback"))
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = model_gate.grades({}, {}, env, importer=_importer(infer))
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])
        self.assertEqual(err.getvalue(), "model error: RuntimeError\n")
        for leaked in ("boom", "/secret", "Traceback", "no crmodel"):
            self.assertNotIn(leaked, err.getvalue())


class VerdictUnchangedTest(unittest.TestCase):
    def test_verdict_unchanged_sweep(self):
        self.assertEqual(len(inspect.signature(verdict.decide).parameters), 1)
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            for kept in VERDICT_FIXTURES:
                baseline = verdict.decide(kept)
                frozen = copy.deepcopy(kept)
                for label, result in MODELED_RESULTS:
                    with self.subTest(fixture=baseline["outcome"], model=label):
                        if result is None:
                            got = model_gate.grades({}, {}, {})
                        else:
                            got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer(result)))
                        self.assertIn(got["state"], {
                            "not available", "graded", "not graded", "not used", "no price",
                        })
                        self.assertEqual(kept, frozen)
                        self.assertEqual(verdict.decide(kept), baseline)


class GradeLinesTest(unittest.TestCase):
    def test_no_price_line(self):
        result = {"state": "no price", "date": "2025-12-31"}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer(result)))
        self.assertEqual(got["state"], "no price")
        self.assertEqual(
            got["lines"],
            ["Model grades: not computed (no licensed price data for 2025-12-31)"],
        )
        self.assertEqual(got["grades"], [])

    def test_no_price_date_falls_back_to_meta(self):
        result = {"state": "no price"}
        meta = {"period_end": "2025-06-30"}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            got = model_gate.grades({}, meta, env, importer=_importer(_FakeInfer(result)))
        self.assertEqual(got["state"], "no price")
        self.assertEqual(
            got["lines"],
            ["Model grades: not computed (no licensed price data for 2025-06-30)"],
        )

    def test_no_price_without_date_is_error(self):
        result = {"state": "no price"}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer(result)))
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])
        self.assertEqual(err.getvalue(), "model error: ValueError\n")
        self.assertNotIn("None", " ".join(got["lines"]))

    def test_not_graded_without_missing_is_error(self):
        result = {"state": "not graded", "missing": []}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer(result)))
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])
        self.assertEqual(err.getvalue(), "model error: ValueError\n")
        self.assertNotIn("not graded (missing: )", " ".join(got["lines"]))

    def test_not_graded_line(self):
        result = {"state": "not graded", "missing": ["interest_expense", "total_debt"]}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer(result)))
        self.assertEqual(got["state"], "not graded")
        self.assertEqual(
            got["lines"],
            ["Model grades: not graded (missing: interest_expense, total_debt)"],
        )

    def test_graded_lines_and_caveat(self):
        result = {
            "state": "graded",
            "grades": [{"agency": "S&P", "grade": "BB"}],
            "training_window": "2015-2019",
            "test_window": "2020-2024",
            "build_date": "2026-01-15",
            "test_scores": "0.82",
            "baselines": "logistic 0.71",
            "citation": "results_a.json#test_scores",
            "reviewed_fy": "FY2025",
            "latest_tested_year": "2024",
            "covariate_range_flag": True,
        }
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CREDIT_REVIEW_MODEL_DIR": tmp}
            got = model_gate.grades({}, {}, env, importer=_importer(_FakeInfer(result)))
        self.assertEqual(got["state"], "graded")
        self.assertEqual(got["grades"][0]["agency"], "S&P")
        self.assertEqual(got["grades"][0]["grade"], "BB")
        self.assertEqual(got["grades"][0]["notch"], 12)
        self.assertEqual(got["grades"][0]["category"], "BB")
        lines = got["lines"]
        self.assertIn("scores come from agency-rated companies; an unrated company may differ", lines)
        self.assertTrue(any("notch 12" in line and "BB" in line for line in lines))
        joined = "\n".join(lines)
        self.assertIn("2015-2019", joined)
        self.assertIn("2020-2024", joined)
        self.assertIn("2026-01-15", joined)

        score_lines = [line for line in lines if "[data:results_a.json#test_scores]" in line]
        self.assertEqual(len(score_lines), 1)
        self.assertIn("test scores 0.82", score_lines[0])
        self.assertIn("vs baselines logistic 0.71", score_lines[0])
        self.assertTrue(any(
            "review year 2025" in line and "latest tested year 2024" in line for line in lines
        ))
        self.assertTrue(any(
            "covariate outside rated training 1st-99th percentiles" in line for line in lines
        ))


if __name__ == "__main__":
    unittest.main()
