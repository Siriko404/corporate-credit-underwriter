"""FINISH (step 4): render the review and term sheet, audit every figure, then archive the run."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import audit
import checks51
import common
import downside
import model_gate
import pricing
import ratios
import render_review
import render_termsheet
import scale
import verdict
from ledger import Ledger

_DATA = common.SKILL / "data"
_MONEY_FLAGS = ("--amount", "--deposits", "--fees")
_FLAGS = _MONEY_FLAGS + ("--term-years", "--grade")

_POLICY_LABELS = (
    "Current statements",
    "Statements spread from XBRL and identity-checked",
    "Repayment capacity over 3 years",
    "Covenants tested",
    "Loan-level downside stress",
    "Verdict by rule",
    "Every figure cited",
)
_POLICY_STATUSES = (
    "met",
    "not met (10-K older than 15 months)",
    "met (identity residual warned in Section 4)",
    "not met (identity check unverifiable)",
    "no covenants stated",
    "not met (no covenant tested)",
    "computed ratios only (no limit to compare)",
    "not met (no downside computed)",
    "not met (no verdict)",
    "not met (no as-of date)",
)
_WARNING_LINES = (
    "- 10-K older than 15 months",
    "- later 10-Q and 8-K filings were not read",
)


class _UsageError(Exception):
    pass


def _utc(now: datetime) -> datetime:
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def parse_args(argv: list[str]) -> tuple[dict, str | None]:
    """Parse FINISH flags into pricing inputs; return (args, error) with error None on success."""
    args = {"amount": None, "term_years": None, "deposits": None, "fees": None, "grade": None}
    index = 0
    try:
        while index < len(argv):
            flag = argv[index]
            if "=" in flag and flag.split("=", 1)[0] in _FLAGS:
                name, raw = flag.split("=", 1)
            elif flag in _FLAGS:
                index += 1
                if index >= len(argv):
                    raise _UsageError(f"{flag} requires a value")
                name, raw = flag, argv[index]
            else:
                raise _UsageError(f"unknown option: {flag}")
            if name == "--term-years":
                text = str(raw).strip()
                if not text.isdigit() or int(text) < 1:
                    raise _UsageError(f"invalid term-years: {raw!r}")
                args["term_years"] = int(text)
            elif name == "--grade":
                grade = str(raw).strip()
                if scale.notch("S&P", grade) is None and not scale.is_default(grade):
                    raise _UsageError(f"invalid grade: {raw!r}")
                args["grade"] = grade
            else:
                value = common.parse_money(str(raw))
                key = name[2:]
                if key == "amount" and value <= 0:
                    raise _UsageError("--amount must be positive")
                if key in ("deposits", "fees") and value < 0:
                    raise _UsageError(f"--{key} cannot be negative")
                args[key] = value
            index += 1
    except (_UsageError, ValueError) as exc:
        return args, str(exc)
    return args, None


def load_data() -> dict:
    """Read the skill data files needed by pricing and the citation audit."""
    out = {}
    for name in ("pricing_assumptions.json", "risk_weights.json", "pd_table.json"):
        with open(_DATA / name, encoding="utf-8") as handle:
            out[name.removesuffix(".json")] = json.load(handle)
    return out


def _load_json(path: Path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _facts_by_year(facts: dict) -> dict:
    """Reshape facts.json rows into the year-keyed mapping used by checks51."""
    by_year: dict[str, dict] = {}
    for row in facts.get("rows") or []:
        if not isinstance(row, dict):
            continue
        year = str(row.get("period_end") or "")[:4]
        line = row.get("line") or row.get("id")
        if not year.isdigit() or not line:
            continue
        by_year.setdefault(year, {})[line] = {
            "value": row.get("value"),
            "unit": row.get("unit") or "USD",
            "tag": row.get("tag"),
        }
    return by_year


def _current_ratios(per_year: dict, fy_end) -> dict:
    year = int(str(fy_end)[:4]) if fy_end else None
    out = {}
    for name, values in per_year.items():
        if not isinstance(values, dict):
            continue
        out[name] = values.get(year) if year is not None else None
    return out



def _missing_xbrl(facts: dict, fy_end: str | None) -> set[str]:
    if not isinstance(facts, dict) or not fy_end:
        return set()
    year = str(fy_end)[:4]
    out = set()
    for item in facts.get("no_fact") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]).startswith(year):
            out.add(str(item[0]))
    return out


def build_context(project: Path, args: dict, env: dict, now: datetime) -> dict:
    """Assemble everything the renderers need from a checked run folder."""
    run = common.run_dir(project)
    meta = _load_json(run / "meta.json")
    facts = _load_json(run / "facts.json")
    checked = _load_json(run / "checked.json")
    kept = [row for row in (checked.get("kept") or []) if isinstance(row, dict)]
    ratio_defs = _load_json(_DATA / "ratio_defs.json")
    per_year = ratios.build(facts, ratio_defs)
    by_year = _facts_by_year(facts)
    data = load_data()
    fy_end = facts.get("fy_end") or meta.get("latest_fy_end")
    model = model_gate.grades(facts, meta, env)
    pricing_result = pricing.price(
        kept, model.get("grades") or [], {**args, "as_of": meta.get("as_of")}, data,
        filer_name=meta.get("name"),
    )
    return {
        "meta": meta,
        "facts": facts,
        "checked": checked,
        "ratios": per_year,
        "identities": checks51.identities(by_year),
        "debt_tie": checks51.debt_tie(by_year, kept),
        "verdict": verdict.decide(kept),
        "downside": downside.table(kept, _current_ratios(per_year, fy_end), missing_inputs=_missing_xbrl(facts, fy_end)),
        "model": model,
        "pricing": pricing_result,
        "data": data,
        "args": {**args, "as_of": meta.get("as_of")},
        "warnings": [],
        "limits": [
            "Public filings only; no management contact.",
            "Covenant ratios are company-reported; agreement definitions are not recomputed.",
        ],
    }


def _fixed_literals() -> list[str]:
    """Only fixed policy status texts and labels; computed counts stay cited in the ledger."""
    literals = list(_WARNING_LINES)
    literals.extend(
        f"| {label} | {status} |"
        for label in _POLICY_LABELS
        for status in _POLICY_STATUSES
    )
    return literals


def build_sources(ctx: dict, led: Ledger, rendered: str) -> dict:
    """Build the audit sources from pipeline data, never from rendered review lines."""
    kept = [row for row in ((ctx.get("checked") or {}).get("kept") or []) if isinstance(row, dict)]
    derived = {}
    for marker, _formatted, raw, _kind, _places in led.entries:
        if marker.startswith("[f:"):
            derived[marker[3:-1]] = raw
    pricing_result = ctx.get("pricing") or {}
    args = ctx.get("args") or {}
    labels = {
        "amount": "[user input]" if args.get("amount") is not None else "[desk assumption]",
        "term_years": "[user input]" if args.get("term_years") is not None else "[desk assumption]",
        "grade": "[user input]" if args.get("grade") else "[desk assumption]",
        "LGD": "[desk assumption]",
        "capital_ratio": "[desk assumption]",
        "ROE_target": "[desk assumption]",
        "operating_cost": "[desk assumption]",
        "deposit_margin": "[desk assumption]",
        "funding_cost": "[desk assumption]",
        "deposits": pricing_result.get("deposits_label") or "[labelled example]",
        "fees": pricing_result.get("fees_label") or "[labelled example]",
    }
    data = {f"{name}.json": value for name, value in (ctx.get("data") or {}).items()}
    pd_table = data.get("pd_table.json") or {}
    if not pd_table.get("categories") and pd_table.get("pd"):
        pd_table["categories"] = pd_table["pd"]
    literals = list(_fixed_literals())
    borrower_name = ((ctx.get("meta") or {}).get("name") or "").strip()
    if borrower_name:
        literals.append(f"- Borrower: {borrower_name}")
    return {
        "facts": ctx.get("facts") or {},
        "kept": {row["id"]: row for row in kept if row.get("id")},
        "derived": derived,
        "data": data,
        "ledger": led.entries,
        "labels": labels,
        "literals": literals,
    }


def render_documents(ctx: dict) -> tuple[str, str, dict, dict]:
    """Render both documents with independent ledgers and return (review, termsheet, sources, term sources)."""
    review_ledger, term_ledger = Ledger(), Ledger()
    review = render_review.render(ctx, review_ledger)
    term = render_termsheet.render(ctx, term_ledger)
    return (
        review,
        term,
        build_sources(ctx, review_ledger, review),
        build_sources(ctx, term_ledger, term),
    )


def _ticker(meta: dict) -> str:
    return str(meta.get("ticker") or f"CIK{meta.get('cik', '')}")


def _pricing_lines(review: str) -> list[str]:
    section = review.split("## 7. Loan Pricing & Whole-Client Return", 1)
    if len(section) != 2:
        return []
    return [line for line in section[1].split("\n## ", 1)[0].splitlines() if line.strip()]


def _problem_figure(problem: str) -> str:
    quoted = re.search(r"'([^']*)'", problem)
    if quoted:
        return quoted.group(1)
    valued = re.match(r"value (\S+)", problem)
    if valued:
        return valued.group(1)
    marker = re.search(r"\[[^\]]+\]", problem)
    return marker.group(0) if marker else problem


def _failing_line(text: str, problem: str, sources: dict) -> int:
    """Locate the audited occurrence, not just the first line that contains its figure."""
    figure = _problem_figure(problem)
    lines = text.splitlines()
    candidates = [index for index, line in enumerate(lines) if figure in line]
    if not candidates:
        return 0
    expected = audit.check(text, sources).count(problem)
    for index in candidates:
        masked = list(lines)
        masked[index] = masked[index].replace(figure, " " * len(figure))
        if audit.check("\n".join(masked), sources).count(problem) < expected:
            return index + 1
    return candidates[0] + 1


def _audit_reason(documents: list[tuple[str, str, list[str], dict]]) -> str:
    details = []
    total = 0
    for name, text, problems, sources in documents:
        total += len(problems)
        for problem in problems:
            if len(details) >= 5:
                break
            figure = _problem_figure(problem)
            line_no = _failing_line(text, problem, sources)
            details.append(f"{figure} ({name}:{line_no})")
    return f"citation audit failed: {total} figure(s): " + "; ".join(details)


def _archive(project: Path, run: Path, meta: dict, now: datetime) -> Path:
    base = project / "credit-review" / "runs"
    stamp = _utc(now).strftime("%Y-%m-%d_%H%M%SZ")
    name = f"{stamp}_{_ticker(meta)}"
    target = base / name
    suffix = 2
    while target.exists():
        target = base / f"{name}-{suffix}"
        suffix += 1
    shutil.copytree(run, target)
    return target


def _relative(path: Path, project: Path) -> str:
    try:
        return path.relative_to(project).as_posix()
    except ValueError:
        return path.as_posix()


def main(argv: list[str], project: Path, env: dict, now: datetime) -> int:
    project = Path(project)
    run = common.run_dir(project)
    stamp = _utc(now)
    reason = common.verify_manifest(run)
    if reason is not None:
        common.fail(run, "finish", reason, stamp)
        return 1
    args, error = parse_args(list(argv))
    if error is not None:
        print(error)
        return 2
    try:
        checked = _load_json(run / "checked.json")
    except (OSError, ValueError):
        common.fail(run, "finish", "checked.json malformed", stamp)
        return 1
    round_number = checked.get("round") if isinstance(checked, dict) else None
    if not isinstance(round_number, int) or isinstance(round_number, bool) or round_number not in (1, 2):
        common.fail(run, "finish", "checked.json malformed", stamp)
        return 1
    try:
        ctx = build_context(project, args, env, stamp)
        review, term, review_sources, term_sources = render_documents(ctx)
        review_problems = audit.check(review, review_sources)
        term_problems = audit.check(term, term_sources)
        ticker = _ticker(ctx["meta"])
        if review_problems or term_problems:
            reason = _audit_reason([
                (f"review_{ticker}.md", review, review_problems, review_sources),
                (f"termsheet_{ticker}.md", term, term_problems, term_sources),
            ])
            print(reason)
            common.fail(run, "finish", reason, stamp)
            return 1
        review_path = run / f"review_{ticker}.md"
        term_path = run / f"termsheet_{ticker}.md"
        with open(review_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(review)
        with open(term_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(term)
        failed_path = run / "FAILED.md"
        if failed_path.exists():
            failed_path.unlink()
        archive = _archive(project, run, ctx["meta"], stamp)
    except Exception:
        common.fail(run, "finish", "unexpected error in finish", stamp)
        return 1

    decision = ctx["verdict"]
    print(f"verdict: {decision.get('outcome')} (rule line {decision.get('rule_line')})")
    for line in render_review._model_lines(ctx):
        print(line)
    for line in _pricing_lines(review):
        print(line)
    print(f"kept rows: {len(ctx['checked'].get('kept') or [])}; set aside: {len(ctx['checked'].get('set_aside') or [])}")
    print(f"review: {_relative(review_path, project)}")
    print(f"termsheet: {_relative(term_path, project)}")
    print(f"archive: {_relative(archive, project)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], Path.cwd(), dict(os.environ), datetime.now(timezone.utc)))
