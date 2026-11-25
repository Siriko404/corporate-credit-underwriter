"""HTTP client tests: no network outside localhost, fake clock, no real sleeping."""
import json
import sys
import tempfile
import threading
import traceback
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import sec  # noqa: E402

_CANARY = "Canary Person <canary@validtest.org>"
_CANARY_UA = "credit-review " + _CANARY
_CANARY_PLACEHOLDER = "Your Name <" + _CANARY.split("<", 1)[1]


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


class TimeoutOpener:
    """Minimal opener seam: accepts handler wrapping and records every open timeout."""

    def __init__(self):
        self.timeouts = []

    def add_handler(self, handler):
        pass

    def open(self, request, timeout=None):
        self.timeouts.append(timeout)

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"ok"

        return Response()


class MockHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.received.append(self.path)
        code, headers, body = self.server.queue.pop(0) if self.server.queue else (200, {}, b"ok")
        self.send_response(code)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Rewrite(urllib.request.BaseHandler):
    """Point the four allowed SEC prefixes at the local mock server; record what the client sent."""

    def __init__(self, base, sends, blocked, clock):
        self.base, self.sends, self.blocked, self.clock = base, sends, blocked, clock

    def http_request(self, req):
        url = req.full_url
        if not any(url.startswith(prefix) for prefix in sec.ALLOWED):
            self.blocked.append(url)
            return req
        self.sends.append({"ua": req.get_header("User-agent"), "t": self.clock()})
        local = self.base + urllib.parse.quote(url, safe="")
        rewritten = urllib.request.Request(local, headers=dict(req.header_items()), method=req.get_method())
        rewritten.timeout = getattr(req, "timeout", None)
        return rewritten

    https_request = http_request


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        self.server.queue = []
        self.server.received = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.sends = []
        self.blocked = []
        self.opener = urllib.request.build_opener(
            Rewrite(f"http://127.0.0.1:{self.server.server_port}/", self.sends, self.blocked, self.clock)
        )
        self.url = "https://data.sec.gov/submissions/CIK0000000001.json"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def client(self):
        return sec.Client(
            _CANARY,
            sleep=self.clock.sleep,
            clock=self.clock,
            opener=self.opener,
        )

    def test_user_agent_every_request(self):
        client = self.client()
        for _ in range(12):
            client.get(self.url)
        self.assertEqual(len(self.sends), 12)
        self.assertTrue(all(s["ua"] == _CANARY_UA for s in self.sends))
        self.assertEqual(len(self.server.received), 12)

    def test_spacing(self):
        client = self.client()
        for _ in range(6):
            client.get(self.url)
        gaps = [b["t"] - a["t"] for a, b in zip(self.sends, self.sends[1:])]
        self.assertEqual(len(gaps), 5)
        self.assertTrue(all(gap >= 0.5 for gap in gaps), gaps)

    def test_retry_429_503(self):
        self.server.queue = [(429, {}, b""), (503, {}, b""), (503, {}, b""), (503, {}, b"")]
        client = self.client()
        with self.assertRaises(sec.FetchError):
            client.get(self.url)
        self.assertEqual(len(self.server.received), 4)
        self.assertEqual(self.clock.sleeps, [2, 4, 8])

    def test_no_redirect(self):
        self.server.queue = [(302, {"Location": "https://evil.example/steal"}, b"")]
        with self.assertRaises(sec.FetchError):
            self.client().get(self.url)
        self.assertEqual(len(self.server.received), 1)
        self.assertEqual(self.blocked, [])

    def test_4xx_no_retry(self):
        for code in (400, 403, 404):
            with self.subTest(code=code):
                self.clock.sleeps = []
                self.server.queue = [(code, {}, b"")]
                before = len(self.server.received)
                with self.assertRaises(sec.FetchError):
                    self.client().get(self.url)
                self.assertEqual(len(self.server.received) - before, 1)
                self.assertEqual(self.clock.sleeps, [])

    def test_opener_wrapped(self):
        target = "https://data.sec.gov/submissions/CIK0000000099.json"
        self.server.queue = [(302, {"Location": target}, b"")]
        opener = urllib.request.build_opener(
            Rewrite(f"http://127.0.0.1:{self.server.server_port}/", self.sends, self.blocked, self.clock)
        )
        client = sec.Client(_CANARY, sleep=self.clock.sleep, clock=self.clock, opener=opener)
        with self.assertRaises(sec.FetchError):
            client.get(self.url)
        self.assertEqual(len(self.server.received), 1)
        self.assertNotIn("CIK0000000099", " ".join(self.server.received))

    def test_timeout_passed(self):
        opener = TimeoutOpener()
        client = sec.Client(_CANARY, sleep=self.clock.sleep, clock=self.clock, opener=opener)
        for _ in range(3):
            client.get(self.url)
        self.assertEqual(opener.timeouts, [30, 30, 30])

    def test_disallowed_host(self):
        with self.assertRaises(sec.HostError):
            self.client().get("https://example.com/x")
        self.assertEqual(self.sends, [])
        self.assertEqual(self.server.received, [])

    def test_get_json(self):
        self.server.queue = [(200, {"Content-Type": "application/json"}, b'{"a": 1}')]
        self.assertEqual(self.client().get_json(self.url), {"a": 1})

    def test_fetch_error_never_contains_contact(self):
        self.server.queue = [(503, {}, b"")] * 4
        try:
            self.client().get(self.url)
        except sec.FetchError as exc:
            self.assertNotIn(_CANARY.split("@")[1][:-1], str(exc))
            self.assertNotIn(_CANARY.split("@")[1][:-1], traceback.format_exc())
        else:
            self.fail("expected FetchError")


class ContactTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.contact_file = self.home / ".config" / "credit-review" / "contact.txt"
        self.contact_file.parent.mkdir(parents=True)
        self.env = {}

    def tearDown(self):
        self.tmp.cleanup()

    def test_contact_precedence(self):
        self.contact_file.write_text(
            "File Person <file@contact.invalid>\nsecond line is ignored\n", encoding="utf-8"
        )
        self.env = {
            "SEC_CONTACT": "Env Person <env@contact.invalid>",
            "TCF_SEC_CONTACT": "Tcf Person <tcf@contact.invalid>",
        }
        self.assertEqual(sec.load_contact(self.env, self.home), "Env Person <env@contact.invalid>")
        self.assertEqual(
            sec.load_contact({"TCF_SEC_CONTACT": "Tcf Person <tcf@contact.invalid>"}, self.home),
            "File Person <file@contact.invalid>",
        )
        with self.assertRaises(sec.ContactError):
            sec.load_contact({"TCF_SEC_CONTACT": "Tcf Person <tcf@contact.invalid>"}, self.home / "empty")

    def test_contact_grammar(self):
        for contact in ("Jane Doe <jane@corp.invalid>", "Jane Doe jane@corp.invalid"):
            with self.subTest(contact=contact):
                self.assertEqual(sec.load_contact({"SEC_CONTACT": contact}, self.home), contact)
        with self.assertRaises(sec.ContactError):
            sec.load_contact({"SEC_CONTACT": "jane@corp.invalid"}, self.home)

    def test_placeholder_refused(self):
        for value in (
            "your name", "example.com", "example.org", "test@test", "<email>",
            "user@domain", "changeme", "placeholder", "Your Name <x@example.com>", "NoEmail",
        ):
            with self.subTest(value=value), self.assertRaises(sec.ContactError):
                sec.load_contact({"SEC_CONTACT": value}, self.home)

    def test_contact_never_in_errors(self):
        try:
            sec.load_contact({"SEC_CONTACT": _CANARY_PLACEHOLDER}, self.home)
        except sec.ContactError as exc:
            self.assertNotIn(_CANARY.split("@")[1][:-1], str(exc))
            self.assertNotIn(_CANARY.split("@")[1][:-1], traceback.format_exc())
        else:
            self.fail("expected ContactError")


class FailTest(unittest.TestCase):
    def test_fail_fetch_writes_failed_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            (run / "review_SAMPLE.md").write_text("x", encoding="utf-8")
            sec.fail_fetch(run, "https://data.sec.gov/submissions/x", datetime(2026, 1, 1, tzinfo=timezone.utc))
            text = (run / "FAILED.md").read_text(encoding="utf-8")
            self.assertIn("step: FETCH\n", text)
            self.assertIn("reason: request failed: https://data.sec.gov/submissions/x\n", text)
            self.assertIn("time: 2026-01-01T00:00:00Z\n", text)
            self.assertFalse((run / "review_SAMPLE.md").exists())


if __name__ == "__main__":
    unittest.main()
