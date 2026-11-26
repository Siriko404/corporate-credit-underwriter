"""Skill-side gate for the optional rating model (s.6, VRD-04): information only, never a verdict input."""
from __future__ import annotations

import importlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import scale

_NOT_AVAILABLE = "Model grades: not available on this device"
_CAVEAT = "scores come from agency-rated companies; an unrated company may differ"


def _result(state: str, lines: list[str], grades: list[dict]) -> dict:
    return {"state": state, "lines": lines, "grades": grades}


def _not_available() -> dict:
    return _result("not available", [_NOT_AVAILABLE], [])


def _first(obj, *keys):
    if not isinstance(obj, dict):
        return None
    for key in keys:
        value = obj.get(key)
        if value is not None and value != "" and value != [] and value != {}:
            return value
    return None


def _year(value):
    if value is None:
        return None
    match = re.search(r"\d{4}", str(value))
    return int(match.group()) if match else None


def _model_error(exc: Exception) -> None:
    print(f"model error: {type(exc).__name__}", file=sys.stderr)


def _no_price(result: dict, meta: dict) -> dict:
    date = _first(result, "date", "as_of", "period_end", "fiscal_year_end")
    if date is None:
        date = _first(meta, "period_end", "fiscal_year_end", "date", "as_of")
    if date is None:
        raise ValueError
    reason = _first(result, "reason")
    line = (f"Model grades: not computed for FY end {date} ({reason})" if reason
            else f"Model grades: not computed (no licensed price data for {date})")
    return _result("no price", [line], [])


def _not_graded(result: dict) -> dict:
    missing = _first(result, "missing", "missing_inputs", "names") or []
    if isinstance(missing, str):
        names = [part.strip() for part in missing.split(",") if part.strip()]
    else:
        names = [str(name) for name in missing]
    if not names:
        raise ValueError
    line = "Model grades: not graded (missing: " + ", ".join(names) + ")"
    return _result("not graded", [line], [])


def _normalize_grades(rows) -> list[dict]:
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        agency, grade = row.get("agency"), row.get("grade")
        if agency is None and grade is None:
            continue
        notch = row.get("notch")
        if notch is None:
            notch = scale.notch(str(agency or ""), str(grade or ""))
        category = row.get("category")
        if category is None and notch is not None:
            try:
                category = scale.category(int(notch))
            except (TypeError, ValueError):
                category = ""
        out.append({"agency": agency, "notch": notch, "grade": grade, "category": category})
    return out


def _graded_lines(result: dict, grades: list[dict]) -> list[str]:
    lines = []
    for row in grades:
        detail = str(row.get("grade") or "")
        if row.get("notch") is not None:
            detail += f", notch {row['notch']}"
        if row.get("category"):
            detail += f", {row['category']}"
        lines.append(f"Model grades: {row.get('agency')} predicted {detail.strip(', ')}")

    training = _first(result, "training_window")
    if training is not None:
        lines.append(f"Model grades: training window {training}")
    testing = _first(result, "test_window")
    if testing is not None:
        lines.append(f"Model grades: test window {testing}")
    build = _first(result, "build_date", "model_build_date")
    if build is not None:
        lines.append(f"Model grades: model build date {build}")

    scores = _first(result, "test_scores")
    if scores is not None:
        line = f"Model grades: test scores {scores}"
        baselines = _first(result, "baselines")
        if baselines is not None:
            line += f" vs baselines {baselines}"
        citation = _first(result, "citation")
        if citation is not None:
            line += f" [data:{str(citation).removeprefix('data:')}]"
        lines.append(line)

    reviewed, tested = _year(_first(result, "reviewed_fy", "reviewed_year")), _year(
        _first(result, "latest_tested_year", "tested_through")
    )
    if reviewed is not None and tested is not None and reviewed > tested:
        lines.append(
            f"Model grades: review year {reviewed} is later than latest tested year {tested}"
        )

    flag = _first(result, "covariate_range_flag", "range_flag")
    if flag is True:
        lines.append(
            "Model grades: covariate outside rated training 1st-99th percentiles"
        )
    elif flag is not None:
        lines.append(f"Model grades: covariate-range flag {flag}")

    lines.append(_CAVEAT)
    return lines


def _graded(result: dict, meta: dict) -> dict:
    grades = _normalize_grades(result.get("grades"))
    canonical = result.get("lines")
    lines = (
        [str(line) for line in canonical]
        if isinstance(canonical, list) and canonical
        else _graded_lines(result, grades)
    )
    return _result("graded", lines, grades)


def _dispatch(result: dict, meta: dict) -> dict:
    state = result.get("state")
    if state is None and result.get("grades"):
        state = "graded"
    if state in ("no price", "no_price", "no-price"):
        return _no_price(result, meta)
    if state in ("not graded", "not_graded"):
        return _not_graded(result)
    if state in ("not used", "not_used"):
        return _result("not used", [], [])
    if state in ("not available", "not_available"):
        return _not_available()
    if state == "graded":
        return _graded(result, meta)
    return _not_available()


_ALLOWED_BOUNDARY_KEYS = frozenset({
    "state", "grades", "reason", "lines", "date", "missing",
})


def _call_grade_boundary(cmd_str: str, facts: dict, meta: dict) -> dict:
    """Invoke external leak-free grade boundary command (W8c) with only public facts + meta."""
    with tempfile.TemporaryDirectory() as tmp:
        # The boundary runs as the data user: it must read these two public files (SEC facts and meta only).
        os.chmod(tmp, 0o755)
        fp = Path(tmp) / "facts.json"
        mp = Path(tmp) / "meta.json"
        fp.write_text(json.dumps(facts), encoding="utf-8")
        mp.write_text(json.dumps(meta), encoding="utf-8")
        os.chmod(fp, 0o644)
        os.chmod(mp, 0o644)
        argv = shlex.split(cmd_str) + ["--facts", str(fp), "--meta", str(mp)]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(f"grade boundary exit {proc.returncode}")
        raw = json.loads(proc.stdout)
        if not isinstance(raw, dict):
            raise TypeError("grade boundary output is not a dict")
        # Defensive strip of any forbidden licensed keys
        cleaned = {k: v for k, v in raw.items() if k in _ALLOWED_BOUNDARY_KEYS}
        return _dispatch(cleaned, meta)


def grades(facts: dict, meta: dict, env: dict, importer=importlib.import_module) -> dict:
    boundary_cmd = env.get("CREDIT_REVIEW_GRADE_CMD") if isinstance(env, dict) else None
    if boundary_cmd:
        try:
            return _call_grade_boundary(str(boundary_cmd), facts, meta)
        except Exception as exc:
            _model_error(exc)
            return _not_available()
    raw_dir = env.get("CREDIT_REVIEW_MODEL_DIR") if isinstance(env, dict) else None
    if not raw_dir:
        return _not_available()
    model_dir = Path(str(raw_dir))
    if not model_dir.is_dir():
        return _not_available()
    src_dir = Path(__file__).resolve().parents[3] / "src"
    if src_dir.is_dir() and str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    try:
        infer = importer("crmodel.infer")
    except ImportError:
        return _not_available()
    grade_fn = getattr(infer, "grade", None)
    if not callable(grade_fn):
        return _not_available()
    try:
        result = grade_fn(facts, meta, model_dir, env)
        if not isinstance(result, dict):
            raise TypeError
        return _dispatch(result, meta)
    except Exception as exc:
        _model_error(exc)
        return _not_available()
