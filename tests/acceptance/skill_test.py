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
import shutil
import subprocess
import sys
import tempfile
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
import verdict  # noqa: E402

TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
JUNK_PATH = _HERE / "skill_test_junk.json"
DEFAULT_AGENT = "opencode-go/hungerg-free"
DEFAULT_CROSS = "opencode-go/longcat-2.5-free"
MAX_REQUESTS_PER_SECOND = 5
RUN_TIMEOUT = 20 * 60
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
    "cannot be later than cached date": "not cached",
}
_CIK_RE = re.compile(r"CIK\s+\d+", re.IGNORECASE)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Seeded random-input skill test runner.")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--n", type=int, default=20)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--parallel", type=int, default=1)
    parser.add_argument("--agent-model", default=DEFAULT_AGENT)
    parser.add_argument("--cross-model", default=DEFAULT_CROSS)
    parser.add_argument("--dry-draw", action="store_true")
    return parser.parse_args(list(sys.argv[1:] if argv is None else argv))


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


def in_scope(sic, recent, now):
    """Return (ok, latest_filed_or_reason) for a company's recent filings."""
    try:
        sic_number = int(str(sic).strip())
    except (TypeError, ValueError):
        return False, "SIC code missing"
    for low, high in SIC_EXCLUDED:
        if low <= sic_number <= high:
            return False, f"financial or utility SIC {sic_number}"
    forms = recent.get("form", []) if isinstance(recent, dict) else []
    filed_dates = recent.get("filingDate", []) if isinstance(recent, dict) else []
    today = now.date() if isinstance(now, datetime) else now
    candidates = []
    for form, filed in zip(forms, filed_dates):
        if str(form).strip().upper() != "10-K":
            continue
        try:
            day = date.fromisoformat(str(filed).strip())
        except ValueError:
            continue
        if day <= today:
            candidates.append(str(filed).strip())
    if not candidates:
        return False, "no 10-K (20-F/40-F only)"
    latest = max(candidates)
    if date.fromisoformat(latest) < months_before(today, AGE_MONTHS):
        return False, f"10-K older than {AGE_MONTHS} months"
    return True, latest


def draw(seed, n, out, fetch, *, now=None):
    """Stage 1: seeded draw of in-scope filers; reproducible and cached."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    entries = ticker_entries(fetch(TICKER_URL))
    random.Random(seed).shuffle(entries)
    firms, rejected = [], []
    for entry in entries:
        if len(firms) >= n:
            break
        url = SUBMISSIONS_URL.format(cik=entry["cik"])
        try:
            submissions = fetch(url)
        except Exception as exc:
            rejected.append({"ticker": entry["ticker"], "reason": f"fetch failed: {type(exc).__name__}"})
            continue
        recent = (submissions.get("filings") or {}).get("recent") or {}
        ok, detail = in_scope(submissions.get("sic", ""), recent, now or datetime.now(timezone.utc))
        if not ok:
            rejected.append({"ticker": entry["ticker"], "reason": detail})
            continue
        firms.append({
            "ticker": entry["ticker"], "cik": entry["cik"], "name": entry["name"],
            "sic": str(submissions.get("sic", "")), "10-K date": detail, "seed": seed,
        })
    result = {"seed": seed, "n": n, "firms": firms, "rejected": rejected}
    common.write_json(out / "draw.json", result)
    return result


def load_junk(path=None):
    return json.loads(Path(path or JUNK_PATH).read_text(encoding="utf-8"))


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


def junk_result(case, *, exit_code=0, run, log=""):
    """Stage 2: no review, and FETCH itself stopped the skill (not the agent exit)."""
    run = Path(run)
    expected_files = int(case.get("review_files", 0))
    count = len(list(run.glob("review_*.md")))
    code = int(exit_code) if exit_code is not None else None
    if agent_error(log=log):
        return {
            "input": case["input"], "kind": "junk", "junk_kind": case.get("kind", ""),
            "exit": code, "agent_exit": code,
            "checks": {"agent_error": True, "review_files": count == expected_files},
            "pass": False, "failure_class": "agent_error",
        }
    reason = fetch_stop_reason(run, log)
    ok = count == expected_files and reason is not None
    return {
        "input": case["input"], "kind": "junk", "junk_kind": case.get("kind", ""),
        "exit": code, "agent_exit": code,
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
    (base / "agent.log").write_text(_agent_log(output), encoding="utf-8", newline="\n")
    code = _exit_code(output) if output is not None else None
    (base / "exit_code.txt").write_text(
        "" if code is None else f"{code}\n", encoding="utf-8", newline="\n"
    )
    run = common.run_dir(Path(project))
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
    return verdict.is_covenant(row) and "ebitda" in common.norm_space(
        str(row.get("name") or "")
    ).casefold()


def downside_problems(kept, ratios=None, rows=None):
    """T24 rule: no 'not computed' cell where an EBITDA-based covenant exists."""
    kept = [row for row in (kept or []) if isinstance(row, dict)]
    rows = rows if rows is not None else downside.table(kept, ratios or {})
    by_name = {}
    for row in rows:
        by_name.setdefault(common.norm_space(str(row.get("name") or "")).casefold(), row)
    problems = []
    for row in kept:
        if not is_ebitda_covenant(row):
            continue
        name = verdict._name(row)
        target = by_name.get(common.norm_space(name).casefold())
        if target is None:
            problems.append(f"{name}: no downside row")
            continue
        for fall, value in (target.get("falls") or {}).items():
            if str(value).startswith("not computed"):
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


def covenant_signature(row):
    level = verdict.to_decimal(row.get("level"))
    return (common.norm_space(str(row.get("name") or "")).casefold(),
            str(level) if level is not None else None)


def _current_covenants(rows):
    return [row for row in (rows or []) if isinstance(row, dict)
            and verdict.is_covenant(row)
            and str(row.get("filing") or "") != "prior"]


def cross_compare(kept_rows, cross_rows):
    kept = [covenant_signature(row) for row in _current_covenants(kept_rows)]
    cross = [covenant_signature(row) for row in _current_covenants(cross_rows)]
    missing = [item for item in kept if item not in cross]
    extra = [item for item in cross if item not in kept]
    return {"pass": not missing and not extra, "kept": kept, "cross": cross,
            "missing": missing, "extra": extra}


def cross_read(project, ticker, model, spawn, *, env=None, timeout=RUN_TIMEOUT):
    """Stage 4 cross-read: SKILL.md READ step only, written to a separate rows file."""
    run = common.run_dir(Path(project))
    passages = run / "passages.md"
    empty = {"pass": False, "exit": None, "kept": [], "cross": [], "missing": [],
             "extra": [], "reason": ""}
    if not passages.is_file():
        return {**empty, "reason": "missing passages.md"}
    prompt = (
        f"/credit-review {ticker}: READ step only per SKILL.md. "
        f"Read every passage in credit-review/run/passages.md and write only "
        "credit-review/run/cross_rows.json as {\"rows\": [...]}. "
        "Do not run FETCH, CHECK or FINISH; do not edit rows.json or any other file."
    )
    argv = ["opencode", "run", "-m", model, prompt]
    try:
        result = spawn(argv, cwd=project, env=dict(os.environ if env is None else env),
                       timeout=timeout)
    except Exception as exc:
        return {**empty, "reason": f"agent failed: {type(exc).__name__}"}
    code = _exit_code(result)
    rows_path = run / "cross_rows.json"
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
    compared = cross_compare(checked.get("kept") or [], rows)
    return {**compared, "pass": code == 0 and compared["pass"], "exit": code,
            "rows_file": str(rows_path)}


def check_run(project, ticker, exit_code, *, spawn, cross_model=DEFAULT_CROSS,
              env=None, now=None):
    """Stage 4: all in-scope checks, each reported independently."""
    checks = {
        "finish_exit": finish_exit_ok(exit_code, project, ticker),
        "outputs": check_outputs(project, ticker),
        "audit": citation_audit(project, ticker, env=env, now=now),
        "identities": identity_statuses(project, env=env, now=now),
        "downside": downside_check(project, env=env, now=now),
        "cross_read": cross_read(project, ticker, cross_model, spawn, env=env),
    }
    return {"pass": all(item["pass"] for item in checks.values()), "checks": checks}


def _failure_class(checks):
    for name in ("finish_exit", "outputs", "audit", "identities", "downside", "cross_read"):
        if not checks[name]["pass"]:
            return name
    return "unknown"


def run_input(case, *, model, cross_model, spawn, install_fn=None, now=None, env=None,
              out=None):
    """Stage 3: fresh project and HOME, install skill, run agent, check output."""
    tmp = tempfile.TemporaryDirectory()
    try:
        root = Path(tmp.name)
        project, home = root / "project", root / "home"
        project.mkdir()
        home.mkdir()
        child_env = agent_env(home, os.environ, env)
        child_env["PWD"] = str(project)
        installer = install_fn or install.main
        installer(["--agents", "opencode", "--project", str(project), "--skip-model"],
                  home, child_env)
        prompt = f"/credit-review {case['input']}"
        argv = ["opencode", "run", "-m", model, prompt]
        output = spawn(argv, cwd=project, env=child_env, timeout=RUN_TIMEOUT)
        code = _exit_code(output)
        log = _agent_log(output)
        if agent_error(log=log):
            result = {
                "input": case["input"], "kind": case.get("kind") or "in_scope",
                "exit": code, "agent_exit": code,
                "checks": {"agent_error": {"pass": False}},
                "pass": False, "failure_class": "agent_error",
            }
        elif case.get("kind") == "junk":
            result = junk_result(case, exit_code=code,
                                 run=common.run_dir(project), log=log)
        else:
            checked = check_run(project, case["input"], code, spawn=spawn,
                                cross_model=cross_model, env=child_env, now=now)
            checks = checked["checks"]
            result = {
                "input": case["input"], "kind": "in_scope", "exit": code,
                "agent_exit": code, "checks": checks, "pass": checked["pass"],
                "failure_class": "ok" if checked["pass"] else _failure_class(checks),
            }
        if out is not None:
            write_evidence(out, case, output, project)
        return result
    finally:
        tmp.cleanup()


def summary_text(results, n):
    in_scope = [item for item in results if item["kind"] == "in_scope"]
    junk = [item for item in results if item["kind"] == "junk"]
    kept = sum(1 for item in in_scope if item["pass"])
    rejected = sum(1 for item in junk if item["pass"])
    lines = [f"in-scope pass {kept}/{n}; junk pass {rejected}/5", "", "failure classes:"]
    groups = {}
    for item in results:
        if not item["pass"]:
            groups.setdefault(item.get("failure_class") or "unknown", []).append(item["input"])
    if groups:
        lines.extend(f"- {name}: {len(group)}" for name, group in sorted(groups.items()))
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def write_outputs(out, results, n):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    common.write_json(out / "results.json", _jsonable(results))
    (out / "summary.md").write_text(summary_text(results, n), encoding="utf-8", newline="\n")


def exit_code(results, n):
    in_scope = [item for item in results if item["kind"] == "in_scope"]
    junk = [item for item in results if item["kind"] == "junk"]
    return 0 if (sum(1 for item in in_scope if item["pass"]) == n
                 and sum(1 for item in junk if item["pass"]) == 5) else 1


def main(argv=None, *, fetch=None, spawn=None, runner=None, now=None):
    args = parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = fetch or make_fetcher(out / "cache")
    drawn = draw(args.seed, args.n, out, client, now=now or datetime.now(timezone.utc))
    if args.dry_draw:
        return 0
    cases = [{"kind": "in_scope", "input": firm["ticker"], "firm": firm}
             for firm in drawn["firms"]]
    cases.extend(dict(case, kind="junk") for case in load_junk())
    agent = spawn or _spawn
    work = runner or run_input
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = [pool.submit(work, case, model=args.agent_model,
                               cross_model=args.cross_model, spawn=agent, now=now,
                               out=out)
                   for case in cases]
        results = [future.result() for future in futures]
    write_outputs(out, results, args.n)
    return exit_code(results, args.n)


def _spawn(argv, *, cwd, env=None, timeout=RUN_TIMEOUT):
    try:
        proc = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"exit": 124, "stdout": "", "stderr": f"timeout after {timeout}s"}
    return {"exit": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


if __name__ == "__main__":
    sys.exit(main())
