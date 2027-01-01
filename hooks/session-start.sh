#!/usr/bin/env bash
set -euo pipefail

# SessionStart hook: prints local spec-board summary + unread events if initialized.
# Silent no-op (exit 0) when node is missing or no board exists for the workspace.

INPUT=""
if [[ ! -t 0 ]]; then
  INPUT="$(cat || true)"
fi

CWD="$PWD"
SESSION_ID="default"
if [[ -n "$INPUT" ]] && command -v python3 >/dev/null 2>&1; then
  PARSED="$(python3 -c 'import json,sys; d=json.loads(sys.stdin.read() or "{}"); print(d.get("cwd") or ""); print(d.get("session_id") or d.get("conversationId") or "default")' <<< "$INPUT" 2>/dev/null || true)"
  P_CWD="$(sed -n '1p' <<< "$PARSED")"
  P_SID="$(sed -n '2p' <<< "$PARSED")"
  [[ -n "$P_CWD" ]] && CWD="$P_CWD"
  [[ -n "$P_SID" ]] && SESSION_ID="$P_SID"
fi

if ! command -v node >/dev/null 2>&1; then
  exit 0
fi

HOOKS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOARD_CLI="$HOOKS_DIR/../scripts/board/spec-board.mjs"
if [[ ! -f "$BOARD_CLI" ]]; then
  exit 0
fi

node "$BOARD_CLI" hook-summary --event session-start --repo "$CWD" --session "$SESSION_ID" 2>/dev/null || true
exit 0
