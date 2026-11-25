import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEEDLES_FILE = ROOT / "tests" / "fixtures" / "needles.json"
SCAN_ROOTS = ("src", "skills")
EXCLUDED_PARTS = ("cache", "__pycache__")


def load_needles(path=NEEDLES_FILE):
    obj = json.loads(path.read_text(encoding="utf-8"))
    needles = []
    for key in ("names", "tickers", "ciks", "accessions"):
        needles.extend(obj[key])
    return needles, obj["patterns"]


def scan_hardcoding(root, needles=None, patterns=None):
    if needles is None or patterns is None:
        needles, patterns = load_needles()
    violations = []
    for root_name in SCAN_ROOTS:
        base = Path(root) / root_name
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix == ".pyc":
                continue
            if any(part in EXCLUDED_PARTS for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for needle in needles:
                if needle in text:
                    violations.append("needle " + needle + " in " + str(path.relative_to(root)))
            for pattern in patterns:
                if pattern in text:
                    violations.append("pattern " + pattern + " in " + str(path.relative_to(root)))
    return sorted(set(violations))


class NoHardcodingTest(unittest.TestCase):
    def test_no_hardcoding(self):
        self.assertEqual(scan_hardcoding(ROOT), [])

    def test_control_injected_borrower_code_fails(self):
        needles, patterns = load_needles()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src"
            src.mkdir()
            (src / "probe.py").write_text('if ticker == "KOP":\n    pass\n', encoding="utf-8")
            violations = scan_hardcoding(root, needles, patterns)
            self.assertTrue(any("pattern if ticker ==" in v for v in violations))
            self.assertTrue(any("needle KOP" in v for v in violations))


if __name__ == "__main__":
    unittest.main()
