"""AI-04 runner: score three agents' blind reads against the AI-01 marks.

Usage: python3 run_ai04.py <agent-log-dir>

The log dir holds haiku/, sonnet/ and deepseek/. Each agent dir has model.txt
("<model-id> <YYYY-MM-DD>") and one subdir per firm with checked.json and
truth.json. Every agent must pass AI-01 on every firm, or the runner exits 1.
The model versions are written to ai04_model_versions.json via _evidence.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import _evidence  # noqa: E402
import score_ai_read  # noqa: E402

AGENTS = ("haiku", "sonnet", "deepseek")
EVIDENCE_FILE = "ai04_model_versions.json"


def _model(path: Path) -> tuple[str, str]:
    parts = path.read_text(encoding="utf-8").split()
    if len(parts) != 2:
        raise ValueError(f"{path}: expected '<model-id> <YYYY-MM-DD>'")
    return parts[0], parts[1]


def _firms(agent: Path) -> list[str]:
    return sorted(p.name for p in agent.iterdir()
                  if p.is_dir() and (p / "checked.json").is_file())


def run(log_dir: Path) -> dict:
    """Score every agent/firm pair; return the version ledger and overall pass."""
    log_dir = Path(log_dir)
    agents = {}
    expected = None
    passed = True
    for name in AGENTS:
        agent = log_dir / name
        model_id, model_date = _model(agent / "model.txt")
        firms = _firms(agent)
        if expected is None:
            expected = firms
        elif firms != expected:
            passed = False
        scores = {}
        for ticker in expected or firms:
            firm = agent / ticker
            truth = json.loads((firm / "truth.json").read_text(encoding="utf-8"))
            checked = json.loads((firm / "checked.json").read_text(encoding="utf-8"))
            result = score_ai_read.score(checked.get("kept", []), truth, checked)
            scores[ticker] = result
            if not result["pass"]:
                passed = False
        agents[name] = {"model": model_id, "date": model_date, "scores": scores}
    result = {"agents": agents, "pass": passed}
    _evidence.write(EVIDENCE_FILE, result)
    return result


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: run_ai04.py <agent-log-dir>", file=sys.stderr)
        return 2
    try:
        result = run(Path(argv[0]))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
