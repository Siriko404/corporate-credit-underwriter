"""G116 (Item 16 MODEL-GRADE): FINISH prints a model grade line end-to-end offline with a synthetic fitted model."""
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

from tests import _pipe  # noqa: E402


def _make_synthetic_model_dir(root: Path) -> Path:
    mdir = root / "model_dir"
    (mdir / "models").mkdir(parents=True)
    features = ["Debt/EBITDA", "EBITDA/Revenues"]
    (mdir / "results_a.json").write_text(json.dumps({
        "selected": {"model": "oprobit", "set": "set2"},
        "scores": [{
            "agency": "S&P",
            "model": "oprobit",
            "set": "set2",
            "selected": True,
            "train_window": [2015, 2022],
            "test_window": [2023, 2024],
            "build_date": "2026-11-26",
            "scores": {"F0": 0.42, "cat_exact": 0.75},
            "baseline": {"F0": 0.20, "cat_exact": 0.50},
        }],
    }), encoding="utf-8")
    (mdir / "train_medians.json").write_text(json.dumps({
        "Debt/EBITDA": 3.0, "EBITDA/Revenues": 0.15,
    }), encoding="utf-8")
    (mdir / "ranges.json").write_text(json.dumps({
        "Debt/EBITDA": [0.0, 20.0], "EBITDA/Revenues": [-0.5, 0.8],
    }), encoding="utf-8")
    (mdir / "models" / "S_P_oprobit_set2.json").write_text(json.dumps({
        "features": features,
        "weights": [0.2, -1.0],
        "intercept": 10.0,
        "sigma": 0.8,
        "train_medians": {"Debt/EBITDA": 3.0, "EBITDA/Revenues": 0.15},
    }), encoding="utf-8")
    return mdir


class ModelGradeE2ETest(unittest.TestCase):
    def test_kop_finish_prints_model_grade_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            mdir = _make_synthetic_model_dir(Path(td))
            with _pipe.Pipeline() as pipe:
                code, out, err = pipe.do_fetch()
                self.assertEqual(code, 0, (out, err))
                pipe.copy_rows()
                self.assertEqual(pipe.do_check()[0], 0)
                code, out, err = pipe.do_finish(env={"CREDIT_REVIEW_MODEL_DIR": str(mdir)})
                self.assertEqual(code, 0, (out, err))
                self.assertIn("Model grades: S&P predicted ", out)
                review = (pipe.run / "review_KOP.md").read_text(encoding="utf-8")
                self.assertIn("Model grades: S&P predicted ", review)
                self.assertIn("[model grade]", review)


if __name__ == "__main__":
    unittest.main()
