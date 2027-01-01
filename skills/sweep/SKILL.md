---
name: sweep
description: Audit every file for the same rule using parallel cheap workers, with spec-check-quotes proving every quote is real and no file was skipped.
---

# Sweep

An audit is mostly reading. Cheap workers read every file, `spec-check-quotes` proves their quotes are real and flags any skipped file, and you judge only the hits.

If a search, typecheck, or lint rule can find it, use that first.

1. **List** the target files into a file (`files.txt`), one relative path per line.
2. **Define the rule** with one hit example and one near miss.
3. **Dispatch** ~15-file batches in parallel to `tier-cheap` workers (`Model: "flash_lite"`), saving each answer to a report file. Require either:
   - `> path/from/root.ts:42 | exact line of code`
   - `clean: path/from/root.ts`
4. **Verify** all reports at once:
   ```bash
   spec-check-quotes --repo <repo> --files files.txt report-*.md
   ```
   Re-run any `NOT COVERED` files and drop any `BAD QUOTE` claims.
5. **Judge** each verified hit from the printed context. Fix nothing until the user asks.
