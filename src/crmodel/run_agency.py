"""Single-command per-agency driver (sp, moodys, fitch): labels, panel, split plan, shared test lock, real model fit, and RESULTS-A.md."""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from . import lock as shared_lock, metrics, models, moodys_csv, r1_market, results

AGENCY_CANON = {
    "sp": "S&P",
    "moodys": "Moody's",
    "fitch": "Fitch",
}
DEFAULT_MIN_LABELS = 10
MARKET_UNAVAILABLE_NOTE = (
    "Market-return covariate unavailable (r1_market vwretd check failed); "
    "model run without market-return covariate."
)
TestLockError = shared_lock.TestLockError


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


def _feature_matrix(rows: list[dict], feature_names: list[str], medians: np.ndarray | None = None):
    raw = []
    for r in rows:
        src = r.get("features", r)
        raw.append([
            float(src[f]) if src.get(f) is not None else np.nan
            for f in feature_names
        ])
    arr = np.asarray(raw, dtype=float)
    if medians is None:
        med = np.nanmedian(arr, axis=0)
        med = np.where(np.isnan(med), 0.0, med)
    else:
        med = medians
    filled = np.where(np.isnan(arr), med[None, :], arr)
    return filled, med


def _fit_real_model(model_name: str, train_rows: list[dict], eval_rows: list[dict],
                    feature_names: list[str], seed: int = 0) -> np.ndarray:
    """Fit real OrderedProbit or RandomForest from crmodel.models (never a fallback scorer)."""
    X_tr, med = _feature_matrix(train_rows, feature_names)
    y_tr = np.array([int(r["notch"]) for r in train_rows], dtype=int)
    X_ev, _ = _feature_matrix(eval_rows, feature_names, medians=med)
    if model_name == "oprobit":
        fitted = models.OrderedProbit.fit(X_tr, y_tr, seed=seed)
        return fitted.predict_proba(X_ev)
    if model_name == "rf":
        if not models.HAS_SKLEARN:
            raise ImportError("scikit-learn is required for rf model")
        fitted = models.RandomForest.fit(X_tr, y_tr, seed=seed)
        return fitted.predict_proba(X_ev)
    raise ValueError(f"unsupported model: {model_name!r}")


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


def _build_panel_from_moodys(moodys_csv_path: Path, moodys_map: Path | None,
                             issuers: list[dict], features_by_cik_fy: dict,
                             out_path: Path) -> tuple[Path, dict]:
    """Run Moody's CSV labels -> obligor-to-CIK linking -> panel JSON in one pipeline."""
    events = moodys_csv.parse_csvs(moodys_csv_path, column_map=moodys_map)
    link_info = moodys_csv.link_events(events, issuers)
    rows = []
    for ev in link_info["linked"]:
        cik = ev["cik"]
        fy = int(ev["action_date"][:4])
        feats = features_by_cik_fy.get((cik, fy)) or features_by_cik_fy.get((cik, str(fy)))
        if not feats:
            continue
        rows.append({
            "agency": "Moody's",
            "cik": cik,
            "fy": fy,
            "filed": ev["action_date"],
            "notch": ev["notch"],
            "grade": ev["grade"],
            "features": feats,
        })
    _write_json(out_path, {"rows": rows, "link_rate": link_info["link_rate"]})
    return out_path, link_info


def _check_market_covariate(dsf_zip: Path | None, msi_parquet: Path | None,
                            out_dir: Path, market_check_fn=None) -> bool:
    """Return True if market-return covariate is available, False if r1_market trips vwretd check (exit 3)."""
    if market_check_fn is not None:
        rc = market_check_fn()
        return rc == 0
    if dsf_zip is None or msi_parquet is None:
        return True
    rc = r1_market.main([
        "--dsf-zip", str(dsf_zip),
        "--msi-parquet", str(msi_parquet),
        "--out", str(out_dir / "market"),
    ])
    return rc == 0


def run_agency(
    agency: str,
    *,
    panel_path: Path | str | None = None,
    out_dir: Path | str,
    results_md: Path | str,
    min_labels: int = DEFAULT_MIN_LABELS,
    fit_fn=None,
    build_date: str | None = None,
    moodys_csv_path: Path | str | None = None,
    moodys_map: Path | str | None = None,
    issuers: list[dict] | None = None,
    features_by_cik_fy: dict | None = None,
    dsf_zip: Path | str | None = None,
    msi_parquet: Path | str | None = None,
    market_check_fn=None,
) -> dict:
    agency_key = agency.strip().lower()
    if agency_key not in AGENCY_CANON:
        raise ValueError(f"unsupported agency: {agency!r}")
    agency_label = AGENCY_CANON[agency_key]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results_md = Path(results_md)

    # Check shared test_read.json lock BEFORE touching test data
    shared_lock.check_test_lock(out)

    extra_notes = [moodys_csv.test_window_note(moodys_map)] if agency_key == "moodys" else []
    link_info = None

    # Optional one-command Moody's labels -> link -> panel stage
    if panel_path is None:
        if agency_key == "moodys" and moodys_csv_path is not None:
            panel_path, link_info = _build_panel_from_moodys(
                Path(moodys_csv_path),
                Path(moodys_map) if moodys_map else None,
                issuers or [],
                features_by_cik_fy or {},
                out / "panel_moodys.json",
            )
            extra_notes.append(
                f"Moody's obligor link rate: {link_info['linked_obligors']}/{link_info['total_obligors']} "
                f"({link_info['link_rate']:.1%})"
            )
        else:
            raise ValueError("either --panel or raw pipeline inputs (--moodys-csv) must be provided")
    panel_path = Path(panel_path)

    # Item 19 (VWRETD): report-only when r1_market vwretd check fails (exit 3)
    market_ok = _check_market_covariate(
        Path(dsf_zip) if dsf_zip else None,
        Path(msi_parquet) if msi_parquet else None,
        out,
        market_check_fn=market_check_fn,
    )
    if not market_ok:
        extra_notes.append(MARKET_UNAVAILABLE_NOTE)

    # Step 1: inspect only metadata to verify link coverage and write split_plan.json BEFORE reading test rows
    meta_rows = _load_panel_meta(panel_path, agency_label)
    if len(meta_rows) < min_labels:
        reason = f"only {len(meta_rows)} linked labels (minimum {min_labels})"
        status_line = f"{agency_key}: not linked: {reason}"
        plan = {
            "agency": agency_label, "agency_key": agency_key,
            "status": "not_linked", "reason": reason,
            "linked_labels": len(meta_rows),
            "link_rate": link_info["link_rate"] if link_info else None,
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

    plan["market_covariate_available"] = market_ok
    if link_info is not None:
        plan["link_rate"] = link_info["link_rate"]
    # Write split plan BEFORE reading any test row
    _write_json(out / "split_plan.json", plan)

    # Step 2: load full panel rows; split train/val first, select on validation years ONLY
    payload = json.loads(panel_path.read_text(encoding="utf-8"))
    all_rows = payload.get("rows", payload) if isinstance(payload, dict) else payload
    agency_rows = _filter_window(
        [r for r in all_rows if isinstance(r, dict) and str(r.get("agency") or "").casefold() == agency_label.casefold()],
        agency_key,
    )
    train_years = set(plan["train_years"])
    val_years = set(plan["val_years"])
    test_years = set(plan["test_years"])
    train_only = [r for r in agency_rows if int(r.get("fy") or 0) in train_years]
    val_rows = [r for r in agency_rows if int(r.get("fy") or 0) in val_years]
    train_full = train_only + val_rows
    test_rows = [r for r in agency_rows if int(r.get("fy") or 0) in test_years]

    # Write shared test_read.json lock immediately when test rows are read once
    test_digest = hashlib.sha256(
        json.dumps(test_rows, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    lock_path = shared_lock.record_test_read(out, {
        "agency": agency_label,
        "agency_key": agency_key,
        "test_years": sorted(test_years),
        "test_count": len(test_rows),
        "sha256": test_digest,
        "read_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })

    if not train_full or not test_rows:
        reason = "empty train or test split"
        status_line = f"{agency_key}: not linked: {reason}"
        _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes)
        return {"agency": agency_label, "status": "not_linked", "reason": reason}

    drop_feats = {"market_ret", "vwretd", "beta", "se"} if not market_ok else set()
    sample_feats = train_full[0].get("features", train_full[0])
    feature_names = sorted(
        k for k, v in sample_feats.items()
        if k not in ("agency", "cik", "fy", "fiscal_year", "filed", "filing_date", "notch", "grade")
        and k not in drop_feats
        and isinstance(v, (int, float))
    )

    # Candidate models: real oprobit + rf (when sklearn installed), or explicit fit_fn
    if isinstance(fit_fn, dict):
        candidates = list(fit_fn.items())
    elif callable(fit_fn):
        candidates = [("custom", fit_fn)]
    else:
        candidates = [("oprobit", lambda tr, ev, fn: _fit_real_model("oprobit", tr, ev, fn))]
        if models.HAS_SKLEARN:
            candidates.append(("rf", lambda tr, ev, fn: _fit_real_model("rf", tr, ev, fn)))

    # Select winning model strictly on validation years ONLY
    val_scores_by_model = {}
    if train_only and val_rows:
        y_tr_only = np.array([int(r["notch"]) for r in train_only], dtype=int)
        y_val = np.array([int(r["notch"]) for r in val_rows], dtype=int)
        for mname, fn in candidates:
            vprobs = fn(train_only, val_rows, feature_names)
            val_scores_by_model[mname] = metrics.scores(vprobs, y_val, y_tr_only)
        chosen_model = max(
            val_scores_by_model,
            key=lambda m: (val_scores_by_model[m]["cat_w1"], -val_scores_by_model[m]["log_loss7"]),
        )
    else:
        chosen_model = candidates[0][0]

    # Refit on train + val and score ONCE on test_rows
    y_train = np.array([int(r["notch"]) for r in train_full], dtype=int)
    y_true = np.array([int(r["notch"]) for r in test_rows], dtype=int)
    base_scores = metrics.baseline(y_train, y_true)
    bdate = build_date or dt.date.today().isoformat()
    train_win = [min(plan["train_years"]), max(plan["val_years"])]
    test_win = [min(plan["test_years"]), max(plan["test_years"])]

    all_scores = {
        (agency_label, "baseline", "set2"): {
            **base_scores, "n": len(test_rows), "train_window": train_win,
            "test_window": test_win, "build_date": bdate,
        }
    }
    for mname, fn in candidates:
        probs = fn(train_full, test_rows, feature_names)
        mscores = metrics.scores(probs, y_true, y_train)
        all_scores[(agency_label, mname, "set2")] = {
            **mscores, "baseline": base_scores, "n": len(test_rows),
            "train_window": train_win, "test_window": test_win, "build_date": bdate,
        }

    tmp_md = out / f"results_{agency_key}.md"
    results.export(all_scores, (chosen_model, "set2"), out / "results_a.json", tmp_md)
    table_lines = [l for l in tmp_md.read_text(encoding="utf-8").splitlines() if l.startswith("|")]
    _update_results_md(
        results_md, agency_label,
        table_block="\n".join(table_lines),
        extra_notes=extra_notes,
    )
    return {
        "agency": agency_label,
        "status": "ok",
        "chosen_model": chosen_model,
        "models_fitted": [m for m, _ in candidates],
        "val_scores": val_scores_by_model,
        "market_covariate_available": market_ok,
        "split_plan": plan,
        "test_read": str(lock_path),
        "results_json": str(out / "results_a.json"),
        "results_md": str(results_md),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Per-agency model driver (sp, moodys, fitch).")
    parser.add_argument("--agency", choices=("sp", "moodys", "fitch"), required=True)
    parser.add_argument("--panel", type=Path, default=None)
    parser.add_argument("--moodys-csv", type=Path, default=None)
    parser.add_argument("--moodys-map", type=Path, default=None)
    parser.add_argument("--dsf-zip", type=Path, default=None)
    parser.add_argument("--msi-parquet", type=Path, default=None)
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
            moodys_csv_path=args.moodys_csv,
            moodys_map=args.moodys_map,
            dsf_zip=args.dsf_zip,
            msi_parquet=args.msi_parquet,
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
