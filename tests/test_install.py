import datetime as real_dt
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
            backups = list((target.parent / ".install-backups").glob("claude-*"))
            self.assertEqual(len(backups), 1, backups)
            self.assertFalse((repo / ".install-backups").exists())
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


class OfflinePipelineTest(unittest.TestCase):
    def test_real_cache_offline_check_passes(self):
        ok, detail = install.check_offline_pipeline(_ROOT)
        self.assertTrue(ok, detail)
        self.assertEqual(detail, "")

    def test_corrupt_real_cache_fails_at_check(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            skill = repo / "skills" / "credit-review"
            shutil.rmtree(skill)
            shutil.copytree(_ROOT / "skills" / "credit-review", skill)
            rows = skill / "cache" / "KOP" / "rows.json"
            rows.write_bytes(rows.read_bytes() + b"\ncorrupt\n")
            rc, out, err = fx.run_main(install.main, ["--check", "--skip-model"], home, repo)
            self.assertNotEqual(rc, 0, out + err)
            self.assertIn("check offline case: FAIL (fetch.py exit 1)", out)

    def test_offline_check_strips_contact(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(
                install.main, ["--check", "--skip-model"], home, repo,
                env={"SEC_CONTACT": "Canary Person <canary@validtest.org>"},
            )
            self.assertEqual(rc, 0, out + err)
            self.assertIn("check offline case: PASS", out)


class InstallerAmendmentsTest(unittest.TestCase):
    MODEL_NOTE = (
        "model: optional, private project VM only; "
        "create the venv by hand from src/crmodel/requirements.txt"
    )

    def test_agents_single_value(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(
                install.main, ["--agents", "claude,codex", "--skip-model"], home, repo
            )
            self.assertEqual(rc, 2, out + err)

    def test_invalid_contact_exit2(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(
                install.main, ["--contact", "Your Name <email>", "--skip-model"], home, repo
            )
            self.assertEqual(rc, 2, out + err)
            self.assertIn("invalid contact", out)

    def test_model_note(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(install.main, ["--agents", "claude"], home, repo)
            self.assertEqual(rc, 0, out + err)
            self.assertIn(self.MODEL_NOTE, out)
            self.assertFalse((repo / ".venv").exists())
            self.assertFalse((home / ".venv").exists())

            rc, out, err = fx.run_main(
                install.main, ["--agents", "claude", "--skip-model"], home, repo
            )
            self.assertEqual(rc, 0, out + err)
            self.assertNotIn(self.MODEL_NOTE, out)
            self.assertFalse((repo / ".venv").exists())
            self.assertFalse((home / ".venv").exists())

    def test_codex_project_refused(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            project = Path(d) / "project"
            rc, out, err = fx.run_main(
                install.main,
                ["--project", str(project), "--agents", "codex", "--skip-model"],
                home,
                repo,
            )
            self.assertEqual(rc, 2, out + err)
            self.assertIn("codex has no project-level skills folder", out)

    def test_backup_utc_collision(self):
        real_datetime = real_dt.datetime

        def frozen_now(tz=None):
            if tz is None:
                return real_datetime(2026, 3, 1, 7, 30, 45)
            return real_datetime(2026, 3, 1, 12, 30, 45, tzinfo=tz)

        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            target = home / ".claude" / "skills" / "credit-review"
            target.mkdir(parents=True)
            with mock.patch.object(install.dt, "datetime") as fake_dt:
                fake_dt.now.side_effect = frozen_now
                (target / "SKILL.md").write_text("old one\n", encoding="utf-8")
                rc, out, err = fx.run_main(
                    install.main, ["--agents", "claude", "--skip-model"], home, repo
                )
                self.assertEqual(rc, 0, out + err)
                (target / "SKILL.md").write_text("old two\n", encoding="utf-8")
                rc, out, err = fx.run_main(
                    install.main, ["--agents", "claude", "--skip-model"], home, repo
                )
                self.assertEqual(rc, 0, out + err)

            names = sorted(p.name for p in (target.parent / ".install-backups").glob("claude-*"))
            self.assertEqual(names, ["claude-20260301-123045", "claude-20260301-123045-2"])
            self.assertFalse((repo / ".install-backups").exists())

    def test_subprocess_timeout(self):
        slow_tool = "import time\ntime.sleep(3)\n"
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            for step in ("fetch", "check", "finish"):
                (repo / "skills" / "credit-review" / "tools" / f"{step}.py").write_text(
                    slow_tool, encoding="utf-8"
                )
            with mock.patch.object(install, "SUBPROCESS_TIMEOUT", 1, create=True):
                rc, out, err = fx.run_main(install.main, ["--check", "--skip-model"], home, repo)
            self.assertEqual(rc, 1, out + err)
            self.assertIn("FAIL", out)
            self.assertIn("check offline case: FAIL", out)
            self.assertIn("INSTALL SUMMARY", out)


if __name__ == "__main__":
    unittest.main()
