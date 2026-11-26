"""Fixed leak-free grade boundary CLI (run as the data user in the pinned model venv).

Reads only public facts.json + meta.json; outputs ONLY state, grades, reason, and lines.
Never emits a market input, a stock key, a price field or any other licensed value.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import infer

_ALLOWED_KEYS = frozenset({"state", "grades", "reason", "lines", "date", "missing"})


def sanitize_response(raw: dict) -> dict:
    """Keep only state, grades (agency/notch/grade/category), reason, and lines."""
    state = str(raw.get("state") or "not available")
    grades = []
    for row in raw.get("grades") or []:
        if isinstance(row, dict):
            grades.append({
                "agency": row.get("agency"),
                "notch": row.get("notch"),
                "grade": row.get("grade"),
                "category": row.get("category"),
            })
    lines = [str(x) for x in (raw.get("lines") or [])]
    reason = str(raw.get("reason") or "")
    if not reason and lines and state != "graded":
        reason = lines[0]
    out = {"state": state, "grades": grades, "reason": reason, "lines": lines}
    if state == "no price" and raw.get("date"):
        out["date"] = str(raw["date"])
    if state == "not graded" and raw.get("missing"):
        out["missing"] = [str(m) for m in raw["missing"]]
    return out


def run_grade(facts_path: Path, meta_path: Path, model_dir: Path, price_dir: Path | None = None,
              companyfacts: Path | None = None) -> dict:
    facts = json.loads(Path(facts_path).read_text(encoding="utf-8"))
    meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    env = dict(os.environ)
    env["CREDIT_REVIEW_MODEL_DIR"] = str(model_dir)
    if price_dir is not None:
        env["CREDIT_REVIEW_PRICE_DIR"] = str(price_dir)
    try:
        if companyfacts is not None:
            # Grade from the bulk SEC file on this machine with the training snapshot code (not the fetched facts).
            raw = infer.grade_bulk(meta, Path(model_dir), env, Path(companyfacts))
        else:
            raw = infer.grade(facts, meta, Path(model_dir), env)
    except RuntimeError as exc:
        msg = str(exc)
        return {
            "state": "not graded",
            "grades": [],
            "reason": msg,
            "lines": [f"Model grades: not graded ({msg})"],
            "missing": [msg],
        }
    return sanitize_response(raw)


def combine(results: list[dict]) -> dict:
    """One answer for several agency model dirs: graded if any agency is graded; lines and grades kept in order."""
    if len(results) == 1:
        return results[0]
    graded = [r for r in results if r.get("state") == "graded"]
    first = graded[0] if graded else results[0]
    out = {"state": first.get("state"), "grades": [g for r in results for g in (r.get("grades") or [])],
           "reason": "; ".join(dict.fromkeys(r.get("reason") for r in results if r.get("reason"))),
           "lines": [line for r in results for line in (r.get("lines") or [])]}
    for key in ("date", "missing"):
        if key in first:
            out[key] = first[key]
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Leak-free model grade boundary CLI.")
    p.add_argument("--facts", type=Path, required=True)
    p.add_argument("--meta", type=Path, required=True)
    p.add_argument("--model-dir", type=Path, action="append", required=True,
                   help="one per agency; repeat for S&P, Moody's and Fitch")
    p.add_argument("--price-dir", type=Path, default=None)
    p.add_argument("--companyfacts", type=Path, default=None,
                   help="bulk SEC companyfacts.zip: grade with the training snapshot code instead of facts.json")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    out = combine([run_grade(args.facts, args.meta, d, args.price_dir, args.companyfacts) for d in args.model_dir])
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
