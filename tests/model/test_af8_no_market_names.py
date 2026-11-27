"""A final AF8: model lines never name a market input (size, beta, se) or print its training median."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for p in (str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools"), str(_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from crmodel import infer, r2_fit  # noqa: E402
from tests.model import test_af_set1_bar_runtime as af1  # noqa: E402


class NoMarketNamesTest(unittest.TestCase):
    def test_lines_hide_market_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            af1._panel(t / "panel.csv")
            out = t / "fit"
            self.assertEqual(r2_fit.main(["--panel", str(t / "panel.csv"), "--agency", "sp", "--out", str(out),
                                          "--input-set", "set1", "--lock-dir", str(t / "lock")]), 0)
            ranges = json.loads((out / "ranges.json").read_text())
            def squeeze(node):
                if isinstance(node, dict):
                    return {k: ([1e9, 1e9 + 1] if k in ("size", "beta", "se") else squeeze(v)) for k, v in node.items()}
                return node
            (out / "ranges.json").write_text(json.dumps(squeeze(ranges)))
            _, model_name, rows = (None,) + infer._selected(out)[0:1] + (infer._selected(out)[2],)
            raw = {"coverage_1": 1.0, "coverage_2": 0.0, "coverage_3": 0.0, "coverage_4": 0.0, "op_margin": 0.1,
                   "ltd_ta": 0.2, "td_ta": 0.25, "size": 8.0, "beta": None, "se": 0.9}
            res = infer._score(out, {}, "2024-12-31", infer._selected(out)[0], "set1", rows, raw, "", "", fill_all=True)
            text = "\n".join(res["lines"])
            self.assertEqual(res["state"], "graded", res)
            self.assertIn("imputed a market input with its training median", text)
            self.assertIn("a market input", text)
            self.assertIsNone(re.search(r"\b(size|beta|se)\b", text), text)


if __name__ == "__main__":
    unittest.main()
