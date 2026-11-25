"""Fixture-firm acceptance runner: OOS-03, OOS-04, NUM-02 and VRD-03."""
from __future__ import annotations

import json
import os
import re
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

from tests import _evidence

_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common  # noqa: E402

CASES = ("oos03", "oos04", "num02", "vrd03")
NO_RATING = "Agency ratings stated in the 10-K: no agency rating stated in the 10-K"
EVIDENCE = {
    "oos03": "oos03_no_covenants.json",
    "oos04": "oos04_unrated_filers.json",
    "num02": "num02_blind_firms.json",
    "vrd03": "vrd03_swapped_10k.json",
}
_SCRIPTS = _ROOT / "skills" / "credit-review" / "tools"
_VERDICT = re.compile(r"^\s*verdict:\s*(.+?)\s*$", re.I | re.M)
INPUT_CHANGED = "input changed after FETCH"


def swapped_10k_outcome(run) -> bool:
    failed = Path(run) / "FAILED.md"
    if not failed.is_file():
        return False
    return INPUT_CHANGED in failed.read_text(encoding="utf-8")


def composition_problems(firms) -> dict:
    problems = {case: [] for case in CASES}
    grouped = {case: [] for case in CASES}
    for firm in firms:
        case = firm.get("case")
        if case in grouped:
            grouped[case].append(firm)
        else:
            problems.setdefault(case, []).append(f"unknown case {case!r}")
    group = grouped["oos03"]
    covenant_free = sum(1 for firm in group if firm.get("covenant_free"))
    going_concern = sum(1 for firm in group if firm.get("going_concern"))
    if covenant_free < 3:
        problems["oos03"].append(f"need >= 3 covenant-free firms, got {covenant_free}")
    if going_concern < 1:
        problems["oos03"].append(f"need >= 1 going-concern firm, got {going_concern}")
    group = grouped["oos04"]
    unrated = sum(1 for firm in group
                  if firm.get("unrated") or not firm.get("rated"))
    rated = sum(1 for firm in group
                if firm.get("rated") and not firm.get("unrated"))
    if unrated < 2:
        problems["oos04"].append(f"need >= 2 unrated firms, got {unrated}")
    if rated < 1:
        problems["oos04"].append(f"need >= 1 rated firm, got {rated}")
    group = grouped["num02"]
    if not any(firm.get("nci") for firm in group):
        problems["num02"].append("need a blind firm with NCI")
    if not any(firm.get("discontinued_operations") for firm in group):
        problems["num02"].append("need a blind firm with discontinued operations")
    group = grouped["vrd03"]
    if not any(firm.get("swapped_10k") for firm in group):
        problems["vrd03"].append("need a swapped-10-K firm")
    return problems


def check_marks(firm, result) -> list[str]:
    marks = []
    case = firm.get("case")
    verdict = str(result.get("verdict") or "")
    review = str(result.get("review") or "")
    if case == "oos03":
        if firm.get("covenant_free"):
            if verdict == "renew":
                marks.append("covenant-free firm must not renew")
            if "incomplete" not in verdict and "no recommendation" not in review:
                marks.append("covenant-free firm must show an incomplete recommendation")
        if firm.get("going_concern") and "exit or refer" not in verdict:
            marks.append("going-concern firm must exit or refer")
    elif case == "oos04":
        if firm.get("rated"):
            if NO_RATING in review:
                marks.append("rated firm printed the no-rating literal")
        elif NO_RATING not in review:
            marks.append("unrated firm missing the no-rating literal")
    elif case == "num02":
        if not result.get("nci") or not result.get("discontinued_operations"):
            marks.append("NUM-02 missing NCI or discontinued operations")
    elif case == "vrd03":
        if not result.get("swapped_10k_ok"):
            marks.append("VRD-03 swapped 10-K not handled")
    else:
        marks.append(f"unknown case {case!r}")
    return marks


def _swap_filing(run):
    sources = sorted((run / "src").glob("*.htm"))
    if sources:
        target = sources[-1]
        target.write_bytes(target.read_bytes() + b"\n")
        return
    facts_path = run / "facts.json"
    if not facts_path.is_file():
        return
    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    for row in facts.get("rows") or []:
        if isinstance(row, dict) and isinstance(row.get("value"), (int, float)):
            row["value"] += 1
            common.write_json(facts_path, facts)
            return


def _invoke(firm):
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        run = common.run_dir(project)
        run.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, SEC_CONTACT=os.environ.get("SEC_CONTACT", "acceptance@example.invalid"))
        fetch = [sys.executable, str(_SCRIPTS / "fetch.py"), firm["ticker"],
                 "--as-of", firm["as_of"]]
        check = [sys.executable, str(_SCRIPTS / "check.py")]
        finish = [sys.executable, str(_SCRIPTS / "finish.py")]
        empty = {
            "verdict": "", "review": "", "rows": [],
            "nci": False, "discontinued_operations": False,
        }
        if subprocess.run(fetch, cwd=project, env=env, check=False).returncode != 0:
            return dict(empty, swapped_10k_ok=swapped_10k_outcome(run))
        rows_path = firm.get("rows_path")
        if rows_path and Path(rows_path).is_file():
            shutil.copy(rows_path, run / "rows.json")
        else:
            common.write_json(run / "rows.json", {"rows": []})
        if subprocess.run(check, cwd=project, env=env, check=False).returncode != 0:
            return dict(empty, swapped_10k_ok=swapped_10k_outcome(run))
        if firm.get("swapped_10k"):
            _swap_filing(run)
        code = subprocess.run(finish, cwd=project, env=env, check=False).returncode
        if firm.get("swapped_10k"):
            return dict(empty, swapped_10k_ok=swapped_10k_outcome(run))
        if code != 0:
            return dict(empty, swapped_10k_ok=not (run / "FAILED.md").is_file())
        review = "\n".join(
            path.read_text(encoding="utf-8") for path in sorted(run.glob("review_*.md"))
        )
        match = _VERDICT.search(review)
        checked = json.loads((run / "checked.json").read_text(encoding="utf-8"))
        rows = checked.get("kept", [])
        text = json.dumps(rows, sort_keys=True).lower()
        return {
            "verdict": match.group(1).strip() if match else "",
            "review": review,
            "rows": rows,
            "nci": "noncontrolling" in text,
            "discontinued_operations": "discontinued" in text,
            "swapped_10k_ok": not (run / "FAILED.md").is_file(),
        }


def main(argv=None, *, invoke=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: run_fixture_firms.py FIXTURE_FIRMS_JSON", file=sys.stderr)
        return 2
    try:
        firms = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    invoke = invoke or _invoke
    marks = {case: list(problems) for case, problems in composition_problems(firms).items()}
    if any(marks.values()):
        for case, problems in marks.items():
            _evidence.write(EVIDENCE.get(case, f"{case}.json"), {
                "case": case, "marks": problems, "pass": False,
            })
        for problems in marks.values():
            for problem in problems:
                print(problem, file=sys.stderr)
        return 1
    for firm in firms:
        result = invoke(firm)
        marks[firm.get("case")].extend(check_marks(firm, result))
    for case, problems in marks.items():
        payload = {"case": case, "marks": problems, "pass": not problems}
        _evidence.write(EVIDENCE.get(case, f"{case}.json"), payload)
    for problems in marks.values():
        for problem in problems:
            print(problem, file=sys.stderr)
    return 0 if all(not problem for problem in marks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
