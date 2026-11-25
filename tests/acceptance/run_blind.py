"""Blind acceptance runner: FETCH-01, NUM-01 and NUM-05 on unseen US 10-K filers."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_TESTS = _HERE.parent
_ROOT = _TESTS.parent
for _path in (str(_ROOT), str(_TESTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tests import _evidence, compare_spreads, test_fetch_recall
from tests.acceptance import verify_sha256

_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
import common  # noqa: E402

P1_PATH = _TESTS / "fixtures" / "p1_firms.json"
MIN_FIRMS = 10
MIN_EVENT_FIRMS = 2
_EVENT_STRATA = frozenset({"breach", "waiver", "going_concern"})
_SCRIPTS = _ROOT / "skills" / "credit-review" / "tools"
_PCT_MIN = 0.95


def validate_firms(firms, p1_path=P1_PATH) -> list[str]:
    problems = []
    if len(firms) < MIN_FIRMS:
        problems.append(f"need >= {MIN_FIRMS} firms, got {len(firms)}")
    events = sum(
        1 for firm in firms
        if _EVENT_STRATA.intersection(firm.get("strata") or ())
    )
    if events < MIN_EVENT_FIRMS:
        problems.append(
            f"need >= {MIN_EVENT_FIRMS} breach/waiver/going-concern firms, got {events}"
        )
    path = Path(p1_path)
    if not path.is_file():
        problems.append(f"File 14 P1 list missing: {path}")
        return problems
    p1 = set(json.loads(path.read_text(encoding="utf-8")))
    for firm in firms:
        if firm.get("ticker") in p1:
            problems.append(f"firm {firm.get('ticker')} is in the File 14 P1 list")
    return problems


def _spawn(argv, *, cwd, env):
    return subprocess.run(argv, cwd=cwd, env=env, check=False).returncode


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _score_firm(ticker, as_of, truth_dir, project, env, spawn, *,
                rows_dir=None, with_num05=False):
    run = common.run_dir(project)
    run.mkdir(parents=True, exist_ok=True)
    fetch = [sys.executable, str(_SCRIPTS / "fetch.py"), ticker, "--as-of", as_of]
    if spawn(fetch, cwd=project, env=env) != 0:
        return None

    sentences = _load(truth_dir / ticker / "sentences.json")
    if not isinstance(sentences, list):
        sentences = []
    passages = (run / "passages.md").read_text(encoding="utf-8")
    recall = test_fetch_recall.recall(passages, sentences)

    spread = _load(run / "facts.json")
    spread_truth = _load(truth_dir / ticker / "spread_truth.json")
    compare = compare_spreads.compare(spread, spread_truth)
    num01_pass = (
        compare["pct"] >= _PCT_MIN
        and compare["missing_debt_current"] == 0
        and compare["bad_dep_amort"] == 0
    )
    compare["pass"] = num01_pass

    result = {"ticker": ticker, "fetch01": recall, "num01": compare}
    if not with_num05:
        return result

    rows_path = Path(rows_dir) / ticker / "rows.json" if rows_dir else None
    if rows_path is None or not rows_path.is_file():
        result["num05"] = {
            "pass": False,
            "reason": "no rows: run after AI-01 with --rows-dir",
        }
        return result
    shutil.copy(rows_path, run / "rows.json")
    for name in ("check.py", "finish.py"):
        argv = [sys.executable, str(_SCRIPTS / name)]
        code = spawn(argv, cwd=project, env=env)
        if code != 0:
            result["num05"] = {"pass": False, "problems": [f"{name} exit {code}"]}
            return result
    reviews = sorted(run.glob("review_*.md"))
    if not reviews:
        problems = ["missing review_*.md after finish"]
    else:
        review = "\n".join(
            path.read_text(encoding="utf-8") for path in reviews
        )
        checked = _load(run / "checked.json")
        sources = {
            "ledger": _load(run / "ledger.json") or [],
            "facts": spread,
            "kept": {
                row.get("id"): row for row in (checked.get("kept") or [])
                if isinstance(row, dict)
            },
            "derived": _load(run / "derived.json") or {},
            "data": {
                path.name: _load(path) for path in run.glob("data*.json")
            },
            "labels": _load(run / "labels.json") or {},
        }
        problems = audit.check(review, sources)
    result["num05"] = {"problems": problems, "pass": not problems}
    return result


def _parse_args(args):
    positional, options = [], {}
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--with-num05":
            options["with-num05"] = True
            index += 1
        elif token == "--rows-dir" and index + 1 < len(args):
            options["rows-dir"] = args[index + 1]
            index += 2
        elif token.startswith("--rows-dir="):
            options["rows-dir"] = token.split("=", 1)[1]
            index += 1
        else:
            positional.append(token)
            index += 1
    return positional, options


def main(argv=None, *, spawn=None, p1_path=P1_PATH, rows_dir=None,
         with_num05=False) -> int:
    positional, options = _parse_args(list(sys.argv[1:] if argv is None else argv))
    if len(positional) != 2:
        print("usage: run_blind.py FIRMS_JSON TRUTH_DIR "
              "[--rows-dir DIR] [--with-num05]", file=sys.stderr)
        return 2
    firms_path, truth_dir = Path(positional[0]), Path(positional[1])
    rows_dir = rows_dir or options.get("rows-dir")
    with_num05 = with_num05 or options.get("with-num05", False)
    spawn = spawn or _spawn
    try:
        firms = json.loads(firms_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if not verify_sha256(truth_dir):
        print("truth hash mismatch", file=sys.stderr)
        return 1
    problems = validate_firms(firms, p1_path)
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1

    env = dict(os.environ, SEC_CONTACT=os.environ.get("CR_DEV_CONTACT", "acceptance@example.invalid"))
    fetch01, num01, num05 = [], [], []
    passed = num05_pass = True
    with tempfile.TemporaryDirectory() as tmp:
        for firm in firms:
            ticker, as_of = firm["ticker"], firm["as_of"]
            result = _score_firm(
                ticker, as_of, truth_dir, Path(tmp) / ticker, env, spawn,
                rows_dir=rows_dir, with_num05=with_num05,
            )
            if result is None:
                passed = False
                continue
            fetch01.append({"ticker": ticker, **result["fetch01"]})
            num01.append({"ticker": ticker, **result["num01"]})
            passed = passed and result["fetch01"]["pass"] and result["num01"]["pass"]
            if "num05" in result:
                num05.append({"ticker": ticker, **result["num05"]})
                num05_pass = num05_pass and result["num05"]["pass"]
                passed = passed and result["num05"]["pass"]

    _evidence.write("fetch01_passage_recall.json", {"firms": fetch01, "pass": passed})
    _evidence.write("num01_xbrl_accuracy.json", {"firms": num01, "pass": passed})
    _evidence.write("num05_cite_audit.json", {
        "firms": num05, "pass": num05_pass, "scored": with_num05,
    })
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
