"""Seeded random-input acceptance runner for the credit-review skill.

Draws in-scope US 10-K filers from the SEC ticker list with a fixed seed, drives
the installed skill with an agent, reruns the checker tools on the written
output, and cross-reads every kept covenant with a second model. Standard
library only; network and agent calls are injectable so the suite stays offline.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import random
import re
import select
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_TESTS = _HERE.parent
_ROOT = _TESTS.parent
_TOOLS = _ROOT / "skills" / "credit-review" / "tools"
for _path in (str(_ROOT), str(_TESTS), str(_TOOLS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import audit  # noqa: E402
import common  # noqa: E402
import downside  # noqa: E402
import finish  # noqa: E402
import install  # noqa: E402
import resolve  # noqa: E402
import rows_schema  # noqa: E402
import verdict  # noqa: E402

TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
JUNK_PATH = _HERE / "skill_test_junk.json"
DEFAULT_AGENT = "opencode-go/hungerg-free"
DEFAULT_CROSS = "opencode-go/longcat-2.5-free"
MAX_REQUESTS_PER_SECOND = 5
RUN_TIMEOUT = 20 * 60
STALL_TIMEOUT = 300
SIC_EXCLUDED = ((4900, 4999), (6000, 6999))
AGE_MONTHS = 18
_FILING_KEYS = ("accessionNumber", "form", "filingDate", "reportDate", "primaryDocument")
_AGENT_ERROR_MARKERS = (
    "unknownerror", "unexpected server error", "authentication", "unauthorized",
    "invalid api key", "api key", "not logged in", "login required", "auth error",
    "model not found", "no such model", "insufficient credits", "insufficient balance",
)
_FETCH_STOP_MARKERS = {
    "no sec filer matches": "no filer",
    "no 10-k found": "no 10-k",
    "only us 10-k filers are supported": "no 10-k",
    "out of scope": "out of scope",
    "sic code missing": "out of scope",
    "no usd revenue facts": "out of scope",
    "revenue not reported in usd": "out of scope",
    "cached companies": "not cached",
    "not cached for offline use": "not cached",
    "cannot be later than cached date": "not cached",
}
_CIK_RE = re.compile(r"CIK\s+\d+", re.IGNORECASE)
_SHARD_RE = re.compile(r"^(\d+)/(\d+)$")


def _tag_rules():
    return json.loads((common.SKILL / "data" / "tag_rules.json").read_text(encoding="utf-8"))


def parse_shard(value):
    if value is None:
        return None
    match = _SHARD_RE.fullmatch(str(value).strip())
    if not match:
        raise ValueError(f"invalid shard {value!r}; expected K/N")
    k, n = int(match.group(1)), int(match.group(2))
    if n < 1 or k < 1 or k > n:
        raise ValueError(f"invalid shard {value!r}; require 1 <= K <= N")
    return k, n


def select_shard(cases, shard):
    if shard is None:
        return list(cases)
    k, n = parse_shard(shard) if isinstance(shard, str) else shard
    return [case for idx, case in enumerate(cases) if (idx % n) == (k - 1)]


def load_exclude_ids(path):
    if not path or str(path).strip() == "-":
        return set()
    p = Path(path)
    if not p.is_file():
        return set()
    excluded = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        first = stripped.split("\t", 1)[0].strip()
        if first.isdigit():
            excluded.add(int(first))
    return excluded


def append_drawn_ids(path, firms, source_label="skill_test"):
    if not path or str(path).strip() == "-":
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8", newline="\n") as handle:
        for firm in firms:
            handle.write(f"{int(firm['cik'])}\t{firm['ticker']}\t{source_label}\n")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Seeded random-input skill test runner.")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--n", type=int, default=100)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--parallel", type=int, default=1)
    parser.add_argument("--agent-model", default=DEFAULT_AGENT)
    parser.add_argument("--cross-model", default=DEFAULT_CROSS)
    parser.add_argument("--timeout", type=int, default=RUN_TIMEOUT)
    parser.add_argument("--stall-timeout", type=int, default=STALL_TIMEOUT)
    parser.add_argument("--exclude-ids", default="-")
    parser.add_argument("--append-ids", default="-")
    parser.add_argument("--source-label", default="skill_test")
    parser.add_argument("--shard", default=None)
    parser.add_argument("--merge", nargs="+", type=Path, default=None)
    parser.add_argument("--draw-file", type=Path, default=None)
    parser.add_argument("--dry-draw", action="store_true")
    parser.add_argument("--no-warmup", action="store_true")
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if not args.merge and args.draw_file is None and args.seed is None:
        parser.error("--seed is required unless --merge or --draw-file is used")
    return args


def months_before(day, months):
    year, month = day.year, day.month - months
    while month <= 0:
        month += 12
        year -= 1
    return day.replace(year=year, month=month,
                       day=min(day.day, calendar.monthrange(year, month)[1]))


def make_fetcher(cache_dir, *, env=None, sleep=time.sleep, clock=time.monotonic, opener=None):
    """Rate-limited SEC JSON fetch with on-disk cache; contact never printed."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    state = {"last": None}
    environ = dict(os.environ if env is None else env)

    def fetch(url):
        path = cache / (hashlib.sha256(url.encode("utf-8")).hexdigest()[:24] + ".json")
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        contact = (environ.get("SEC_CONTACT") or "").strip()
        if not contact:
            raise ValueError("SEC_CONTACT is required")
        interval = 1.0 / MAX_REQUESTS_PER_SECOND
        now = clock()
        if state["last"] is not None:
            wait = interval - (now - state["last"])
            if wait > 0:
                sleep(wait)
        state["last"] = clock()
        request = urllib.request.Request(
            url, headers={"User-Agent": f"credit-review {contact}"}
        )
        session = opener or urllib.request.build_opener()
        with session.open(request, timeout=30) as response:
            raw = response.read()
        data = json.loads(raw.decode("utf-8"))
        path.write_text(json.dumps(data, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        return data

    return fetch


def ticker_entries(data):
    """Accept both SEC ticker-list shapes: fields/data rows and keyed records."""
    if not isinstance(data, dict):
        return []
    rows = data.get("data")
    if isinstance(rows, list):
        fields = [str(name).strip().lower() for name in data.get("fields", [])]
        index = {name: fields.index(name) for name in ("cik", "name", "ticker", "exchange")
                 if name in fields}
        out = []
        for row in rows:
            if not isinstance(row, (list, tuple)):
                continue
            def value(name):
                at = index.get(name)
                return row[at] if at is not None and at < len(row) else ""
            out.append(_entry(value("cik"), value("name"), value("ticker"), value("exchange")))
        return [entry for entry in out if entry is not None]
    out = []
    for value in data.values():
        if isinstance(value, dict):
            entry = _entry(value.get("cik_str", value.get("cik")),
                           value.get("title", value.get("name")),
                           value.get("ticker"), value.get("exchange"))
            if entry is not None:
                out.append(entry)
    return out


def _entry(cik, name, ticker, exchange):
    try:
        number = int(str(cik).strip())
    except (TypeError, ValueError):
        return None
    return {"cik": number, "name": str(name or ""), "ticker": str(ticker or "").upper(),
            "exchange": str(exchange or "")}


def _normalize_recent(recent):
    """Ensure recent dict has all _FILING_KEYS so resolve.annual_filings works on minimal test stubs."""
    if not isinstance(recent, dict):
        return {}
    forms = recent.get("form") or []
    filed = recent.get("filingDate") or []
    n = min(len(forms), len(filed))
    return {
        "accessionNumber": list(recent.get("accessionNumber") or [f"0000000000-00-{i:06d}" for i in range(n)]),
        "form": list(forms),
        "filingDate": list(filed),
        "reportDate": list(recent.get("reportDate") or filed),
        "primaryDocument": list(recent.get("primaryDocument") or ["doc.htm"] * n),
    }


def in_scope(sic, recent, now, *, companyfacts=None, rules=None):
    """Shared scope predicate (via resolve.check_scope) for a company's recent filings and facts."""
    today = now.date() if isinstance(now, datetime) else now
    submissions = {"sic": sic, "filings": {"recent": _normalize_recent(recent)}}
    use_rules = rules if rules is not None else (_tag_rules() if companyfacts is not None else None)
    return resolve.check_scope(
        submissions, today, companyfacts=companyfacts, rules=use_rules,
        min_filed=months_before(today, AGE_MONTHS),
    )


def draw(seed, n, out, fetch, *, now=None, exclude_ids=None, append_ids=None,
         source_label="skill_test"):
    """Stage 1: seeded draw of in-scope filers; reproducible and cached."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    excluded_ciks: set[int] = set()
    for x in (exclude_ids or ()):
        s = str(x).strip()
        if s.isdigit():
            excluded_ciks.add(int(s))
    raw_entries = ticker_entries(fetch(TICKER_URL))
    by_cik: dict[int, dict] = {}
    for ent in raw_entries:
        cik = int(ent["cik"])
        cand = {**ent, "cik": cik}
        prev = by_cik.get(cik)
        if prev is None or (
            "-" in cand["ticker"], len(cand["ticker"]), cand["ticker"]
        ) < (
            "-" in prev["ticker"], len(prev["ticker"]), prev["ticker"]
        ):
            by_cik[cik] = cand
    entries = [by_cik[k] for k in sorted(by_cik)]
    random.Random(seed).shuffle(entries)
    rules = _tag_rules()
    firms, rejected = [], []
    counts: dict[str, int] = {}

    def _reject(ticker, reason):
        rejected.append({"ticker": ticker, "reason": reason})
        counts[reason] = counts.get(reason, 0) + 1

    for entry in entries:
        if len(firms) >= n:
            break
        if int(entry["cik"]) in excluded_ciks:
            _reject(entry["ticker"], "excluded id")
            continue
        url = SUBMISSIONS_URL.format(cik=entry["cik"])
        try:
            submissions = fetch(url)
        except Exception as exc:
            _reject(entry["ticker"], f"fetch failed: {type(exc).__name__}")
            continue
        recent = (submissions.get("filings") or {}).get("recent") or {}
        stamp = now or datetime.now(timezone.utc)
        ok, detail = in_scope(submissions.get("sic", ""), recent, stamp)
        if not ok:
            _reject(entry["ticker"], detail)
            continue
        # Fetch companyfacts to enforce the exact same USD revenue scope check as FETCH
        facts_url = FACTS_URL.format(cik=entry["cik"])
        try:
            companyfacts = fetch(facts_url)
        except Exception as exc:
            _reject(entry["ticker"], f"companyfacts fetch failed: {type(exc).__name__}")
            continue
        if not isinstance(companyfacts, dict) or "facts" not in companyfacts:
            _reject(entry["ticker"], "companyfacts has no facts")
            continue
        ok, detail = in_scope(
            submissions.get("sic", ""), recent, stamp,
            companyfacts=companyfacts, rules=rules,
        )
        if not ok:
            _reject(entry["ticker"], detail)
            continue
        firms.append({
            "ticker": entry["ticker"], "cik": entry["cik"], "name": entry["name"],
            "sic": str(submissions.get("sic", "")), "10-K date": detail, "seed": seed,
        })
    result = {
        "seed": seed, "n": n, "firms": firms, "rejected": rejected,
        "exclusion_counts": dict(sorted(counts.items())),
    }
    common.write_json(out / "draw.json", result)
    if append_ids:
        append_drawn_ids(append_ids, firms, source_label=source_label)
    return result


def load_junk(path=None):
    return json.loads(Path(path or JUNK_PATH).read_text(encoding="utf-8"))



def load_out_of_scope():
    """6th junk-style input: pre-revenue out-of-scope filer (exit 2, no review)."""
    return [{"input": "INAB", "kind": "pre_revenue", "exit": 2, "review_files": 0}]


_TRANSIENT_PATTERNS = (
    "the inference service is overloaded",
    "inference service is overloaded",
    "rate limit",
    "too many requests",
    "429",
    "502 bad gateway",
    "503 service unavailable",
    "504 gateway timeout",
    "service unavailable",
    "temporarily unavailable",
    "upstream connect error",
    "connection reset by peer",
)


def is_transient_provider_error(log: str) -> bool:
    low = (log or "").casefold()
    return any(pat in low for pat in _TRANSIENT_PATTERNS)


_USAGE_LIMIT_PATTERNS = (
    "usage limit",
    "quota exceeded",
    "exceeded your current quota",
    "billing hard limit",
    "credit balance is too low",
    "out of credits",
    "daily limit reached",
    "monthly limit reached",
    "spend limit",
    "token quota",
    "insufficient_quota",
)


def is_usage_limit_error(log: str) -> bool:
    low = (log or "").casefold()
    return any(pat in low for pat in _USAGE_LIMIT_PATTERNS)


def opencode_permission_config(*, cross_only: bool = False) -> dict:
    """OpenCode permission config denying external directories, web tools, and non-skill shell commands."""
    if cross_only:
        return {
            "permission": {
                "external_directory": "deny",
                "webfetch": "deny",
                "websearch": "deny",
                "bash": {"*": "deny"},
            }
        }
    return {
        "permission": {
            "external_directory": "deny",
            "webfetch": "deny",
            "websearch": "deny",
            "bash": {
                "*": "deny",
                "python3 *fetch.py*": "allow",
                "python3 *check.py*": "allow",
                "python3 *finish.py*": "allow",
                "python3 *audit.py*": "allow",
            },
        }
    }

def _exit_code(result):
    if isinstance(result, dict):
        return int(result.get("exit", 0))
    return int(result)


def agent_env(home, parent=None, overrides=None):
    """Fresh HOME, but the parent agent's opencode data/config folders."""
    base = dict(os.environ if parent is None else parent)
    parent_home = Path(base.get("HOME") or Path.home()).expanduser()
    data = base.get("XDG_DATA_HOME") or str(parent_home / ".local" / "share")
    config = base.get("XDG_CONFIG_HOME") or str(parent_home / ".config")
    env = dict(base)
    env.update(overrides or {})
    env["XDG_DATA_HOME"] = data
    env["XDG_CONFIG_HOME"] = config
    env["HOME"] = str(home)
    return env


def _agent_log(output):
    if isinstance(output, dict):
        stdout = str(output.get("stdout") or "")
        stderr = str(output.get("stderr") or "")
    else:
        stdout = str(getattr(output, "stdout", "") or "")
        stderr = str(getattr(output, "stderr", "") or "")
    return "".join(text if not text or text.endswith("\n") else text + "\n"
                   for text in (stdout, stderr))


def agent_error(*, log=None):
    text = str(log or "").casefold()
    return any(marker in text for marker in _AGENT_ERROR_MARKERS)


def fetch_stop_reason(run, log=""):
    """FETCH exit-2 evidence: FAILED.md or the tool output that stopped it."""
    run = Path(run)
    if (run / "passages.md").is_file():
        return None
    texts = []
    failed = run / "FAILED.md"
    try:
        texts.append(failed.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        pass
    texts.append(str(log or ""))
    for text in texts:
        low = text.casefold()
        for marker, reason in _FETCH_STOP_MARKERS.items():
            if marker in low:
                return reason
    if len(_CIK_RE.findall(str(log or ""))) >= 2:
        return "ambiguous filer"
    return None


def read_fetch_exit(run, log=""):
    """Return FETCH tool's exit code from fetch_exit_code.txt or infer from FETCH artifacts."""
    run = Path(run)
    path = run / "fetch_exit_code.txt"
    if path.is_file():
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
        if raw.lstrip("-").isdigit():
            return int(raw)
    if (run / "passages.md").is_file():
        return 0
    if fetch_stop_reason(run, log) is not None:
        return 2
    failed = run / "FAILED.md"
    if failed.is_file():
        body = failed.read_text(encoding="utf-8", errors="replace").casefold()
        if "step: fetch" in body:
            return 1
    return None


def junk_result(case, *, exit_code=0, run, log=""):
    """Stage 2: no review, and FETCH itself stopped the skill (not the agent exit)."""
    run = Path(run)
    expected_files = int(case.get("review_files", 0))
    count = len(list(run.glob("review_*.md")))
    code = int(exit_code) if exit_code is not None else None
    fetch_exit = read_fetch_exit(run, log)
    if agent_error(log=log):
        return {
            "input": case["input"], "kind": "junk", "junk_kind": case.get("kind", ""),
            "exit": code, "agent_exit": code, "fetch_exit": fetch_exit,
            "checks": {"agent_error": True, "review_files": count == expected_files},
            "pass": False, "failure_class": "agent_error",
        }
    reason = fetch_stop_reason(run, log)
    ok = count == expected_files and reason is not None
    return {
        "input": case["input"], "kind": "junk", "junk_kind": case.get("kind", ""),
        "exit": code, "agent_exit": code, "fetch_exit": fetch_exit,
        "checks": {"fetch_stop": reason, "review_files": count == expected_files},
        "pass": ok, "failure_class": "expected_reject" if ok else "junk_not_rejected",
    }


def _safe_name(value):
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("._")
    return text or "input"


def write_evidence(out, case, output, project):
    """Copy agent output and the project's text run files before temp cleanup."""
    base = Path(out) / "runs" / _safe_name(case.get("input"))
    base.mkdir(parents=True, exist_ok=True)
    log_text = _agent_log(output)
    (base / "agent.log").write_text(log_text, encoding="utf-8", newline="\n")
    code = _exit_code(output) if output is not None else None
    (base / "exit_code.txt").write_text(
        "" if code is None else f"{code}\n", encoding="utf-8", newline="\n"
    )
    run = common.run_dir(Path(project))
    fetch_exit = read_fetch_exit(run, log_text)
    if fetch_exit is not None:
        (base / "fetch_exit_code.txt").write_text(f"{fetch_exit}\n", encoding="utf-8", newline="\n")
    if not run.is_dir():
        return base
    for path in sorted(run.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(run)
        if relative.parts and relative.parts[0] == "src":
            continue
        if path.suffix.casefold() in (".html", ".htm"):
            continue
        target = base / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(path, target)
        except OSError:
            continue
    return base


def check_outputs(project, ticker):
    run = common.run_dir(Path(project))
    missing = [name for name in (f"review_{ticker}.md", f"termsheet_{ticker}.md")
               if not (run / name).is_file()]
    return {"pass": not missing, "missing": missing}


def finish_done(project, ticker):
    """FINISH succeeded: both documents written and archived (agent exit ignored)."""
    project = Path(project)
    run = common.run_dir(project)
    missing = [name for name in (f"review_{ticker}.md", f"termsheet_{ticker}.md")
               if not (run / name).is_file()]
    base = project / "credit-review" / "runs"
    archives = [path for path in base.glob("*") if path.is_dir()] if base.is_dir() else []
    archived = [str(path) for path in archives
                if (path / f"review_{ticker}.md").is_file()
                and (path / f"termsheet_{ticker}.md").is_file()]
    return {"pass": not missing and bool(archived), "missing": missing,
            "archive": bool(archives), "archived": archived}


def finish_exit_ok(exit_code, project, ticker=None):
    """Back-compat name; the agent's process exit is deliberately ignored."""
    if ticker is not None:
        return finish_done(project, ticker)
    base = Path(project) / "credit-review" / "runs"
    archives = [path for path in base.glob("*") if path.is_dir()] if base.is_dir() else []
    return {"pass": bool(archives), "archive": bool(archives)}


def _context(project, env, now):
    return finish.build_context(Path(project), {}, dict(env or {}),
                                now or datetime.now(timezone.utc))


def citation_audit(project, ticker, *, env=None, now=None):
    """Rerun tools/audit on the written review and term sheet."""
    run = common.run_dir(Path(project))
    try:
        ctx = _context(project, env, now)
        _review, _term, review_sources, term_sources = finish.render_documents(ctx)
    except Exception as exc:
        return {"pass": False, "problems": [f"rebuild failed: {type(exc).__name__}"]}
    problems = []
    for name, sources in ((f"review_{ticker}.md", review_sources),
                          (f"termsheet_{ticker}.md", term_sources)):
        path = run / name
        if not path.is_file():
            problems.append(f"missing {name}")
            continue
        problems.extend(f"{name}: {problem}" for problem in
                        audit.check(path.read_text(encoding="utf-8"), sources))
    return {"pass": not problems, "problems": problems}


def identity_pass(checks):
    """FAIL/unverifiable identities fail; absent inputs ('not computed') do not."""
    bad = {"FAIL", "unverifiable", "error"}
    return all(str(item.get("status")) not in bad for item in checks)


def identity_statuses(project, *, env=None, now=None):
    try:
        ctx = _context(project, env, now)
    except Exception as exc:
        return {"pass": False, "checks": [], "statuses": [f"rebuild failed: {type(exc).__name__}"]}
    checks = [dict(item) for item in (ctx.get("identities") or [])]
    checks.extend(dict(item) for item in (ctx.get("debt_tie") or []))
    return {"pass": identity_pass(checks), "checks": checks,
            "statuses": [str(item.get("status")) for item in checks]}


def is_ebitda_covenant(row):
    if not verdict.is_covenant(row):
        return False
    if "ebitda" in common.norm_space(str(row.get("name") or "")).casefold():
        return True
    return (str(row.get("basis") or "").strip().lower() == "earnings"
            and row.get("filing") != "prior" and verdict.is_testable(row))


def downside_problems(kept, ratios=None, rows=None):
    """T24 rule: no 'not computed' cell where an EBITDA-based covenant exists."""
    kept = [row for row in (kept or []) if isinstance(row, dict)]
    rows = rows if rows is not None else downside.table(kept, ratios or {})
    by_name = {}
    for row in rows:
        by_name.setdefault(common.norm_space(str(row.get("name") or "")).casefold(), row)
    problems = []
    for row in kept:
        if (row.get("filing") or "latest") == "prior":
            continue
        if verdict.to_decimal(row.get("level")) is None:
            continue
        if row.get("springing") and row.get("trigger_met") == "no":
            continue
        if not is_ebitda_covenant(row):
            continue
        name = verdict._name(row)
        target = by_name.get(common.norm_space(name).casefold())
        if target is None:
            problems.append(f"{name}: no downside row")
            continue
        for fall, value in (target.get("falls") or {}).items():
            text_val = str(value)
            if text_val.startswith("not computed") and not text_val.startswith("not computed (filing omits "):
                problems.append(f"{name}: not computed in downside cell {fall}")
    return problems


def downside_check(project, *, env=None, now=None):
    try:
        ctx = _context(project, env, now)
    except Exception as exc:
        return {"pass": False, "problems": [f"rebuild failed: {type(exc).__name__}"], "rows": []}
    kept = [row for row in ((ctx.get("checked") or {}).get("kept") or [])
            if isinstance(row, dict)]
    problems = downside_problems(kept, rows=ctx.get("downside") or [])
    return {"pass": not problems, "problems": problems, "rows": ctx.get("downside") or []}


def _norm_level(level):
    if level is None:
        return None
    normalized = level.normalize()
    return format(normalized, "f")


_MONEY_UNIT_SCALE = {
    "dollars": Decimal(1),
    "thousands": Decimal(1000),
    "millions": Decimal(1000000),
    "billions": Decimal(1000000000),
}


def _norm_covenant_name(name, facility=None):
    text = common.norm_space(str(name or "")).casefold()
    stripped = re.sub(r"\s*\([^)]*\)\s*$", "", text).strip()
    if stripped:
        text = stripped
    fac = common.norm_space(str(facility or "")).casefold()
    if fac and text.startswith(fac + " ") and len(text) > len(fac) + 1:
        text = text[len(fac):].strip()
    text = re.sub(r"\s*/\s*", "/", text)
    text = re.sub(r"\s*-\s*", "-", text)
    changed = True
    while changed:
        changed = False
        for prefix in ("the ", "a ", "ratio of ", "minimum ", "maximum ", "min ", "max ", "consolidated "):
            if text.startswith(prefix) and len(text) > len(prefix):
                text = text[len(prefix):].strip()
                changed = True
        for suffix in (" minimum", " maximum", " min", " max", " test", " requirement"):
            if text.endswith(suffix) and len(text) > len(suffix):
                text = text[:-len(suffix)].strip()
                changed = True
        if text.endswith(" covenant") and len(text[:-9].split()) >= 2:
            text = text[:-9].strip()
            changed = True
    return text


def _quotes_match(q1, q2):
    a = common.norm_space(str(q1 or "")).casefold()
    b = common.norm_space(str(q2 or "")).casefold()
    if not a or not b:
        return False
    return a == b or a[:60] in b or b[:60] in a


def covenant_signature(row):
    level = verdict.to_decimal(row.get("level"))
    unit = common.norm_space(str(row.get("unit") or "")).casefold()
    if level is not None and unit in _MONEY_UNIT_SCALE:
        level = level * _MONEY_UNIT_SCALE[unit]
    return (_norm_covenant_name(row.get("name"), row.get("facility")), _norm_level(level))


def _current_covenants(rows):
    return [row for row in (rows or []) if isinstance(row, dict)
            and verdict.is_covenant(row)
            and str(row.get("filing") or "") != "prior"
            and verdict.to_decimal(row.get("level")) is not None]


def _match_set_aside(row, set_aside):
    """Return stated CHECK reason if a cross covenant row matches a set-aside candidate."""
    if not set_aside or not isinstance(row, dict):
        return None
    row_quote = common.norm_space(str(row.get("quote") or "")).casefold()
    row_sig = covenant_signature(row)
    for cand in set_aside:
        if not isinstance(cand, dict) or cand.get("kind") != "covenant":
            continue
        reason = str(cand.get("reason") or "").strip()
        if not reason:
            continue
        cand_quote = common.norm_space(str(cand.get("quote") or "")).casefold()
        if row_sig == covenant_signature(cand):
            return reason
        # named candidate excuses only its own covenant name, never another covenant in same quote (L501)
        if str(cand.get("name") or "").strip() and row_sig[0] != covenant_signature(cand)[0]:
            continue
        # same passage alone is not enough: it must be the same covenant (L403)
        if row_quote and cand_quote and (row_quote[:60] in cand_quote or cand_quote[:60] in row_quote):
            return reason
    return None


def _validate_cross_row(row):
    if not isinstance(row, dict):
        return "row is not a dict"
    kind = row.get("kind")
    if kind not in rows_schema._SPEC:
        return f"invalid or missing kind {kind!r}"
    if kind == "covenant":
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            return "covenant missing string name"
        level = row.get("level")
        if level is not None and (isinstance(level, bool) or not isinstance(level, (int, float, Decimal))):
            return f"covenant level not a number: {level!r}"
        filing = row.get("filing")
        if filing is not None and filing not in ("latest", "prior"):
            return f"covenant filing invalid: {filing!r}"
    return None


def _uncompared_kept_covenants(rows):
    out = []
    for row in (rows or []):
        if not isinstance(row, dict) or not verdict.is_covenant(row):
            continue
        if str(row.get("filing") or "") == "prior":
            continue
        if verdict.to_decimal(row.get("level")) is None:
            out.append({
                "name": str(row.get("name") or ""),
                "reason": "no numeric level (cross prompt asks for numeric level only)",
            })
    return out


def cross_compare(kept_rows, cross_rows, *, set_aside=None):
    uncompared_kept = _uncompared_kept_covenants(kept_rows)
    if cross_rows is not None and not isinstance(cross_rows, list):
        return {
            "pass": False,
            "reason": "cross_rows is not a list",
            "invalid_rows": [{"index": 0, "error": "cross_rows is not a list"}],
            "kept": [covenant_signature(row) for row in _current_covenants(kept_rows)],
            "cross": [],
            "missing": [covenant_signature(row) for row in _current_covenants(kept_rows)],
            "extra": [],
            "set_aside_matches": [],
            "uncompared_kept": uncompared_kept,
            "duplicate_cross": [],
        }
    invalid_rows = []
    for idx, row in enumerate(cross_rows or []):
        err = _validate_cross_row(row)
        if err is not None:
            invalid_rows.append({"index": idx, "error": err})
    raw_kept_covs = _current_covenants(kept_rows)
    cross_covs = _current_covenants(cross_rows)
    kept_covs = []
    seen_kept = set()
    for row in raw_kept_covs:
        sig = covenant_signature(row)
        if sig in seen_kept:
            continue
        seen_kept.add(sig)
        kept_covs.append(row)
    kept = [covenant_signature(row) for row in kept_covs]

    # Deduplicate cross rows by normalized signature, retaining all quotes per signature
    dedup_entries = []
    seen_cross = {}
    duplicate_cross = []
    for row in cross_covs:
        sig = covenant_signature(row)
        if sig in seen_cross:
            duplicate_cross.append(sig)
            q = str(row.get("quote") or "")
            if q:
                seen_cross[sig]["quotes"].append(q)
            continue
        entry = {
            "sig": sig,
            "row": row,
            "quotes": [str(row.get("quote") or "")] if row.get("quote") else [],
        }
        seen_cross[sig] = entry
        dedup_entries.append(entry)
    cross = [e["sig"] for e in dedup_entries]

    # Pass 1: exact normalized (name, level) match
    matched_kept_idx = set()
    matched_cross_idx = set()
    for ci, entry in enumerate(dedup_entries):
        for ki, ksig in enumerate(kept):
            if ki not in matched_kept_idx and entry["sig"] == ksig:
                matched_kept_idx.add(ki)
                matched_cross_idx.add(ci)
                break

    # Pass 2: renamed covenant with same level, same type/direction, and same quote
    for ci, entry in enumerate(dedup_entries):
        if ci in matched_cross_idx:
            continue
        crow = entry["row"]
        clevel = entry["sig"][1]
        ctype = verdict.direction(crow)
        for ki, krow in enumerate(kept_covs):
            if ki in matched_kept_idx:
                continue
            if kept[ki][1] != clevel:
                continue
            ktype = verdict.direction(krow)
            if ktype and ctype and ktype != ctype:
                continue
            kquote = krow.get("quote")
            klevel = verdict.to_decimal(krow.get("level"))
            if klevel is not None and sum(
                    1 for n in common.numbers_in(str(kquote or "")) if n == klevel) > 1:
                continue
            if any(_quotes_match(cq, kquote) for cq in entry["quotes"]):
                matched_kept_idx.add(ki)
                matched_cross_idx.add(ci)
                break

    missing = [kept[ki] for ki in range(len(kept)) if ki not in matched_kept_idx]
    extra = []
    set_aside_matches = []
    for ci, entry in enumerate(dedup_entries):
        if ci in matched_cross_idx:
            continue
        sig = entry["sig"]
        reason = _match_set_aside(entry["row"], set_aside)
        if reason:
            set_aside_matches.append({"signature": sig, "reason": reason})
        else:
            extra.append(sig)
    reason = f"invalid cross row schema ({len(invalid_rows)} row(s))" if invalid_rows else ""
    return {
        "pass": not missing and not extra and not invalid_rows,
        "reason": reason,
        "invalid_rows": invalid_rows,
        "kept": kept,
        "cross": cross,
        "missing": missing,
        "extra": extra,
        "set_aside_matches": set_aside_matches,
        "uncompared_kept": uncompared_kept,
        "duplicate_cross": duplicate_cross,
    }


def cross_read_prompt(ticker):
    return (
        f"/credit-review {ticker}: READ step only per SKILL.md. "
        "Read all passages in credit-review/run/passages.md. "
        "Extract EVERY current debt covenant with numeric level. INCLUDE: active debt financial maintenance, minimum liquidity/cash, and springing financial maintenance covenants "
        "(step-down/step-up schedules: current/latest-period level only, 1 row per covenant); clean name without parenthetical agreement tag. "
        "EXCLUDE: repaid/terminated deals, non-numeric negative covenants, default/prepayment triggers, pricing-grid/margin step-downs, min-borrowing/utilization fee floors, "
        "stock-exchange listing rules (Nasdaq/NYSE), negative-covenant baskets/conditions (acquisitions, buybacks, restricted payments/dividends/distributions, even with a ratio test), non-financial collateral/LC/endowment/royalty pledges. "
        'Row schema: {"passage_id":"P#","kind":"covenant","quote":"verbatim","name":str,"type":"maximum"|"minimum",'
        '"basis":"earnings"|"balance_sheet"|"other","level":number|null,"reported":number|null,'
        '"unit":"ratio"|"dollars"|"thousands"|"millions"|"billions"|"percent","period_end":"YYYY-MM-DD"|null,'
        '"facility":str|null,"springing":bool,"trigger":str|null,"trigger_met":"yes"|"no"|"unknown"|null,'
        '"not_reported_reason":str|null,"filing":"latest"|"prior"}. '
        'Write only credit-review/run/cross_rows.json as {"rows": [...]} (empty: {"rows": []}). '
        "Confirm credit-review/run/cross_rows.json exists before exit. "
        "No FETCH, CHECK, FINISH, bash, or other files."
    )


def cross_read(project, ticker, model, spawn, *, env=None, timeout=RUN_TIMEOUT):
    """Stage 4 cross-read in an isolated project holding only passages.md, with log and one retry."""
    run = common.run_dir(Path(project))
    passages = run / "passages.md"
    empty = {"pass": False, "exit": None, "kept": [], "cross": [], "missing": [],
             "extra": [], "set_aside_matches": [], "reason": ""}
    if not passages.is_file():
        return {**empty, "reason": "missing passages.md"}
    prompt = cross_read_prompt(ticker)
    argv = ["opencode", "run", "-m", model, prompt]
    rows_path = run / "cross_rows.json"
    if rows_path.exists():
        rows_path.unlink()
    code = None
    logs = []
    perm_json = json.dumps(opencode_permission_config(cross_only=True))
    with tempfile.TemporaryDirectory() as iso_tmp:
        cross_project = Path(iso_tmp) / "project"
        cross_run = common.run_dir(cross_project)
        cross_run.mkdir(parents=True)
        shutil.copy2(passages, cross_run / "passages.md")
        skill_md = _ROOT / "skills" / "credit-review" / "SKILL.md"
        if skill_md.is_file():
            dst_skill = cross_project / ".agents" / "skills" / "credit-review"
            dst_skill.mkdir(parents=True, exist_ok=True)
            shutil.copy2(skill_md, dst_skill / "SKILL.md")
        (cross_project / "opencode.json").write_text(perm_json, encoding="utf-8")
        cross_rows_iso = cross_run / "cross_rows.json"
        for attempt in range(2):
            cross_env = dict(os.environ if env is None else env)
            cross_env["PWD"] = str(cross_project)
            cross_env["OPENCODE_CONFIG_CONTENT"] = perm_json
            try:
                result = spawn(argv, cwd=cross_project, env=cross_env, timeout=timeout)
            except Exception as exc:
                logs.append(f"attempt {attempt + 1} failed: {type(exc).__name__}\n")
                (run / "cross_agent.log").write_text("".join(logs), encoding="utf-8", newline="\n")
                return {**empty, "reason": f"agent failed: {type(exc).__name__}"}
            code = _exit_code(result)
            attempt_log = _agent_log(result)
            logs.append(f"=== attempt {attempt + 1} (exit {code}) ===\n{attempt_log}")
            if cross_rows_iso.is_file():
                shutil.copy2(cross_rows_iso, rows_path)
            if rows_path.is_file():
                break
            if (isinstance(result, dict) and result.get("usage_limit")) or is_usage_limit_error(attempt_log):
                (run / "cross_agent.log").write_text("".join(logs), encoding="utf-8", newline="\n")
                return {**empty, "exit": code, "reason": "usage_limit"}
    (run / "cross_agent.log").write_text("".join(logs), encoding="utf-8", newline="\n")
    if not rows_path.is_file():
        return {**empty, "exit": code, "reason": "no cross_rows.json"}
    try:
        data = json.loads(rows_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {**empty, "exit": code, "reason": "cross_rows.json malformed"}
    rows = data.get("rows") if isinstance(data, dict) else data
    checked = {}
    try:
        checked = json.loads((run / "checked.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {**empty, "exit": code, "reason": "checked.json malformed"}
    compared = cross_compare(
        checked.get("kept") or [],
        rows,
        set_aside=checked.get("set_aside") or [],
    )
    return {**compared, "pass": code == 0 and compared["pass"], "exit": code,
            "rows_file": str(rows_path)}


_PRICING_UNITS = {
    "dollar": Decimal(1), "dollars": Decimal(1),
    "thousand": Decimal(1000), "thousands": Decimal(1000),
    "million": Decimal(1000000), "millions": Decimal(1000000),
    "billion": Decimal(1000000000), "billions": Decimal(1000000000),
}


def _section_text(review_text: str, prefix: str) -> str:
    idx = review_text.find(prefix)
    if idx < 0:
        return ""
    rest = review_text[idx:]
    nxt = rest.find("\n## ", len(prefix))
    return rest[:nxt] if nxt > 0 else rest


def pricing_check(project, ticker, *, env=None):
    """W9(1) / P5: Independently recompute review Section 7 pricing figures from saved run files."""
    run = common.run_dir(Path(project))
    review_path = run / f"review_{ticker}.md"
    checked_path = run / "checked.json"
    meta_path = run / "meta.json"
    if not (review_path.is_file() and checked_path.is_file() and meta_path.is_file()):
        return {"pass": False, "reason": "missing saved run files for pricing check", "mismatches": []}
    review = review_path.read_text(encoding="utf-8")
    sec7 = _section_text(review, "## 7.")
    if not sec7:
        return {"pass": False, "reason": "missing Section 7 in review", "mismatches": []}
    checked = json.loads(checked_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    kept = [r for r in (checked.get("kept") or []) if isinstance(r, dict)]

    data_dir = _ROOT / "skills" / "credit-review" / "data"
    assump = json.loads((data_dir / "pricing_assumptions.json").read_text(encoding="utf-8"))
    rw_tbl = json.loads((data_dir / "risk_weights.json").read_text(encoding="utf-8"))["weights"]
    pd_tbl = json.loads((data_dir / "pd_table.json").read_text(encoding="utf-8"))
    pd_cats = pd_tbl.get("categories") or pd_tbl.get("pd") or {}

    # Independent largest facility amount
    facs = [r for r in kept if r.get("kind") == "facility"]
    def _fusd(r, fld):
        v = r.get(fld)
        if v is None:
            return Decimal(0)
        return Decimal(str(v)) * _PRICING_UNITS.get(str(r.get("unit") or "dollars").lower(), Decimal(1))

    largest = sorted(facs, key=lambda r: (-_fusd(r, "commitment"), -_fusd(r, "drawn"), str(r.get("name") or "")))[0] if facs else None
    exp_amount = _fusd(largest, "commitment") if largest is not None else Decimal(0)

    mismatches = []
    # Check amount consistency
    if exp_amount <= 0:
        if "not computed (no amount)" not in sec7:
            mismatches.append("expected 'not computed (no amount)' when no facility commitment > 0")
        return {"pass": not mismatches, "reason": "; ".join(mismatches), "mismatches": mismatches}
    if "not computed (no amount)" in sec7:
        mismatches.append(f"review says 'not computed (no amount)' but largest facility commitment is {exp_amount}")

    # Parse grade line from Section 7 if present
    m_grade = re.search(r"^- grade:\s*([^\s\[]+)", sec7, re.M)
    if not m_grade:
        return {"pass": not mismatches, "reason": "; ".join(mismatches), "mismatches": mismatches}
    grade_str = m_grade.group(1).strip()
    import scale as _scale
    notch_num = _scale.notch("S&P", grade_str) or _scale.notch("Moody's", grade_str) or _scale.notch("Fitch", grade_str)
    if notch_num is None:
        return {"pass": not mismatches, "reason": "; ".join(mismatches), "mismatches": mismatches}
    cat = _scale.category(notch_num)
    if cat not in pd_cats:
        return {"pass": not mismatches, "reason": "; ".join(mismatches), "mismatches": mismatches}

    pd_v = Decimal(str(pd_cats[cat]))
    lgd = Decimal(str(assump["LGD"]))
    cap_ratio = Decimal(str(assump["capital_ratio"]))
    roe_t = Decimal(str(assump["ROE_target"]))
    op_cost = Decimal(str(assump["operating_cost"]))
    fund = Decimal(str(assump["funding_cost"]))
    rw = Decimal(str(rw_tbl.get(cat, rw_tbl["unrated"])))

    el = pd_v * lgd
    cpd = rw * cap_ratio
    cap_chg = cpd * (roe_t - fund)
    floor = fund + el
    req_rate = max(floor, fund + el + cap_chg + op_cost)

    def _check_pct(label, expected_dec):
        pat = re.search(rf"^- {re.escape(label)}:\s*([+-]?\d+(?:\.\d+)?)%", sec7, re.M)
        if pat:
            got = Decimal(pat.group(1)) / Decimal(100)
            if abs(got - expected_dec) > Decimal("0.0005"):
                mismatches.append(f"{label}: review={got:.4%}, expected={expected_dec:.4%}")

    _check_pct("PD", pd_v)
    _check_pct("expected_loss", el)
    _check_pct("required_rate", req_rate)
    return {"pass": not mismatches, "reason": "; ".join(mismatches), "mismatches": mismatches}


_NO_LICENSED_PREFIX = "no licensed market data for any fiscal year to "


def model_grade_check(project, ticker, *, env=None):
    """W9(2), Amendment 2: recompute the grade from saved facts.json + meta.json through the same entry point.

    Pass only when (a) graded and every recomputed grade line is in Section 6 verbatim, or (b) no price with the
    true reason "no licensed market data for any fiscal year to <year>" and that exact line in Section 6.
    Not graded or any other state fails (a listed filer with no grade is a FAIL). "Not available" (no model
    on this device) fails only when CREDIT_REVIEW_REQUIRE_GRADE=1 (set for the scored fresh-100 run).
    """
    import model_gate as _mg
    run = common.run_dir(Path(project))
    review_path = run / f"review_{ticker}.md"
    facts_path = run / "facts.json"
    meta_path = run / "meta.json"
    if not (review_path.is_file() and facts_path.is_file() and meta_path.is_file()):
        return {"pass": False, "reason": "missing saved run files for model_grade check", "state": "error"}
    sec6 = _section_text(review_path.read_text(encoding="utf-8"), "## 6.") or ""
    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    recomp = _mg.grades(facts, meta, dict(os.environ if env is None else env))
    state = recomp.get("state")
    # A recomputed line counts as shown if Section 6 holds it raw or as the review prints it
    # (render_review._model_lines turns data markers into [model grade]).
    import render_review as _rr
    lines = [str(x) for x in (recomp.get("lines") or [])]
    shown_lines = set(sec6.splitlines())
    shown = lambda x: x in shown_lines or (_rr._model_lines({"model": {"lines": [x]}}) or [x])[0] in shown_lines
    if state == "graded":
        grade_lines = [x for x in lines if re.match(r"^Model grades: .+ predicted ", x)]
        missing = [x for x in grade_lines if not shown(x)]
        ok = bool(grade_lines) and not missing and len(grade_lines) == len(recomp.get("grades") or [])
        return {"pass": ok, "state": state, "grades": recomp.get("grades") or [],
                "reason": "" if ok else f"grade lines not in Section 6 verbatim: {missing or 'none recomputed'}"}
    if state == "no price":
        line = lines[0] if lines else ""
        true_reason = _NO_LICENSED_PREFIX in line
        ok = true_reason and shown(line)
        return {"pass": ok, "state": state, "no_licensed_data": bool(true_reason),
                "reason": "" if ok else f"no-price line {line!r} is not the no-licensed-data reason or not in Section 6"}
    line = lines[0] if lines else ""
    require = str((os.environ if env is None else env).get("CREDIT_REVIEW_REQUIRE_GRADE") or "") == "1"
    if state == "not available" and not require:
        return {"pass": True, "state": state, "reason": ""}
    return {"pass": False, "state": state or "unknown",
            "reason": f"no model grade ({state}): {line}"}


def read_opencode_spend(xdg_data_home) -> float:
    """S2 (report only, no cap): sum per-message cost from opencode.db under XDG_DATA_HOME."""
    if not xdg_data_home:
        return 0.0
    base = Path(xdg_data_home)
    candidates = [base / "opencode" / "opencode.db", base / "opencode.db"]
    db_path = next((p for p in candidates if p.is_file()), None)
    if db_path is None:
        return 0.0
    total = 0.0
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        for tbl in ("message", "messages"):
            if tbl not in tables:
                continue
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if "cost" in cols:
                row = cur.execute(f"SELECT COALESCE(SUM(cost), 0.0) FROM {tbl}").fetchone()
                total += float(row[0] or 0.0)
            elif "data" in cols:
                for (raw,) in cur.execute(f"SELECT data FROM {tbl}").fetchall():
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw) if isinstance(raw, str) else {}
                        if isinstance(obj, dict) and obj.get("cost") is not None:
                            total += float(obj["cost"])
                    except (ValueError, TypeError):
                        continue
    finally:
        conn.close()
    return round(total, 6)


def _spawn_with_watchdog(argv, cwd, env, timeout=RUN_TIMEOUT, stall_timeout=STALL_TIMEOUT):
    """S1: spawn process with no-output watchdog; kills after stall_timeout s of silence."""
    proc = subprocess.Popen(
        argv, cwd=cwd, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    out_chunks, err_chunks = [], []
    start = time.monotonic()
    last_output = start
    stalled = False
    usage_limit = False
    fds = [proc.stdout, proc.stderr]
    try:
        while fds:
            now_t = time.monotonic()
            rem_total = max(0.0, timeout - (now_t - start))
            rem_stall = max(0.0, stall_timeout - (now_t - last_output))
            wait = min(rem_total, rem_stall, 1.0)
            if rem_total <= 0:
                proc.kill()
                break
            if rem_stall <= 0:
                stalled = True
                proc.kill()
                break
            ready, _, _ = select.select(fds, [], [], wait)
            if not ready:
                if proc.poll() is not None:
                    break
                continue
            for stream in list(ready):
                chunk = os.read(stream.fileno(), 4096)
                if not chunk:
                    fds.remove(stream)
                    continue
                last_output = time.monotonic()
                if stream is proc.stdout:
                    out_chunks.append(chunk)
                else:
                    err_chunks.append(chunk)
                if is_usage_limit_error(chunk.decode("utf-8", errors="replace")):
                    usage_limit = True
                    proc.kill()
                    fds.clear()
                    break
        proc.wait(timeout=5)
    finally:
        for s in (proc.stdout, proc.stderr):
            if s:
                s.close()
    out_text = b"".join(out_chunks).decode("utf-8", errors="replace")
    err_text = b"".join(err_chunks).decode("utf-8", errors="replace")
    if not usage_limit and is_usage_limit_error(out_text + "\n" + err_text):
        usage_limit = True
    exit_val = -2 if usage_limit else (-1 if stalled else proc.returncode)
    return {
        "exit": exit_val,
        "stdout": out_text,
        "stderr": err_text,
        "stalled": stalled,
        "usage_limit": usage_limit,
    }


def check_run(project, ticker, exit_code, *, spawn, cross_model=DEFAULT_CROSS,
              env=None, now=None, timeout=RUN_TIMEOUT):
    """Stage 4: all in-scope checks, each reported independently."""
    checks = {
        "finish_exit": finish_exit_ok(exit_code, project, ticker),
        "outputs": check_outputs(project, ticker),
        "audit": citation_audit(project, ticker, env=env, now=now),
        "identities": identity_statuses(project, env=env, now=now),
        "downside": downside_check(project, env=env, now=now),
        "cross_read": cross_read(project, ticker, cross_model, spawn, env=env, timeout=timeout),
        "pricing": pricing_check(project, ticker, env=env),
        "model_grade": model_grade_check(project, ticker, env=env),
    }
    return {"pass": all(item["pass"] for item in checks.values()), "checks": checks}


def _failure_class(checks, *, has_rows: bool = True, has_failed_md: bool = False,
                   fetch_exit: int | None = None):
    if not has_rows and fetch_exit not in (None, 0):
        return f"fetch_exit_{fetch_exit}"
    if not has_rows and not has_failed_md:
        return "no_rows"
    for name in ("finish_exit", "outputs", "audit", "identities", "downside", "cross_read", "pricing", "model_grade"):
        if not checks[name]["pass"]:
            return name
    return "unknown"


def run_input(case, *, model, cross_model, spawn, install_fn=None, now=None, env=None,
              out=None, timeout=RUN_TIMEOUT, max_retries=3, backoff=(2.0, 5.0),
              sleep=time.sleep):
    """Stage 3: fresh project and HOME, install skill, run agent (with transient retry), check output."""
    perm_json = json.dumps(opencode_permission_config(cross_only=False))
    attempt_logs = []
    attempts_limit = max(1, int(max_retries))
    for attempt in range(attempts_limit):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            project, home = root / "project", root / "home"
            project.mkdir()
            home.mkdir()
            child_env = agent_env(home, os.environ, env)
            child_env["PWD"] = str(project)
            child_env["OPENCODE_CONFIG_CONTENT"] = perm_json
            (project / "opencode.json").write_text(perm_json, encoding="utf-8")
            installer = install_fn or install.main
            installer(["--agents", "opencode", "--project", str(project), "--skip-model"],
                      home, child_env)
            prompt = f"/credit-review {case['input']}"
            argv = ["opencode", "run", "-m", model, prompt]
            output = spawn(argv, cwd=project, env=child_env, timeout=timeout)
            code = _exit_code(output)
            log = _agent_log(output)
            run = common.run_dir(project)
            fetch_exit = read_fetch_exit(run, log)
            has_failed_md = (run / "FAILED.md").is_file()
            attempt_logs.append(f"=== attempt {attempt + 1} (exit {code}) ===\n{log}")
            usage_limit = (
                bool(isinstance(output, dict) and output.get("usage_limit"))
                or (is_usage_limit_error(log) and not has_failed_md)
            )
            stalled = (
                not usage_limit
                and bool(isinstance(output, dict) and output.get("stalled"))
                and not has_failed_md
                and not (run / "checked.json").is_file()
            )
            transient = not usage_limit and is_transient_provider_error(log) and not has_failed_md
            if (transient or stalled) and attempt + 1 < attempts_limit:
                delay = backoff[min(attempt, len(backoff) - 1)] if backoff else 0
                if delay:
                    sleep(delay)
                continue

            combined_output = dict(output) if isinstance(output, dict) else {"exit": code}
            if len(attempt_logs) > 1:
                combined_output["stdout"] = "".join(attempt_logs)
                combined_output["stderr"] = ""

            spend_usd = read_opencode_spend(child_env.get("XDG_DATA_HOME"))
            if usage_limit:
                result = {
                    "input": case["input"], "kind": case.get("kind") or "in_scope",
                    "exit": code, "agent_exit": code, "fetch_exit": fetch_exit,
                    "attempts": attempt + 1, "stalls": 0, "spend_usd": spend_usd,
                    "checks": {"usage_limit": {"pass": False}},
                    "pass": False, "failure_class": "usage_limit",
                }
            elif stalled:
                result = {
                    "input": case["input"], "kind": case.get("kind") or "in_scope",
                    "exit": code, "agent_exit": code, "fetch_exit": fetch_exit,
                    "attempts": attempt + 1, "stalls": attempt + 1, "spend_usd": spend_usd,
                    "checks": {"provider_stall": {"pass": False}},
                    "pass": False, "failure_class": "provider_stall",
                }
            elif transient:
                result = {
                    "input": case["input"], "kind": case.get("kind") or "in_scope",
                    "exit": code, "agent_exit": code, "fetch_exit": fetch_exit,
                    "attempts": attempt + 1,
                    "checks": {"provider_transient": {"pass": False}},
                    "pass": False, "failure_class": "provider_transient",
                }
            elif case.get("kind") in ("junk", "pre_revenue"):
                result = junk_result(case, exit_code=code, run=run, log=log)
                result["kind"] = case.get("kind")
            elif agent_error(log=log) and not has_failed_md:
                result = {
                    "input": case["input"], "kind": case.get("kind") or "in_scope",
                    "exit": code, "agent_exit": code, "fetch_exit": fetch_exit,
                    "checks": {"agent_error": {"pass": False}},
                    "pass": False, "failure_class": "agent_error",
                }
            else:
                checked = check_run(project, case["input"], code, spawn=spawn,
                                    cross_model=cross_model, env=child_env, now=now,
                                    timeout=timeout)
                checks = checked["checks"]
                has_rows = (run / "rows.json").is_file()
                fc = "ok" if checked["pass"] else _failure_class(
                    checks, has_rows=has_rows, has_failed_md=has_failed_md,
                    fetch_exit=fetch_exit,
                )
                result = {
                    "input": case["input"], "kind": "in_scope", "exit": code,
                    "agent_exit": code, "fetch_exit": fetch_exit,
                    "attempts": attempt + 1, "stalls": 0, "spend_usd": spend_usd,
                    "checks": checks, "pass": checked["pass"],
                    "failure_class": fc,
                }
            if out is not None:
                ev = write_evidence(out, case, combined_output, project)
                if len(attempt_logs) > 1:
                    for idx, alog in enumerate(attempt_logs, 1):
                        (ev / f"attempt_{idx}.log").write_text(alog, encoding="utf-8", newline="\n")
            return result
        finally:
            tmp.cleanup()

def warmup_agent(model, spawn, *, env=None, timeout=60):
    """Run one sequential opencode call before parallel pool to avoid fresh-host SQLite races."""
    tmp = tempfile.TemporaryDirectory()
    try:
        root = Path(tmp.name)
        child_env = agent_env(root, os.environ, env)
        return spawn(["opencode", "run", "-m", model, "Reply OK."],
                     cwd=root, env=child_env, timeout=timeout)
    finally:
        tmp.cleanup()


def summary_text(results, n, *, junk_n=None, pre_rev_n=None, model=None, cross_model=None):
    in_scope_rows = [item for item in results if item["kind"] == "in_scope"]
    junk = [item for item in results if item["kind"] == "junk"]
    pre_rev = [item for item in results if item["kind"] == "pre_revenue"]
    kept = sum(1 for item in in_scope_rows if item["pass"])
    rejected = sum(1 for item in junk if item["pass"])
    jn = junk_n if junk_n is not None else 5
    header = f"in-scope pass {kept}/{n}; junk pass {rejected}/{jn}"
    pn = pre_rev_n if pre_rev_n is not None else len(pre_rev)
    if pn > 0 or pre_rev:
        pre_ok = sum(1 for item in pre_rev if item["pass"])
        header += f"; pre-revenue pass {pre_ok}/{pn}"
    lines = [header, "", "failure classes:"]
    groups = {}
    for item in results:
        if not item["pass"]:
            groups.setdefault(item.get("failure_class") or "unknown", []).append(item["input"])
    if groups:
        lines.extend(f"- {name}: {len(group)}" for name, group in sorted(groups.items()))
    else:
        lines.append("- none")
    if model or cross_model:
        lines.append("")
        lines.append(f"models: agent={model or 'unspecified'}; cross_read={cross_model or model or 'unspecified'}")
    comp_total = 0
    uncomp_total = 0
    for item in in_scope_rows:
        cr = (item.get("checks") or {}).get("cross_read") or {}
        comp_total += len(cr.get("kept") or [])
        uncomp_total += len(cr.get("uncompared_kept") or [])
    if in_scope_rows:
        lines.append(f"covenants: compared={comp_total}; uncompared={uncomp_total}")
        p_ok = sum(1 for r in in_scope_rows if ((r.get("checks") or {}).get("pricing") or {}).get("pass"))
        m_ok = sum(1 for r in in_scope_rows if ((r.get("checks") or {}).get("model_grade") or {}).get("pass"))
        lines.append(f"pricing pass {p_ok}/{len(in_scope_rows)}; model_grade pass {m_ok}/{len(in_scope_rows)}")
    total_attempts = sum(int(r.get("attempts") or 1) for r in results)
    total_stalls = sum(int(r.get("stalls") or 0) for r in results)
    total_spend = sum(float(r.get("spend_usd") or 0.0) for r in results)
    lines.append(f"attempts: {total_attempts}; stalls: {total_stalls}; spend_usd: {total_spend:.4f}")
    return "\n".join(lines) + "\n"


def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def write_outputs(out, results, n, *, junk_n=None, pre_rev_n=None, model=None, cross_model=None):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    common.write_json(out / "results.json", _jsonable(results))
    (out / "summary.md").write_text(
        summary_text(results, n, junk_n=junk_n, pre_rev_n=pre_rev_n,
                     model=model, cross_model=cross_model),
        encoding="utf-8", newline="\n",
    )


def exit_code(results, n, *, junk_n=None, pre_rev_n=None):
    in_scope_rows = [item for item in results if item["kind"] == "in_scope"]
    junk = [item for item in results if item["kind"] == "junk"]
    pre_rev = [item for item in results if item["kind"] == "pre_revenue"]
    jn = junk_n if junk_n is not None else 5
    pn = pre_rev_n if pre_rev_n is not None else len(pre_rev)
    return 0 if (
        sum(1 for item in in_scope_rows if item["pass"]) == n
        and sum(1 for item in junk if item["pass"]) == jn
        and sum(1 for item in pre_rev if item["pass"]) == pn
    ) else 1


def merge_shards(shard_dirs, out, n=None):
    """Join shard results into one results.json, summary.md, and combined exit code."""
    merged = []
    seen = set()
    draw_hashes = set()
    drawn_tickers = None
    for shard_dir in shard_dirs:
        sdir = Path(shard_dir)
        draw_p = sdir / "draw.json"
        if draw_p.is_file():
            raw_d = draw_p.read_bytes()
            draw_hashes.add(hashlib.sha256(raw_d).hexdigest())
            d_obj = json.loads(raw_d.decode("utf-8"))
            if isinstance(d_obj, dict) and isinstance(d_obj.get("firms"), list):
                drawn_tickers = [f["ticker"] for f in d_obj["firms"]]
        path = sdir / "results.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        for row in rows:
            if row.get("draw_sha256"):
                draw_hashes.add(str(row["draw_sha256"]))
            key = (row.get("kind"), row.get("input"))
            if key in seen:
                raise ValueError(f"duplicate input across shards: {key}")
            seen.add(key)
            merged.append(row)
    if len(draw_hashes) > 1:
        raise ValueError(f"shards have different draws: {sorted(draw_hashes)}")
    if drawn_tickers is not None:
        got_in_scope = {r.get("input") for r in merged if r.get("kind") == "in_scope"}
        missing_drawn = [t for t in drawn_tickers if t not in got_in_scope]
        if missing_drawn:
            raise ValueError(f"missing drawn inputs in shard merge: {missing_drawn}")
    expected_n = n if n is not None else sum(1 for r in merged if r.get("kind") == "in_scope")
    expected_junk = sum(1 for r in merged if r.get("kind") == "junk") or 5
    expected_pre = sum(1 for r in merged if r.get("kind") == "pre_revenue")
    write_outputs(out, merged, expected_n, junk_n=expected_junk, pre_rev_n=expected_pre)
    return exit_code(merged, expected_n, junk_n=expected_junk, pre_rev_n=expected_pre), merged


def main(argv=None, *, fetch=None, spawn=None, runner=None, now=None, warmup=None):
    args = parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.merge:
        try:
            code, _ = merge_shards(
                args.merge, out,
                n=args.n if "--n" in (argv or sys.argv[1:]) else None,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        return code
    if args.draw_file is not None:
        raw_draw = Path(args.draw_file).read_bytes()
        draw_sha256 = hashlib.sha256(raw_draw).hexdigest()
        drawn = json.loads(raw_draw.decode("utf-8"))
        (out / "draw.json").write_bytes(raw_draw)
    else:
        client = fetch or make_fetcher(out / "cache")
        exclude_ids = load_exclude_ids(args.exclude_ids)
        append_path = None if args.append_ids == "-" else args.append_ids
        drawn = draw(
            args.seed, args.n, out, client, now=now or datetime.now(timezone.utc),
            exclude_ids=exclude_ids, append_ids=append_path, source_label=args.source_label,
        )
        draw_sha256 = hashlib.sha256((out / "draw.json").read_bytes()).hexdigest()
    if args.dry_draw:
        return 0
    cases = [{"kind": "in_scope", "input": firm["ticker"], "firm": firm}
             for firm in drawn["firms"]]
    cases.extend(dict(case, kind="junk") for case in load_junk())
    cases.extend(dict(case) for case in load_out_of_scope())
    if args.shard:
        cases = select_shard(cases, args.shard)
    agent = spawn or _spawn
    work = runner or run_input
    do_warmup = (warmup if warmup is not None else (not args.no_warmup and spawn is None and runner is None))
    if do_warmup and cases:
        warmup_agent(args.agent_model, agent)
    abort_event = threading.Event()

    def _run_case(case):
        if abort_event.is_set():
            return {
                "input": case["input"], "kind": case.get("kind") or "in_scope",
                "exit": -2, "agent_exit": -2, "fetch_exit": None,
                "attempts": 0, "stalls": 0, "spend_usd": 0.0,
                "checks": {"usage_limit": {"pass": False}},
                "pass": False, "failure_class": "usage_limit",
            }
        res = (
            work(case, model=args.agent_model, cross_model=args.cross_model,
                 spawn=agent, now=now, out=out, timeout=args.timeout)
            if runner is None
            else work(case, model=args.agent_model, cross_model=args.cross_model,
                      spawn=agent, now=now, out=out)
        )
        if isinstance(res, dict) and res.get("failure_class") == "usage_limit":
            abort_event.set()
        return res

    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = [pool.submit(_run_case, case) for case in cases]
        results = [future.result() for future in futures]
    for item in results:
        if isinstance(item, dict):
            item["draw_sha256"] = draw_sha256
    in_n = len([c for c in cases if c["kind"] == "in_scope"]) if args.shard else len(drawn["firms"])
    jn = len([c for c in cases if c["kind"] == "junk"]) if args.shard else len(load_junk())
    pn = len([c for c in cases if c["kind"] == "pre_revenue"])
    write_outputs(out, results, in_n, junk_n=jn, pre_rev_n=pn)
    return exit_code(results, in_n, junk_n=jn, pre_rev_n=pn)

def _spawn(argv, *, cwd, env=None, timeout=RUN_TIMEOUT):
    try:
        proc = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        out_text = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout.decode("utf-8", errors="replace") if exc.stdout else "")
        err_text = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr.decode("utf-8", errors="replace") if exc.stderr else "")
        suffix = f"timeout after {timeout}s"
        stderr = f"{err_text}\n{suffix}".strip() if err_text else suffix
        return {"exit": 124, "stdout": out_text, "stderr": stderr}
    return {"exit": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


if __name__ == "__main__":
    sys.exit(main())
