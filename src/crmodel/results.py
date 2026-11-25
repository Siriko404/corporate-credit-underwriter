"""Aggregate model-score exports for the private VM and public report."""
from __future__ import annotations

import json
import math
from numbers import Real
from pathlib import Path

SCORE_FIELDS = (
    "F0", "DC", "ADC", "stdY", "cat_exact", "cat_w1", "off2plus",
    "log_loss7", "ece10", "ccc_ratio", "base_log_loss",
)
BASELINE_FIELDS = ("F0", "cat_exact", "cat_w1", "ADC", "off2plus", "log_loss7")
METADATA_FIELDS = ("n", "train_window", "test_window", "build_date", "train_notch_counts")
MD_COLUMNS = (
    ("F0", "F(0)"),
    ("DC", "DC"),
    ("ADC", "ADC"),
    ("stdY", "std(Y)"),
    ("cat_exact", "Category exact"),
    ("cat_w1", "Category within one"),
    ("off2plus", "Off-by-two+"),
    ("log_loss7", "Log loss"),
    ("ece10", "ECE"),
    ("ccc_ratio", "CCC ratio"),
    ("base_log_loss", "Baseline log loss"),
)


def _plain(value):
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        return _plain(value.item())
    return value


def _metrics(value, fields):
    source = value.get("scores", value)
    if not isinstance(source, dict):
        raise ValueError("score row must be a dict")
    out = {key: _plain(source[key]) for key in fields if key in source}
    if "F_table" in source:
        table = source["F_table"]
        if not isinstance(table, dict):
            raise ValueError("F_table must be a dict")
        out["F_table"] = {str(key): _plain(item) for key, item in table.items()}
    return out


def _row(agency, model, input_set, selected, value):
    if not isinstance(value, dict):
        raise ValueError("score row must be a dict")
    row = {
        "agency": agency,
        "model": model,
        "set": input_set,
        "selected": selected,
        "scores": _metrics(value, SCORE_FIELDS),
    }
    baseline = value.get("baseline")
    if isinstance(baseline, dict):
        row["baseline"] = _metrics(baseline, BASELINE_FIELDS)
    for key in METADATA_FIELDS:
        if key in value:
            row[key] = _plain(value[key])
    return row


def _number(value):
    if value is None:
        return "n/a"
    if isinstance(value, Real) and not isinstance(value, bool):
        if not math.isfinite(float(value)):
            raise ValueError("non-finite score")
        return format(float(value), ".12g")
    raise ValueError(f"non-numeric score: {value!r}")


def export(all_scores: dict[tuple[str, str, str], dict], selected: tuple[str, str],
           path_json: Path, path_md: Path) -> None:
    rows = [
        _row(agency, model, input_set, (model, input_set) == selected, value)
        for (agency, model, input_set), value in all_scores.items()
    ]
    rows.sort(key=lambda row: (row["agency"], row["model"], row["set"]))
    baseline_rows = {
        (row["agency"], row["set"]): row["scores"]
        for row in rows if row["model"] == "baseline"
    }
    for row in rows:
        if row["model"] != "baseline" and "baseline" not in row:
            baseline = baseline_rows.get((row["agency"], row["set"]))
            if baseline is not None:
                row["baseline"] = _metrics(baseline, BASELINE_FIELDS)
    payload = {
        "selected": {"model": selected[0], "set": selected[1]},
        "scores": rows,
    }
    path_json = Path(path_json)
    path_md = Path(path_md)
    path_json.parent.mkdir(parents=True, exist_ok=True)
    path_md.parent.mkdir(parents=True, exist_ok=True)
    with path_json.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")

    headers = ["Agency", "Model", "Input set", "Selected"]
    headers.extend(label for _, label in MD_COLUMNS)
    headers.append("Baseline off-by-two+")
    lines = [
        "# Model results",
        "",
        f"Selected pair: {selected[0]} / {selected[1]}",
        "",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        scores = row["scores"]
        baseline = row.get("baseline", scores if row["model"] == "baseline" else {})
        cells = [
            row["agency"], row["model"], row["set"], "yes" if row["selected"] else "no",
            *[_number(scores.get(key)) for key, _ in MD_COLUMNS],
            _number(baseline.get("off2plus")),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    with path_md.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
