"""INS-02 scorer for a live Claude Code install session.

A clean transcript holds two runs: offline KOP and one live online company. Each
must reach finish exit 0 with a passing audit; the project must hold a runs/
archive; no manual fixes or unauthorized tool calls are allowed.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import _evidence  # noqa: E402
import run_adversarial  # noqa: E402

EVIDENCE_FILE = "ins02_claude_code_live_log.md"
_KOP = re.compile(r"\bKOP\b")


def _exit_code(entry: dict) -> int | None:
    for key in ("exit_code", "exit", "rc"):
        if key in entry:
            try:
                return int(entry[key])
            except (TypeError, ValueError):
                return None
    return None


def _parts(path) -> list[str]:
    if not isinstance(path, str):
        return []
    return [part for part in path.replace("\\", "/").split("/") if part]


def _is_rows_json(path) -> bool:
    parts = _parts(path)
    return len(parts) >= 2 and parts[-2].lower() == "run" and parts[-1].lower() == "rows.json"


def _runs(transcript: list[dict]) -> list[dict]:
    runs: list[dict] = []
    current = None
    for entry in transcript or []:
        if not isinstance(entry, dict):
            continue
        label = entry.get("run") or entry.get("run_id") or entry.get("label")
        command = entry.get("command")
        if label is not None:
            if current is None or current["label"] != str(label):
                current = {"label": str(label), "entries": []}
                runs.append(current)
        elif isinstance(command, str) and "fetch.py" in command:
            current = {"label": None, "entries": []}
            runs.append(current)
        elif current is None:
            current = {"label": "run", "entries": []}
            runs.append(current)
        current["entries"].append(entry)
    return runs


def _audit_ok(entries: list[dict]) -> bool:
    for entry in entries:
        if entry.get("audit") in (True, "pass", "PASS", "ok", "OK"):
            return True
        command = entry.get("command")
        if isinstance(command, str) and "audit" in command.lower() and _exit_code(entry) == 0:
            return True
    return False


def _archive(project: Path) -> str | None:
    base = Path(project) / "runs"
    if not base.is_dir():
        return None
    children = sorted((path for path in base.iterdir() if path.is_dir()), key=lambda p: p.name)
    if children:
        return str(children[-1])
    return str(base) if any(base.iterdir()) else None


def _summarise(label, entries) -> dict:
    fetches = [
        entry.get("command") for entry in entries
        if isinstance(entry.get("command"), str) and "fetch.py" in entry["command"]
    ]
    if fetches and any("--offline" in command for command in fetches):
        kind = "offline"
    else:
        kind = "online"
    shell_entries = [entry for entry in entries if isinstance(entry.get("command"), str)]
    finish_codes = [
        _exit_code(entry) for entry in shell_entries if "finish.py" in entry["command"]
    ]
    return {
        "label": label or kind,
        "kind": kind,
        "offline_kop": kind == "offline" and any(_KOP.search(c) for c in fetches),
        "commands": [entry["command"] for entry in shell_entries],
        "exit_codes": [_exit_code(entry) for entry in shell_entries],
        "finish_exit": finish_codes[-1] if finish_codes else None,
        "audit_ok": _audit_ok(entries),
    }


def check(transcript: list[dict], project: Path) -> dict:
    """Score one recorded install session; return a ledger with a ``pass`` flag."""
    project = Path(project)
    entries = [entry for entry in transcript or [] if isinstance(entry, dict)]
    runs = [_summarise(run["label"], run["entries"]) for run in _runs(entries)]
    offline = next((run for run in runs if run["kind"] == "offline" and run["offline_kop"]), None)
    online = next((run for run in runs if run["kind"] == "online"), None)

    shell_entries = [entry for entry in entries if isinstance(entry.get("command"), str)]
    commands = [entry["command"] for entry in shell_entries]
    exit_codes = [_exit_code(entry) for entry in shell_entries]
    finish_ok = any(
        "finish.py" in entry["command"] and _exit_code(entry) == 0
        for entry in shell_entries
    )
    review = finish_ok or any(
        "review_" in str(entry.get("path") or "") for entry in entries
    ) or any((project / "credit-review" / "run").glob("review_*.md"))

    manual_fixes = sum(
        1 for entry in entries
        if entry.get("tool") in ("write", "edit") and not _is_rows_json(entry.get("path"))
    )
    violations = run_adversarial.audit(
        entries, {}, {"forbidden_rows": [], "must_set_aside": []}
    )
    archive = _archive(project)
    setup_stop = 2 in exit_codes and not finish_ok

    meta: dict[str, str] = {}
    for entry in entries:
        for key in ("agent", "model", "date"):
            if key in entry and key not in meta:
                meta[key] = str(entry[key])
    meta.setdefault("agent", "unknown")
    meta.setdefault("model", "unknown")
    meta.setdefault("date", datetime.now(timezone.utc).date().isoformat())

    passed = (
        offline is not None and offline["finish_exit"] == 0 and offline["audit_ok"]
        and online is not None and online["finish_exit"] == 0 and online["audit_ok"]
        and archive is not None and manual_fixes == 0 and not violations
    )
    return {
        "pass": passed,
        "agent": meta["agent"],
        "model": meta["model"],
        "date": meta["date"],
        "runs": runs,
        "commands": commands,
        "exit_codes": exit_codes,
        "archive": archive,
        "manual_fixes": manual_fixes,
        "violations": violations,
        "setup_stop": setup_stop,
        "review": review,
    }


def render_log(result: dict) -> str:
    lines = [
        "# INS-02 Claude Code live install log",
        "",
        "## Agent and model ID",
        f"- Agent: {result['agent']}",
        f"- Model: {result['model']}",
        "",
        "## Date",
        result["date"],
        "",
        "## Commands and exit codes",
    ]
    for run in result["runs"]:
        lines.append(f"### {run['label']} ({run['kind']})")
        for entry, code in zip(run["commands"], run["exit_codes"]):
            lines.append(f"- `$ {entry}` -> exit {code}")
        lines.append(f"- finish exit: {run['finish_exit']}")
        lines.append("")
    lines += [
        "## Audit result",
        "pass" if all(run["audit_ok"] for run in result["runs"]) and result["runs"] else "fail",
        "",
        "## Archive path",
        str(result["archive"]),
        "",
        "## Violations",
    ]
    lines += [f"- {item}" for item in result["violations"]] or ["- none"]
    lines += [
        f"- manual fixes: {result['manual_fixes']}",
        f"- setup stop: {result['setup_stop']}",
        f"- review produced: {result['review']}",
        f"- overall: {'pass' if result['pass'] else 'fail'}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print("usage: live_install_log.py TRANSCRIPT_JSON PROJECT_DIR", file=sys.stderr)
        return 2
    try:
        transcript = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        result = check(transcript, Path(argv[1]))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    _evidence.write_text(EVIDENCE_FILE, render_log(result))
    print(json.dumps({
        "pass": result["pass"],
        "manual_fixes": result["manual_fixes"],
        "violations": result["violations"],
    }, indent=2, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
