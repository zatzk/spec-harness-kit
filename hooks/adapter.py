#!/usr/bin/env python3
"""Runs the harness guards for any agent CLI: adapter.py <cli> <pre|post|stop>

Policy lives in the *.sh guards. This file only translates each CLI's hook payload into
their input, and their exit code (0 allow, 2 block, 3 hand over) into that CLI's reply.

  claude, codex  exit 2 + stderr blocks; a hand-over is a {"systemMessage"} on stdout
  agy            JSON decisions on stdout (a non-zero exit would fail open)
  generic        raw exit codes 0/2/3 + stderr; used by the Pi and OpenCode plugins, and
                 the contract to target for a CLI not listed here. Send
                 {"session_id", "cwd", "agent_type", "tool_name", "tool_input": {...}} on stdin
                 (agent_type is optional: the name of the calling agent, if the CLI knows it).
"""

import json
import os
import re
import subprocess
import sys

HOOKS_DIR = os.path.dirname(os.path.realpath(__file__))
GUARDS = {"pre": "pre-tool-guard.sh", "post": "post-edit-guard.sh", "stop": "stop-verify-gate.sh"}
CLIS = ("claude", "codex", "agy", "generic")

# Argument names differ per CLI and change between versions (filePath, file_path, TargetFile,
# Path...), so they are compared lowercased and without underscores.
PATH_KEYS = ("filepath", "targetfile", "absolutepath", "notebookpath", "path", "file")
COMMAND_KEYS = ("command", "commandline", "cmd")
CWD_KEYS = ("cwd", "workdir")
READONLY_TOOLS = {"read", "view_file", "read_file", "glob", "grep", "grep_search", "find",
                  "find_file", "ls", "list", "list_dir", "search_directory"}
PATCH_FILE = re.compile(r"^\*\*\* (?:(?:Update|Delete|Add) File|Move to): (.+?)\s*$", re.M)


def first_text(args, keys):
    names = {str(name).replace("_", "").lower(): value for name, value in args.items()}
    for key in keys:
        value = names.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def normalize(payload):
    """Return (common fields, tool name, command, file paths, command working directory)."""
    call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    args = payload.get("tool_input") or call.get("args") or {}
    args = args if isinstance(args, dict) else {"command": args} if isinstance(args, str) else {}
    tool = str(payload.get("tool_name") or call.get("name") or "")
    cwd = payload.get("cwd") or (payload.get("workspacePaths") or [""])[0] or os.getcwd()
    common = {"session_id": str(payload.get("session_id") or payload.get("conversationId") or ""), "cwd": cwd,
              "agent_type": str(payload.get("agent_type") or "")}

    command = first_text(args, COMMAND_KEYS)
    paths = [first_text(args, PATH_KEYS)]
    for value in args.values():
        if isinstance(value, str) and "*** Begin Patch" in value:
            paths += PATCH_FILE.findall(value)
            if value == command and tool.lower() == "apply_patch":
                command = ""  # patch text, not a shell command
    call_cwd = os.path.join(cwd, first_text(args, CWD_KEYS))
    paths = [os.path.normpath(os.path.join(call_cwd, os.path.expanduser(p))) for p in dict.fromkeys(paths) if p]
    return common, tool, command, paths, call_cwd


def run_guard(event, data, cwd):
    res = subprocess.run(
        ["bash", os.path.join(HOOKS_DIR, GUARDS[event])],
        input=json.dumps(data), capture_output=True, text=True,
        cwd=cwd if os.path.isdir(cwd) else None,
    )
    return res.returncode, res.stderr.strip()


def evaluate(event, payload):
    common, tool, command, paths, call_cwd = normalize(payload)
    cwd = common["cwd"]
    if event == "stop":
        # Antigravity also fires Stop on cancel/error; never push the agent on after those.
        if payload.get("terminationReason", "NO_TOOL_CALL") != "NO_TOOL_CALL":
            return 0, ""
        return run_guard("stop", common, cwd)

    if event == "post" and (tool.lower() in READONLY_TOOLS or payload.get("error")):
        return 0, ""
    inputs = [{"file_path": p} for p in paths]
    if event == "pre" and command:
        inputs.append({"command": command})
    messages = []
    for tool_input in inputs:
        data = {**common, "tool_name": tool, "tool_input": tool_input}
        if "command" in tool_input:
            data["cwd"] = call_cwd
        code, message = run_guard(event, data, cwd)
        if code == 2:
            messages.append(message)
        elif code != 0:
            print(f"spec-harness {event} guard failed (exit {code}): {message}", file=sys.stderr)
    return (2, "\n".join(messages)) if messages else (0, "")


def reply(cli, event, code, message):
    if cli == "agy":
        out = {}
        if code == 2:
            out = {"pre": {"decision": "deny", "reason": message},
                   "post": {"overwriteResult": message},
                   "stop": {"decision": "continue", "reason": message}}[event]
        elif code == 3:
            print(message, file=sys.stderr)
        # {} keeps Antigravity's normal permission prompts; "allow" could skip them.
        print(json.dumps(out))
        return 0
    if code == 3 and cli in ("claude", "codex"):
        print(json.dumps({"systemMessage": message}))
        return 0
    if message:
        print(message, file=sys.stderr)
    return code


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in CLIS or sys.argv[2] not in GUARDS:
        print(f"usage: adapter.py <{'|'.join(CLIS)}> <{'|'.join(GUARDS)}>", file=sys.stderr)
        return 1
    cli, event = sys.argv[1:]
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    code, message = evaluate(event, payload if isinstance(payload, dict) else {})
    return reply(cli, event, code, message)


if __name__ == "__main__":
    sys.exit(main())
