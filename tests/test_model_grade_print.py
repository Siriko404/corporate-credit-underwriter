"""R2c: the skill prints a fitted-model grade in Section 6 and prices from it."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common
import finish
import model_gate
import render_review
from tests import _pipe

try:
    import joblib  # noqa: F401
    import numpy  # noqa: F401
    import sklearn  # noqa: F401
    HAVE_MODEL = True
except ImportError:
    HAVE_MODEL = False


def section(text: str, heading: str) -> list[str]:
    part = text.split(heading, 1)
    if len(part) != 2:
        return []
    return part[1].split("\n## ", 1)[0].splitlines()


def install_facts(pipe, facts, meta):
    old = pipe.read_json("meta.json")
    meta = dict(meta)
    for key in ("ticker", "name", "as_of", "latest_filed", "latest_accn"):
        if key in old:
            meta[key] = old[key]
    common.write_json(pipe.run / "facts.json", facts)
    common.write_json(pipe.run / "meta.json", meta)
    pipe.refresh_manifest()


class NoModelDeviceTest(unittest.TestCase):
    def test_gate_text_unchanged(self):
        got = model_gate.grades({}, {}, {})
        self.assertEqual(got["state"], "not available")
        self.assertEqual(got["lines"], ["Model grades: not available on this device"])
        self.assertEqual(got["grades"], [])

    def test_review_section_six_unchanged(self):
        with _pipe.Pipeline() as pipe:
            code, out, err = pipe.full()
            self.assertEqual(code, 0, (out, err))
            review = (pipe.run / "review_KOP.md").read_text(encoding="utf-8")
            lines = section(review, "## 6. Ratings & Model Grades")
            self.assertIn("Model grades: not available on this device", lines)
            self.assertIn("Model grades: not available on this device", out)


@unittest.skipUnless(HAVE_MODEL, "model deps absent")
class ModelDirCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.model.test_missing_inputs import _model_dir
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.model_dir = _model_dir(Path(cls.tmp.name))

    def _facts(self, omit=()):
        from tests.model.test_missing_inputs import _facts
        return _facts(omit=omit)

    def _meta(self):
        from tests.model.test_missing_inputs import _meta
        return _meta()


class MissingInputPrintTest(ModelDirCase):
    def test_not_graded_text_printed(self):
        facts, meta = self._facts(omit=("interest_expense",)), self._meta()
        env = {"CREDIT_REVIEW_MODEL_DIR": str(self.model_dir)}
        got = model_gate.grades(facts, meta, env)
        self.assertEqual(got["state"], "not graded")
        self.assertEqual(
            got["lines"],
            ["Model grades: not graded (missing: interest_expense)"],
        )
        self.assertEqual(got["grades"], [])

        with _pipe.Pipeline() as pipe:
            code, out, err = pipe.do_fetch()
            self.assertEqual(code, 0, (out, err))
            pipe.copy_rows()
            self.assertEqual(pipe.do_check()[0], 0)
            install_facts(pipe, facts, meta)
            code, out, err = pipe.do_finish(env=env)
            self.assertEqual(code, 0, (out, err))
            review = (pipe.run / "review_KOP.md").read_text(encoding="utf-8")
            lines = section(review, "## 6. Ratings & Model Grades")
            self.assertIn(
                "Model grades: not graded (missing: interest_expense)", lines
            )
            self.assertIn(
                "Model grades: not graded (missing: interest_expense)", out
            )
            pricing = section(review, "## 7. Loan Pricing & Whole-Client Return")
            self.assertIn("not computed (no grade)", pricing)
            self.assertFalse(any(line.startswith("- grade:") for line in pricing))


class GradedPrintTest(ModelDirCase):
    def _finish(self, mutate=None):
        facts, meta = self._facts(), self._meta()
        env = {"CREDIT_REVIEW_MODEL_DIR": str(self.model_dir)}
        pipe = _pipe.Pipeline()
        self.addCleanup(pipe.close)
        code, out, err = pipe.do_fetch()
        self.assertEqual(code, 0, (out, err))
        pipe.copy_rows()
        self.assertEqual(pipe.do_check()[0], 0)
        install_facts(pipe, facts, meta)
        if mutate is None:
            return pipe, env, pipe.do_finish(env=env)
        original = render_review._model_lines

        def broken(ctx):
            lines = list(original(ctx))
            mutate(lines)
            return lines

        with patch.object(render_review, "_model_lines", side_effect=broken):
            return pipe, env, pipe.do_finish(env=env)

    def test_grade_printed_and_priced(self):
        facts, meta = self._facts(), self._meta()
        env = {"CREDIT_REVIEW_MODEL_DIR": str(self.model_dir)}
        got = model_gate.grades(facts, meta, env)
        self.assertEqual(got["state"], "graded", got)
        self.assertEqual(got["grades"][0]["agency"], "S&P")
        grade = got["grades"][0]["grade"]
        self.assertTrue(grade)

        pipe, env, (code, out, err) = self._finish()
        self.assertEqual(code, 0, (out, err))

        review = (pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        model_lines = section(review, "## 6. Ratings & Model Grades")
        predicted = [line for line in model_lines if "S&P predicted" in line]
        self.assertEqual(len(predicted), 1, model_lines)
        self.assertIn("Model grades: S&P predicted", predicted[0])
        self.assertIn(grade, predicted[0])
        self.assertIn("[model grade]", predicted[0])
        self.assertNotIn("[data:model_grades.json", predicted[0])

        pricing = section(review, "## 7. Loan Pricing & Whole-Client Return")
        grade_lines = [line for line in pricing if line.startswith("- grade:")]
        self.assertEqual(grade_lines, [f"- grade: {grade} [model grade]"])

        self.assertIn("Model grades:", out)
        printed = [line for line in out.splitlines() if "S&P predicted" in line]
        self.assertEqual(len(printed), 1, out)
        self.assertIn("[model grade]", printed[0])

        ctx = finish.build_context(pipe.project, {}, env, pipe.now)
        self.assertEqual(ctx["pricing"]["grade"], grade)
        self.assertIn("model grade", str(ctx["pricing"]["grade_label"]))

    def test_one_figure_missing_its_label_fails(self):
        def drop(lines):
            for index, line in enumerate(lines):
                if line.startswith("Model grades: S&P notch exact accuracy"):
                    lines[index] = line.replace(" [model grade]", "", 1)
                    return
            self.fail("model score line not found")

        pipe, _env, (code, out, _err) = self._finish(drop)
        self.assertEqual(code, 1, out)
        self.assertIn("citation audit failed", out)
        self.assertIn("0.75", out)
        self.assertFalse((pipe.run / "review_KOP.md").exists())

    def test_unrelated_uncited_number_on_model_line_fails(self):
        def add(lines):
            for index, line in enumerate(lines):
                if "S&P predicted" in line:
                    lines[index] = line + " extra 999"
                    return
            self.fail("model grade line not found")

        pipe, _env, (code, out, _err) = self._finish(add)
        self.assertEqual(code, 1, out)
        self.assertIn("999", out)
        self.assertFalse((pipe.run / "review_KOP.md").exists())


if __name__ == "__main__":
    unittest.main()
