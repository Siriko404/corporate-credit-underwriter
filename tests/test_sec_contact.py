"""A project SEC contact is accepted; SEC 403 and block pages stop the run without retry."""
import io
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = _ROOT / "skills" / "credit-review" / "tools"
for _entry in (str(_ROOT), str(_TOOLS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import common  # noqa: E402
import fetch  # noqa: E402
import install  # noqa: E402
import sec  # noqa: E402

from tests import _install_fixture as fx  # noqa: E402

CONTACT = "credit-review research contact@example.org"
TEMPLATES = (
    "", "   ", "Your Name <email>", "your name", "you@domain",
    "user@domain", "<email>", "changeme", "placeholder",
)
_URL = "https://data.sec.gov/submissions/CIK0000000001.json"


class _FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class _StubOpener:
    """Stub HTTP layer: records every request; serves queued responses or raises them."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.timeouts = []

    def add_handler(self, handler):
        pass

    def open(self, request, timeout=None):
        self.requests.append(request.full_url)
        self.timeouts.append(timeout)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        code, headers, body = item
        if code >= 400:
            raise urllib.error.HTTPError(request.full_url, code, "stub", None, io.BytesIO(body))
        return _Response(body)


def _client(opener, clock):
    return sec.Client(CONTACT, sleep=clock.sleep, clock=clock, opener=opener)


class ContactAcceptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_contact_accepted(self):
        self.assertEqual(sec.load_contact({"SEC_CONTACT": CONTACT}, self.home), CONTACT)

    def test_example_domains_accepted(self):
        for domain in ("example.com", "example.org", "example.net"):
            contact = f"credit-review research contact@{domain}"
            with self.subTest(contact=contact):
                self.assertEqual(sec.load_contact({"SEC_CONTACT": contact}, self.home), contact)

    def test_test_style_address_accepted(self):
        contact = "Test Project test@test.invalid"
        self.assertEqual(sec.load_contact({"SEC_CONTACT": contact}, self.home), contact)

    def test_empty_and_template_refused(self):
        for value in TEMPLATES:
            with self.subTest(value=value), self.assertRaises(sec.ContactError):
                sec.load_contact({"SEC_CONTACT": value}, self.home)


class InstallContactAcceptTest(unittest.TestCase):
    def test_install_accepts_project_contact(self):
        with tempfile.TemporaryDirectory() as d:
            repo, home = fx.build_repo(d)
            rc, out, err = fx.run_main(
                install.main, ["--contact", CONTACT, "--skip-model"], home, repo
            )
            self.assertEqual(rc, 0, out + err)
            written = home / ".config" / "credit-review" / "contact.txt"
            self.assertEqual(written.read_text(encoding="utf-8"), CONTACT + "\n")
            self.assertIn("contact: written (value not shown)", out)

    def test_install_refuses_empty_and_template(self):
        for value in ("", "   ", "Your Name <email>"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as d:
                repo, home = fx.build_repo(d)
                rc, out, err = fx.run_main(
                    install.main, ["--contact", value, "--skip-model"], home, repo
                )
                self.assertEqual(rc, 2, out + err)
                self.assertIn("invalid contact", out)
                self.assertFalse((home / ".config" / "credit-review" / "contact.txt").exists())


class StopOnRefusalTest(unittest.TestCase):
    def setUp(self):
        self.clock = _FakeClock()

    def test_403_stops_without_retry(self):
        opener = _StubOpener([(403, {}, b"")])
        with self.assertRaises(sec.FetchError) as caught:
            _client(opener, self.clock).get(_URL)
        self.assertEqual(len(opener.requests), 1)
        self.assertEqual(self.clock.sleeps, [])
        self.assertIn("403", str(caught.exception))

    def test_block_page_stops_without_retry(self):
        for phrase in (
            b"<html>Request Rate Threshold Exceeded</html>",
            b"<html>Your Request Originates from an Undeclared Automated Tool</html>",
        ):
            with self.subTest(phrase=phrase):
                self.clock.sleeps = []
                opener = _StubOpener([(200, {}, phrase)])
                with self.assertRaises(sec.FetchError) as caught:
                    _client(opener, self.clock).get(_URL)
                self.assertEqual(len(opener.requests), 1)
                self.assertEqual(self.clock.sleeps, [])
                self.assertIn("block", str(caught.exception).lower())

    def test_503_retried(self):
        opener = _StubOpener([(503, {}, b"")] * 4)
        with self.assertRaises(sec.FetchError):
            _client(opener, self.clock).get(_URL)
        self.assertEqual(len(opener.requests), 4)
        self.assertEqual(self.clock.sleeps, [2, 4, 8])


class FetchExitTest(unittest.TestCase):
    def _run(self, response):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name) / "project"
        home = Path(tmp.name) / "home"
        home.mkdir()
        clock = _FakeClock()
        client = _client(_StubOpener([response]), clock)
        code = fetch.main(
            ["KOP"], project, {"SEC_CONTACT": CONTACT, "HOME": str(home)},
            datetime(2026, 1, 1, tzinfo=timezone.utc), client_factory=lambda contact: client,
        )
        failed = (common.run_dir(project) / "FAILED.md").read_text(encoding="utf-8")
        return code, failed

    def test_403_exit_and_reason(self):
        code, failed = self._run((403, {}, b""))
        self.assertEqual(code, 1)
        self.assertIn("403", failed)

    def test_block_page_exit_and_reason(self):
        code, failed = self._run((200, {}, b"<html>Request Rate Threshold Exceeded</html>"))
        self.assertEqual(code, 1)
        self.assertIn("block", failed.lower())


if __name__ == "__main__":
    unittest.main()
