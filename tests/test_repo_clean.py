import io
import re
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

WORD_HEADERS = ("permno", "gvkey", "cusip", "crsp", "wrds", "compustat")
WEIGHT_EXTS = (".pkl", ".joblib", ".pt", ".onnx")
DATA_EXTS = (".csv", ".tsv", ".json", ".jsonl", ".parquet", ".txt", ".dat", ".xlsx")
ALLOWED_WORD_FILES = (
    "docs/data-rights.md",
    "docs/literature-a.md",
    "readme.md",
    "tests/test_repo_clean.py",
)
RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIXES = (".invalid", ".test")
TEST_PLACEHOLDERS = frozenset({
    "canary@validtest.org", "file@validfile.org", "env@validenv.org",
    "tcf@validtcf.org", "probe@valid.example",
})
INSTALL_EXAMPLE = "you@" + "company.org"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
PRIVATE_KEY = re.compile("-----BEGIN " + "[A-Z ]{0,30}PRIVATE KEY-----")
TOKENS = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,})"
)
COLUMN = {
    word: re.compile(r'(?im)(?:^|[,\[{|]\s*)["]?' + word + r'["]?\s*(?:[,:\]}])')
    for word in WORD_HEADERS
}


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True
    ).stdout


def load_denylist(path):
    if not path:
        return []
    return [
        re.compile(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def email_violations(name, text):
    violations = []
    lower_name = name.lower()
    for match in EMAIL.finditer(text):
        addr = match.group(0).lower()
        _, _, domain = addr.partition("@")
        if domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES):
            continue
        if addr in TEST_PLACEHOLDERS and lower_name.startswith("tests/"):
            continue
        if addr == INSTALL_EXAMPLE and lower_name.endswith("install.py"):
            continue
        violations.append("email in " + name)
    return violations


def scan_repo(repo_root, denylist=None):
    violations = []
    patterns = load_denylist(denylist)
    output = git(repo_root, "rev-list", "--all", "--objects").decode("utf-8", "replace")
    objects = []
    for line in output.splitlines():
        sha, _, path = line.partition(" ")
        if sha:
            objects.append((sha, path))
    for sha, path in objects:
        kind = git(repo_root, "cat-file", "-t", sha).decode().strip()
        if kind != "blob":
            continue
        data = git(repo_root, "cat-file", "blob", sha)
        scan_blob(path, data, violations, patterns)
    return sorted(set(violations))


def scan_blob(name, data, violations, patterns):
    lower = name.lower()
    base = lower.rsplit("/", 1)[-1]

    for ext in WEIGHT_EXTS:
        if lower.endswith(ext):
            violations.append("weight file: " + name)
    if lower.endswith(".zip") and "17g-7" in lower:
        violations.append("17g-7 archive: " + name)
    if lower == "book/book.md" or lower.endswith("/book/book.md"):
        violations.append("book file: " + name)
    if base in ("rating_thresholds.json", "thresholds.py"):
        violations.append("old ratio-grade file: " + name)

    allowed = any(lower.endswith(p) for p in ALLOWED_WORD_FILES)
    if lower.endswith(DATA_EXTS) and not allowed:
        for word in WORD_HEADERS:
            if word in lower:
                violations.append("data file name contains " + word + ": " + name)

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", "replace")

    for pattern in patterns:
        if pattern.search(name) or pattern.search(text):
            violations.append("denylist pattern in " + name)

    if PRIVATE_KEY.search(text):
        violations.append("private key in " + name)
    if TOKENS.search(text):
        violations.append("token in " + name)
    violations.extend(email_violations(name, text))

    if lower.endswith(DATA_EXTS) and not allowed:
        for word in WORD_HEADERS:
            if COLUMN[word].search(text):
                violations.append("data column header " + word + ": " + name)

    for member_name, member_data in unpack_archives(name, data, violations):
        scan_blob(member_name, member_data, violations, patterns)


def unpack_archives(name, data, violations):
    members = []
    try:
        if zipfile.is_zipfile(io.BytesIO(data)):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    if not info.is_dir():
                        members.append((name + "!" + info.filename, zf.read(info)))
        elif tarfile.is_tarfile(io.BytesIO(data)):
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                for info in tf.getmembers():
                    if info.isfile():
                        members.append((name + "!" + info.name, tf.extractfile(info).read()))
    except (OSError, zipfile.BadZipFile, tarfile.TarError):
        violations.append("unreadable archive: " + name)
    return members


class RepoCleanTest(unittest.TestCase):
    def test_repo_clean_current(self):
        self.assertEqual(scan_repo(ROOT), [])

    def test_control_denylisted_blobs_fail(self):
        with tempfile.TemporaryDirectory() as td:
            clone = Path(td) / "clone"
            subprocess.run(
                ["git", "clone", "--quiet", str(ROOT), str(clone)], check=True, capture_output=True
            )
            git(clone, "config", "user.email", "probe@valid.example")
            git(clone, "config", "user.name", "Probe")
            git(clone, "checkout", "-b", "deny-probe")
            (clone / "bad.csv").write_text("permno,gvkey\n", encoding="utf-8")
            (clone / "weights.pkl").write_bytes(b"x")
            (clone / "book").mkdir()
            (clone / "book" / "book.md").write_text("secret", encoding="utf-8")
            git(clone, "add", "-f", "bad.csv", "weights.pkl", "book/book.md")
            git(clone, "commit", "-m", "probe denied blobs")
            violations = scan_repo(clone)
            try:
                self.assertTrue(any("permno" in v for v in violations))
                self.assertTrue(any("weights.pkl" in v for v in violations))
                self.assertTrue(any("book/book.md" in v or "book file" in v for v in violations))
            finally:
                git(clone, "checkout", "-")
                git(clone, "branch", "-D", "deny-probe")

    def test_email_placeholders_allowed(self):
        text = (
            "a@example.com b@example.org c@example.net "
            "d@foo.invalid e@foo.test canary@validtest.org"
        )
        self.assertEqual(email_violations("tests/fixtures/probe.py", text), [])

    def test_email_real_address_flagged(self):
        address = "you@" + "testcompany.com"
        for name in ("src/probe.py", "tests/probe.py"):
            with self.subTest(name=name):
                self.assertTrue(email_violations(name, address))

    def test_email_canary_outside_tests_flagged(self):
        self.assertTrue(email_violations("src/probe.py", "canary@validtest.org"))
        self.assertEqual(email_violations("tests/probe.py", "canary@validtest.org"), [])

    def test_control_extra_denylist_fails(self):
        needle = (ROOT / "tests" / "fixtures" / "denylist_sample.txt").read_text(
            encoding="utf-8"
        ).strip()
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            git(repo, "init")
            git(repo, "config", "user.email", "probe@valid.example")
            git(repo, "config", "user.name", "Probe")
            (repo / "note.txt").write_text("nothing here\n", encoding="utf-8")
            (repo / "leak.txt").write_text("value = " + needle + "\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-m", "probe extra denylist")
            violations = scan_repo(repo, ROOT / "tests" / "fixtures" / "denylist_sample.txt")
            self.assertTrue(any("denylist pattern in leak.txt" in v for v in violations))


if __name__ == "__main__":
    unittest.main()
