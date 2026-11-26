"""Install the credit-review skill into AI agent folders, verify it offline, and uninstall it cleanly.

Python standard library only. Contact values are written to config but never printed or logged.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent / "skills" / "credit-review" / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import common
import sec

SKILL_NAME = "credit-review"
AGENT_NAMES = ("claude", "opencode", "codex")
SUBPROCESS_TIMEOUT = 600
MODEL_NOTE = (
    "model: optional, private project VM only; "
    "create the venv by hand from src/crmodel/requirements.txt"
)


def run_capture(command, cwd=None, env=None, drop_contact=False):
    child = os.environ.copy()
    child.update(env or {})
    if drop_contact:
        child.pop("SEC_CONTACT", None)
    try:
        proc = subprocess.run(
            command, cwd=cwd, env=child, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return 1, f"timeout after {SUBPROCESS_TIMEOUT}s"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def select_agents(value, which):
    note = ""
    if value:
        name = value.strip().lower()
        if name == "all":
            return list(AGENT_NAMES), note
        if name in AGENT_NAMES:
            return [name], note
        raise ValueError(f"unknown agent '{value}'; use claude, opencode, codex, or all")
    found = [name for name in AGENT_NAMES if which(name)]
    if found:
        return found, note
    note = "note: no agent found on PATH; installed to Claude Code's folder."
    return ["claude"], note


def agent_skills_dir(agent, home, project=None):
    if project is not None:
        return project / (".claude" if agent == "claude" else ".agents") / "skills"
    home = Path(home)
    if agent == "claude":
        return home / ".claude" / "skills"
    if agent == "opencode":
        return home / ".agents" / "skills"
    return home / ".codex" / "skills"


def contact_file(home):
    return Path(home) / ".config" / SKILL_NAME / "contact.txt"


def write_contact(home, text):
    contact = (text or "").strip()
    if not sec._valid_contact(contact):
        raise ValueError("--contact needs a contact with an email address (template text is refused)")
    path = contact_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(contact + "\n")
    return path


def contact_is_set(env, home):
    if (env.get("SEC_CONTACT") or "").strip():
        return True
    path = contact_file(home)
    return path.is_file() and bool(path.read_text(encoding="utf-8", errors="replace").strip())


def skill_files(root):
    files = set()
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if path.is_file() and "__pycache__" not in relative.parts and path.suffix != ".pyc":
            files.add(relative)
    return files


def same_skill(source, target):
    if not target.is_dir():
        return False
    source_files = skill_files(source)
    if source_files != skill_files(target):
        return False
    return all((source / rel).read_bytes() == (target / rel).read_bytes() for rel in source_files)


def backup_skill(target, agent):
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = target.parent / ".install-backups" / f"{agent}-{stamp}"
    number = 2
    while base.exists():
        base = target.parent / ".install-backups" / f"{agent}-{stamp}-{number}"
        number += 1
    base.mkdir(parents=True)
    shutil.move(str(target), str(base / SKILL_NAME))
    return base


def install_skill(source, target, repo, agent):
    if not (source / "SKILL.md").is_file():
        raise FileNotFoundError(f"skill source not found: {source}")
    if target.exists():
        if same_skill(source, target):
            return f"{target} (already installed)"
        backup = backup_skill(target, agent)
        status = f"{target} (replaced; old folder in {backup})"
    else:
        status = f"{target} (installed)"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return status


def uninstall_skills(agents, home, project):
    removed, kept, seen = [], [], set()
    for agent in agents:
        target = agent_skills_dir(agent, home, project) / SKILL_NAME
        if target in seen:
            continue
        seen.add(target)
        if target.is_dir() and (target / "SKILL.md").is_file():
            shutil.rmtree(target)
            removed.append(f"{agent}: {target}")
        elif target.exists():
            kept.append(f"{agent}: {target} (no SKILL.md; left alone)")
    return removed, kept


def offline_cases(repo):
    cache = repo / "skills" / SKILL_NAME / "cache"
    if not cache.is_dir():
        return []
    return sorted(path.stem for path in cache.glob("*.json") if path.stem != "check_case")


def check_case(repo):
    cache = repo / "skills" / SKILL_NAME / "cache"
    marker = cache / "check_case.json"
    if marker.is_file():
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            rows = cache / data["rows"]
            if data["case"] and rows.is_file():
                return data["case"], rows
        except (OSError, ValueError, KeyError, TypeError):
            pass
    for stem in offline_cases(repo):
        rows = cache / stem / "rows.json"
        if rows.is_file():
            return stem, rows
    cases = offline_cases(repo)
    return (cases[0], None) if cases else (None, None)


def verify_fixture(repo):
    cache = repo / "skills" / SKILL_NAME / "cache"
    problems = []
    for meta in sorted(cache.glob("*.json")):
        manifest = cache / meta.stem / "manifest.json"
        if not manifest.is_file():
            continue
        try:
            expected = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            problems.append(meta.stem)
            continue
        base = manifest.parent
        for name, digest in expected.items():
            path = base / name
            if not path.is_file() or common.sha256(path) != digest:
                problems.append(meta.stem)
                break
    return problems


def check_agent_tests(repo, env=None):
    code, _ = run_capture([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=repo, env=env)
    return code == 0, "" if code == 0 else "unittest failed"


def check_offline_pipeline(repo, env=None):
    if verify_fixture(repo):
        return False, "fixture checksum mismatch"
    case, rows = check_case(repo)
    if not case:
        return False, "no offline case in cache"
    if rows is None:
        return False, "no saved rows fixture"
    tool_dir = repo / "skills" / SKILL_NAME / "tools"
    with tempfile.TemporaryDirectory() as folder:
        project = Path(folder)
        run = common.run_dir(project)
        commands = (
            ("fetch", [sys.executable, str(tool_dir / "fetch.py"), case, "--offline"]),
            ("check", [sys.executable, str(tool_dir / "check.py")]),
            ("finish", [sys.executable, str(tool_dir / "finish.py")]),
        )
        for step, command in commands:
            tool = tool_dir / f"{step}.py"
            if not tool.is_file():
                return False, f"{step}.py missing"
            code, _ = run_capture(command, cwd=project, env=env, drop_contact=True)
            if code != 0:
                return False, f"{step}.py exit {code}"
            if step == "fetch":
                run.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(rows, run / "rows.json")
        for name in (f"review_{case}.md", f"termsheet_{case}.md"):
            if not (run / name).is_file():
                return False, f"missing {name}"
    return True, ""


def print_summary(repo, skill_lines, model_line, checks, env, home, uninstalled=None, kept=None):
    print("")
    print("INSTALL SUMMARY")
    print(f"  repository: {repo}")
    for line in skill_lines:
        print(f"  skill: {line}")
    print(f"  model environment: {model_line}")
    print(f"  contact set: {'yes' if contact_is_set(env, home) else 'no'}")
    for name, passed, detail in checks:
        result = "PASS" if passed else "FAIL"
        print(f"  check {name}: {result}" + (f" ({detail})" if detail else ""))
    for line in uninstalled or []:
        print(f"  removed: {line}")
    for line in kept or []:
        print(f"  left: {line}")
    if uninstalled is not None or kept is not None:
        print("  left alone: .venv, contact files, and your own credit-review/ run folders.")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Install the credit-review skill.")
    parser.add_argument("--agents", help="one of claude, opencode, codex, or all")
    parser.add_argument("--project", type=Path, help="install into this project folder instead of the home folder")
    parser.add_argument("--skip-model", action="store_true", help="do not set up the optional model environment")
    parser.add_argument("--contact", help="SEC contact: full name and email address")
    parser.add_argument("--check", action="store_true", help="run unit tests and the offline pipeline")
    parser.add_argument("--uninstall", action="store_true", help="remove installed credit-review skill folders only")
    parser.add_argument("--repo", type=Path, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv, home: Path, env: dict, which=shutil.which) -> int:
    args = parse_args(argv)
    repo = (args.repo or Path(__file__).resolve().parent).resolve()
    project = args.project.resolve() if args.project else None
    home, env = Path(home), dict(env or {})
    try:
        agents, note = select_agents(args.agents, which)
    except ValueError as error:
        print(f"error: {error}")
        print_summary(repo, [], "not attempted", [], env, home)
        return 2
    if note:
        print(note)

    if project is not None and args.agents == "codex":
        print("codex has no project-level skills folder")
        print_summary(repo, [], "not attempted", [], env, home)
        return 2

    if project is not None:
        agents = [agent for agent in agents if agent != "codex"]

    if args.uninstall:
        removed, kept = uninstall_skills(agents, home, project)
        print_summary(repo, [], "left alone (--uninstall)", [], env, home, uninstalled=removed, kept=kept)
        return 0

    ok, checks, skill_lines = True, [], []
    source = repo / "skills" / SKILL_NAME
    for agent in agents:
        target = agent_skills_dir(agent, home, project) / SKILL_NAME
        try:
            skill_lines.append(f"{agent}: {install_skill(source, target, repo, agent)}")
        except OSError as error:
            ok = False
            skill_lines.append(f"{agent}: FAILED ({error})")

    if args.contact is not None:
        try:
            write_contact(home, args.contact)
        except ValueError:
            print("invalid contact")
            print_summary(repo, skill_lines, "not attempted", [], env, home)
            return 2
        except OSError as error:
            ok = False
            print(f"contact: FAILED ({error})")
        else:
            print("contact: written (value not shown)")

    if args.skip_model:
        model_line = "skipped (--skip-model)"
    else:
        print(MODEL_NOTE)
        model_line = "optional (create the venv by hand)"

    if args.check:
        for name, result in (
            ("unit tests", check_agent_tests(repo, env)),
            ("offline case", check_offline_pipeline(repo, env)),
        ):
            checks.append((name, *result))
        ok = ok and all(item[1] is not False for item in checks)

    print_summary(repo, skill_lines, model_line, checks, env, home)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], Path.home(), os.environ.copy()))
