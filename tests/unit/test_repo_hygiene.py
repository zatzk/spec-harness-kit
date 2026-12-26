#!/usr/bin/env python3
"""Offline hygiene tests: invisible/bidi Unicode and leaked personal paths."""

import os
from pathlib import Path
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "plugs", "__pycache__", "node_modules", ".pytest_cache"}
TEXT_EXTS = {".md", ".py", ".sh", ".js", ".ts", ".cjs", ".mjs", ".yaml", ".yml", ".json"}
PLACEHOLDER_USERS = {
    "user", "username", "me", "example", "you", "yourname",
    "yourusername", "your-username", "dev", "runner",
}
PERSONAL_PATH_RE = re.compile(
    r"(?:/(?:home|Users)/([a-zA-Z][a-zA-Z0-9._-]*)|[A-Za-z]:\\Users\\([a-zA-Z][a-zA-Z0-9._-]*))"
)


def iter_repo_text_files():
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() in TEXT_EXTS:
                yield p


class TestRepoHygiene(unittest.TestCase):

    def test_no_invisible_or_bidi_unicode(self):
        findings = []
        for path in iter_repo_text_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                for col, ch in enumerate(line, 1):
                    cp = ord(ch)
                    if (
                        (0x200B <= cp <= 0x200D)
                        or cp == 0x2060
                        or (0x202A <= cp <= 0x202E)
                        or (0x2066 <= cp <= 0x2069)
                        or (cp == 0xFEFF and not (lineno == 1 and col == 1))
                    ):
                        rel = path.relative_to(REPO_ROOT)
                        findings.append(f"{rel}:{lineno}:{col}: U+{cp:04X}")
        self.assertEqual(findings, [], f"Dangerous invisible/bidi Unicode found:\n" + "\n".join(findings[:20]))

    def test_no_personal_absolute_paths(self):
        findings = []
        for path in iter_repo_text_files():
            rel = path.relative_to(REPO_ROOT)
            if rel.parts and rel.parts[0] == "tests":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                for match in PERSONAL_PATH_RE.finditer(line):
                    user = (match.group(1) or match.group(2)).lower()
                    if user not in PLACEHOLDER_USERS:
                        findings.append(f"{rel}:{lineno}: {match.group(0)}")
        self.assertEqual(findings, [], f"Leaked personal absolute paths found:\n" + "\n".join(findings[:20]))


if __name__ == "__main__":
    unittest.main()
