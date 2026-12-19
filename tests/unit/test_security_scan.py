#!/usr/bin/env python3
"""Offline tests for skills/security-scan/scripts/security-scan.py, with fake scanners.

The fakes flag the words LEAK and VULN, honour .gitleaksignore, and fail when told to.
"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "skills/security-scan/scripts/security-scan.py"

FAKE_GITLEAKS = r'''
import json, os, pathlib, subprocess, sys
args = sys.argv[1:]
if os.environ.get("FAIL") == "gitleaks": sys.exit(1)
opt = lambda name: args[args.index(name) + 1]
ignored = pathlib.Path(opt("--gitleaks-ignore-path"), ".gitleaksignore")
ignored = ignored.read_text().split() if ignored.exists() else []
found = []
if args[0] == "dir":
    for p in pathlib.Path(".").rglob("*"):
        if p.is_file():
            for n, line in enumerate(p.read_text().splitlines(), 1):
                if "LEAK" in line and str(p) not in ignored:
                    found.append({"File": str(p), "StartLine": n, "RuleID": "fake"})
else:
    span = [a.split("=", 1)[1] for a in args if a.startswith("--log-opts=")]
    for c in subprocess.check_output(["git", "rev-list", *(span or ["HEAD"])], text=True).split():
        if "+LEAK" in subprocess.check_output(["git", "show", c], text=True):
            found.append({"File": "f", "StartLine": 1, "RuleID": "fake", "Commit": c})
pathlib.Path(opt("--report-path")).write_text(json.dumps(found))
sys.exit(int(opt("--exit-code")) if found else 0)
'''
FAKE_SEMGREP = r'''
import json, os, pathlib, sys, time
args = sys.argv[1:]
if os.environ.get("FAIL") == "semgrep": sys.exit(2)
if os.environ.get("FAIL") == "hang": time.sleep(30)
hits = [{"path": str(p), "start": {"line": n}, "check_id": "a.b.vuln", "extra": {"message": "bad"}}
        for p in pathlib.Path(".").rglob("*") if p.is_file()
        for n, line in enumerate(p.read_text().splitlines(), 1) if "VULN" in line]
if os.environ.get("FAIL") != "noreport":
    pathlib.Path(args[args.index("--output") + 1]).write_text(json.dumps({"results": hits}))
sys.exit(1 if hits else 0)
'''


class TestSecurityScan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.bin, self.repo = base / "bin", base / "repo"
        self.bin.mkdir()
        self.repo.mkdir()
        for name, code in (("gitleaks", FAKE_GITLEAKS), ("semgrep", FAKE_SEMGREP)):
            (self.bin / name).write_text(f"#!{sys.executable}\n{code}")
            (self.bin / name).chmod(0o755)
        self.git("init", "-q")
        self.write(".gitignore", "ignored/\n")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def scan(self, *args, path=None, **env):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, capture_output=True, text=True,
                              env={**os.environ, "PATH": path or f"{self.bin}:{os.environ['PATH']}", **env})

    def assertScan(self, code, *args, **env):
        res = self.scan(*args, **env)
        self.assertEqual(res.returncode, code, res.stdout + res.stderr)
        return res.stderr

    def test_clean_change_passes_and_ignored_files_are_skipped(self):
        self.write("a.py", "ok\n")
        self.write("ignored/a.py", "LEAK\n")
        self.assertScan(0)

    def test_untracked_staged_and_committed_problems_fail(self):
        for word in ("LEAK", "VULN"):
            self.write("dir with space/é.py", f"ok\n{word}\n")
            self.assertIn("dir with space/é.py:2", self.assertScan(1))
            self.git("add", "-A")
            self.assertScan(1)

    def test_secret_removed_in_a_later_commit_still_fails(self):
        self.write("a.py", "LEAK\n")
        self.commit()
        self.write("a.py", "ok\n")
        self.commit()
        self.assertIn("in commit", self.assertScan(1))

    def test_old_findings_only_fail_with_all(self):
        self.write("old.py", "VULN\n")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("new.py", "ok\n")
        self.assertScan(0)
        self.assertIn("old.py:1", self.assertScan(1, "--all"))

    def test_without_remote_everything_is_scanned(self):
        self.write("old.py", "VULN\n")
        self.commit()
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertIn("old.py:1", self.assertScan(1))

    def test_inline_exceptions_need_a_commit(self):
        self.write("a.py", "VULN  # nosemgrep\n")
        self.write("b.py", "# nosemgrep\nVULN\n")
        self.assertScan(1)
        self.commit()
        self.assertScan(0)
        self.write("a.py", "VULN other  # nosemgrep\n")  # changed code is not covered by the old exception
        self.assertScan(1)

    def test_ignore_files_need_a_commit(self):
        self.write("a.py", "ok\nLEAK\n")
        self.write(".gitleaksignore", "a.py\n")
        self.assertScan(1)
        self.git("add", ".gitleaksignore")
        self.git("commit", "-qm", "x")
        self.assertScan(0)

    def test_scanner_problems_fail_the_gate(self):
        self.write("a.py", "ok\n")
        self.assertIn("gitleaks could not complete", self.assertScan(1, FAIL="gitleaks"))
        self.assertIn("semgrep could not complete", self.assertScan(1, FAIL="semgrep"))
        self.assertIn("valid report", self.assertScan(1, FAIL="noreport"))
        self.assertIn("did not finish", self.assertScan(1, FAIL="hang", SECURITY_SCAN_TIMEOUT="1"))

    def test_missing_tool_fails_with_install_help(self):
        (self.bin / "semgrep").unlink()
        os.symlink(subprocess.check_output(["which", "git"], text=True).strip(), self.bin / "git")
        self.assertIn("uv tool install semgrep", self.assertScan(1, path=str(self.bin)))

    def test_repository_without_commits(self):
        fresh = self.repo.parent / "fresh"
        subprocess.run(["git", "init", "-q", str(fresh)], check=True)
        self.repo = fresh
        self.write("a.py", "LEAK\n")
        self.assertScan(1)


if __name__ == "__main__":
    unittest.main()
