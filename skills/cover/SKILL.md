---
name: cover
description: Generate behavior tests for untested code using cheap workers and spec-gaps, a zero-config diff mutation script that breaks one line at a time.
---

# Cover

Passing tests prove little. `spec-gaps` breaks code one line at a time and lists every break the tests miss.

1. **Pick** the target files and the fastest single-file test command. If the user only asks whether existing tests are good, run `spec-gaps --test "<cmd>" <file>` and report the gaps.
2. **Dispatch** one `tier-cheap` worker per file (`Model: "flash_lite"` or `"flash"`):
   - Write behavior tests through public exports from names, comments, and intent—never by copying what buggy code returns.
   - If the code looks wrong, leave that case out and report it.
   - Loop against `spec-gaps --test "<single-file test cmd>" <file>` until remaining gaps cannot change any result.
3. **Verify** all tests pass together and only test files changed.
4. **Judge** any "looks wrong" reports yourself; surface real bugs to the user rather than locking them in.
