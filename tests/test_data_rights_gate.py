import os
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RIGHTS = ROOT / "docs" / "DATA-RIGHTS.md"

QUOTE = (
    "All software and data are provided on an 'as is' basis, without warranties, "
    "for non-commercial purposes"
)
COLUMNS = ["item", "url", "date checked", "terms quote", "status"]
STATUSES = {"ALLOWED", "FORBIDDEN", "UNCONFIRMED"}
WEIGHT_SUFFIXES = (".pkl", ".joblib", ".pt", ".onnx")
WEIGHT_TOKEN = re.compile(r"[A-Za-z0-9_-]+\.(?:pkl|joblib|pt|onnx)\b", re.I)
ZERO_CLAIMS = ("zero 17g-7", "zero licensed data", "zero trained weights")


def parse_table(text):
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith("|")]
    if not lines:
        return [], []
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in lines[2:]
    ]
    return header, rows


def artifact_violations(root=ROOT):
    root = Path(root)
    violations = []
    for directory, subdirs, filenames in os.walk(root):
        subdirs[:] = [name for name in subdirs if name != ".git"]
        for filename in filenames:
            path = Path(directory) / filename
            relative = path.relative_to(root).as_posix()
            lowered = filename.lower()
            if lowered.endswith(WEIGHT_SUFFIXES):
                violations.append("model weight: " + relative)
            if "17g-7" in lowered:
                violations.append("17g-7 file: " + relative)
    return sorted(set(violations))


def check_data_rights(text):
    violations = []
    header, rows = parse_table(text)
    if header != COLUMNS:
        violations.append("wrong table columns")
    sraf_rows = [row for row in rows if "sraf" in row[0].lower()]
    if not sraf_rows:
        violations.append("missing SRAF row")
    else:
        row = sraf_rows[0]
        if len(row) != len(COLUMNS):
            violations.append("wrong column count")
        else:
            if row[1] != "sraf.nd.edu":
                violations.append("missing or wrong URL field")
            if row[2] != "2026-11-24":
                violations.append("missing or wrong date checked field")
            if row[3] != QUOTE:
                violations.append("missing verbatim SRAF quote")
    for row in rows:
        status = row[4] if len(row) > 4 else ""
        if status not in STATUSES:
            violations.append("missing or invalid status field")
        elif status == "UNCONFIRMED":
            violations.append("UNCONFIRMED status present")
    if WEIGHT_TOKEN.search(text):
        violations.append("weight artifact in text")
    for claim in ZERO_CLAIMS:
        if claim not in text:
            violations.append("missing zero claim: " + claim)
    return violations


class DataRightsGateTest(unittest.TestCase):
    def test_rights_gate(self):
        text = RIGHTS.read_text(encoding="utf-8")
        self.assertEqual(check_data_rights(text), [])
        self.assertEqual(artifact_violations(ROOT), [])

    def test_artifact_gate_rejects_model_weights(self):
        for suffix in (".pkl", ".joblib", ".pt", ".onnx"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / ("weights" + suffix)).write_bytes(b"x")
                self.assertEqual(
                    artifact_violations(root),
                    ["model weight: weights" + suffix],
                )

    def test_artifact_gate_rejects_17g7_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nested = root / "nested"
            nested.mkdir()
            artifact = nested / "FORM-17G-7.ZIP"
            artifact.write_bytes(b"x")
            self.assertEqual(
                artifact_violations(root),
                ["17g-7 file: nested/FORM-17G-7.ZIP"],
            )

    def test_data_rights_table(self):
        header, rows = parse_table(RIGHTS.read_text(encoding="utf-8"))
        self.assertEqual(
            header, ["item", "url", "date checked", "terms quote", "status"]
        )
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(len(row), 5)
            self.assertIn(row[4], {"ALLOWED", "FORBIDDEN", "UNCONFIRMED"})

    def test_control_unconfirmed_fails(self):
        text = RIGHTS.read_text(encoding="utf-8").replace(
            "| ALLOWED |", "| UNCONFIRMED |"
        )
        self.assertTrue(any("UNCONFIRMED" in v for v in check_data_rights(text)))

    def test_control_weight_file_fails(self):
        text = RIGHTS.read_text(encoding="utf-8") + "\nartifact: x.joblib\n"
        self.assertTrue(any("weight artifact" in v for v in check_data_rights(text)))

    def test_url_date_status_fields(self):
        header, rows = parse_table(RIGHTS.read_text(encoding="utf-8"))
        sraf = [row for row in rows if "sraf" in row[0].lower()]
        self.assertTrue(sraf)
        self.assertEqual(sraf[0][1], "sraf.nd.edu")
        self.assertEqual(sraf[0][2], "2026-11-24")
        self.assertIn(sraf[0][4], {"ALLOWED", "FORBIDDEN"})

    def test_control_dot_pt_substring_not_weight_artifact(self):
        text = RIGHTS.read_text(encoding="utf-8") + "\nterm: x.ptx\n"
        self.assertEqual(check_data_rights(text), [])

    def test_control_missing_quote_fails(self):
        text = RIGHTS.read_text(encoding="utf-8").replace(QUOTE, "")
        self.assertTrue(any("verbatim" in v for v in check_data_rights(text)))


if __name__ == "__main__":
    unittest.main()
