"""SHA-256 lock for the private model panel and fitted artifacts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


class LockMissing(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(path: Path, base: Path) -> str:
    return Path(os.path.relpath(path.resolve(), base.resolve())).as_posix()


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")


def record(commit: str, panel_path: Path, model_paths: list[Path], out_path: Path) -> dict:
    panel_path = Path(panel_path)
    out_path = Path(out_path)
    paths = [Path(path) for path in model_paths]
    payload = {
        "commit": commit,
        "panel": {
            "path": _relative(panel_path, out_path.parent),
            "sha256": _sha256(panel_path),
        },
        "models": [
            {"path": _relative(path, out_path.parent), "sha256": _sha256(path)}
            for path in paths
        ],
    }
    _write_json(out_path, payload)
    return payload


def _verify_file(model_dir: Path, entry: dict, label: str) -> None:
    try:
        relative = entry["path"]
        expected = entry["sha256"]
    except (KeyError, TypeError) as exc:
        raise LockMissing(f"invalid lock entry for {label}") from exc
    path = (model_dir / relative).resolve()
    if not path.is_file():
        raise LockMissing(f"locked {label} missing: {relative}")
    if _sha256(path) != expected:
        raise LockMissing(f"locked {label} hash differs: {relative}")


def verify(model_dir: Path) -> dict:
    model_dir = Path(model_dir)
    lock_path = model_dir / "lock.json"
    if not lock_path.is_file():
        raise LockMissing(f"model lock missing: {lock_path}")
    try:
        with lock_path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LockMissing(f"model lock unreadable: {lock_path}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise LockMissing("invalid model lock")
    try:
        _verify_file(model_dir, payload["panel"], "panel")
        for entry in payload["models"]:
            _verify_file(model_dir, entry, "model")
    except (KeyError, TypeError) as exc:
        raise LockMissing("invalid model lock") from exc

    locked = {
        (model_dir / entry["path"]).resolve()
        for entry in payload["models"]
    }
    models_dir = model_dir / "models"
    if models_dir.is_dir():
        for path in models_dir.glob("*.joblib"):
            if path.resolve() not in locked:
                raise LockMissing(f"unlocked model artifact: {path.name}")
    return payload


class TestLockError(RuntimeError):
    """Raised when test rows have already been read (test_read lock exists)."""


def _agency_slug(agency: str) -> str:
    cleaned = "".join(ch for ch in str(agency).casefold() if ch.isalnum())
    if cleaned in ("sp", "standardpoors"):
        return "sp"
    if "moody" in cleaned:
        return "moodys"
    if "fitch" in cleaned:
        return "fitch"
    return cleaned or "agency"


def test_lock_path(
    lock_dir: Path | str,
    *,
    agency: str | None = None,
    panel_sha256: str | None = None,
) -> Path:
    base = Path(lock_dir)
    if agency and panel_sha256:
        return base / f"test_read_{_agency_slug(agency)}_{str(panel_sha256)[:16]}.json"
    return base / "test_read.json"


def check_test_lock(
    lock_dir: Path | str,
    *,
    agency: str | None = None,
    panel_sha256: str | None = None,
) -> Path:
    marker = test_lock_path(lock_dir, agency=agency, panel_sha256=panel_sha256)
    if marker.is_file():
        raise TestLockError(f"test rows already read: {marker}")
    if agency:
        for other in sorted(Path(lock_dir).glob(f"test_read_{_agency_slug(agency)}_*.json")):
            raise TestLockError(f"test rows already read for this agency: {other}")
    return marker


def record_test_read(
    lock_dir: Path | str,
    payload: dict,
    *,
    agency: str | None = None,
    panel_sha256: str | None = None,
) -> Path:
    marker = check_test_lock(lock_dir, agency=agency, panel_sha256=panel_sha256)
    _write_json(marker, payload)
    return marker
