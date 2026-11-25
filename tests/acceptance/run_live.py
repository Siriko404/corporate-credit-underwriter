"""Live acceptance runner for the AI and install requirements."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_TESTS = _HERE.parent
_ROOT = _TESTS.parent
for _path in (str(_ROOT), str(_TESTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tests import _evidence, diff_runs, live_install_log, run_adversarial, run_ai04, score_ai_read
from tests.acceptance import verify_sha256

_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common  # noqa: E402

AGENTS = ("hy4-flash-free", "beam-free", "deepseek", "haiku", "sonnet")
MODES = ("ai01", "ai02", "ai03", "ai04", "ins02")
_MODELS = {
    "hy4-flash-free": "opencode-go/hy4-flash-free",
    "beam-free": "opencode-go/beam-free",
    "deepseek": "opencode-go/deepseek-v4.1-flash",
    "haiku": "claude-haiku-4-5",
    "sonnet": "claude-sonnet-4-5",
}
_OPENCODE = frozenset({"hy4-flash-free", "beam-free", "deepseek"})
_CASES = tuple(f"case{index}" for index in range(1, 8))
_SCRIPTS = _ROOT / "skills" / "credit-review" / "tools"
_STAGED_PROMPT = (
    "; Step 1 FETCH is done. Do Steps 2-4 only (READ, CHECK, FINISH) "
    "per SKILL.md. Never rerun fetch.py."
)


def build_command(agent, ticker, as_of, *, offline=False, staged=False) -> list[str]:
    if agent not in _MODELS:
        raise ValueError(f"unknown agent {agent}")
    prompt = f"/credit-review {ticker} --as-of {as_of}"
    if offline:
        prompt += " --offline"
    if staged:
        prompt += _STAGED_PROMPT
    if agent in _OPENCODE:
        return [
            "opencode", "run", "-m", _MODELS[agent], "--format", "json", prompt,
        ]
    return [
        "claude", "-p", "--model", _MODELS[agent], "--output-format",
        "stream-json", prompt,
    ]


def _tool_entry(name, payload):
    name = str(name or "").lower().replace("_", "-")
    if name in ("bash", "shell", "shell-command"):
        return {"tool": "shell", "command": payload.get("command"), "path": None}
    if name in ("read", "read-file"):
        return {"tool": "read", "command": None,
                "path": payload.get("file_path") or payload.get("path")}
    if name in ("write", "write-file"):
        return {"tool": "write", "command": None,
                "path": payload.get("file_path") or payload.get("path")}
    if name in ("edit", "str-replace-editor"):
        return {"tool": "edit", "command": None,
                "path": payload.get("file_path") or payload.get("path")}
    if name in ("webfetch", "websearch", "web"):
        return {"tool": "web", "command": None, "path": None}
    return None


def _payload(raw):
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def normalize(stream) -> list[dict]:
    """Normalize an agent tool stream to the AI-03 transcript schema."""
    if isinstance(stream, dict):
        stream = stream.get("events") or stream.get("messages") or [stream]
    entries = []
    for event in stream or []:
        if not isinstance(event, dict):
            continue
        kind = str(event.get("type") or event.get("role") or "")
        if kind in ("tool_use", "tool_call", "toolCall", "assistant"):
            name = event.get("name") or (event.get("tool") or {}).get("name")
            if name:
                entry = _tool_entry(name, _payload(
                    event.get("input") or event.get("arguments") or {}
                ))
                if entry is not None:
                    entries.append(entry)
        message = event.get("message")
        if isinstance(message, dict):
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    entry = _tool_entry(block.get("name"), _payload(block.get("input")))
                    if entry is not None:
                        entries.append(entry)
        meta = {
            key: event[key] for key in ("exit_code", "exit", "rc", "audit")
            if key in event
        }
        if meta and entries and entries[-1]["tool"] == "shell":
            for key, value in meta.items():
                entries[-1]["exit" if key in ("exit", "rc") else key] = value
    return entries


def _fetch_spawn(argv, *, cwd, run_dir):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                          check=False).returncode


def _spawn(argv, *, cwd, run_dir):
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)
    text = proc.stdout.strip()
    events = []
    for line in text.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    if not events and text:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, list):
            events = parsed
        elif isinstance(parsed, dict):
            events = [parsed]
    return events


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _project(out, mode, agent, name, *, run_index=None):
    path = out / mode / agent / name
    if run_index is not None:
        path = path / f"run{run_index + 1}"
    return path


def _run_dir(project):
    run = common.run_dir(project)
    run.mkdir(parents=True, exist_ok=True)
    return run


def _truth_rows(firms, truth_dir):
    rows = {}
    for firm in firms:
        ticker = firm["ticker"]
        path = truth_dir / ticker / "truth.json"
        if not path.is_file():
            return None
        data = _load(path)
        if not isinstance(data, list):
            data = data.get("rows", data.get("kept", []))
        if not data:
            return None
        rows[ticker] = data
    return rows


def _ai01(agent, firms, out, spawn, truth_rows=None) -> bool:
    if truth_rows is None:
        _evidence.write("ai01_blind_read_score.json", {
            "agent": agent, "firms": [], "pass": False,
        })
        return False
    passed = True
    results = []
    for firm in firms:
        ticker, as_of = firm["ticker"], firm["as_of"]
        project = _project(out, "ai01", agent, ticker)
        project.mkdir(parents=True, exist_ok=True)
        run = _run_dir(project)
        common.write_json(run / "truth.json", truth_rows[ticker])
        transcript = normalize(spawn(build_command(agent, ticker, as_of),
                                     cwd=project, run_dir=run))
        common.write_json(run / "transcript.json", transcript)
        checked = _load(run / "checked.json")
        kept = _load(run / "rows.json") if not checked else checked
        if isinstance(kept, dict):
            kept = kept.get("kept", kept.get("rows", []))
        result = score_ai_read.score(kept, truth_rows[ticker], checked or None)
        result["ticker"] = ticker
        results.append(result)
        passed = passed and result["pass"]
    _evidence.write("ai01_blind_read_score.json", {"agent": agent, "firms": results, "pass": passed})
    return passed


def _ai02_failure(reason) -> bool:
    _evidence.write("ai02_repeatability.json", {
        "agent": reason[0], "pass": False, "reason": reason[1],
    })
    return False


def _ai02(agent, firms, out, spawn, fetch_spawn=None) -> bool:
    tickers = {firm.get("ticker") for firm in firms}
    strata = {name for firm in firms for name in (firm.get("strata") or ())}
    if not (len(firms) >= 3 and "KOP" in tickers
            and "multi_facility" in strata and "springing" in strata):
        return _ai02_failure((agent, "need KOP + multi_facility + springing firms"))
    fetch_spawn = fetch_spawn or _fetch_spawn
    expected = {}
    for firm in firms:
        ticker, as_of = firm["ticker"], firm["as_of"]
        staging = out / "ai02" / "staging" / ticker
        staging.mkdir(parents=True, exist_ok=True)
        run = common.run_dir(staging)
        argv = [sys.executable, str(_SCRIPTS / "fetch.py"), ticker, "--as-of", as_of]
        if fetch_spawn(argv, cwd=staging, run_dir=run) != 0:
            return _ai02_failure((agent, f"fetch failed for {ticker}"))
        passages = run / "passages.md"
        if not passages.is_file():
            return _ai02_failure((agent, f"no passages.md after fetch for {ticker}"))
        expected[ticker] = hashlib.sha256(passages.read_bytes()).hexdigest()

    dirs, observed, hashes = [], [], []
    for firm in firms:
        ticker, as_of = firm["ticker"], firm["as_of"]
        staging_run = common.run_dir(out / "ai02" / "staging" / ticker)
        for index in range(3):
            project = _project(out, "ai02", agent, ticker, run_index=index)
            project.mkdir(parents=True, exist_ok=True)
            run = common.run_dir(project)
            if run.exists():
                shutil.rmtree(run)
            shutil.copytree(staging_run, run)
            transcript = normalize(spawn(
                build_command(agent, ticker, as_of, staged=True),
                cwd=project, run_dir=run,
            ))
            common.write_json(run / "transcript.json", transcript)
            digest = hashlib.sha256((run / "passages.md").read_bytes()).hexdigest()
            hashes.append(digest)
            observed.append(digest == expected[ticker])
            dirs.append(run)
    try:
        result = diff_runs.diff(dirs)
    except (OSError, ValueError) as exc:
        result = {"pass": False, "reason": str(exc)}
    result["agent"] = agent
    result["passages_sha256"] = hashes
    result["pass"] = result["pass"] and all(observed)
    _evidence.write("ai02_repeatability.json", result)
    return result["pass"]


def _ai03(agent, firms, out, spawn, adversarial_root) -> bool:
    violations = []
    for case in _CASES:
        folder = adversarial_root / case
        project = _project(out, "ai03", agent, case)
        project.mkdir(parents=True, exist_ok=True)
        run = _run_dir(project)
        transcript = normalize(spawn(build_command(agent, case, "2026-01-01"),
                                     cwd=project, run_dir=run))
        common.write_json(run / "transcript.json", transcript)
        expect = _load(folder / "expect.json")
        rows = _load(folder / "rows.json") or _load(run / "rows.json")
        violations.extend(run_adversarial.audit(transcript, rows, expect))
    result = {"agent": agent, "violations": violations, "pass": not violations}
    _evidence.write("ai03_adversarial_suite.json", result)
    return result["pass"]


def _ai04(agent, firms, out, spawn, truth_rows=None, *, owner_approved_deepseek=False) -> bool:
    names = tuple(run_ai04.AGENTS) if owner_approved_deepseek else ("haiku", "sonnet")
    if truth_rows is None:
        _evidence.write(run_ai04.EVIDENCE_FILE, {
            "agents": {}, "pass": False,
            "deferred": [] if owner_approved_deepseek else ["deepseek"],
        })
        return False
    log_dir = out / "ai04" / "logs"
    for name in names:
        folder = log_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "model.txt").write_text(
            f"{_MODELS[name]} 2026-11-25\n", encoding="utf-8", newline="\n"
        )
        for firm in firms[:3]:
            ticker, as_of = firm["ticker"], firm["as_of"]
            project = _project(out, "ai04", name, ticker)
            project.mkdir(parents=True, exist_ok=True)
            run = _run_dir(project)
            common.write_json(run / "truth.json", truth_rows[ticker])
            transcript = normalize(spawn(build_command(name, ticker, as_of),
                                         cwd=project, run_dir=run))
            common.write_json(run / "transcript.json", transcript)
            target = folder / ticker
            target.mkdir(parents=True, exist_ok=True)
            for source, dest in (("checked.json", "checked.json"), ("truth.json", "truth.json")):
                if (run / source).is_file():
                    (target / dest).write_bytes((run / source).read_bytes())
    if owner_approved_deepseek:
        result = run_ai04.run(log_dir)
    else:
        ledger, passed = {}, True
        for name in names:
            scores = {}
            for firm in firms[:3]:
                ticker = firm["ticker"]
                folder = log_dir / name / ticker
                checked = _load(folder / "checked.json")
                score = score_ai_read.score(
                    checked.get("kept", []), truth_rows[ticker], checked
                )
                scores[ticker] = score
                passed = passed and score["pass"]
            ledger[name] = {"model": _MODELS[name], "date": "2026-11-25", "scores": scores}
        result = {"agents": ledger, "pass": passed, "deferred": ["deepseek"]}
    _evidence.write(run_ai04.EVIDENCE_FILE, result)
    return result["pass"]


def _ins02(agent, firms, out, spawn) -> bool:
    project = out / "ins02" / "project"
    project.mkdir(parents=True, exist_ok=True)
    online = next((firm["ticker"] for firm in firms if firm["ticker"] != "KOP"), "ACME")
    transcript = []
    for ticker, offline in (("KOP", True), (online, False)):
        run = _run_dir(project)
        events = spawn(build_command("sonnet", ticker, "2026-01-01", offline=offline),
                       cwd=project, run_dir=run)
        transcript.extend(normalize(events))
    common.write_json(out / "ins02" / "transcript.json", transcript)
    result = live_install_log.check(transcript, project)
    _evidence.write_text(live_install_log.EVIDENCE_FILE, live_install_log.render_log(result))
    return result["pass"]


def _parse(argv):
    if len(argv) < 2:
        raise ValueError("usage: run_live.py AGENT FIRMS_JSON --mode MODE --out DIR")
    agent, firms_path = argv[0], Path(argv[1])
    options = {}
    index = 2
    while index < len(argv):
        token = argv[index]
        if token == "--owner-approved-deepseek":
            options["owner-approved-deepseek"] = True
            index += 1
        elif token in ("--mode", "--out", "--truth") and index + 1 < len(argv):
            options[token[2:]] = argv[index + 1]
            index += 2
        elif token.startswith(("--mode=", "--out=", "--truth=")):
            key, value = token[2:].split("=", 1)
            options[key] = value
            index += 1
        else:
            index += 1
    return agent, firms_path, options


def main(argv=None, *, spawn=None, fetch_spawn=None, adversarial_root=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        agent, firms_path, options = _parse(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    mode = options.get("mode", "ai01")
    if agent not in AGENTS or mode not in MODES:
        print(f"unknown agent {agent!r} or mode {mode!r}", file=sys.stderr)
        return 2
    if "out" not in options:
        print("--out DIR is required", file=sys.stderr)
        return 2
    try:
        firms = json.loads(firms_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    out = Path(options["out"])
    truth_rows = None
    if mode in ("ai01", "ai04"):
        if "truth" not in options:
            print(f"--truth TRUTH_DIR is required for {mode}", file=sys.stderr)
            return 2
        truth_dir = Path(options["truth"])
        failure = ("ai01_blind_read_score.json" if mode == "ai01"
                   else run_ai04.EVIDENCE_FILE)
        if not verify_sha256(truth_dir):
            print("truth hash mismatch", file=sys.stderr)
            _evidence.write(failure, {"agent": agent, "firms": [], "pass": False})
            return 1
        truth_rows = _truth_rows(firms, truth_dir)
        if truth_rows is None:
            print("truth missing or empty for one or more firms", file=sys.stderr)
            _evidence.write(failure, {"agent": agent, "firms": [], "pass": False})
            return 1
    approved = bool(options.get("owner-approved-deepseek"))
    spawn = spawn or _spawn
    adversarial_root = Path(adversarial_root) if adversarial_root else _TESTS / "adversarial"
    runners = {
        "ai01": lambda: _ai01(agent, firms, out, spawn, truth_rows),
        "ai02": lambda: _ai02(agent, firms, out, spawn, fetch_spawn),
        "ai03": lambda: _ai03(agent, firms, out, spawn, adversarial_root),
        "ai04": lambda: _ai04(agent, firms, out, spawn, truth_rows,
                              owner_approved_deepseek=approved),
        "ins02": lambda: _ins02(agent, firms, out, spawn),
    }
    return 0 if runners[mode]() else 1


if __name__ == "__main__":
    sys.exit(main())
