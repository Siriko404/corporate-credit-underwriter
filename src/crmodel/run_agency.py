"""Single-command per-agency driver (sp, moodys, fitch): labels, split plan, test lock, fit, and RESULTS-A.md."""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

from . import metrics, moodys_csv, results

AGENCY_CANON = {
    "sp": "S&P",
    "moodys": "Moody's",
    "fitch": "Fitch",
}
DEFAULT_MIN_LABELS = 10


class TestLockError(RuntimeError):
    """Raised when test rows have already been read (test_read.json exists)."""


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")


def _load_panel_meta(panel_path: Path, agency_label: str) -> list[dict]:
    """Read only agency/year/date metadata to build the split plan without reading test features."""
    payload = json.loads(Path(panel_path).read_text(encoding="utf-8"))
    rows = payload.get("rows", payload) if isinstance(payload, dict) else payload
    meta = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("agency") or "").casefold() != agency_label.casefold():
            continue
        fy = int(row.get("fy") or row.get("fiscal_year") or str(row.get("filed") or "0000")[:4])
        filed = str(row.get("filed") or row.get("filing_date") or "")[:10]
        meta.append({"fy": fy, "filed": filed})
    return meta


def _filter_window(rows: list[dict], agency_key: str) -> list[dict]:
    if agency_key != "moodys":
        return rows
    cutoff = "2024-11-30"
    out = []
    for row in rows:
        filed = str(row.get("filed") or row.get("filing_date") or "")[:10]
        if filed and filed > cutoff:
            continue
        out.append(row)
    return out


def plan_split(meta_rows: list[dict], agency_key: str) -> dict:
    """Build strict temporal split plan (train/val/test years and counts) before reading any test row."""
    scoped = _filter_window(meta_rows, agency_key)
    by_year = collections.Counter(row["fy"] for row in scoped)
    years = sorted(by_year)
    if len(years) < 3:
        return {
            "agency": AGENCY_CANON[agency_key],
            "status": "not_linked",
            "reason": f"fewer than 3 fiscal years ({len(years)})",
            "train_years": [], "val_years": [], "test_years": [],
            "counts": {"train": 0, "val": 0, "test": 0},
        }
    test_years = years[-1:]
    val_years = years[-2:-1]
    train_years = years[:-2]
    return {
        "agency": AGENCY_CANON[agency_key],
        "status": "locked",
        "train_years": train_years,
        "val_years": val_years,
        "test_years": test_years,
        "counts": {
            "train": sum(by_year[y] for y in train_years),
            "val": sum(by_year[y] for y in val_years),
            "test": sum(by_year[y] for y in test_years),
        },
        "test_window_end": "2024-11" if agency_key == "moodys" else None,
    }


def _naive_probs(train_notches: list[int], n_test: int) -> np.ndarray:
    counts = np.zeros(21, dtype=float)
    for n in train_notches:
        if 1 <= int(n) <= 21:
            counts[int(n) - 1] += 1.0
    total = counts.sum()
    dist = counts / total if total > 0 else np.full(21, 1.0 / 21.0)
    return np.tile(dist, (n_test, 1))


def _fit_simple_model(train_rows: list[dict], test_rows: list[dict], feature_names: list[str]) -> np.ndarray:
    """Deterministic ridge-centroid softmax scorer (stdlib+numpy) used when sklearn is absent or in synthetic runs."""
    X_tr = np.array([[float(r.get("features", r).get(f) or 0.0) for f in feature_names] for r in train_rows], dtype=float)
    y_tr = np.array([int(r["notch"]) for r in train_rows], dtype=int)
    X_te = np.array([[float(r.get("features", r).get(f) or 0.0) for f in feature_names] for r in test_rows], dtype=float)
    mean = X_tr.mean(axis=0)
    std = X_tr.std(axis=0)
    std[std == 0] = 1.0
    Z_tr = (X_tr - mean) / std
    Z_te = (X_te - mean) / std
    # Ridge regression to notch + Gaussian kernel over 21 notches
    lam = 1.0
    A = Z_tr.T @ Z_tr + lam * np.eye(Z_tr.shape[1])
    b = Z_tr.T @ y_tr.astype(float)
    w = np.linalg.solve(A, b)
    intercept = float(y_tr.mean() - mean @ (w / std))
    preds = Z_te @ w + y_tr.mean()
    resid = float(np.std(y_tr - (Z_tr @ w + y_tr.mean())))
    sigma = max(resid, 0.75)
    grid = np.arange(1, 22, dtype=float)[None, :]
    logits = -0.5 * ((preds[:, None] - grid) / sigma) ** 2
    logits -= logits.max(axis=1, keepdims=True)
    probs = np.exp(logits)
    probs /= probs.sum(axis=1, keepdims=True)
    return probs


def _update_results_md(path_md: Path, agency_label: str, *, status_line: str | None = None,
                       table_block: str | None = None, extra_notes: list[str] | None = None) -> None:
    path_md.parent.mkdir(parents=True, exist_ok=True)
    existing = path_md.read_text(encoding="utf-8") if path_md.is_file() else "# Model results\n"
    marker_start = f"<!-- agency:{agency_label}:start -->"
    marker_end = f"<!-- agency:{agency_label}:end -->"
    parts = [marker_start, f"## {agency_label}"]
    if status_line:
        parts.append(status_line)
    if table_block:
        parts.append(table_block.strip())
    for note in extra_notes or ():
        if note not in parts:
            parts.append(note)
    parts.append(marker_end)
    block = "\n".join(parts) + "\n"
    if marker_start in existing and marker_end in existing:
        head, tail = existing.split(marker_start, 1)
        _, after = tail.split(marker_end, 1)
        updated = head.rstrip() + "\n\n" + block + after.lstrip("\n")
    else:
        updated = existing.rstrip() + "\n\n" + block
    path_md.write_text(updated.rstrip() + "\n", encoding="utf-8", newline="\n")


def run_agency(
    agency: str,
    *,
    panel_path: Path | str,
    out_dir: Path | str,
    results_md: Path | str,
    min_labels: int = DEFAULT_MIN_LABELS,
    fit_fn=None,
    build_date: str | None = None,
) -> dict:
    agency_key = agency.strip().lower()
    if agency_key not in AGENCY_CANON:
        raise ValueError(f"unsupported agency: {agency!r}")
    agency_label = AGENCY_CANON[agency_key]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    panel_path = Path(panel_path)
    results_md = Path(results_md)
    lock_path = out / "test_read.json"

    # Check if test rows were already read BEFORE touching test data
    if lock_path.is_file():
        raise TestLockError(f"test rows already read: {lock_path}")

    # Step 1: inspect only metadata to verify link coverage and write split_plan.json BEFORE reading test rows
    meta_rows = _load_panel_meta(panel_path, agency_label)
    extra_notes = [moodys_csv.test_window_note()] if agency_key == "moodys" else []
    if len(meta_rows) < min_labels:
        reason = f"only {len(meta_rows)} linked labels (minimum {min_labels})"
        status_line = f"{agency_key}: not linked: {reason}"
        plan = {
            "agency": agency_label, "agency_key": agency_key,
            "status": "not_linked", "reason": reason,
            "linked_labels": len(meta_rows),
        }
        _write_json(out / "split_plan.json", plan)
        _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes)
        return plan

    plan = plan_split(meta_rows, agency_key)
    if plan.get("status") != "locked":
        reason = plan.get("reason") or "insufficient years for temporal split"
        status_line = f"{agency_key}: not linked: {reason}"
        _write_json(out / "split_plan.json", plan)
        _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes)
        return plan

    # Write split plan BEFORE reading any test row
    _write_json(out / "split_plan.json", plan)

    # Step 2: load full panel rows and lock test_read.json on single test read
    payload = json.loads(panel_path.read_text(encoding="utf-8"))
    all_rows = payload.get("rows", payload) if isinstance(payload, dict) else payload
    agency_rows = _filter_window(
        [r for r in all_rows if isinstance(r, dict) and str(r.get("agency") or "").casefold() == agency_label.casefold()],
        agency_key,
    )
    train_years = set(plan["train_years"])
    val_years = set(plan["val_years"])
    test_years = set(plan["test_years"])
    train_rows = [r for r in agency_rows if int(r.get("fy") or 0) in (train_years | val_years)]
    test_rows = [r for r in agency_rows if int(r.get("fy") or 0) in test_years]

    # Write test_read.json lock immediately when test rows are read once
    test_digest = hashlib.sha256(
        json.dumps(test_rows, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    _write_json(lock_path, {
        "agency": agency_label,
        "agency_key": agency_key,
        "test_years": sorted(test_years),
        "test_count": len(test_rows),
        "sha256": test_digest,
        "read_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })

    if not train_rows or not test_rows:
        reason = "empty train or test split"
        status_line = f"{agency_key}: not linked: {reason}"
        _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes)
        return {"agency": agency_label, "status": "not_linked", "reason": reason}

    sample_feats = train_rows[0].get("features", train_rows[0])
    feature_names = sorted(
        k for k, v in sample_feats.items()
        if k not in ("agency", "cik", "fy", "fiscal_year", "filed", "filing_date", "notch", "grade")
        and isinstance(v, (int, float))
    )
    y_train = np.array([int(r["notch"]) for r in train_rows], dtype=int)
    y_true = np.array([int(r["notch"]) for r in test_rows], dtype=int)
    model_probs = (
        fit_fn(train_rows, test_rows, feature_names)
        if fit_fn is not None
        else _fit_simple_model(train_rows, test_rows, feature_names)
    )
    base_scores = metrics.baseline(y_train, y_true)
    model_scores = metrics.scores(model_probs, y_true, y_train)
    bdate = build_date or dt.date.today().isoformat()
    train_win = [min(plan["train_years"]), max(plan["val_years"])]
    test_win = [min(plan["test_years"]), max(plan["test_years"])]
    all_scores = {
        (agency_label, "baseline", "set2"): {
            **base_scores, "n": len(test_rows), "train_window": train_win,
            "test_window": test_win, "build_date": bdate,
        },
        (agency_label, "oprobit", "set2"): {
            **model_scores, "baseline": base_scores, "n": len(test_rows),
            "train_window": train_win, "test_window": test_win, "build_date": bdate,
        },
    }
    tmp_md = out / f"results_{agency_key}.md"
    results.export(all_scores, ("oprobit", "set2"), out / "results_a.json", tmp_md)
    table_lines = [l for l in tmp_md.read_text(encoding="utf-8").splitlines() if l.startswith("|")]
    _update_results_md(
        results_md, agency_label,
        table_block="\n".join(table_lines),
        extra_notes=extra_notes,
    )
    return {
        "agency": agency_label,
        "status": "ok",
        "split_plan": plan,
        "test_read": str(lock_path),
        "results_json": str(out / "results_a.json"),
        "results_md": str(results_md),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Per-agency model driver (sp, moodys, fitch).")
    parser.add_argument("--agency", choices=("sp", "moodys", "fitch"), required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--results-md", type=Path, default=Path("docs/RESULTS-A.md"))
    parser.add_argument("--min-labels", type=int, default=DEFAULT_MIN_LABELS)
    args = parser.parse_args(argv)
    try:
        run_agency(
            args.agency,
            panel_path=args.panel,
            out_dir=args.out,
            results_md=args.results_md,
            min_labels=args.min_labels,
        )
        return 0
    except TestLockError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
