from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import common
import passages
import resolve
import sec
import spread

SEC_LIST = "https://www.sec.gov/files/company_tickers_exchange.json"
NO_10K = "No 10-K found; only US 10-K filers are supported"
INPUT_CHANGED = "input changed after FETCH"
_CACHE_KEYS = {
    "ticker", "cik", "name", "as_of", "tickers_entry", "submissions_file",
    "companyfacts_file", "latest_doc", "prior_doc",
}
_CACHE_FILE_KEYS = ("submissions_file", "companyfacts_file", "latest_doc", "prior_doc")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class _UsageError(Exception):
    pass


def _reset_run(run: Path) -> None:
    if run.is_symlink() or run.is_file():
        run.unlink()
    elif run.exists():
        shutil.rmtree(run)
    run.mkdir(parents=True)


def _parse(argv: list[str]) -> tuple[str, date | None, bool]:
    company = None
    raw_date = None
    offline = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--offline":
            offline = True
        elif arg == "--as-of":
            index += 1
            if index >= len(argv):
                raise _UsageError("--as-of requires YYYY-MM-DD")
            raw_date = argv[index]
        elif arg.startswith("--as-of="):
            raw_date = arg.split("=", 1)[1]
        elif arg.startswith("-"):
            raise _UsageError(f"unknown option: {arg}")
        elif company is None:
            company = arg
        else:
            raise _UsageError("one company per run")
        index += 1
    if not company:
        raise _UsageError("company is required")
    try:
        as_of = common.parse_date(raw_date) if raw_date is not None else None
    except ValueError as exc:
        raise _UsageError(str(exc)) from None
    return company, as_of, offline


def _utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _cache_path(cache: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("invalid cache path")
    path = (cache / relative).resolve()
    try:
        path.relative_to(cache.parent.resolve())
    except ValueError:
        raise ValueError("cache path escapes cache folder") from None
    return path


def _verify_cache(cache: Path) -> set[Path] | None:
    sums = cache / "SHA256SUMS"
    try:
        lines = sums.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    listed: set[Path] = set()
    for line in lines:
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not _HASH_RE.fullmatch(parts[0]):
            return None
        digest, relative = parts
        if relative.startswith("*"):
            relative = relative[1:]
        try:
            path = _cache_path(cache, relative)
            if not path.is_file() or common.sha256(path) != digest:
                return None
        except (OSError, ValueError):
            return None
        listed.add(path)
    try:
        actual = {path.resolve() for path in cache.rglob("*")
                  if path.is_file() and path.name != "SHA256SUMS"}
    except OSError:
        return None
    if not actual.issubset(listed):
        return None
    return listed


def _cache_entries(cache: Path) -> list[tuple[Path, dict, dict]]:
    entries = []
    for path in sorted(cache.glob("*.json")):
        if path.name == "check_case.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError("invalid cache metadata") from None
        if not isinstance(data, dict) or not _CACHE_KEYS.issubset(data):
            raise ValueError("invalid cache metadata")
        raw = data.get("tickers_entry")
        if isinstance(raw, dict):
            cik = int(raw.get("cik", data["cik"]))
            name = str(raw.get("name", data["name"]))
            ticker = str(raw.get("ticker", data["ticker"]))
            exchange = str(raw.get("exchange", ""))
        elif isinstance(raw, list) and len(raw) >= 4:
            cik = int(data["cik"])
            name = str(data["name"])
            ticker = str(data["ticker"])
            exchange = str(raw[3])
        else:
            raise ValueError("invalid cache ticker entry")
        entries.append((path, data, {
            "cik": cik,
            "name": name,
            "ticker": ticker.upper(),
            "exchange": exchange,
        }))
    return entries


def _tickers(entries: list[tuple[Path, dict, dict]]) -> dict:
    return {
        "fields": ["cik", "name", "ticker", "exchange"],
        "data": [[entry["cik"], entry["name"], entry["ticker"], entry["exchange"]]
                 for _, _, entry in entries],
    }


def _read_cache(cache: Path, relative: str) -> bytes:
    return _cache_path(cache, relative).read_bytes()


def _download_json(client, url: str) -> tuple[dict, bytes]:
    get = getattr(client, "get", None)
    if callable(get):
        raw = get(url)
        if not isinstance(raw, bytes):
            raw = str(raw).encode("utf-8")
        try:
            data = json.loads(raw)
        except (UnicodeDecodeError, ValueError):
            raise ValueError("invalid JSON response") from None
        if not isinstance(data, dict):
            raise ValueError("invalid JSON response")
        return data, raw
    data = client.get_json(url)
    if not isinstance(data, dict):
        raise ValueError("invalid JSON response")
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return data, raw


def _rules() -> list[dict]:
    data = json.loads((common.SKILL / "data" / "tag_rules.json").read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("invalid tag rules")
    return data


def _matches_fy(fact: dict, fy_end: date) -> bool:
    try:
        end = date.fromisoformat(fact["end"])
        start = date.fromisoformat(fact["start"])
    except (KeyError, TypeError, ValueError):
        return False
    return (abs((end - fy_end).days) <= spread.FY_WINDOW_DAYS
            and 350 <= (end - start).days <= 380)


def _revenue_units(companyfacts: dict, fy_end: date, rules: list[dict]) -> set[str]:
    tags = next((rule.get("tags", []) for rule in rules if rule.get("line") == "revenue"), [])
    units: set[str] = set()
    facts = companyfacts.get("facts", {})
    taxonomy = facts.get("us-gaap", {}) if isinstance(facts, dict) else {}
    for tag in tags:
        by_unit = taxonomy.get(tag, {}).get("units", {})
        for unit, entries in by_unit.items():
            if any(isinstance(fact, dict) and _matches_fy(fact, fy_end) for fact in entries):
                units.add(unit)
    return units


def _document_name(accn: str, hint: str | None) -> str:
    suffix = Path(hint or "").suffix.lower()
    if suffix not in (".htm", ".html", ".txt"):
        suffix = ".htm"
    return accn + suffix


def _assemble(run: Path, entry: dict, submissions: dict, companyfacts: dict,
              latest: dict, prior: dict | None, amendments: list[dict], as_of: date,
              offline: bool, now: datetime, submissions_raw: bytes, facts_raw: bytes,
              latest_raw: bytes, prior_raw: bytes | None, rules: list[dict]) -> None:
    src = run / "src"
    src.mkdir()
    sources: dict[str, Path] = {}

    def store(name: str, raw: bytes) -> None:
        path = src / name
        path.write_bytes(raw)
        sources[f"src/{name}"] = path

    store("submissions.json", submissions_raw)
    store("companyfacts.json", facts_raw)
    store(_document_name(latest["accn"], latest.get("primary_doc")), latest_raw)
    if prior is not None and prior_raw is not None:
        store(_document_name(prior["accn"], prior.get("primary_doc")), prior_raw)

    meta = {
        "ticker": entry["ticker"],
        "cik": entry["cik"],
        "name": entry["name"],
        "sic": str(submissions.get("sic", "")),
        "as_of": as_of.isoformat(),
        "offline": offline,
        "latest_accn": latest["accn"],
        "latest_filed": latest["filed"],
        "latest_fy_end": latest["fy_end"],
        "prior_accn": prior["accn"] if prior is not None else None,
        "prior_filed": prior["filed"] if prior is not None else None,
        "amendments_10ka": amendments,
        "made_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "statement_unit": "USD",
    }
    common.write_json(run / "meta.json", meta)

    fy_end = date.fromisoformat(latest["fy_end"])
    facts = spread.build(companyfacts.get("facts", {}), fy_end, latest["accn"], rules)
    common.write_json(run / "facts.json", facts)

    latest_text = latest_raw.decode("utf-8", errors="replace")
    prior_text = prior_raw.decode("utf-8", errors="replace") if prior_raw is not None else None
    cut = passages.cut([latest_text], [prior_text] if prior_text is not None else None, meta)
    with open(run / "passages.md", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(cut["md"])
    common.write_json(run / "passages.json", cut["json"])
    common.write_manifest(run, sources, latest["accn"])


def _fail(run: Path, reason: str, now: datetime) -> int:
    common.fail(run, "fetch", reason, now)
    return 1


def _offline(cache: Path, query: str, as_of: date | None, explicit_as_of: bool,
             run: Path, now: datetime) -> int:
    if not cache.is_dir():
        print("Cached companies: ")
        return 2
    listed = _verify_cache(cache)
    if listed is None:
        return _fail(run, INPUT_CHANGED, now)
    try:
        entries = _cache_entries(cache)
    except ValueError:
        return _fail(run, INPUT_CHANGED, now)
    if not entries:
        print("Cached companies: ")
        return 2
    tickers = _tickers(entries)
    if not resolve.match(query, tickers):
        print("Cached companies: " + ", ".join(sorted({entry["ticker"] for _, _, entry in entries})))
        return 2
    entry = resolve.pick(query, tickers)
    print(resolve.firm_line(query, entry))
    _, data, _ = next(item for item in entries if item[2]["cik"] == entry["cik"])
    for key in _CACHE_FILE_KEYS:
        relative = data.get(key)
        if relative:
            try:
                if _cache_path(cache, relative) not in listed:
                    return _fail(run, INPUT_CHANGED, now)
            except ValueError:
                return _fail(run, INPUT_CHANGED, now)

    cache_as_of = common.parse_date(data["as_of"])
    if explicit_as_of and as_of > cache_as_of:
        print(f"--as-of cannot be later than cached date {cache_as_of.isoformat()}")
        return 2
    selected_as_of = as_of or cache_as_of
    submissions_raw = _read_cache(cache, data["submissions_file"])
    submissions = json.loads(submissions_raw)
    latest = resolve.latest_10k(submissions, cache_as_of)
    if explicit_as_of and selected_as_of < date.fromisoformat(latest["filed"]):
        print(NO_10K)
        return 2
    annual = resolve.annual_filings(submissions, cache_as_of)
    prior = annual[1] if len(annual) > 1 else None
    amendments = [{"accn": row["accn"], "filed": row["filed"]}
                  for row in resolve.amendments(submissions, selected_as_of, latest)]

    facts_raw = _read_cache(cache, data["companyfacts_file"])
    companyfacts = json.loads(facts_raw)
    rules = _rules()
    resolve.scope(submissions, _revenue_units(companyfacts, date.fromisoformat(latest["fy_end"]), rules))
    latest_raw = _read_cache(cache, data["latest_doc"])
    prior_raw = _read_cache(cache, data["prior_doc"]) if prior is not None else None
    _assemble(run, entry, submissions, companyfacts, latest, prior, amendments,
              selected_as_of, True, now, submissions_raw, facts_raw, latest_raw, prior_raw, rules)
    return 0


def _filing_url(cik: int, filing: dict) -> str:
    folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{filing['accn'].replace('-', '')}/"
    return folder + filing["primary_doc"]


def _online(query: str, as_of: date, env: dict, run: Path, now: datetime,
            client_factory) -> int:
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    contact = sec.load_contact(env, home)
    client = client_factory(contact)
    tickers, _ = _download_json(client, SEC_LIST)
    entry = resolve.pick(query, tickers)
    print(resolve.firm_line(query, entry))
    cik = entry["cik"]
    submissions_url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
    submissions, submissions_raw = _download_json(client, submissions_url)
    latest = resolve.latest_10k(submissions, as_of)
    annual = resolve.annual_filings(submissions, as_of)
    prior = annual[1] if len(annual) > 1 else None
    amendments = [{"accn": row["accn"], "filed": row["filed"]}
                  for row in resolve.amendments(submissions, as_of, latest)]
    facts_url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    companyfacts, facts_raw = _download_json(client, facts_url)
    rules = _rules()
    resolve.scope(submissions, _revenue_units(companyfacts, date.fromisoformat(latest["fy_end"]), rules))
    latest_raw = client.get(_filing_url(cik, latest))
    prior_raw = client.get(_filing_url(cik, prior)) if prior is not None else None
    _assemble(run, entry, submissions, companyfacts, latest, prior, amendments,
              as_of, False, now, submissions_raw, facts_raw, latest_raw, prior_raw, rules)
    return 0


def main(argv: list[str], project: Path, env: dict, now: datetime,
         client_factory=sec.Client) -> int:
    run = common.run_dir(Path(project))
    _reset_run(run)
    stamp = _utc(now)
    try:
        query, as_of, offline = _parse(argv)
    except _UsageError as exc:
        print(str(exc))
        return 2
    try:
        if offline:
            raw_cache = env.get("CREDIT_REVIEW_CACHE")
            cache = Path(raw_cache) if raw_cache else common.SKILL / "cache"
            return _offline(cache, query, as_of, as_of is not None, run, stamp)
        return _online(query, as_of or stamp.date(), env, run, stamp, client_factory)
    except resolve.Stop as exc:
        print(str(exc))
        return 2
    except sec.ContactError as exc:
        print(str(exc))
        return 2
    except sec.FetchError as exc:
        return _fail(run, str(exc) or "SEC request failed", stamp)
    except Exception:
        return _fail(run, "invalid or missing fetch input", stamp)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], Path.cwd(), dict(os.environ), datetime.now(timezone.utc)))
