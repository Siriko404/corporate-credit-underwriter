"""Offline FETCH -> CHECK -> FINISH pipeline harness for the finish/end-to-end tests."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIX = _ROOT / "tests" / "fixtures"
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import check
import common
import fetch
import finish

NOW = datetime(2026, 3, 1, 12, 30, 45, tzinfo=timezone.utc)


def _call(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(*args, **kwargs)
    return code, out.getvalue(), err.getvalue()


class Pipeline:
    def __init__(self, now=NOW, as_of=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache = self.root / "fixtures" / "cache"
        self.cache.mkdir(parents=True)
        shutil.copy(_FIX / "cache" / "KOP.json", self.cache)
        shutil.copy(_FIX / "cache" / "SHA256SUMS", self.cache)
        self.kop = self.root / "fixtures" / "KOP"
        shutil.copytree(_FIX / "KOP", self.kop)
        self.project = self.root / "project"
        self.run = common.run_dir(self.project)
        self.env = {"CREDIT_REVIEW_CACHE": str(self.cache), "HOME": str(self.root / "home")}
        self.now = now
        self.as_of = as_of
        self.stdout = []

    def close(self):
        self.tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def fetch_argv(self):
        argv = ["KOP", "--offline"]
        if self.as_of:
            argv += ["--as-of", self.as_of]
        return argv

    def do_fetch(self, env=None, now=None, argv=None, client_factory=None):
        environ = dict(self.env)
        environ.update(env or {})
        code, out, err = _call(
            fetch.main, argv or self.fetch_argv(), self.project, environ, now or self.now,
            client_factory=client_factory or fetch.sec.Client,
        )
        self.stdout.append(out)
        return code, out, err

    def copy_rows(self, rows=None, path=None):
        self.run.mkdir(parents=True, exist_ok=True)
        if path is not None:
            shutil.copy(path, self.run / "rows.json")
        elif rows is None:
            shutil.copy(_FIX / "KOP" / "rows.json", self.run / "rows.json")
        else:
            common.write_json(self.run / "rows.json", rows)

    def do_check(self):
        code, out, err = _call(check.main, self.project)
        self.stdout.append(out)
        return code, out, err

    def do_finish(self, argv=(), env=None, now=None):
        environ = dict(self.env)
        environ.update(env or {})
        code, out, err = _call(finish.main, list(argv), self.project, environ, now or self.now)
        self.stdout.append(out)
        return code, out, err

    def full(self, argv=(), rows=None, now=None):
        code, out, err = self.do_fetch(now=now)
        assert code == 0, (code, out, err)
        self.copy_rows(rows)
        code, out, err = self.do_check()
        assert code == 0, (code, out, err)
        return self.do_finish(argv, now=now)

    def read_json(self, name):
        return json.loads((self.run / name).read_text(encoding="utf-8"))

    def read_json_rows_fixture(self):
        return json.loads((_FIX / "KOP" / "rows.json").read_text(encoding="utf-8"))["rows"]

    def refresh_manifest(self, accn=None):
        manifest = self.read_json("manifest.json")
        for name, path in manifest["files"].items():
            target = self.run / name
            if target.is_file():
                manifest["files"][name] = common.sha256(target)
        if accn:
            manifest["accn"] = accn
        common.write_json(self.run / "manifest.json", manifest)

    def stale_outputs(self):
        self.run.mkdir(parents=True, exist_ok=True)
        (self.run / "review_KOP.md").write_text("stale", encoding="utf-8")
        (self.run / "termsheet_KOP.md").write_text("stale", encoding="utf-8")

    def output_count(self):
        return len(list(self.run.glob("review_*.md"))) + len(list(self.run.glob("termsheet_*.md")))
