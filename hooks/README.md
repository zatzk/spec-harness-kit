# Deterministic guards

The same policy for every agent CLI and model. Nothing here depends on the model following a prompt.

| Guard | Event | What it does |
| :--- | :--- | :--- |
| `session-start.sh` | session start / compact | Prints local `spec-board` summary and unread events (no-op if uninitialized) |
| `pre-tool-guard.sh` | before a tool | Blocks `.env` access, destructive git, skipping git hooks (`--no-verify`, `HUSKY=0`, changing `core.hooksPath`), and unauthorized pushes; calls `git_guard.py` and `protected_paths.py` |
| `protected_paths.py` | before a tool / stop | Makes **committed** spec tests and quality-gate configs read-only (plus `--check-diff` at stop to guard the result against script bypasses) |
| `post-edit-guard.sh` | after an edit | Reports secret fallbacks, `any`, empty catches and similar with actionable `Fix:` hints, tracks edit-thrash (`SPEC_EDIT_THRASH_LIMIT`), and marks the workspace dirty |
| `stop-verify-gate.sh` | agent finishes | Runs `protected_paths.py --check-diff` and the verify command; after 3 consecutive failures, hands over to the human |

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
| oh-my-pi (`omp`) | `~/.omp/agent/extensions/` | extension result | Shares `adapters/pi.ts` |

**Another CLI:** if it can run a command on these events, call `adapter.py generic <pre|post|stop>` with
`{"session_id", "cwd", "agent_type", "tool_name", "tool_input": {"file_path" | "command"}}` on stdin.
Exit 0 allows, 2 blocks (reason on stderr), 3 means stop and hand over.

## Settings

Set these in the environment that launches the CLI.

| Variable | Default | Effect |
| :--- | :--- | :--- |
| `SPEC_VERIFY_CMD` | unset | Turns the stop gate on with this command, e.g. `make check` |
| `SPEC_ENFORCE_STOP_GATE` | `0` | `1` turns the gate on and guesses the test command |
| `SPEC_STOP_MAX_FAILURES` | `3` | Consecutive failures per session before handing over |
| `SPEC_ALLOW_PROTECTED_EDITS` | `0` | `1` lets agents edit protected files in this session |
| `SPEC_EDIT_THRASH_LIMIT` | `6` | Per-session, per-file edit count before `post-edit-guard.sh` warns to stop and pivot (`0` disables) |

## Who may push

Only `@devops`, and never with force. The guard accepts either:

- `SPEC_AGENT_ROLE=devops` in the environment that launches the CLI (any CLI). When this variable is set, it wins.
- The calling agent being `devops`, as reported by the CLI (`agent_type` in the payload): Claude Code and OpenCode.
  Antigravity and Pi do not report an agent name, and Codex does not document one for tool calls, so use the
  variable there.

Any session that can start the `devops` agent can therefore push through it. To keep agents from pushing at all,
launch with another role, e.g. `SPEC_AGENT_ROLE=dev`.

## Protected files

Built in: `tests/{acceptance,contracts,properties}/`, `quality_thresholds.*`, `scripts/quality-gate.*`,
`.dependency-cruiser.*`, `stryker.conf*`, `.jscpd.json`, `scripts/security-scan.*`,
`.gitleaks.toml`, `.gitleaksignore`, `.semgrepignore`, `.semgrep.yml`, `.semgrep/`,
and linter/formatter configs & ignore files (`.eslintrc*`, `eslint.config.*`, `.eslintignore`,
`.prettierrc*`, `prettier.config.*`, `.prettierignore`, `biome.json*`, `.biome.json*`,
`.ruff.toml`, `ruff.toml`, `.stylelintrc*`, `stylelint.config.*`, `.stylelintignore`,
`.shellcheckrc`, `.markdownlint*`). `package.json` and `pyproject.toml` stay editable.

Protection starts at commit, so agents can create these files but not weaken them later. To change the list for
a project, commit `.spec-harness/protected-paths`:

```text
# one glob per line; ! exempts
tsconfig.strict.json
!tests/contracts/generated/*
```

**Limits:** shell commands are parsed best-effort. A script that writes the file itself
(`python -c "open(...).write(...)"`) gets through, and so does an agent that edits the CLI's own hook config,
or a git alias or script that skips git hooks.
Treat this as a guard against shortcuts, not a sandbox, and keep CI as the final gate.
