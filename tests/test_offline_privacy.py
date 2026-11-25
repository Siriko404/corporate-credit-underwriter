import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import install
from tests import _evidence

from tests import _install_fixture as fx

CANARY = "Canary Person <canary@validtest.org>"
PLACEHOLDER = "Your Name <email>"
NEEDLES = (CANARY, "canary@validtest.org", "Canary Person")


class OfflinePrivacyTest(unittest.TestCase):
    def assert_clean(self, text, where):
        for needle in NEEDLES:
            self.assertNotIn(needle, text, where)

    def test_offline_privacy(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            env = {"SEC_CONTACT": CANARY}
            rc, out, err = fx.run_main(
                install.main,
                ["--contact", CANARY, "--check", "--skip-model"],
                home,
                repo,
                env=env,
                which=fx.all_agents,
            )
            self.assertEqual(rc, 0, out + err)
            self.assertIn("contact set: yes", out)
            self.assertIn("INSTALL SUMMARY", out)
            self.assert_clean(out + err, "install stdout/stderr")

            fx.force_online_failure(repo)
            run = home / "credit-review" / "run"
            forced_env = dict(env, CR_RUN_DIR=str(run), CR_EXPECTED_CASE=fx.CASE)
            rc2, out2, err2 = fx.run_main(
                install.main,
                ["--check", "--skip-model"],
                home,
                repo,
                env=forced_env,
                which=fx.all_agents,
            )
            self.assertNotEqual(rc2, 0, out2 + err2)
            self.assertIn("FAIL", out2)
            self.assertIn("check offline case: FAIL", out2)
            self.assertIn("INSTALL SUMMARY", out2)
            self.assert_clean(out2 + err2, "forced-error stdout/stderr")

            failed = run / "FAILED.md"
            self.assertTrue(failed.is_file())
            self.assertIn("forced online error", failed.read_text(encoding="utf-8"))
            self.assert_clean(failed.read_text(encoding="utf-8"), "FAILED.md")

            archive = home / "credit-review" / "runs"
            archived = sorted(path for path in archive.rglob("*") if path.is_file())
            self.assertTrue(archived)
            for path in archived:
                self.assert_clean(path.read_text(encoding="utf-8"), path)

            contact = home / ".config" / "credit-review" / "contact.txt"
            self.assertIn(CANARY, contact.read_text(encoding="utf-8"))

            for base in (home, repo):
                for path in base.rglob("*"):
                    if not path.is_file():
                        continue
                    if path == contact or "__pycache__" in path.parts or ".git" in path.parts:
                        continue
                    try:
                        text = path.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        continue
                    self.assert_clean(text, path)

            _evidence.write("ins03_offline_privacy.json", {
                "offline_exit": rc,
                "forced_error_exit": rc2,
                "canary_hits_stdout_stderr": 0,
                "canary_hits_failed_md": 0,
                "canary_hits_runs": 0,
                "canary_hits_files": 0,
                "contact_in_config_only": True,
            })

    def test_placeholder_contact_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(install.main, ["--contact", PLACEHOLDER, "--skip-model"], home, repo)
            self.assertEqual(rc, 2, out + err)
            self.assertNotIn(PLACEHOLDER, out + err)
            self.assertNotIn("Your Name", out + err)
            self.assertFalse((home / ".config" / "credit-review" / "contact.txt").exists())


if __name__ == "__main__":
    unittest.main()
