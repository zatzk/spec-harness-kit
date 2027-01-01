#!/usr/bin/env bash
set -euo pipefail

# Stop hook: blocks agent completion if code files were edited since last passing check.
# Active when SPEC_VERIFY_CMD is set OR SPEC_ENFORCE_STOP_GATE=1.
#
# Exit codes: 0 = may stop, 2 = keep working (reason on stderr),
#             3 = retry budget spent, stop and hand over to the human (reason on stderr).
# Budget: SPEC_STOP_MAX_FAILURES consecutive failures per session (default 3).

INPUT=""
if [[ ! -t 0 ]]; then
  INPUT="$(cat || true)"
fi

# Added: 2027-01-01 | Catches: script-mediated bypasses of pre-tool-guard on committed protected files
HOOKS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! DIFF_MSG="$(python3 "$HOOKS_DIR/protected_paths.py" --check-diff "$PWD" 2>&1)"; then
  echo "$DIFF_MSG" >&2
  exit 2
fi

WORKSPACE_HASH="$(printf '%s' "$PWD" | sha256sum | cut -c1-12)"
DIRTY_MARKER="${TMPDIR:-/tmp}/spec-harness-dirty-${WORKSPACE_HASH}"

if [[ ! -f "$DIRTY_MARKER" ]]; then
  exit 0
fi

VERIFY_CMD="${SPEC_VERIFY_CMD:-}"
if [[ -z "$VERIFY_CMD" ]]; then
  if [[ "${SPEC_ENFORCE_STOP_GATE:-0}" != "1" ]]; then
    exit 0
  fi
  if [[ -f "package.json" ]]; then
    VERIFY_CMD="npm test --if-present"
  elif [[ -f "pyproject.toml" || -f "pytest.ini" || -d "tests" ]]; then
    if command -v pytest >/dev/null 2>&1; then
      VERIFY_CMD="pytest"
    else
      VERIFY_CMD="python3 -m unittest discover -s tests -p 'test_*.py'"
    fi
  elif [[ -f "go.mod" ]]; then
    VERIFY_CMD="go test ./..."
  else
    exit 0
  fi
fi

MAX_FAILURES="${SPEC_STOP_MAX_FAILURES:-3}"
if [[ ! "$MAX_FAILURES" =~ ^[1-9][0-9]{0,3}$ ]]; then
  MAX_FAILURES=3
fi

# Count per session, so parallel agents in one workspace do not share a budget
SESSION_ID="$(python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('session_id') or '')" <<< "$INPUT" 2>/dev/null || true)"
SESSION_HASH="$(printf '%s' "$SESSION_ID" | sha256sum | cut -c1-12)"
FAILURE_FILE="${TMPDIR:-/tmp}/spec-harness-stopfail-${WORKSPACE_HASH}-${SESSION_HASH}"

set +e
OUTPUT="$(bash -c "$VERIFY_CMD" 2>&1 < /dev/null)"
STATUS=$?
set -e

if [[ $STATUS -eq 0 ]]; then
  rm -f "$DIRTY_MARKER" "$FAILURE_FILE"
  exit 0
fi

FAILURES="$(cat "$FAILURE_FILE" 2>/dev/null || true)"
[[ "$FAILURES" =~ ^[0-9]{1,4}$ ]] || FAILURES=0
FAILURES=$((10#$FAILURES + 1))

if (( FAILURES >= MAX_FAILURES )); then
  # Dirty marker stays: the work is still unverified. The next turn gets a fresh budget.
  rm -f "$FAILURE_FILE"
  echo "HANDOFF by stop-verify-gate: '$VERIFY_CMD' still fails (exit $STATUS) after $FAILURES attempts. Work is NOT verified; a human needs to take a look:" >&2
  tail -n 40 <<< "$OUTPUT" >&2
  exit 3
fi

# If the counter cannot be saved the loop would be unbounded, so hand over instead
if ! printf '%s' "$FAILURES" > "$FAILURE_FILE" 2>/dev/null; then
  echo "HANDOFF by stop-verify-gate: cannot record attempts in '$FAILURE_FILE'; '$VERIFY_CMD' fails (exit $STATUS)." >&2
  exit 3
fi

echo "BLOCKED by stop-verify-gate: verification command failed ('$VERIFY_CMD', exit $STATUS), attempt $FAILURES of $MAX_FAILURES:" >&2
tail -n 40 <<< "$OUTPUT" >&2
if (( FAILURES + 1 == MAX_FAILURES )); then
  echo "This is your last attempt. If you cannot fix it, tell the user what fails, what you tried and what you suspect." >&2
fi
exit 2
