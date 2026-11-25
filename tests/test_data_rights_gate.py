import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RIGHTS = ROOT / "docs" / "DATA-RIGHTS.md"

QUOTE = (
    "All software and data are provided on an 'as is' basis, without warranties, "
    "for non-commercial purposes"
)
URL_FIELD = re.compile(r"(?m)^- URL: sraf\.nd\.edu$")
DATE_FIELD = re.compile(r"(?m)^- Date checked: 2026-11-24$")
STATUS_FIELD = re.compile(r"(?m)^- Status: (ALLOWED|FORBIDDEN|UNCONFIRMED)$")
WEIGHT_TOKEN = re.compile(r"[A-Za-z0-9_-]+\.(?:pkl|joblib|pt|onnx)\b", re.I)
ZERO_CLAIMS = ("zero 17g-7", "zero licensed data", "zero trained weights")


def check_data_rights(text):
    violations = []
    if QUOTE not in text:
        violations.append("missing verbatim SRAF quote")
    if not URL_FIELD.search(text):
        violations.append("missing or wrong URL field")
    if not DATE_FIELD.search(text):
        violations.append("missing or wrong date checked field")
    status = STATUS_FIELD.search(text)
    if not status:
        violations.append("missing or invalid status field")
    elif status.group(1) == "UNCONFIRMED":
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

    def test_control_unconfirmed_fails(self):
        text = re.sub(
            r"(?m)^- Status: (ALLOWED|FORBIDDEN)$",
            "- Status: UNCONFIRMED",
            RIGHTS.read_text(encoding="utf-8"),
        )
        self.assertTrue(any("UNCONFIRMED" in v for v in check_data_rights(text)))

    def test_control_weight_file_fails(self):
        text = RIGHTS.read_text(encoding="utf-8") + "\nartifact: x.joblib\n"
        self.assertTrue(any("weight artifact" in v for v in check_data_rights(text)))

    def test_url_date_status_fields(self):
        text = RIGHTS.read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^- URL: sraf\.nd\.edu$")
        self.assertRegex(text, r"(?m)^- Date checked: 2026-11-24$")
        status = re.search(r"(?m)^- Status: (ALLOWED|FORBIDDEN|UNCONFIRMED)$", text)
        self.assertIsNotNone(status)
        self.assertNotEqual(status.group(1), "UNCONFIRMED")

    def test_control_dot_pt_substring_not_weight_artifact(self):
        text = RIGHTS.read_text(encoding="utf-8") + "\nterm: x.ptx\n"
        self.assertEqual(check_data_rights(text), [])

    def test_control_missing_quote_fails(self):
        text = RIGHTS.read_text(encoding="utf-8").replace(QUOTE, "")
        self.assertTrue(any("verbatim" in v for v in check_data_rights(text)))


if __name__ == "__main__":
    unittest.main()
