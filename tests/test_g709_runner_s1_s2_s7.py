import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test


class G709RunnerS1S2S7Test(unittest.TestCase):
    def test_s1_watchdog_kills_stalled_process(self):
        res = skill_test._spawn_with_watchdog(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            cwd=None, env=None, timeout=10, stall_timeout=0.3,
        )
        self.assertTrue(res["stalled"])
        self.assertEqual(res["exit"], -1)

    def test_s2_read_opencode_spend_from_sqlite_no_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            xdg = Path(tmp)
            db_dir = xdg / "opencode"
            db_dir.mkdir(parents=True)
            conn = sqlite3.connect(str(db_dir / "opencode.db"))
            conn.execute("CREATE TABLE message (id TEXT, cost REAL)")
            conn.execute("INSERT INTO message VALUES ('m1', 0.125), ('m2', 0.375)")
            conn.commit()
            conn.close()
            self.assertAlmostEqual(skill_test.read_opencode_spend(xdg), 0.5)

    def test_s7_merge_shards_refuses_missing_or_duplicate_drawn_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            draw_obj = {"seed": 1, "n": 2, "firms": [{"ticker": "AAA", "cik": 1}, {"ticker": "BBB", "cik": 2}]}
            s1 = t / "s1"
            s2 = t / "s2"
            s1.mkdir()
            s2.mkdir()
            (s1 / "draw.json").write_text(json.dumps(draw_obj), encoding="utf-8")
            (s2 / "draw.json").write_text(json.dumps(draw_obj), encoding="utf-8")

            # Missing BBB -> must raise ValueError
            (s1 / "results.json").write_text(json.dumps([{"kind": "in_scope", "input": "AAA", "pass": True}]), encoding="utf-8")
            (s2 / "results.json").write_text(json.dumps([]), encoding="utf-8")
            with self.assertRaises(ValueError):
                skill_test.merge_shards([s1, s2], t / "out_miss")

            # Duplicate AAA across shards -> must raise ValueError
            (s2 / "results.json").write_text(json.dumps([
                {"kind": "in_scope", "input": "AAA", "pass": True},
                {"kind": "in_scope", "input": "BBB", "pass": True},
            ]), encoding="utf-8")
            with self.assertRaises(ValueError):
                skill_test.merge_shards([s1, s2], t / "out_dup")

            # Exact partition -> succeeds
            (s2 / "results.json").write_text(json.dumps([{"kind": "in_scope", "input": "BBB", "pass": True}]), encoding="utf-8")
            code, merged = skill_test.merge_shards([s1, s2], t / "out_ok", n=2)
            self.assertEqual(len(merged), 2)


if __name__ == "__main__":
    unittest.main()
