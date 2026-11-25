import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
INVITE = ROOT / "docs" / "INVITE-TEMPLATE.md"
LITERATURE = ROOT / "docs" / "LITERATURE-A.md"
LITERATURE_HEADINGS = ["BLM (1998)", "GFC (2020)", "Data", "Not used"]

SLOT = "MODEL-ID-AND-DATE"
AGENTS = (
    "Claude Code with Haiku",
    "Claude Code with Sonnet",
    "opencode with DeepSeek",
)
REAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]* \(\d{4}-\d{2}-\d{2}\)")
CODEX_LINE = "Codex is installed by install.py but not tested live"
OPUS_LINE = "Opus is not a tested agent"

HONEST_CLAIM = (
    "A reproducible, citation-checked public-filing credit review prototype for US "
    "non-financial, non-utility 10-K filers. Code spreads statements, computes ratios, "
    "checks accounting ties, and applies the rule-based verdict. An AI skill extracts "
    "quoted loan terms that code verifies against the filing text. The rating model is "
    "trained on licensed data, never leaves the owner's machine, and appears only in the "
    "owner's own demonstration and as an aggregate test-score summary against a naive "
    "baseline. Loan pricing uses labelled desk assumptions, Basel/OSFI standardised risk "
    "weights, and a published one-year default table, not a bank's pricing model. Not for "
    "credit approval, not an agency credit rating, and not validated for private borrowers, "
    "financials, utilities, or non-SEC filers."
)


def check_disclosure(text, acceptance=False):
    violations = []
    for agent in AGENTS:
        lines = [line for line in text.splitlines() if agent in line]
        if not lines:
            violations.append("missing agent: " + agent)
        elif not any(SLOT in line or REAL_ID.search(line) for line in lines):
            violations.append("agent lacks model-id/date slot: " + agent)
    if CODEX_LINE not in text:
        violations.append("missing Codex untested-live sentence")
    if OPUS_LINE not in text:
        violations.append("missing Opus not-tested sentence")
    if acceptance and SLOT in text:
        violations.append("unreplaced MODEL-ID-AND-DATE in acceptance mode")
    if not acceptance and text.count(SLOT) != len(AGENTS):
        violations.append("expected three MODEL-ID-AND-DATE slots in build mode")
    return violations


def _without_line(text, needle):
    return "\n".join(line for line in text.splitlines() if needle not in line)


class DocsDisclosureTest(unittest.TestCase):
    def test_disclosure_both_files(self):
        acceptance = os.environ.get("CR_ACCEPTANCE") == "1"
        for path in (README, INVITE):
            with self.subTest(path=str(path)):
                text = path.read_text(encoding="utf-8")
                self.assertEqual(check_disclosure(text, acceptance), [])

    def test_readme_honest_claim_verbatim(self):
        self.assertIn(HONEST_CLAIM, README.read_text(encoding="utf-8"))

    def test_readme_has_install_and_run_steps(self):
        text = README.read_text(encoding="utf-8").lower()
        self.assertIn("install.py", text)
        self.assertIn("python3", text)

    def test_literature_sections(self):
        text = LITERATURE.read_text(encoding="utf-8")
        headings = re.findall(r"(?m)^## (.+)$", text)
        self.assertEqual(headings, LITERATURE_HEADINGS)

    def test_control_removing_codex_note_fails(self):
        text = _without_line(README.read_text(encoding="utf-8"), CODEX_LINE)
        self.assertTrue(any("Codex" in v for v in check_disclosure(text)))

    def test_control_removing_deepseek_line_fails(self):
        text = _without_line(README.read_text(encoding="utf-8"), "opencode with DeepSeek")
        self.assertTrue(any("opencode with DeepSeek" in v for v in check_disclosure(text)))

    def test_control_acceptance_with_slot_left_fails(self):
        text = README.read_text(encoding="utf-8")
        self.assertTrue(any("unreplaced" in v for v in check_disclosure(text, acceptance=True)))


if __name__ == "__main__":
    unittest.main()
