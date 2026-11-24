"""The only door to the SEC: identifies the caller, spaces requests, retries failure, and refuses redirects."""
from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import common

ALLOWED = (
    "https://data.sec.gov/submissions/",
    "https://data.sec.gov/api/xbrl/companyfacts/",
    "https://www.sec.gov/Archives/edgar/data/",
    "https://www.sec.gov/files/company_tickers_exchange.json",
)
_MIN_INTERVAL = 0.5
_BACKOFF = (2, 4, 8)
_SETUP = (
    "Set SEC_CONTACT or add ~/.config/credit-review/contact.txt with your real name and email "
    "(no placeholders or example addresses)."
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
_BAD_NAMES = {
    "", "name", "your name", "yourname", "changeme", "change me", "placeholder",
    "noemail", "no email", "user", "someone", "test", "foo", "bar",
}
_BAD_LABELS = {"example", "test", "domain", "invalid", "localhost", "yourdomain"}


class ContactError(Exception):
    """No usable contact: the message never repeats what the user supplied."""


class HostError(Exception):
    """The URL is not one of the four allowed SEC resources."""


class FetchError(Exception):
    """The request failed after all retries; the message never repeats the contact."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a 3xx: the body of a redirect is not an SEC filing."""

    handler_order = 400

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, None)


def _valid_contact(contact: str) -> bool:
    if not contact:
        return False
    name = contact.split("<", 1)[0].strip().strip("\"'").lower()
    if name in _BAD_NAMES or contact.strip().lower() in _BAD_NAMES:
        return False
    match = _EMAIL.search(contact)
    if not match:
        return False
    domain = match.group(0).split("@", 1)[1].lower()
    return not any(label in _BAD_LABELS for label in domain.split(".")[:-1])


def load_contact(env: dict, home: Path) -> str:
    """SEC_CONTACT wins; otherwise line 1 of ~/.config/credit-review/contact.txt. TCF_SEC_CONTACT is ignored."""
    contact = (env.get("SEC_CONTACT") or "").strip()
    if not contact:
        path = Path(home) / ".config" / "credit-review" / "contact.txt"
        if path.is_file():
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            if lines:
                contact = lines[0].strip()
    if not _valid_contact(contact):
        raise ContactError(_SETUP)
    return contact


def fail_fetch(run: Path, url: str, now: datetime | None = None) -> None:
    """Record a failed fetch as FAILED.md and drop any stale review output."""
    common.fail(run, "FETCH", f"request failed: {url}", now or datetime.now(timezone.utc))


class Client:
    def __init__(self, contact: str, sleep=time.sleep, clock=time.monotonic, opener=None):
        self.contact = contact
        self.sleep = sleep
        self.clock = clock
        self.last: float | None = None
        self.opener = opener or urllib.request.build_opener()
        self.opener.add_handler(NoRedirect())

    def _throttle(self) -> None:
        now = self.clock()
        if self.last is not None:
            wait = _MIN_INTERVAL - (now - self.last)
            if wait > 0:
                self.sleep(wait)
                now = self.clock()
        self.last = now

    def get(self, url: str) -> bytes:
        if not any(url.startswith(prefix) for prefix in ALLOWED):
            raise HostError(f"host not allowed: {url}")
        request = urllib.request.Request(
            url, headers={"User-Agent": f"credit-review {self.contact}"}
        )
        error: Exception | None = None
        for attempt in range(len(_BACKOFF) + 1):
            self._throttle()
            try:
                with self.opener.open(request, timeout=15) as response:
                    return response.read()
            except urllib.error.HTTPError as exc:
                error = exc
                if exc.code != 429 and not 500 <= exc.code < 600:
                    raise FetchError(f"SEC request failed: {url}") from exc
            except (urllib.error.URLError, http.client.HTTPException, OSError, EOFError) as exc:
                error = exc
            if attempt < len(_BACKOFF):
                self.sleep(_BACKOFF[attempt])
        raise FetchError(f"SEC request failed: {url}") from error

    def get_json(self, url: str) -> dict:
        return json.loads(self.get(url).decode("utf-8"))
