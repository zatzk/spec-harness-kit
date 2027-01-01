#!/usr/bin/env python3
"""Blocks agents from modifying committed spec tests and quality-gate configs.

Reads a hook payload on stdin ({"cwd", "tool_name", "tool_input": {"file_path" | "command"}}).
Exit 0 = allow, exit 2 = block (reason on stderr). CLI- and model-agnostic.

Protection starts when a file is committed (present in HEAD): agents may create and iterate
on new tests/configs, but not weaken them afterwards. Outside git, any existing file counts.

Project overrides: `.spec-harness/protected-paths` at the repo root, one glob per line
(`!glob` exempts, `#` comments). Human override: launch the CLI with SPEC_ALLOW_PROTECTED_EDITS=1.

Shell commands are parsed best-effort (rm, mv, cp, tee, sed -i, redirects...). A script that
opens a file itself (e.g. `python -c "open(...)"`) is not detected.
"""

import fnmatch
import glob
import json
import os
import re
import shlex
import subprocess
import sys

OVERRIDE_FILE = ".spec-harness/protected-paths"

SPEC_TEST_PATTERNS = [
    "tests/acceptance/*",
    "tests/contracts/*",
    "tests/properties/*",
]
GATE_PATTERNS = [
    OVERRIDE_FILE,
    "quality_thresholds.*",
    "scripts/quality-gate.*",
    ".dependency-cruiser.*",
    "stryker.conf*",
    ".jscpd.json",
    "scripts/security-scan.*",
    ".gitleaks.toml",
    ".gitleaksignore",
    ".semgrepignore",
    ".semgrep.y*ml",
    ".semgrep/*",
    ".eslintrc",
    ".eslintrc.*",
    "eslint.config.*",
    ".eslintignore",
    ".prettierrc",
    ".prettierrc.*",
    "prettier.config.*",
    ".prettierignore",
    "biome.json",
    "biome.jsonc",
    ".biome.json",
    ".biome.jsonc",
    ".ruff.toml",
    "ruff.toml",
    ".stylelintrc",
    ".stylelintrc.*",
    "stylelint.config.*",
    ".stylelintignore",
    ".shellcheckrc",
    ".markdownlint*",
]

READONLY_TOOLS = {
    "read", "view_file", "read_file", "glob", "grep", "grep_search", "find", "find_file",
    "ls", "list", "list_dir", "search_directory", "codebase_search",
}
SHELLS = {"bash", "sh", "zsh", "dash"}
WRAPPERS = {"sudo", "env", "command", "nohup", "time", "xargs", "exec"}
WRITES_ALL_ARGS = {"rm", "unlink", "shred", "truncate", "tee", "mv", "rmdir"}
WRITES_LAST_ARG = {"cp", "install", "ln", "rsync"}
INPLACE_EDITORS = {"sed", "gsed", "perl", "ruby"}


def git(cwd, *args):
    try:
        res = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 else None


def existing_parent(path):
    parent = os.path.dirname(path)
    while parent and not os.path.isdir(parent) and parent != os.path.dirname(parent):
        parent = os.path.dirname(parent)
    return parent or "/"


def matches(path, pattern):
    pattern = pattern.lstrip("/")
    return fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, "*/" + pattern)


class Policy:
    def __init__(self):
        self.roots = {}

    def patterns(self, root):
        if root not in self.roots:
            block, allow = list(GATE_PATTERNS), []
            if os.environ.get("SPEC_AGENT_ROLE") != "spec-test-author":
                block += SPEC_TEST_PATTERNS
            # Read the committed copy, so editing the working copy cannot lift protection.
            text = git(root, "show", "HEAD:" + OVERRIDE_FILE) if root else None
            for line in (text or "").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                (allow if line.startswith("!") else block).append(line.lstrip("!"))
            self.roots[root] = (block, allow)
        return self.roots[root]

    def listed(self, root, rel):
        block, allow = self.patterns(root)
        return any(matches(rel, p) for p in block) and not any(matches(rel, p) for p in allow)

    def violation(self, path):
        """Return the protected file that writing/removing `path` would affect, or None."""
        path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        is_dir = os.path.isdir(path) and not os.path.islink(path)
        if is_dir and os.path.exists(os.path.join(path, ".git")):
            return None  # removing a whole clone/worktree is cleanup, not gate tampering
        top = git(existing_parent(path), "rev-parse", "--show-toplevel")
        if not top:
            return path if os.path.isfile(path) and self.listed(None, path) else None
        root = os.path.realpath(top.strip())
        rel = os.path.relpath(path, root)
        if is_dir:
            names = git(root, "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", rel) or ""
            return next((n for n in names.split("\0") if n and self.listed(root, n)), None)
        if self.listed(root, rel) and git(root, "cat-file", "-e", "HEAD:" + rel) is not None:
            return rel
        return None


def tokenize(command):
    lexer = shlex.shlex(command.replace("\\\n", " ").replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # unbalanced quotes, usually heredoc bodies
        return re.findall(r"[;|&()<>]+|[^\s;|&()<>'\"]+", command.replace("\n", " ; "))


def shell_targets(command, cwd, depth=0):
    """Yield absolute paths the command appears to write, move or delete."""
    segment = []
    tokens = tokenize(command) + [";"]
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok and set(tok) <= set(";|&()<>"):
            if ">" in tok:
                if i + 1 < len(tokens):
                    yield from expand(tokens[i + 1], cwd)
                i += 2
                continue
            if "<" in tok:
                i += 2
                continue
            if segment:
                yield from segment_targets(segment, cwd, depth)
                if segment[0] == "cd" and len(segment) > 1:
                    cwd = os.path.join(cwd, os.path.expanduser(segment[1]))
            segment = []
        else:
            segment.append(tok)
        i += 1


def expand(arg, cwd):
    full = os.path.normpath(os.path.join(cwd, os.path.expanduser(arg)))
    return glob.glob(full) or [full]


def segment_targets(words, cwd, depth):
    words = list(words)
    while words and (re.match(r"^\w+=", words[0]) or os.path.basename(words[0]) in WRAPPERS):
        words.pop(0)
    if not words:
        return
    verb, args = os.path.basename(words[0]), words[1:]

    if verb in SHELLS and depth < 3:
        for flag, script in zip(args, args[1:]):
            if re.match(r"^-\w*c$", flag):
                yield from shell_targets(script, cwd, depth + 1)
                return
    if verb == "git":
        while len(args) > 1 and args[0] in ("-C", "-c"):
            if args[0] == "-C":
                cwd = os.path.join(cwd, args[1])
            args = args[2:]
        if not args or args[0] not in ("rm", "mv"):
            return
        verb, args = args[0], args[1:]

    operands = [a for a in args if not a.startswith("-")]
    hits = []
    if verb in WRITES_ALL_ARGS:
        hits = operands
    elif verb in WRITES_LAST_ARG and len(operands) > 1:
        dest = operands[-1]
        hits = [dest]
        if os.path.isdir(os.path.join(cwd, dest)):
            hits = [os.path.join(dest, os.path.basename(src.rstrip("/"))) for src in operands[:-1]]
    elif verb in INPLACE_EDITORS and any(re.match(r"^(-[a-zA-Z0-9]*i|--in-place)", a) for a in args):
        hits = operands
    elif verb == "dd":
        hits = [a[3:] for a in args if a.startswith("of=")]
    elif verb == "find" and ("-delete" in args or "rm" in args):
        hits = operands[:1]
    for hit in hits:
        yield from expand(hit, cwd)


def check_diff(cwd):
    """Guard the result: block if any committed protected file was modified or deleted."""
    if os.environ.get("SPEC_ALLOW_PROTECTED_EDITS") == "1":
        return 0
    top = git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return 0
    root = os.path.realpath(top.strip())
    if git(root, "rev-parse", "--verify", "-q", "HEAD") is None:
        return 0
    changed = git(root, "diff", "--name-only", "-z", "HEAD") or ""
    policy = Policy()
    hits = [
        rel for rel in changed.split("\0")
        if rel and policy.listed(root, rel) and git(root, "cat-file", "-e", "HEAD:" + rel) is not None
    ]
    if hits:
        print(
            f"BLOCKED (guard-the-result): committed protected file(s) modified: {', '.join(hits)}. "
            "Restore them with 'git checkout HEAD -- <file>' instead of weakening tests or gates.",
            file=sys.stderr,
        )
        return 2
    return 0


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--check-diff":
        return check_diff(sys.argv[2] if len(sys.argv) > 2 else os.getcwd())
    if os.environ.get("SPEC_ALLOW_PROTECTED_EDITS") == "1":
        return 0
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    cwd = payload.get("cwd") or os.getcwd()

    targets = []
    if str(payload.get("tool_name") or "").lower() not in READONLY_TOOLS:
        path = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("notebook_path")
        if isinstance(path, str) and path:
            targets.append(os.path.normpath(os.path.join(cwd, os.path.expanduser(path))))
    command = tool_input.get("command")
    if isinstance(command, str) and command:
        targets.extend(shell_targets(command, cwd))

    policy = Policy()
    for target in targets:
        hit = policy.violation(target)
        if hit:
            print(
                f"BLOCKED: '{hit}' is a committed spec test or quality-gate config, so agents cannot change it. "
                "Fix the implementation instead. If the test or gate itself is wrong, stop and explain why "
                "to the user, who can edit it or relaunch with SPEC_ALLOW_PROTECTED_EDITS=1.",
                file=sys.stderr,
            )
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
