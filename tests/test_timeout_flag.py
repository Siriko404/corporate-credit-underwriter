"""G109 (Item 9 TIMEOUT): --timeout CLI flag forwarded to spawn and partial output preserved on TimeoutExpired."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402


class TimeoutFlagTest(unittest.TestCase):
    def test_timeout_flag_parsed_and_default(self):
        args_default = skill_test.parse_args(["--seed", "1", "--out", "/tmp/o"])
        self.assertEqual(args_default.timeout, skill_test.RUN_TIMEOUT)
        args_custom = skill_test.parse_args(["--seed", "1", "--out", "/tmp/o", "--timeout", "90"])
        self.assertEqual(args_custom.timeout, 90)

    def test_spawn_preserves_partial_output_on_timeout(self):
        exc = subprocess.TimeoutExpired(cmd=["opencode"], timeout=5, output="step 2 READ", stderr="slow")
        with mock.patch.object(subprocess, "run", side_effect=exc):
            res = skill_test._spawn(["opencode"], cwd=".", timeout=5)
        self.assertEqual(res["exit"], 124)
        self.assertIn("step 2 READ", res["stdout"])
        self.assertIn("timeout after 5s", res["stderr"])


if __name__ == "__main__":
    unittest.main()
