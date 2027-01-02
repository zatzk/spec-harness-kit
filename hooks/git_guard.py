#!/usr/bin/env python3
"""Blocks git commands that skip hooks (--no-verify, commit -n, core.hooksPath, HUSKY=0...).

Reads a hook payload on stdin ({"tool_input": {"command"}}).
Exit 0 = allow, exit 2 = block (reason on stderr).

Shell commands are parsed best-effort. Git aliases, commands inside a quoted "$(...)" or backticks,
and scripts that run git themselves are not detected.
"""

import json
import os
import re
import shlex
import sys

SHELLS = {"bash", "sh", "zsh", "dash"}
WRAPPERS = {
    "sudo", "doas", "env", "command", "builtin", "nohup", "time", "xargs", "exec",
    "timeout", "nice", "ionice", "stdbuf", "setsid", "flock",
}
KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{"}
GLOBAL_VALUE_OPTS = {
    "-C", "-c", "--config-env", "--git-dir", "--work-tree", "--namespace",
    "--super-prefix", "--exec-path",
}
# Options whose value is the next word. Options with an optional value (-u, -S) only take an attached one.
LONG_VALUE_OPTS = {
    "--message", "--file", "--reuse-message", "--reedit-message", "--author", "--date", "--template",
}
SHORT_VALUE_OPTS = {"commit": "mFCct", "merge": "mFsX"}
SHORT_ATTACHED_OPTS = {"commit": "uSU", "merge": "S", "am": "SCp"}
SHORT_N_SKIPS_HOOKS = {"commit", "am"}
# Here --no-verify can only be a search term
READONLY_SUBCMDS = {"log", "show", "diff", "grep", "blame", "shortlog", "reflog", "rev-list"}
CONFIG_READS = {"get", "list", "-l", "--list", "--get", "--get-all", "--get-regexp", "--get-urlmatch"}

HOOK_REDIRECT_RE = re.compile(r"^(?:core\.hookspath|include\.path|includeif\..*\.path)$")
ASSIGNMENT_RE = re.compile(r"^\w+=")
SHELL_WORD_RE = re.compile(r"(?:^|[\s;|&(/])(?:ba|z|da)?sh(?=\s|$)")
HEREDOC_RE = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(?:.*?\n)??[ \t]*\2(?=\n|$)", re.S)


def is_hook_redirect_key(key: str) -> bool:
    return bool(HOOK_REDIRECT_RE.match(key.strip().lower()))


def drop_heredocs(command: str) -> str:
    """Remove heredoc bodies, which are data, unless a shell on the same line may run them."""
    def body_removed(match):
        line = command[command.rfind("\n", 0, match.start()) + 1:match.start()] + match[3]
        return match[0] if SHELL_WORD_RE.search(line) else match[3]
    return HEREDOC_RE.sub(body_removed, command)


def split_words(text: str):
    lexer = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def tokenize(command: str):
    command = drop_heredocs(command).replace("\\\n", " ")
    try:
        return split_words(command)
    except ValueError:  # unbalanced quotes, usually an apostrophe in a comment: keep the other lines exact
        tokens = []
        for line in command.split("\n"):
            try:
                tokens += split_words(line)
            except ValueError:
                tokens += re.findall(r"[;|&()<>]+|[^\s;|&()<>'\"]+", line)
            tokens.append(";")
        return tokens


def iter_segments(command: str, depth: int = 0, env=()):
    """Yield (assignments, words) for each simple command, without its redirections."""
    segment = []
    redirected = False
    for tok in tokenize(command) + [";"]:
        if tok and set(tok) <= set(";|&()<>"):
            if set(tok) & set("<>") and not set(tok) & set("()"):
                if segment and segment[-1].isdigit():
                    segment.pop()
                redirected = True
                continue
            redirected = False
            if segment:
                yield from expand_segment(segment, depth, env)
                segment = []
        elif redirected:
            redirected = False
        else:
            segment.append(tok)


def expand_segment(words, depth: int, env=()):
    start = 0
    while start < len(words) and (words[start] in KEYWORDS or ASSIGNMENT_RE.match(words[start])):
        start += 1
    env = [*env, *(w for w in words[:start] if ASSIGNMENT_RE.match(w))]
    words = words[start:]
    if not words:
        yield env, []
        return
    verb = os.path.basename(words[0])
    if verb == "export":
        yield [w for w in words[1:] if ASSIGNMENT_RE.match(w)], []
        return
    if verb in WRAPPERS:
        # Wrappers have options and operands of their own, so look for the command behind them
        for i, word in enumerate(words[1:], 1):
            if os.path.basename(word) in SHELLS | {"git"}:
                passed = [w for w in words[1:i] if ASSIGNMENT_RE.match(w)]
                yield from expand_segment(words[i:], depth, [*env, *passed])
        return
    if depth < 2:
        if verb == "eval":
            yield from iter_segments(" ".join(words[1:]), depth + 1, env)
            return
        if verb in SHELLS:
            for flag, script in zip(words[1:], words[2:]):
                if re.match(r"^-\w*c$", flag):
                    yield from iter_segments(script, depth + 1, env)
                    return
    yield env, words


def check_env(env, words):
    for assignment in env:
        name, value = assignment.split("=", 1)
        if re.match(r"^GIT_CONFIG_KEY_\d+$", name) and is_hook_redirect_key(value):
            return f"{name}={value}"
        if name == "GIT_CONFIG_PARAMETERS" and "core.hookspath" in value.lower():
            return f"{name}=..."
        # Without a command the assignment is there for a later one; for other commands it is harmless
        if assignment == "HUSKY=0" and (not words or os.path.basename(words[0]) == "git"):
            return assignment
    return None


def check_config_args(args):
    at = next((i for i, arg in enumerate(args) if is_hook_redirect_key(arg)), None)
    if at is None or CONFIG_READS & set(args):
        return None
    unsets = any(arg == "unset" or arg.startswith("--unset") for arg in args[:at])
    if unsets or any(not arg.startswith("-") for arg in args[at + 1:]):
        return f"git config {args[at]}"
    return None


def check_git_words(words):
    if not words or os.path.basename(words[0]) != "git":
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

    if subcmd == "config":
        return check_config_args(args[i:])
    if subcmd in READONLY_SUBCMDS:
        return None

    # Scan subcommand flags
    while i < len(args):
        tok = args[i]
        if tok == "--":
            break
        # Git accepts any unambiguous abbreviation of a long option
        if tok.startswith("--no-v") and "--no-verify".startswith(tok):
            return "git --no-verify"
        if tok in LONG_VALUE_OPTS:
            i += 2
            continue
        if tok.startswith("-") and not tok.startswith("--"):
            for pos, ch in enumerate(tok[1:], 1):
                if ch == "n" and subcmd in SHORT_N_SKIPS_HOOKS:
                    return f"git {subcmd} -n"
                if ch in SHORT_ATTACHED_OPTS.get(subcmd, ""):
                    break
                if ch in SHORT_VALUE_OPTS.get(subcmd, ""):
                    # Remainder of this token (or next arg) is the option's value
                    if pos == len(tok) - 1:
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

    for env, words in iter_segments(command):
        hit = check_env(env, words) or check_git_words(words)
        if hit:
            print(
                f"BLOCKED: '{hit}' bypasses git hooks. Run git hooks normally instead of skipping them; "
                "changing where they live is up to the user.",
                file=sys.stderr,
            )
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
