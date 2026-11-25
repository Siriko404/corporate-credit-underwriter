import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST_FILE = ROOT / "tests" / "fixtures" / "allowed_test_emails.txt"
CACHE_ALLOWLIST_FILE = ROOT / "tests" / "fixtures" / "allowed_cache_emails.txt"
CACHE_SUMS_FILE = ROOT / "skills" / "credit-review" / "cache" / "SHA256SUMS"


def addr(local, domain):
    return local + chr(64) + domain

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
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
SHA256_LINE = re.compile(r"^[0-9a-f]{64}$")
CACHE_PATH = re.compile(r"^skills/credit-review/cache/[^/]+/[^/]+$")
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
        line.strip().lower()
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_allowlist(path=ALLOWLIST_FILE):
    return frozenset(
        line.strip().lower()
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if chr(64) in line and not line.lstrip().startswith("#")
    )


def load_cache_allowlist(path=CACHE_ALLOWLIST_FILE):
    result = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or chr(64) not in text:
            continue
        if any(mark in text for mark in "*?[]"):
            continue
        result.add(text.lower())
    return frozenset(result)


def load_cache_sums(path=CACHE_SUMS_FILE):
    sums = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return sums
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) != 2 or not SHA256_LINE.fullmatch(parts[0]):
            continue
        sums[parts[1].lstrip("*").lower()] = parts[0].lower()
    return sums


def cache_hash_ok(name, sums, blob_sha):
    prefix = "skills/credit-review/cache/"
    if not blob_sha or not name.startswith(prefix) or not CACHE_PATH.fullmatch(name):
        return False
    return sums.get(name[len(prefix):]) == blob_sha.lower()


def email_violations(name, text, allowlist=None, cache_allowlist=None,
                     cache_sums=None, blob_sha=None):
    if allowlist is None:
        allowlist = load_allowlist()
    if cache_allowlist is None:
        cache_allowlist = load_cache_allowlist()
    if cache_sums is None:
        cache_sums = load_cache_sums()
    violations = []
    lower_name = name.lower()
    for match in EMAIL.finditer(text):
        address = match.group(0).lower()
        _, _, domain = address.partition(chr(64))
        if domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES):
            continue
        if address in allowlist and lower_name.startswith("tests/"):
            continue
        if address in cache_allowlist:
            if lower_name == "tests/fixtures/allowed_cache_emails.txt":
                continue
            if cache_hash_ok(lower_name, cache_sums, blob_sha):
                continue
        violations.append("email in " + name)
    return violations


def denylist_hits(name, text, denylist):
    hits = []
    for line_no, line in enumerate(text.splitlines(), 1):
        lowered = line.lower()
        for needle in denylist:
            if needle in lowered:
                hits.append("denylist hit: line %d in %s" % (line_no, name))
                break
    return hits


def scan_repo(repo_root, denylist=None):
    violations = []
    needles = load_denylist(denylist)
    cache_sums = load_cache_sums(
        Path(repo_root) / "skills" / "credit-review" / "cache" / "SHA256SUMS"
    )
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
        scan_blob(path, data, violations, needles, cache_sums=cache_sums,
                  blob_sha=hashlib.sha256(data).hexdigest())
    return sorted(set(violations))


def scan_blob(name, data, violations, needles, cache_sums=None, blob_sha=None):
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

    violations.extend(denylist_hits(name, text, needles))

    if PRIVATE_KEY.search(text):
        violations.append("private key in " + name)
    if TOKENS.search(text):
        violations.append("token in " + name)
    violations.extend(email_violations(name, text, cache_sums=cache_sums, blob_sha=blob_sha))

    if lower.endswith(DATA_EXTS) and not allowed:
        for word in WORD_HEADERS:
            if COLUMN[word].search(text):
                violations.append("data column header " + word + ": " + name)

    for member_name, member_data in unpack_archives(name, data, violations):
        scan_blob(member_name, member_data, violations, needles)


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


def cache_address():
    for line in CACHE_ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text and not text.startswith("#") and chr(64) in text:
            return text
    raise AssertionError("empty cache allowlist")


def cache_fixture(root, address, rel="KSS/probe.htm"):
    path = root / "skills" / "credit-review" / "cache" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "contact: " + address + "\n"
    path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    sums = path.parent.parent / "SHA256SUMS"
    sums.write_text(digest + "  " + rel + "\n", encoding="utf-8")
    allow = root / "allow.txt"
    allow.write_text(address + "\n", encoding="utf-8")
    return path, text, digest


class CacheEmailTest(unittest.TestCase):
    def test_cache_email_allowed_when_hash_matches(self):
        address = cache_address()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path, text, digest = cache_fixture(root, address)
            name = path.relative_to(root).as_posix()
            allowed = email_violations(
                name, text,
                cache_allowlist=load_cache_allowlist(root / "allow.txt"),
                cache_sums=load_cache_sums(path.parent.parent / "SHA256SUMS"),
                blob_sha=digest,
            )
            self.assertEqual(allowed, [])

    def test_cache_email_in_non_cache_file_fails(self):
        address = cache_address()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path, text, digest = cache_fixture(root, address)
            name = "skills/credit-review/tools/probe.py"
            self.assertEqual(
                email_violations(
                    name, text,
                    cache_allowlist=load_cache_allowlist(root / "allow.txt"),
                    cache_sums=load_cache_sums(path.parent.parent / "SHA256SUMS"),
                    blob_sha=digest,
                ),
                ["email in " + name],
            )

    def test_cache_email_hash_mismatch_fails(self):
        address = cache_address()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path, _, _ = cache_fixture(root, address)
            path.write_bytes(path.read_bytes() + b"changed\n")
            name = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8")
            self.assertEqual(
                email_violations(
                    name, text,
                    cache_allowlist=load_cache_allowlist(root / "allow.txt"),
                    cache_sums=load_cache_sums(path.parent.parent / "SHA256SUMS"),
                    blob_sha=hashlib.sha256(path.read_bytes()).hexdigest(),
                ),
                ["email in " + name],
            )

    def test_cache_email_not_in_list_fails(self):
        address = cache_address()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path, _, _ = cache_fixture(root, address)
            other = "other" + chr(64) + "realfirm.com"
            text = "contact: " + other + "\n"
            name = path.relative_to(root).as_posix()
            self.assertEqual(
                email_violations(
                    name, text,
                    cache_allowlist=load_cache_allowlist(root / "allow.txt"),
                    cache_sums=load_cache_sums(path.parent.parent / "SHA256SUMS"),
                    blob_sha=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                ),
                ["email in " + name],
            )

    def test_cache_allowlist_no_patterns(self):
        address = cache_address()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path, text, digest = cache_fixture(root, address)
            domain = address.partition(chr(64))[2]
            patterns = root / "patterns.txt"
            patterns.write_text("*" + chr(64) + domain + "\n" + domain + "\n", encoding="utf-8")
            name = path.relative_to(root).as_posix()
            self.assertEqual(
                email_violations(
                    name, text,
                    cache_allowlist=load_cache_allowlist(patterns),
                    cache_sums=load_cache_sums(path.parent.parent / "SHA256SUMS"),
                    blob_sha=digest,
                ),
                ["email in " + name],
            )


class RepoCleanTest(unittest.TestCase):
    def test_repo_clean_current(self):
        self.assertEqual(scan_repo(ROOT), [])

    def test_control_denylisted_blobs_fail(self):
        with tempfile.TemporaryDirectory() as td:
            clone = Path(td) / "clone"
            subprocess.run(
                ["git", "clone", "--quiet", str(ROOT), str(clone)], check=True, capture_output=True
            )
            git(clone, "config", "user.email", addr("probe", "valid.example"))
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
        text = " ".join((
            addr("a", "example.com"), addr("b", "example.org"),
            addr("c", "example.net"), addr("d", "foo.invalid"),
            addr("e", "foo.test"), addr("canary", "validtest.org"),
        ))
        self.assertEqual(email_violations("tests/fixtures/probe.py", text), [])

    def test_email_real_address_flagged(self):
        address = addr("you", "testcompany.com")
        for name in ("src/probe.py", "tests/probe.py"):
            with self.subTest(name=name):
                self.assertTrue(email_violations(name, address))

    def test_email_canary_outside_tests_flagged(self):
        address = addr("canary", "validtest.org")
        self.assertTrue(email_violations("src/probe.py", address))
        self.assertEqual(email_violations("tests/probe.py", address), [])

    def test_control_extra_denylist_fails(self):
        needle = (ROOT / "tests" / "fixtures" / "denylist_sample.txt").read_text(
            encoding="utf-8"
        ).strip()
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            git(repo, "init")
            git(repo, "config", "user.email", addr("probe", "valid.example"))
            git(repo, "config", "user.name", "Probe")
            (repo / "note.txt").write_text("nothing here\n", encoding="utf-8")
            (repo / "leak.txt").write_text("value = " + needle + "\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-m", "probe extra denylist")
            violations = scan_repo(repo, ROOT / "tests" / "fixtures" / "denylist_sample.txt")
            self.assertTrue(any("denylist hit: line 1 in leak.txt" in v for v in violations))

    def test_email_allowlist(self):
        allowed = [
            line.strip()
            for line in ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertTrue(allowed)
        address = allowed[0]
        self.assertEqual(email_violations("tests/probe.py", address), [])
        self.assertTrue(email_violations("skills/credit-review/tools/probe.py", address))
        self.assertTrue(email_violations("src/probe.py", addr("a", "sub.example.com")))
        self.assertEqual(email_violations("src/probe.py", addr("a", "example.com")), [])

    def test_needles_schema(self):
        obj = json.loads((ROOT / "tests" / "fixtures" / "needles.json").read_text(
            encoding="utf-8"
        ))
        self.assertEqual(len(obj), 5)
        self.assertEqual(
            set(obj), {"names", "tickers", "ciks", "accessions", "patterns"}
        )

    def test_no_hardcoded_exemptions(self):
        source = (ROOT / "tests" / "test_repo_clean.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        self.assertNotIn("INSTALL" + "_EXAMPLE", source)

    def test_denylist_hit_output(self):
        denylist = ROOT / "tests" / "fixtures" / "denylist_sample.txt"
        needle = denylist.read_text(encoding="utf-8").strip()
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            git(repo, "init")
            git(repo, "config", "user.email", addr("probe", "valid.example"))
            git(repo, "config", "user.name", "Probe")
            git(repo, "checkout", "-b", "deny-output")
            (repo / "leak.txt").write_text("value = " + needle + "\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-m", "probe deny output")
            env = dict(os.environ, CR_DENYLIST=str(denylist))
            proc = subprocess.run(
                [sys.executable, str(ROOT / "tests" / "test_repo_clean.py"), str(repo)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("denylist hit: line 1 in", proc.stdout)
            self.assertNotIn(needle, proc.stdout + proc.stderr)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    repo = Path(argv[0]).resolve() if argv else ROOT
    violations = scan_repo(repo, os.environ.get("CR_DENYLIST"))
    for violation in violations:
        print(violation)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
