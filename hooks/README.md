# Deterministic guards

The same policy for every agent CLI and model. Nothing here depends on the model following a prompt.

| Guard | Event | What it does |
| :--- | :--- | :--- |
| `pre-tool-guard.sh` | before a tool | Blocks `.env` access, destructive git and unauthorized pushes; calls `protected_paths.py` |
| `protected_paths.py` | before a tool | Makes **committed** spec tests and quality-gate configs read-only for agents |
| `post-edit-guard.sh` | after an edit | Reports secret fallbacks, `any`, empty catches and similar; marks the workspace dirty |
| `stop-verify-gate.sh` | agent finishes | Runs the verify command; after 3 consecutive failures, hands over to the human |

## Install

`scripts/install.sh` does this for you, or run it alone:

```bash
python3 scripts/install-hooks.py --dry-run      # preview
python3 scripts/install-hooks.py                # every installed CLI
python3 scripts/install-hooks.py --only codex,pi
```

| CLI | Registered in | Blocks with | Notes |
| :--- | :--- | :--- | :--- |
| Claude Code | `~/.claude/settings.json` | exit 2 | |
| Codex | `~/.codex/hooks.json` | exit 2 | Run `/hooks` once to trust them; untrusted hooks are skipped |
| Antigravity | `~/.gemini/config/hooks.json` | JSON decision | Its Stop hook cannot message the user, so the agent is told to report on its last attempt |
| OpenCode 1.x | `~/.config/opencode/plugins/` | plugin throws | V2 uses a different plugin API. `opencode run` exits at the first idle, so the stop gate only retries in the TUI and server |
| Pi | `~/.pi/agent/extensions/` | extension result | |

**Another CLI:** if it can run a command on these events, call `adapter.py generic <pre|post|stop>` with
`{"session_id", "cwd", "tool_name", "tool_input": {"file_path" | "command"}}` on stdin.
Exit 0 allows, 2 blocks (reason on stderr), 3 means stop and hand over.

## Settings

Set these in the environment that launches the CLI.

| Variable | Default | Effect |
| :--- | :--- | :--- |
| `SPEC_VERIFY_CMD` | unset | Turns the stop gate on with this command, e.g. `make check` |
| `SPEC_ENFORCE_STOP_GATE` | `0` | `1` turns the gate on and guesses the test command |
| `SPEC_STOP_MAX_FAILURES` | `3` | Consecutive failures per session before handing over |
| `SPEC_ALLOW_PROTECTED_EDITS` | `0` | `1` lets agents edit protected files in this session |

## Protected files

Built in: `tests/{acceptance,contracts,properties}/`, `quality_thresholds.*`, `scripts/quality-gate.*`,
`.dependency-cruiser.*`, `stryker.conf*`, `.gitleaks.toml`, `.semgrep.yml`, `.semgrep/`.

Protection starts at commit, so agents can create these files but not weaken them later. To change the list for
a project, commit `.spec-harness/protected-paths`:

```text
# one glob per line; ! exempts
eslint.config.*
!tests/contracts/generated/*
```

**Limits:** shell commands are parsed best-effort. A script that writes the file itself
(`python -c "open(...).write(...)"`) gets through, and so does an agent that edits the CLI's own hook config.
Treat this as a guard against shortcuts, not a sandbox, and keep CI as the final gate.
