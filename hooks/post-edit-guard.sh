#!/usr/bin/env bash
set -euo pipefail

# PostToolUse hook: scans edited code files for mechanical rule violations
# (hardcoded secret fallbacks, TypeScript 'any', ::ng-deep, leftover [DEBUG-*] logs,
# chained type assertions, silent empty catch blocks, and unjustified suppressions)
# and records a workspace dirty marker for stop-verify-gate.sh.

TARGET_FILE="${1:-}"
SESSION_ID="default"
if [[ -z "$TARGET_FILE" ]]; then
  INPUT="$(cat || true)"
  if [[ -n "$INPUT" ]]; then
    if command -v jq >/dev/null 2>&1; then
      TARGET_FILE="$(printf '%s' "$INPUT" | jq -r '.tool_input.file_path // .tool_input.path // empty' 2>/dev/null || true)"
      SESSION_ID="$(printf '%s' "$INPUT" | jq -r '.session_id // "default"' 2>/dev/null || echo "default")"
    else
      TARGET_FILE="$(python3 -c "import json,sys; d=json.load(sys.stdin); ti=d.get('tool_input') or {}; print(ti.get('file_path') or ti.get('path') or '')" <<< "$INPUT" 2>/dev/null || true)"
      SESSION_ID="$(python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('session_id') or 'default')" <<< "$INPUT" 2>/dev/null || echo "default")"
    fi
  fi
fi

if [[ -z "$TARGET_FILE" || ! -f "$TARGET_FILE" ]]; then
  exit 0
fi

EXT="${TARGET_FILE##*.}"
case "$EXT" in
  ts|tsx|js|jsx|mjs|cjs|py|go|html|scss|css) ;;
  *) exit 0 ;;
esac

VIOLATIONS=""

# Added: 2025-01-30 | Catches: hardcoded secret/config fallbacks
MATCHES="$(grep -nE "process\.env\.[A-Z0-9_]+[[:space:]]*(\|\||\?\?)[[:space:]]*['\"][^'\"]+['\"]" "$TARGET_FILE" || true)"
if [[ -n "$MATCHES" ]]; then
  VIOLATIONS+=$'\n'"[Regra Zero: Hardcoded env fallback in $TARGET_FILE — Fix: fail fast at startup if env var is missing]"$'\n'"$MATCHES"
fi

# Added: 2025-01-30 | Catches: explicit TypeScript 'any'
if [[ "$EXT" == "ts" || "$EXT" == "tsx" ]]; then
  MATCHES="$(grep -nE "(:\s*any\b|\bas\s+any\b)" "$TARGET_FILE" || true)"
  if [[ -n "$MATCHES" ]]; then
    VIOLATIONS+=$'\n'"[Strict Typing: forbidden 'any' in $TARGET_FILE — Fix: use 'unknown' with a type guard or an explicit interface]"$'\n'"$MATCHES"
  fi
fi

# 3. Angular ::ng-deep
if [[ "$EXT" == "scss" || "$EXT" == "css" || "$EXT" == "ts" || "$EXT" == "html" ]]; then
  MATCHES="$(grep -nE "::ng-deep" "$TARGET_FILE" || true)"
  if [[ -n "$MATCHES" ]]; then
    VIOLATIONS+=$'\n'"[Angular Standard: forbidden ::ng-deep in $TARGET_FILE]"$'\n'"$MATCHES"
  fi
fi

# 4. Leftover [DEBUG-*] instrumentation markers
MATCHES="$(grep -nE "\[DEBUG-[a-zA-Z0-9_-]+\]" "$TARGET_FILE" || true)"
if [[ -n "$MATCHES" ]]; then
  VIOLATIONS+=$'\n'"[Cleanup: leftover debug tag in $TARGET_FILE]"$'\n'"$MATCHES"
fi

# 5. Chained type assertions (as unknown as / as object as / as any as)
if [[ "$EXT" == "ts" || "$EXT" == "tsx" ]]; then
  MATCHES="$(grep -nE "\bas[[:space:]]+(unknown|object|any)[[:space:]]+as\b" "$TARGET_FILE" || true)"
  if [[ -n "$MATCHES" ]]; then
    VIOLATIONS+=$'\n'"[Anti-Slop: chained type assertion in $TARGET_FILE]"$'\n'"$MATCHES"
  fi
fi

# 6. Silent empty catch blocks
if [[ "$EXT" == "ts" || "$EXT" == "tsx" || "$EXT" == "js" || "$EXT" == "jsx" || "$EXT" == "mjs" || "$EXT" == "cjs" ]]; then
  MATCHES="$(grep -nE "\bcatch[[:space:]]*(\([^)]*\))?[[:space:]]*\{[[:space:]]*\}" "$TARGET_FILE" || true)"
  if [[ -n "$MATCHES" ]]; then
    VIOLATIONS+=$'\n'"[Anti-Slop: silent empty catch block in $TARGET_FILE — Fix: rethrow, return an error Result, or log with context]"$'\n'"$MATCHES"
  fi
fi

# 7. Unjustified compiler/linter suppressions without inline reason
if [[ "$EXT" == "ts" || "$EXT" == "tsx" || "$EXT" == "js" || "$EXT" == "jsx" || "$EXT" == "mjs" || "$EXT" == "cjs" ]]; then
  TS_SUPPRESS="$(grep -nE "@ts-(ignore|nocheck)[[:space:]]*($|\*/)" "$TARGET_FILE" || true)"
  ESLINT_SUPPRESS="$( (grep -nE "eslint-disable(-next-line|-line)?" "$TARGET_FILE" || true) | grep -vE " --[[:space:]]+[A-Za-z0-9]" || true )"
  if [[ -n "$TS_SUPPRESS" || -n "$ESLINT_SUPPRESS" ]]; then
    VIOLATIONS+=$'\n'"[Anti-Slop: unjustified @ts-ignore/@ts-nocheck/eslint-disable (add inline reason or '-- <why>') in $TARGET_FILE]"
    [[ -n "$TS_SUPPRESS" ]] && VIOLATIONS+=$'\n'"$TS_SUPPRESS"
    [[ -n "$ESLINT_SUPPRESS" ]] && VIOLATIONS+=$'\n'"$ESLINT_SUPPRESS"
  fi
fi

# Added: 2027-01-01 | Catches: edit thrash loops (repeated edits to same file without pivoting)
THRASH_LIMIT="${SPEC_EDIT_THRASH_LIMIT:-6}"
if [[ "$THRASH_LIMIT" =~ ^[1-9][0-9]*$ ]]; then
  S_HASH="$(printf '%s' "$SESSION_ID" | sha256sum | cut -c1-12)"
  F_HASH="$(printf '%s' "$TARGET_FILE" | sha256sum | cut -c1-12)"
  WS_HASH_T="$(printf '%s' "$PWD" | sha256sum | cut -c1-12)"
  THRASH_FILE="${TMPDIR:-/tmp}/spec-harness-edits-${WS_HASH_T}-${S_HASH}-${F_HASH}"
  EDIT_COUNT="$(cat "$THRASH_FILE" 2>/dev/null || echo 0)"
  [[ "$EDIT_COUNT" =~ ^[0-9]+$ ]] || EDIT_COUNT=0
  EDIT_COUNT=$((EDIT_COUNT + 1))
  if (( EDIT_COUNT >= THRASH_LIMIT )); then
    rm -f "$THRASH_FILE"
    VIOLATIONS+=$'\n'"[Thrash Guard: Edit #${EDIT_COUNT} of $TARGET_FILE in this session. Stop editing, record what failed in spec-board/notes, re-read the error/spec, and try a different approach.]"
  else
    printf '%s' "$EDIT_COUNT" > "$THRASH_FILE" 2>/dev/null || true
  fi
fi

# Mark workspace dirty so stop-verify-gate.sh knows checks must run
WORKSPACE_HASH="$(printf '%s' "$PWD" | sha256sum | cut -c1-12)"
DIRTY_MARKER="${TMPDIR:-/tmp}/spec-harness-dirty-${WORKSPACE_HASH}"
touch "$DIRTY_MARKER"

if [[ -n "$VIOLATIONS" ]]; then
  echo "BLOCKED by post-edit-guard:$VIOLATIONS" >&2
  exit 2
fi

exit 0
