import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import install

from tests import _install_fixture as fx


class DefaultAgentsTest(unittest.TestCase):
    def test_default_claude_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(install.main, ["--skip-model"], home, repo)
            self.assertEqual(rc, 0, out + err)
            self.assertTrue((home / ".claude" / "skills" / "credit-review" / "SKILL.md").is_file())
            self.assertFalse((home / ".agents").exists())
            self.assertFalse((home / ".codex").exists())
            self.assertIn("no agent found on PATH", out)
            self.assertIn("INSTALL SUMMARY", out)


class TargetsTest(unittest.TestCase):
    def test_targets_per_agent(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(install.main, [], home, repo, which=fx.all_agents)
            self.assertEqual(rc, 0, out + err)
            for skills in (
                home / ".claude" / "skills",
                home / ".agents" / "skills",
                home / ".codex" / "skills",
            ):
                self.assertTrue((skills / "credit-review" / "SKILL.md").is_file(), skills)

    def test_project_targets(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            project = Path(d) / "project"
            rc, out, err = fx.run_main(
                install.main, ["--agents", "all", "--project", str(project), "--skip-model"], home, repo
            )
            self.assertEqual(rc, 0, out + err)
            self.assertTrue((project / ".claude" / "skills" / "credit-review" / "SKILL.md").is_file())
            self.assertTrue((project / ".agents" / "skills" / "credit-review" / "SKILL.md").is_file())
            self.assertFalse((project / ".codex").exists())


class BackupTest(unittest.TestCase):
    def test_backup_existing(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            target = home / ".claude" / "skills" / "credit-review"
            target.mkdir(parents=True)
            (target / "SKILL.md").write_text("old skill\n", encoding="utf-8")
            rc, out, err = fx.run_main(install.main, ["--agents", "claude", "--skip-model"], home, repo)
            self.assertEqual(rc, 0, out + err)
            backups = list((repo / ".install-backups").glob("claude-*"))
            self.assertEqual(len(backups), 1, backups)
            self.assertEqual((backups[0] / "credit-review" / "SKILL.md").read_text(encoding="utf-8"), "old skill\n")
            self.assertEqual((target / "SKILL.md").read_text(encoding="utf-8"), fx.SKILL_MD)


class UninstallTest(unittest.TestCase):
    def test_uninstall_only_skill(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            fx.run_main(install.main, ["--agents", "all", "--skip-model"], home, repo)
            contact = home / ".config" / "credit-review" / "contact.txt"
            contact.parent.mkdir(parents=True)
            contact.write_text("Owner <owner@example.org>\n", encoding="utf-8")
            venv = home / ".venv" / "keep.txt"
            venv.parent.mkdir(parents=True)
            venv.write_text("keep", encoding="utf-8")
            runs = home / "credit-review" / "run"
            runs.mkdir(parents=True)
            (runs / "review_X.md").write_text("keep", encoding="utf-8")
            other = home / ".claude" / "skills" / "other"
            other.mkdir(parents=True)
            (other / "SKILL.md").write_text("other skill\n", encoding="utf-8")

            rc, out, err = fx.run_main(install.main, ["--uninstall", "--agents", "all"], home, repo)
            self.assertEqual(rc, 0, out + err)
            for agent in ("claude", "opencode", "codex"):
                self.assertFalse((fx.all_agents_dir(home, agent) / "credit-review").exists())
            self.assertTrue(contact.is_file())
            self.assertTrue(venv.is_file())
            self.assertTrue((runs / "review_X.md").is_file())
            self.assertTrue((other / "SKILL.md").is_file())
            self.assertIn("INSTALL SUMMARY", out)


class SummaryTest(unittest.TestCase):
    def test_summary_printed(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(install.main, ["--check", "--skip-model"], home, repo)
            self.assertEqual(rc, 0, out + err)
            self.assertEqual(out.count("INSTALL SUMMARY"), 1)
            self.assertIn("  repository: ", out)
            self.assertIn("contact set:", out)
            self.assertIn("check unit tests: PASS", out)
            self.assertIn("check offline case: PASS", out)
            self.assertEqual(out.rstrip().splitlines()[-1].startswith("  "), True)


class CheckTest(unittest.TestCase):
    def test_check_selects_designated_case(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            fx.add_decoy_case(repo)
            rc, out, err = fx.run_main(
                install.main,
                ["--check", "--skip-model"],
                home,
                repo,
                env={"CR_EXPECTED_CASE": fx.CASE},
            )
            self.assertEqual(rc, 0, out + err)
            self.assertIn("check offline case: PASS", out)

    def test_check_corrupt_fixture_fails(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            fx.corrupt_fixture(repo)
            rc, out, err = fx.run_main(install.main, ["--check", "--skip-model"], home, repo)
            self.assertNotEqual(rc, 0)
            self.assertIn("FAIL", out)
            self.assertIn("check offline case: FAIL", out)
            self.assertIn("INSTALL SUMMARY", out)


if __name__ == "__main__":
    unittest.main()
