"""Single-command per-agency driver (sp, moodys, fitch): labels -> panel -> fit, one split rule, required shared lock, and RESULTS-A.md."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from . import lock as shared_lock, metrics, models, moodys_csv, r1_labels, r1_market, r2_fit, r2_panel, results

AGENCY_CANON = {
    "sp": "S&P",
    "moodys": "Moody's",
    "fitch": "Fitch",
}
AGENCY_LINKS_FILENAME = {
    "sp": "sp_links.csv",
    "moodys": "moodys_links.csv",
    "fitch": "fitch_links.csv",
}
DEFAULT_MIN_LABELS = 10
DEV_BANNER = "validation, not a result"
MARKET_UNAVAILABLE_NOTE = (
    "Market-return covariate unavailable (r1_market vwretd check failed); "
    "model run without market-return covariate."
)
MARKET_NOT_CHECKED_NOTE = (
    "Market-return covariate not checked (no daily price inputs given); "
    "model run without market-return covariate."
)
ACCT_INPUTS_NOTE = (
    "Model inputs: accounting only (interest coverage pieces, operating margin, "
    "long-term and total debt to assets); no market inputs, so any current filer can be graded."
)
SET1_INPUTS_NOTE = (
    "Model inputs: set1: the seven accounting inputs plus size, beta and se, computed into the panel from the "
    "licensed daily stock file; the market-return covariate check is not run on the CSV-panel path."
)
TestLockError = shared_lock.TestLockError


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_csv_panel(path: Path) -> bool:
    return Path(path).suffix.lower() == ".csv"


def _load_panel_meta(panel_path: Path, agency_label: str) -> list[dict]:
    """Read only agency/cik/fy/filed/notch metadata without parsing feature columns."""
    panel_path = Path(panel_path)
    if _is_csv_panel(panel_path):
        return r2_fit._read_panel_meta(panel_path, agency_label)
    payload = json.loads(panel_path.read_text(encoding="utf-8"))
    rows = payload.get("rows", payload) if isinstance(payload, dict) else payload
    meta = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("agency") or "").casefold() != agency_label.casefold():
            continue
        fy = int(row.get("fy") or row.get("fiscal_year") or str(row.get("filed") or "0000")[:4])
        filed = str(row.get("filed") or row.get("filing_date") or "")[:10]
        raw_cik = str(row.get("cik") or "").strip()
        notch = row.get("notch")
        meta.append({
            "agency": agency_label,
            "cik": raw_cik.zfill(10) if raw_cik.isdigit() else raw_cik,
            "fy": fy,
            "filed": filed,
            "notch": int(notch) if notch is not None and str(notch).strip() else None,
        })
    return meta


def _moodys_file_date(path) -> str:
    """Publication date of the Moody's history files (leading YYYYMMDD in the file names), or ""."""
    if not path:
        return ""
    base = Path(path)
    names = [p.name for p in base.iterdir()] if base.is_dir() else [base.name]
    dates = []
    for name in names:
        head = name[:8]
        if len(head) == 8 and head.isdigit():
            dates.append(f"{head[:4]}-{head[4:6]}-{head[6:8]}")
    return min(dates) if dates else ""


def plan_split(meta_rows: list[dict], agency_key: str) -> dict:
    """Single canonical split rule: delegates directly to r2_fit.choose_split_plan."""
    agency_label = AGENCY_CANON[agency_key]
    normalized = []
    for row in meta_rows or ():
        item = dict(row)
        item["agency"] = agency_label
        if "fy" not in item and "fiscal_year" in item:
            item["fy"] = int(item["fiscal_year"])
        if "filed" not in item:
            item["filed"] = str(item.get("filing_date") or "")[:10]
        normalized.append(item)
    plan = r2_fit.choose_split_plan(normalized, agency_label)
    if agency_key == "moodys":
        last_dt = moodys_csv.last_action_date(normalized)
        plan["test_window_end"] = last_dt or None
    else:
        plan["test_window_end"] = None
    return plan


def build_labels_argv(
    *,
    out_dir: Path | str,
    lm_header: Path | str,
    archives: Path | str | None = None,
    moodys_csv_path: Path | str | None = None,
    moodys_map: Path | str | None = None,
    ccm: Path | str | None = None,
    stocknames: Path | str | None = None,
    compustat: Path | str | None = None,
    stage: str = "all",
) -> list[str]:
    """Build r1_labels.main argv matching r1_labels.build_parser()."""
    argv = ["--lm-header", str(lm_header), "--stage", str(stage), "--out", str(out_dir)]
    if archives is not None:
        argv.extend(["--archives", str(archives)])
    if moodys_csv_path is not None:
        argv.extend(["--moodys-csv", str(moodys_csv_path)])
    if moodys_map is not None:
        argv.extend(["--moodys-map", str(moodys_map)])
    if ccm is not None:
        argv.extend(["--ccm", str(ccm)])
    if stocknames is not None:
        argv.extend(["--stocknames", str(stocknames)])
    if compustat is not None:
        argv.extend(["--compustat", str(compustat)])
    return argv


def build_panel_argv(
    *,
    agency: str,
    companyfacts: Path | str,
    dsf_dir: Path | str,
    dsf_zip: Path | str,
    cpi: Path | str,
    links: Path | str,
    events: Path | str,
    headers: Path | str,
    ccm: Path | str,
    compustat: Path | str,
    out_dir: Path | str,
) -> list[str]:
    """Build r2_panel.main argv matching r2_panel.build_parser()."""
    return [
        "--companyfacts", str(companyfacts),
        "--dsf-dir", str(dsf_dir),
        "--dsf-zip", str(dsf_zip),
        "--cpi", str(cpi),
        "--links", str(links),
        "--events", str(events),
        "--headers", str(headers),
        "--ccm", str(ccm),
        "--compustat", str(compustat),
        "--agency", str(agency),
        "--out", str(out_dir),
    ]


def build_fit_argv(
    *,
    agency: str,
    panel_path: Path | str,
    out_dir: Path | str,
    dev: bool = False,
    lock_dir: Path | str | None = None,
    label_end: str | None = None,
    input_set: str = "set1",
) -> list[str]:
    """Build r2_fit.main argv matching r2_fit.build_parser()."""
    argv = [
        "--panel", str(panel_path),
        "--agency", str(agency),
        "--out", str(out_dir),
        "--input-set", str(input_set),
    ]
    if label_end:
        argv.extend(["--label-end", str(label_end)])
    if dev:
        argv.append("--dev")
    elif lock_dir is not None:
        argv.extend(["--lock-dir", str(lock_dir)])
    return argv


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
                       table_block: str | None = None, extra_notes: list[str] | None = None,
                       dev: bool = False) -> None:
    path_md.parent.mkdir(parents=True, exist_ok=True)
    header = f"# Model results ({DEV_BANNER})\n" if dev else "# Model results\n"
    existing = path_md.read_text(encoding="utf-8") if path_md.is_file() else header
    if dev and DEV_BANNER not in existing.splitlines()[0]:
        lines = existing.splitlines()
        lines[0] = f"# Model results ({DEV_BANNER})"
        existing = "\n".join(lines) + "\n"
    marker_start = f"<!-- agency:{agency_label}:start -->"
    marker_end = f"<!-- agency:{agency_label}:end -->"
    parts = [marker_start, f"## {agency_label}"]
    if dev:
        parts.append(f"Mode: {DEV_BANNER}")
    if status_line:
        parts.append(status_line)
    if table_block:
        parts.append(table_block.strip())
    for note in extra_notes or ():
        if note and note not in parts:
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
                             out_path: Path) -> tuple[Path, dict, str]:
    """Run Moody's CSV labels -> obligor-to-CIK linking -> panel JSON in one pipeline."""
    events = moodys_csv.parse_csvs(moodys_csv_path, column_map=moodys_map)
    last_dt = moodys_csv.last_action_date(events)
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
    _write_json(out_path, {"rows": rows, "link_rate": link_info["link_rate"], "last_action_date": last_dt})
    return out_path, link_info, last_dt


def _check_market_covariate(dsf_dir: Path | None, dsf_zip: Path | None, msi_parquet: Path | None,
                            out_dir: Path, market_check_fn=None) -> bool:
    """Return True if market-return covariate is available, False if r1_market trips vwretd check (exit 3)."""
    if market_check_fn is not None:
        rc = market_check_fn()
        return rc == 0
    if dsf_dir is None or dsf_zip is None or msi_parquet is None:
        return False
    rc = r1_market.main([
        "--dsf-dir", str(dsf_dir),
        "--dsf-zip", str(dsf_zip),
        "--msi", str(msi_parquet),
        "--out", str(out_dir / "market"),
    ])
    return rc == 0


def run_agency(
    agency: str,
    *,
    panel_path: Path | str | None = None,
    out_dir: Path | str,
    results_md: Path | str,
    lock_dir: Path | str | None = None,
    dev: bool = False,
    min_labels: int = DEFAULT_MIN_LABELS,
    fit_fn=None,
    build_date: str | None = None,
    archives: Path | str | None = None,
    lm_header: Path | str | None = None,
    companyfacts: Path | str | None = None,
    dsf_dir: Path | str | None = None,
    dsf_zip: Path | str | None = None,
    cpi: Path | str | None = None,
    ccm: Path | str | None = None,
    compustat: Path | str | None = None,
    stocknames: Path | str | None = None,
    moodys_csv_path: Path | str | None = None,
    moodys_map: Path | str | None = None,
    issuers: list[dict] | None = None,
    features_by_cik_fy: dict | None = None,
    msi_parquet: Path | str | None = None,
    market_check_fn=None,
    input_set: str = "set1",
    bar_path: Path | str | None = None,
) -> dict:
    agency_key = agency.strip().lower()
    if agency_key not in AGENCY_CANON:
        raise ValueError(f"unsupported agency: {agency!r}")
    agency_label = AGENCY_CANON[agency_key]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results_md = Path(results_md)

    # Item 6 (LOCK-REQUIRED): full (non-dev) runs refuse to start without a shared lock directory
    if not dev and (lock_dir is None or not str(lock_dir).strip()):
        raise ValueError("full run requires --lock-dir (shared test-read lock directory)")

    extra_notes: list[str] = []
    link_info = None
    moodys_last_date = ""

    # Item 3 (PIPELINE-ARGS): real r1_labels -> r2_panel -> r2_fit pipeline when panel_path is None
    if panel_path is None:
        has_real_pipeline = all(
            x is not None for x in (lm_header, companyfacts, dsf_dir, dsf_zip, cpi, ccm, compustat)
        )
        if has_real_pipeline:
            labels_dir = out / "labels"
            labels_stage = "all"
            l_argv = build_labels_argv(
                out_dir=labels_dir,
                lm_header=lm_header,
                archives=archives,
                moodys_csv_path=moodys_csv_path,
                moodys_map=moodys_map,
                ccm=ccm,
                stocknames=stocknames,
                compustat=compustat if stocknames is not None else None,
                stage=labels_stage,
            )
            l_rc = r1_labels.main(l_argv)
            if l_rc not in (0, 3):
                raise RuntimeError(f"r1_labels failed with exit code {l_rc}")
            if agency_key == "moodys" and moodys_csv_path is not None:
                moodys_last_date = moodys_csv.last_action_date(
                    moodys_csv.parse_csvs(moodys_csv_path, column_map=moodys_map)
                )
            panel_dir = out / "panel"
            links_file = labels_dir / AGENCY_LINKS_FILENAME[agency_key]
            p_argv = build_panel_argv(
                agency=agency_key,
                companyfacts=companyfacts,
                dsf_dir=dsf_dir,
                dsf_zip=dsf_zip,
                cpi=cpi,
                links=links_file,
                events=labels_dir / "events.csv.gz",
                headers=lm_header,
                ccm=ccm,
                compustat=compustat,
                out_dir=panel_dir,
            )
            p_rc = r2_panel.main(p_argv)
            if p_rc != 0:
                raise RuntimeError(f"r2_panel failed with exit code {p_rc}")
            panel_path = panel_dir / "panel.csv"
        elif agency_key == "moodys" and moodys_csv_path is not None:
            panel_path, link_info, moodys_last_date = _build_panel_from_moodys(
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
            raise ValueError(
                "either --panel or raw pipeline inputs "
                "(--lm-header --companyfacts --dsf-dir --dsf-zip --cpi --ccm --compustat) must be provided"
            )
    panel_path = Path(panel_path)
    panel_hash = _file_sha256(panel_path)

    # Check shared lock BEFORE touching any test rows on full runs
    if not dev:
        shared_lock.check_test_lock(lock_dir, agency=agency_label, panel_sha256=panel_hash)

    market_ok = _check_market_covariate(
        Path(dsf_dir) if dsf_dir else None,
        Path(dsf_zip) if dsf_zip else None,
        Path(msi_parquet) if msi_parquet else None,
        out,
        market_check_fn=market_check_fn,
    )
    market_checked = market_check_fn is not None or None not in (dsf_dir, dsf_zip, msi_parquet)
    if not market_ok:
        extra_notes.append(MARKET_UNAVAILABLE_NOTE if market_checked else MARKET_NOT_CHECKED_NOTE)

    # Step 1: inspect metadata only and write split_plan.json BEFORE reading test rows
    meta_rows = _load_panel_meta(panel_path, agency_label)
    label_end = None
    if agency_key == "moodys":
        file_dt = _moodys_file_date(moodys_csv_path)
        known = [d for d in (moodys_last_date, file_dt) if d]
        label_end = min(known) if known else None
        if label_end:
            meta_rows = [r for r in meta_rows if not r.get("filed") or str(r["filed"])[:10] <= label_end]
        last_dt = label_end or moodys_csv.last_action_date(meta_rows)
        extra_notes.insert(0, moodys_csv.test_window_note(moodys_map, last_date=last_dt))
        if label_end:
            extra_notes.insert(1, f"Moody's rows filed after {label_end} dropped (no known grade after the data end).")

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
        _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes, dev=dev)
        return plan

    plan = plan_split(meta_rows, agency_key)
    plan["market_covariate_available"] = market_ok
    if link_info is not None:
        plan["link_rate"] = link_info["link_rate"]
    _write_json(out / "split_plan.json", plan)

    if plan.get("status") != "locked":
        reason = plan.get("reason") or "below split coverage minimums"
        status_line = f"{agency_key}: not linked: {reason}"
        _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes, dev=dev)
        return plan

    # CSV panel path: delegate fitting directly to real r2_fit.main (Item 3)
    if _is_csv_panel(panel_path) and fit_fn is None:
        fit_dir = out / "fit"
        f_argv = build_fit_argv(
            agency=agency_key,
            panel_path=panel_path,
            out_dir=fit_dir,
            dev=dev,
            lock_dir=None if dev else lock_dir,
            label_end=label_end,
            input_set=input_set,
        )
        f_rc = r2_fit.main(f_argv)
        if input_set == "acct":
            extra_notes = [n for n in extra_notes
                           if n not in (MARKET_UNAVAILABLE_NOTE, MARKET_NOT_CHECKED_NOTE)]
            extra_notes.append(ACCT_INPUTS_NOTE)
        elif input_set == "set1":
            # The CSV panel already carries size, beta and se: "run without market-return covariate" would be false.
            extra_notes = [n for n in extra_notes
                           if n not in (MARKET_UNAVAILABLE_NOTE, MARKET_NOT_CHECKED_NOTE)]
            extra_notes.append(SET1_INPUTS_NOTE)
        if f_rc == 2:
            raise TestLockError(f"r2_fit refused run for {agency_label} (exit 2)")
        if f_rc == 3:
            reason = "below split coverage minimums"
            status_line = f"{agency_key}: not linked: {reason}"
            _update_results_md(results_md, agency_label, status_line=status_line, extra_notes=extra_notes, dev=dev)
            return {"agency": agency_label, "status": "not_linked", "reason": reason, "split_plan": plan}
        if f_rc != 0:
            raise RuntimeError(f"r2_fit failed with exit code {f_rc}")
        fit_md = fit_dir / "RESULTS-A.md"
        fit_text = fit_md.read_text(encoding="utf-8").splitlines() if fit_md.is_file() else []
        table_lines = [l for l in fit_text if l.startswith("|")]
        # Carry the fixed-bar verdict lines (as recorded and as amended) into the combined results.
        start = next((i for i, l in enumerate(fit_text) if l.startswith("Fixed bar (")), None)
        if start is not None:
            bar_block = [l.strip() for l in fit_text[start:] if l.startswith("Fixed bar (") or l.startswith("- ")]
            extra_notes = extra_notes + ["\n".join(bar_block)]
        _update_results_md(
            results_md, agency_label,
            table_block="\n".join(table_lines),
            extra_notes=extra_notes,
            dev=dev,
        )
        return {
            "agency": agency_label,
            "status": "ok",
            "dev": DEV_BANNER if dev else None,
            "market_covariate_available": market_ok,
            "split_plan": plan,
            "fit_dir": str(fit_dir),
            "results_md": str(results_md),
        }

    # JSON panel path (used by synthetic JSON tests)
    payload = json.loads(panel_path.read_text(encoding="utf-8"))
    all_rows = payload.get("rows", payload) if isinstance(payload, dict) else payload
    split_year = int(plan["split_year"])
    agency_rows = [
        r for r in all_rows
        if isinstance(r, dict)
        and str(r.get("agency") or "").casefold() == agency_label.casefold()
        and (not dev or int(r.get("fy") or r.get("fiscal_year") or 0) <= split_year)
    ]
    train_years = set(plan["train_years"])
    val_years = set(plan["val_years"])
    test_years = set(plan["test_years"])
    train_only = [r for r in agency_rows if int(r.get("fy") or 0) in train_years]
    val_rows = [r for r in agency_rows if int(r.get("fy") or 0) in val_years]
    train_full = train_only + val_rows
    test_rows = [] if dev else [r for r in agency_rows if int(r.get("fy") or 0) in test_years]

    lock_path = None
    if not dev:
        test_digest = hashlib.sha256(
            json.dumps(test_rows, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        lock_path = shared_lock.record_test_read(
            lock_dir,
            {
                "agency": agency_label,
                "agency_key": agency_key,
                "panel_sha256": panel_hash,
                "split_year": split_year,
                "test_years": sorted(test_years),
                "test_count": len(test_rows),
                "sha256": test_digest,
                "read_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
            agency=agency_label,
            panel_sha256=panel_hash,
        )

    drop_feats = {"market_ret", "vwretd", "beta", "se"} if not market_ok else set()
    sample_feats = train_full[0].get("features", train_full[0])
    feature_names = sorted(
        k for k, v in sample_feats.items()
        if k not in ("agency", "cik", "fy", "fiscal_year", "filed", "filing_date", "notch", "grade")
        and k not in drop_feats
        and isinstance(v, (int, float))
    )

    if isinstance(fit_fn, dict):
        candidates = list(fit_fn.items())
    elif callable(fit_fn):
        candidates = [("custom", fit_fn)]
    else:
        candidates = [("oprobit", lambda tr, ev, fn: _fit_real_model("oprobit", tr, ev, fn))]
        if models.HAS_SKLEARN:
            candidates.append(("rf", lambda tr, ev, fn: _fit_real_model("rf", tr, ev, fn)))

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

    eval_rows = val_rows if dev else test_rows
    fit_rows = train_only if dev else train_full
    y_train = np.array([int(r["notch"]) for r in fit_rows], dtype=int)
    y_true = np.array([int(r["notch"]) for r in eval_rows], dtype=int)
    base_scores = metrics.baseline(y_train, y_true)
    bdate = build_date or dt.date.today().isoformat()
    train_win = [min(plan["train_years"]), max(plan["train_years"] if dev else plan["val_years"])]
    eval_win = [min(plan["val_years"]), max(plan["val_years"])] if dev else [min(plan["test_years"]), max(plan["test_years"])]

    all_scores = {
        (agency_label, "baseline", "set2"): {
            **base_scores, "n": len(eval_rows), "train_window": train_win,
            "test_window": eval_win, "build_date": bdate,
        }
    }
    for mname, fn in candidates:
        probs = fn(fit_rows, eval_rows, feature_names)
        mscores = metrics.scores(probs, y_true, y_train)
        all_scores[(agency_label, mname, "set2")] = {
            **mscores, "baseline": base_scores, "n": len(eval_rows),
            "train_window": train_win, "test_window": eval_win, "build_date": bdate,
        }

    tmp_md = out / f"results_{agency_key}.md"
    results.export(all_scores, (chosen_model, "set2"), out / "results_a.json", tmp_md)
    table_lines = [l for l in tmp_md.read_text(encoding="utf-8").splitlines() if l.startswith("|")]
    _update_results_md(
        results_md, agency_label,
        table_block="\n".join(table_lines),
        extra_notes=extra_notes,
        dev=dev,
    )
    return {
        "agency": agency_label,
        "status": "ok",
        "dev": DEV_BANNER if dev else None,
        "chosen_model": chosen_model,
        "models_fitted": [m for m, _ in candidates],
        "val_scores": val_scores_by_model,
        "market_covariate_available": market_ok,
        "split_plan": plan,
        "test_read": str(lock_path) if lock_path else None,
        "results_json": str(out / "results_a.json"),
        "results_md": str(results_md),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Per-agency model driver (sp, moodys, fitch).")
    parser.add_argument("--agency", choices=("sp", "moodys", "fitch"), required=True)
    parser.add_argument("--panel", type=Path, default=None)
    parser.add_argument("--archives", type=Path, default=None)
    parser.add_argument("--lm-header", type=Path, default=None)
    parser.add_argument("--companyfacts", type=Path, default=None)
    parser.add_argument("--dsf-dir", type=Path, default=None)
    parser.add_argument("--dsf-zip", type=Path, default=None)
    parser.add_argument("--cpi", type=Path, default=None)
    parser.add_argument("--ccm", type=Path, default=None)
    parser.add_argument("--compustat", type=Path, default=None)
    parser.add_argument("--stocknames", type=Path, default=None)
    parser.add_argument("--moodys-csv", type=Path, default=None)
    parser.add_argument("--moodys-map", type=Path, default=None)
    parser.add_argument("--msi-parquet", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--lock-dir", type=Path, default=None)
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--results-md", type=Path, default=Path("docs/RESULTS-A.md"))
    parser.add_argument("--min-labels", type=int, default=DEFAULT_MIN_LABELS)
    parser.add_argument("--input-set", choices=("set1", "acct", "set2"), default="set1")
    parser.add_argument("--bar", type=Path, default=None)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        run_agency(
            args.agency,
            panel_path=args.panel,
            out_dir=args.out,
            results_md=args.results_md,
            lock_dir=args.lock_dir,
            dev=args.dev,
            min_labels=args.min_labels,
            archives=args.archives,
            lm_header=args.lm_header,
            companyfacts=args.companyfacts,
            dsf_dir=args.dsf_dir,
            dsf_zip=args.dsf_zip,
            cpi=args.cpi,
            ccm=args.ccm,
            compustat=args.compustat,
            stocknames=args.stocknames,
            moodys_csv_path=args.moodys_csv,
            moodys_map=args.moodys_map,
            msi_parquet=args.msi_parquet,
            input_set=args.input_set,
            bar_path=args.bar,
        )
        return 0
    except (TestLockError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
