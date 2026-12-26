#!/usr/bin/env python3
"""Blocks git hook-bypass flags (--no-verify, commit -n, -c core.hooksPath=...).

Reads a hook payload on stdin ({"tool_input": {"command"}}).
Exit 0 = allow, exit 2 = block (reason on stderr).
"""

import json
import os
import re
import shlex
import sys

SHELLS = {"bash", "sh", "zsh", "dash"}
WRAPPERS = {"sudo", "env", "command", "nohup", "time", "xargs", "exec"}
GLOBAL_VALUE_OPTS = {
    "-C", "-c", "--config-env", "--git-dir", "--work-tree", "--namespace",
    "--super-prefix", "--exec-path",
}
SUBCMD_VALUE_OPTS = {
    "-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c",
    "--reedit-message", "--author", "--date", "-t", "--template", "-u",
    "--untracked-files", "-S", "--gpg-sign", "-o", "--output", "-b", "-B",
}
HOOK_REDIRECT_RE = re.compile(r"^(?:core\.hookspath|include\.path|includeif\..*\.path)$")


def is_hook_redirect_key(key: str) -> bool:
    return bool(HOOK_REDIRECT_RE.match(key.strip().lower()))


def tokenize(command: str):
    lexer = shlex.shlex(command.replace("\\\n", " ").replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def iter_segments(command: str, depth: int = 0):
    try:
        tokens = tokenize(command) + [";"]
    except ValueError:
        return
    segment = []
    for tok in tokens:
        if tok and set(tok) <= set(";|&()"):
            if segment:
                yield from expand_segment(segment, depth)
                segment = []
        else:
            segment.append(tok)


def expand_segment(words, depth: int):
    words = list(words)
    while words and (re.match(r"^\w+=", words[0]) or os.path.basename(words[0]) in WRAPPERS):
        words.pop(0)
    if not words:
        return
    verb = os.path.basename(words[0])
    if verb in SHELLS and depth < 2:
        for flag, script in zip(words[1:], words[2:]):
            if re.match(r"^-\w*c$", flag):
                yield from iter_segments(script, depth + 1)
                return
    yield words


def check_git_words(words):
    if os.path.basename(words[0]) != "git":
        return None
    args = words[1:]
    i = 0
    subcmd = None
    # Parse global git options before the subcommand
    while i < len(args):
        tok = args[i]
        if tok == "--":
            i += 1
            break
        if tok in ("-c", "--config-env"):
            if i + 1 < len(args):
                key = args[i + 1].split("=", 1)[0]
                if is_hook_redirect_key(key):
                    return f"git {tok} {key}=..."
                i += 2
                continue
        if tok.startswith("-c") and len(tok) > 2:
            key = tok[2:].split("=", 1)[0]
            if is_hook_redirect_key(key):
                return f"git -c {key}=..."
            i += 1
            continue
        if tok.startswith("--config-env="):
            key = tok.split("=", 1)[1].split("=", 1)[0]
            if is_hook_redirect_key(key):
                return f"git --config-env={key}=..."
            i += 1
            continue
        if tok in GLOBAL_VALUE_OPTS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        subcmd = tok
        i += 1
        break

    # Scan subcommand flags
    while i < len(args):
        tok = args[i]
        if tok == "--":
            break
        if tok == "--no-verify":
            return "git --no-verify"
        if tok in SUBCMD_VALUE_OPTS:
            i += 2
            continue
        if tok.startswith("--") and "=" in tok:
            i += 1
            continue
        if subcmd == "commit" and tok.startswith("-") and not tok.startswith("--"):
            for ch in tok[1:]:
                if ch == "n":
                    return "git commit -n"
                if ch in ("m", "F", "C", "c", "t", "u", "S"):
                    # Remainder of this token (or next arg) is the option's value
                    if tok.index(ch) == len(tok) - 1:
                        i += 1
                    break
        i += 1
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return 0

    for words in iter_segments(command):
        hit = check_git_words(words)
        if hit:
            print(
                f"BLOCKED: '{hit}' bypasses git hooks. Run git hooks normally instead of skipping them.",
                file=sys.stderr,
            )
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
