"""Shared helpers for the credit-review skill: text/date/money parsing, paths, the citation ledger's JSON writer,
failure output, and the FETCH input manifest. Python standard library only."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path

SKILL = Path(__file__).parents[1]

_HYPHENS = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u2212": "-", "\u00ad": None,
})
_QUOTES = (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u00a0", " "))

_MONEY = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*([kmb]?)\s*$", re.I)
_MULT = {"": 1, "k": 1000, "m": 1000000, "b": 1000000000}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM_TOKEN = re.compile(
    r"(?P<open>\()?\s*(?P<sign>-)?\s*\$?\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<suffix>x|:1|%|to\s+1\.00)?\s*(?P<close>\))?",
    re.I,
)
_GRADE_TOKEN = re.compile(r"\b(?:Aa|A|Baa|Ba|B|Caa|Ca)[1-3]\b", re.I)
_HASHED_OUTPUTS = ("facts.json", "passages.json")
_INPUT_CHANGED = "input changed after FETCH"
RATING_WORDS = ("rating", "rated", "downgrade", "upgrade", "outlook", "credit watch")
_AGENCY_WORDS = ("moody", "fitch", "s&p", "standard&poor", "standardandpoor")


def norm_space(s: str) -> str:
    text = (s or "").translate(_HYPHENS)
    for old, new in _QUOTES:
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).strip()


def parse_money(s: str) -> int:
    match = _MONEY.match(s or "")
    if not match:
        raise ValueError(f"invalid money value: {s!r}")
    value = Decimal(match.group(1)) * _MULT[match.group(2).lower()]
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


def parse_date(s: str) -> date:
    text = (s or "").strip()
    if not _DATE.match(text):
        raise ValueError(f"invalid date: {s!r}")
    return date.fromisoformat(text)


def _trim(d: Decimal) -> Decimal:
    d = d.normalize()
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d


def numbers_in(text: str) -> list[Decimal]:
    normalized = norm_space(text)
    normalized = re.sub(r"(?<=[A-Za-z0-9%])-(?=\d)", " ", normalized)
    out = []
    for match in _NUM_TOKEN.finditer(normalized):
        value = Decimal(match.group("num").replace(",", ""))
        if match.group("sign") or (match.group("open") and match.group("close")):
            value = -value
        out.append(_trim(value))
    return out


def any_agency(text: str) -> bool:
    low = norm_space(text).lower()
    compact = low.replace(" ", "")
    return any(word in compact for word in _AGENCY_WORDS)


def run_dir(project: Path) -> Path:
    return Path(project) / "credit-review" / "run"


def fail(run: Path, step: str, reason: str, now: datetime) -> None:
    run = Path(run)
    run.mkdir(parents=True, exist_ok=True)
    for pattern in ("review_*.md", "termsheet_*.md"):
        for path in run.glob(pattern):
            path.unlink()
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    (run / "FAILED.md").write_text(
        f"step: {step}\nreason: {reason}\ntime: {stamp}\n", encoding="utf-8", newline="\n"
    )


def write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(run: Path, sources: dict[str, Path], accn: str) -> None:
    run = Path(run)
    files = {rel: sha256(src) for rel, src in sources.items()}
    for name in _HASHED_OUTPUTS:
        path = run / name
        if name not in files:
            files[name] = sha256(path) if path.is_file() else ""
    write_json(run / "manifest.json", {"accn": accn, "files": files})


def verify_manifest(run: Path) -> str | None:
    run = Path(run)
    manifest_path, meta_path = run / "manifest.json", run / "meta.json"
    if not manifest_path.is_file() or not meta_path.is_file():
        return _INPUT_CHANGED
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _INPUT_CHANGED
    files = manifest.get("files", {})
    if meta.get("latest_accn") != manifest.get("accn"):
        return _INPUT_CHANGED
    for name in _HASHED_OUTPUTS:
        if name not in files:
            return _INPUT_CHANGED
    for rel, digest in files.items():
        path = run / rel
        if not path.is_file() or sha256(path) != digest:
            return _INPUT_CHANGED
    return None
