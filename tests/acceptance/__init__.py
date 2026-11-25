"""Shared helpers for the acceptance runners."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from tests import _evidence

_HASH = re.compile(r"^[0-9a-f]{64}$")
_TOLERANCE = 1e-6
EVIDENCE_FILE = "rep02_model_repro.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(root: Path) -> bool:
    """Verify every SHA256SUMS file under a truth directory."""
    root = Path(root)
    try:
        folders = sorted(path for path in root.iterdir() if path.is_dir())
    except OSError:
        return False
    if not folders:
        return False
    for folder in folders:
        sums = folder / "SHA256SUMS"
        try:
            lines = sums.read_text(encoding="utf-8").splitlines()
        except OSError:
            return False
        listed = {}
        for line in lines:
            if not line.strip():
                continue
            parts = line.split(None, 1)
            if len(parts) != 2 or not _HASH.fullmatch(parts[0]):
                return False
            relative = parts[1][1:] if parts[1].startswith("*") else parts[1]
            target = (folder / relative).resolve()
            try:
                target.relative_to(folder.resolve())
            except ValueError:
                return False
            if not target.is_file():
                return False
            listed[target] = parts[0]
        actual = {
            path.resolve() for path in folder.rglob("*")
            if path.is_file() and path.name != "SHA256SUMS"
        }
        if actual != set(listed):
            return False
        if any(_sha256(path) != digest for path, digest in listed.items()):
            return False
    return True


def _notch(row) -> int:
    return max(range(len(row)), key=lambda index: row[index])


def _variance(values) -> float:
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return sum((value - mean) ** 2 for value in values) / len(values)


def compare_predictions(first, second) -> dict:
    """Compare two sets of predicted probabilities for rebuild repeatability."""
    first = list(first)
    second = list(second)
    diffs = [
        abs(left - right)
        for row_a, row_b in zip(first, second)
        for left, right in zip(row_a, row_b)
    ]
    max_abs_diff = max(diffs) if diffs else 0.0
    identical_notches = len(first) == len(second) and all(
        len(row_a) == len(row_b) and _notch(row_a) == _notch(row_b)
        for row_a, row_b in zip(first, second)
    )
    prediction_variance = _variance([value for row in first for value in row])
    passed = (
        max_abs_diff <= _TOLERANCE
        and identical_notches
        and prediction_variance > 0
    )
    return {
        "max_abs_diff": max_abs_diff,
        "identical_notches": identical_notches,
        "prediction_variance": prediction_variance,
        "pass": passed,
    }


def compare_and_write(first, second, out_dir=None) -> int:
    result = compare_predictions(first, second)
    _evidence.write(EVIDENCE_FILE, result)
    if out_dir is not None:
        target = Path(out_dir) / EVIDENCE_FILE
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8", newline="\n",
        )
    return 0 if result["pass"] else 1
