#!/usr/bin/env python3
"""Offline unit tests for ostack-derived scripts: tests-fail-on-main, check-quotes.mjs, gaps.mjs."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "scripts"


class TestOstackScripts(unittest.TestCase):
    def test_tests_fail_on_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(os.path.realpath(tmp)) / "repo"
            repo.mkdir()
            git = lambda *a: subprocess.run(
                ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                check=True, capture_output=True, text=True,
            )
            git("init", "-q", "-b", "main")
            (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (repo / "test_calc.py").write_text(
                "import unittest\nfrom calc import add\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self): self.assertEqual(1, 1)\n"
                "if __name__ == '__main__': unittest.main()\n",
                encoding="utf-8",
            )
            git("add", "-A")
            git("commit", "-qm", "init")
            git("checkout", "-qb", "fix")

            # Fix bug + add regression test -> should exit 0 (fails on main, passes on fix)
            (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (repo / "test_calc.py").write_text(
                "import unittest\nfrom calc import add\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self): self.assertEqual(add(2, 3), 5)\n"
                "if __name__ == '__main__': unittest.main()\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                ["bash", str(SCRIPTS / "tests-fail-on-main"), "--", "python3", "-m", "unittest", "test_calc.py"],
                cwd=repo, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            # Tautological test that passes on main too -> exit 1
            (repo / "test_calc.py").write_text(
                "import unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_taut(self): self.assertEqual(2 + 3, 5)\n"
                "if __name__ == '__main__': unittest.main()\n",
                encoding="utf-8",
            )
            res_taut = subprocess.run(
                ["bash", str(SCRIPTS / "tests-fail-on-main"), "--", "python3", "-m", "unittest", "test_calc.py"],
                cwd=repo, capture_output=True, text=True,
            )
            self.assertEqual(res_taut.returncode, 1, res_taut.stdout + res_taut.stderr)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_check_quotes_mjs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src/a.ts").write_text("export const x = 1;\nexport const y = 2;\n", encoding="utf-8")
            (root / "src/b.ts").write_text("export const z = 3;\n", encoding="utf-8")
            (root / "files.txt").write_text("src/a.ts\nsrc/b.ts\n", encoding="utf-8")
            (root / "good.md").write_text("> src/a.ts:1 | export const x = 1;\nclean: src/b.ts\n", encoding="utf-8")
            (root / "bad.md").write_text("> src/a.ts:1 | export const NOPE = 99;\n", encoding="utf-8")

            r_ok = subprocess.run(
                ["node", str(SCRIPTS / "check-quotes.mjs"), "--repo", str(root), "--files", str(root / "files.txt"), str(root / "good.md")],
                capture_output=True, text=True,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)

            r_bad = subprocess.run(
                ["node", str(SCRIPTS / "check-quotes.mjs"), "--repo", str(root), "--files", str(root / "files.txt"), str(root / "bad.md")],
                capture_output=True, text=True,
            )
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn("BAD QUOTE", r_bad.stdout)
            self.assertIn("NOT COVERED src/b.ts", r_bad.stdout)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_gaps_mjs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "logic.py"
            src.write_text("def is_adult(age):\n    if age >= 18:\n        return True\n    return False\n", encoding="utf-8")
            test = root / "test_logic.py"
            # Weak test: only checks age=20, misses boundary 18 (>= vs >)
            test.write_text(
                "import unittest\nfrom logic import is_adult\n"
                "class T(unittest.TestCase):\n"
                "    def test_adult(self):\n"
                "        self.assertTrue(is_adult(20))\n"
                "        self.assertFalse(is_adult(10))\n"
                "if __name__ == '__main__': unittest.main()\n",
                encoding="utf-8",
            )
            r_gap = subprocess.run(
                ["node", str(SCRIPTS / "gaps.mjs"), "--test", "python3 -m unittest test_logic.py", str(src)],
                cwd=root, capture_output=True, text=True,
            )
            self.assertEqual(r_gap.returncode, 1, r_gap.stdout + r_gap.stderr)
            # File must be restored cleanly
            self.assertIn("if age >= 18:", src.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
