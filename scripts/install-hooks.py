#!/usr/bin/env python3
"""Registers the harness guards in every installed agent CLI (idempotent).

  install-hooks.py [--only claude,codex,agy,opencode,pi] [--home DIR] [--dry-run]

JSON configs are merged, never replaced, and a one-time .spec-harness.bak copy is kept.
CLIs whose config directory does not exist are skipped.
"""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
EVENTS = {"pre": "PreToolUse", "post": "PostToolUse", "stop": "Stop"}
GUARDS = {"pre": "pre-tool-guard.sh", "post": "post-edit-guard.sh", "stop": "stop-verify-gate.sh"}
TIMEOUTS = {"pre": 10, "post": 10, "stop": 600}


def handler(cli, event):
    command = f"python3 {shlex.quote(str(HOOKS / 'adapter.py'))} {cli} {event}"
    return {"type": "command", "command": command, "timeout": TIMEOUTS[event]}


def session_start_handler():
    command = f"bash {shlex.quote(str(HOOKS / 'session-start.sh'))}"
    return {"type": "command", "command": command, "timeout": 10}


def merge_groups(config, cli, matchers):
    """Claude Code / Codex layout: hooks.<Event>[] = {matcher, hooks: [handler]}."""
    hooks = config.setdefault("hooks", {})
    for event, name in EVENTS.items():
        groups = hooks.setdefault(name, [])
        commands = [h.get("command", "") for g in groups for h in g.get("hooks", [])]
        # Already there: our adapter, or the guard script wired directly by hand
        if any(GUARDS[event] in c or ("adapter.py" in c and c.endswith(f" {cli} {event}")) for c in commands):
            continue
        group = {"hooks": [handler(cli, event)]}
        if event in matchers:
            group["matcher"] = matchers[event]
        groups.append(group)
    ss_groups = hooks.setdefault("SessionStart", [])
    ss_cmds = [h.get("command", "") for g in ss_groups for h in g.get("hooks", [])]
    if not any("session-start.sh" in c for c in ss_cmds):
        ss_groups.append({"matcher": "startup|resume|clear|compact", "hooks": [session_start_handler()]})


def merge_claude(config):
    merge_groups(config, "claude", {"pre": "Bash|Read|Edit|Write|NotebookEdit", "post": "Edit|Write"})


def merge_codex(config):
    merge_groups(config, "codex", {"pre": "^(Bash|apply_patch)$", "post": "^apply_patch$"})


def merge_agy(config):
    config["spec-harness-kit"] = {
        "PreToolUse": [{"matcher": "*", "hooks": [handler("agy", "pre")]}],
        "PostToolUse": [{"matcher": "*", "hooks": [handler("agy", "post")]}],
        "Stop": [handler("agy", "stop")],
    }


JSON_TARGETS = {
    "claude": (".claude", "settings.json", merge_claude),
    "codex": (".codex", "hooks.json", merge_codex),
    "agy": (".gemini/config", "hooks.json", merge_agy),
}
PLUGIN_TARGETS = {
    "opencode": (".config/opencode", "plugins/spec-harness.js", "opencode.js"),
    "pi": (".pi/agent", "extensions/spec-harness.ts", "pi.ts"),
    "omp": (".omp/agent", "extensions/spec-harness.ts", "pi.ts"),
}


def install_json(path, merge, dry_run):
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    config = json.loads(text) if text.strip() else {}
    before = json.dumps(config)
    merge(config)
    if json.dumps(config) == before:
        return "already registered"
    if dry_run:
        return "would register"
    if text:
        backup = path.with_name(path.name + ".spec-harness.bak")
        if not backup.exists():
            shutil.copy2(path, backup)
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return "registered"


def install_plugin(path, source, dry_run):
    if path.is_symlink() and path.resolve() == source:
        return "already linked"
    if path.exists() and not path.is_symlink():
        raise ValueError("a regular file is already there; not replacing it")
    if dry_run:
        return "would link"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.symlink_to(source)
    return "linked"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="comma-separated CLIs")
    parser.add_argument("--home", default=os.path.expanduser("~"), type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    known = [*JSON_TARGETS, *PLUGIN_TARGETS]
    selected = args.only.split(",") if args.only else known
    unknown = set(selected) - set(known)
    if unknown:
        parser.error(f"unknown CLI: {', '.join(sorted(unknown))} (known: {', '.join(known)})")

    failed = False
    for cli in selected:
        base, name, spec = JSON_TARGETS.get(cli) or PLUGIN_TARGETS[cli]
        if not (args.home / base).is_dir():
            print(f"  {cli}: skipped ({args.home / base} not found)")
            continue
        path = args.home / base / name
        try:
            if cli in JSON_TARGETS:
                status = install_json(path, spec, args.dry_run)
            else:
                status = install_plugin(path, HOOKS / "adapters" / spec, args.dry_run)
        except (OSError, ValueError, AttributeError, TypeError) as error:
            print(f"  {cli}: FAILED, {path} left unchanged: {error}", file=sys.stderr)
            failed = True
            continue
        print(f"  {cli}: {status} ({path})")
        if cli == "codex" and status == "registered":
            print("         Codex skips new hooks until you trust them: open Codex and run /hooks")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
