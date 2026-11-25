import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tests.fixtures.install_case import CASE

TOOL_STUB = '''\
import os
import sys
from pathlib import Path
if "SEC_CONTACT" in os.environ:
    sys.stderr.write("SEC_CONTACT leaked\\n")
    sys.exit(1)
name = Path(sys.argv[0]).name
expected = os.environ.get("CR_EXPECTED_CASE")
if name == "fetch.py":
    if expected and (len(sys.argv) < 2 or sys.argv[1] != expected):
        sys.stderr.write("wrong case\\n")
        sys.exit(1)
    if len(sys.argv) < 3 or sys.argv[2] != "--offline":
        sys.stderr.write("missing --offline\\n")
        sys.exit(1)
    run = Path("credit-review") / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "case.txt").write_text(sys.argv[1], encoding="utf-8")
elif name in ("check.py", "finish.py") and len(sys.argv) != 1:
    sys.stderr.write("unexpected args\\n")
    sys.exit(1)
elif name == "finish.py":
    case = (Path("credit-review") / "run" / "case.txt").read_text(encoding="utf-8").strip()
    run = Path("credit-review") / "run"
    (run / f"review_{case}.md").write_text("stub review\\n", encoding="utf-8")
    (run / f"termsheet_{case}.md").write_text("stub termsheet\\n", encoding="utf-8")
sys.exit(0)
'''
FAIL_FETCH = '''\
import os
import sys
from pathlib import Path
run = Path(os.environ["CR_RUN_DIR"])
run.mkdir(parents=True, exist_ok=True)
(run / "FAILED.md").write_text("step: FETCH\\nreason: forced online error\\n", encoding="utf-8")
archive = run.parent / "runs" / "20260301T000000Z"
archive.mkdir(parents=True, exist_ok=True)
(archive / "review_DEMO.md").write_text("archived run\\n", encoding="utf-8")
sys.stderr.write("forced online error\\n")
sys.exit(1)
'''
PASSING_TEST = (
    "import unittest\n\n\n"
    "class Ok(unittest.TestCase):\n"
    "    def test_ok(self):\n"
    "        self.assertTrue(True)\n"
)
SKILL_MD = "# credit-review\n\nOffline skill stub for installer tests.\n"


def build_repo(root):
    root = Path(root)
    repo = root / "repo"
    home = root / "home"
    skill = repo / "skills" / "credit-review"
    (skill / "tools").mkdir(parents=True)
    (skill / "cache" / CASE).mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    for name in ("fetch", "check", "finish"):
        (skill / "tools" / f"{name}.py").write_text(TOOL_STUB, encoding="utf-8")
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text(PASSING_TEST, encoding="utf-8")
    rows = skill / "cache" / CASE / "rows.json"
    rows.write_text(json.dumps({"fixture": "saved rows"}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    digest = hashlib.sha256(rows.read_bytes()).hexdigest()
    (skill / "cache" / CASE / "manifest.json").write_text(
        json.dumps({"rows.json": digest}, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (skill / "cache" / f"{CASE}.json").write_text(
        json.dumps({"ticker": CASE, "as_of": "2026-03-01"}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (skill / "cache" / "check_case.json").write_text(
        json.dumps({"case": CASE, "rows": f"{CASE}/rows.json"}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    home.mkdir(parents=True, exist_ok=True)
    return repo, home


def add_decoy_case(repo):
    cache = repo / "skills" / "credit-review" / "cache"
    (cache / "AAA.json").write_text(json.dumps({"ticker": "AAA"}) + "\n", encoding="utf-8")


def corrupt_fixture(repo):
    rows = repo / "skills" / "credit-review" / "cache" / CASE / "rows.json"
    rows.write_text(rows.read_text(encoding="utf-8") + "corrupt\n", encoding="utf-8")


def force_online_failure(repo):
    tool = repo / "skills" / "credit-review" / "tools" / "fetch.py"
    tool.write_text(FAIL_FETCH, encoding="utf-8")


def run_main(main, argv, home, repo, env=None, which=None):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = main(["--repo", str(repo), *argv], home, env or {}, which=which if which is not None else (lambda name: None))
    return rc, out.getvalue(), err.getvalue()


def all_agents(name):
    return f"/usr/bin/{name}"


def all_agents_dir(home, agent):
    home = Path(home)
    return {
        "claude": home / ".claude" / "skills",
        "opencode": home / ".agents" / "skills",
        "codex": home / ".codex" / "skills",
    }[agent]
