"""Dev helper: bake one online FETCH into the offline cache; never shipped in the skill."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = _ROOT / "skills" / "credit-review" / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import common
import fetch
import sec

CACHE = _ROOT / "skills" / "credit-review" / "cache"
_USAGE = "usage: build_cache.py <TICKER> --as-of YYYY-MM-DD"
_FORBIDDEN = "SEC returned 403; cache not updated"
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.-]*$")


class _UsageError(Exception):
    pass


class _Watch:
    def __init__(self, factory):
        self.factory = factory
        self.forbidden = False

    def __call__(self, contact):
        return _Watched(self.factory(contact), self)


class _Watched:
    def __init__(self, client, watch):
        self.client = client
        self.watch = watch

    def _note(self, exc):
        cause = exc.__cause__
        if isinstance(cause, urllib.error.HTTPError) and cause.code == 403:
            self.watch.forbidden = True

    def get(self, url):
        try:
            return self.client.get(url)
        except sec.FetchError as exc:
            self._note(exc)
            raise


def _parse(argv: list[str]) -> tuple[str, str]:
    ticker = None
    raw_date = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--as-of":
            index += 1
            if index >= len(argv):
                raise _UsageError("--as-of requires YYYY-MM-DD")
            raw_date = argv[index]
        elif arg.startswith("--as-of="):
            raw_date = arg.split("=", 1)[1]
        elif arg.startswith("-"):
            raise _UsageError(f"unknown option: {arg}")
        elif ticker is None:
            ticker = arg
        else:
            raise _UsageError("one company per run")
        index += 1
    if not ticker or not raw_date:
        raise _UsageError(_USAGE)
    label = ticker.strip().upper()
    if not _TICKER_RE.fullmatch(label):
        raise _UsageError("invalid ticker")
    try:
        day = common.parse_date(raw_date)
    except ValueError as exc:
        raise _UsageError(str(exc)) from None
    return label, day.isoformat()


def _relative(cache: Path, path: Path) -> str:
    return path.relative_to(cache).as_posix()


def _write_sums(cache: Path) -> None:
    files = sorted(
        (path for path in cache.rglob("*")
         if path.is_file() and path.name != "SHA256SUMS"),
        key=lambda path: _relative(cache, path),
    )
    lines = [f"{common.sha256(path)}  {_relative(cache, path)}\n" for path in files]
    with open(cache / "SHA256SUMS", "w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(lines)


def _stored_doc(src: Path, accn, ticker: str) -> str | None:
    if not accn:
        return None
    hits = [path for path in sorted(src.iterdir())
            if path.is_file() and path.stem == accn]
    if len(hits) != 1:
        raise ValueError("missing cached filing")
    return f"{ticker}/{hits[0].name}"


def _store(ticker: str, day, cache: Path, project: Path) -> int:
    run = common.run_dir(project)
    meta = json.loads((run / "meta.json").read_text("utf-8"))
    src = run / "src"
    latest = _stored_doc(src, meta["latest_accn"], ticker)
    prior = _stored_doc(src, meta.get("prior_accn"), ticker)
    entry = {
        "cik": int(meta["cik"]),
        "name": str(meta["name"]),
        "ticker": ticker,
        "exchange": str(meta.get("exchange", "")),
    }
    data = {
        "ticker": ticker,
        "cik": entry["cik"],
        "name": entry["name"],
        "as_of": day.isoformat(),
        "tickers_entry": entry,
        "submissions_file": f"{ticker}/submissions.json",
        "companyfacts_file": f"{ticker}/companyfacts.json",
        "latest_doc": latest,
        "prior_doc": prior,
    }
    folder = cache / ticker
    folder.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.iterdir()):
        if path.is_file():
            shutil.copyfile(path, folder / path.name)
    common.write_json(cache / f"{ticker}.json", data)
    _write_sums(cache)
    print(f"cached {ticker} at {day.isoformat()}")
    return 0


def build(ticker: str, as_of: str, cache: Path, project: Path, now=None,
          client_factory=sec.Client, fetch_main=fetch.main, env=None, home=None) -> int:
    try:
        day = common.parse_date(as_of)
    except ValueError as exc:
        print(str(exc))
        return 2
    environ = dict(os.environ) if env is None else dict(env)
    try:
        sec.load_contact(environ, Path(home) if home is not None else Path.home())
    except sec.ContactError as exc:
        print(str(exc))
        return 2
    watch = _Watch(client_factory)
    code = fetch_main(
        [ticker, "--as-of", day.isoformat()], Path(project), environ,
        now or datetime.now(timezone.utc), client_factory=watch,
    )
    if watch.forbidden:
        print(_FORBIDDEN)
        return 2
    if code != 0:
        print(f"fetch exited {code}; cache not updated")
        return code if code in (1, 2) else 1
    try:
        return _store(ticker, day, Path(cache), Path(project))
    except (OSError, ValueError, KeyError, TypeError):
        print("invalid FETCH output; cache not updated")
        return 1


def main(argv=None) -> int:
    try:
        ticker, as_of = _parse(sys.argv[1:] if argv is None else list(argv))
    except _UsageError as exc:
        print(str(exc))
        return 2
    with tempfile.TemporaryDirectory(prefix="credit-review-cache-") as tmp:
        return build(ticker, as_of, CACHE, Path(tmp) / "project")


if __name__ == "__main__":
    sys.exit(main())
