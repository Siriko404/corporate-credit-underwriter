"""Recall check for FETCH passages: truth sentences must survive the cutter."""
from __future__ import annotations

import json
import sys
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common

THRESHOLD = 0.95
KINDS = ("covenant", "rating", "event")


def recall(passages_md: str, truth: list[dict]) -> dict:
    text = common.norm_space(passages_md)
    found = {kind: 0 for kind in KINDS}
    total = {kind: 0 for kind in KINDS}
    missing = []
    for item in truth:
        kind = item.get("kind", "")
        if kind not in total:
            continue
        total[kind] += 1
        if common.norm_space(item.get("sentence", "")) in text:
            found[kind] += 1
        else:
            missing.append(item)
    rates = {kind: found[kind] / total[kind] if total[kind] else 1.0
             for kind in ("covenant", "rating")}
    missed_events = total["event"] - found["event"]
    return {
        "covenant_recall": rates["covenant"],
        "rating_recall": rates["rating"],
        "missed_events": missed_events,
        "found": found,
        "total": total,
        "missing": missing,
        "pass": rates["covenant"] >= THRESHOLD and rates["rating"] >= THRESHOLD
        and missed_events == 0,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: test_fetch_recall.py PASSAGES.md TRUTH.json", file=sys.stderr)
        return 2
    md = Path(args[0]).read_text(encoding="utf-8")
    truth = json.loads(Path(args[1]).read_text(encoding="utf-8"))
    result = recall(md, truth)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
