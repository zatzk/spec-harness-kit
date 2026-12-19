---
name: security-scan
description: Set up and run a deterministic security gate with gitleaks (leaked secrets) and Semgrep (risky code patterns such as SQL injection). Use when adding security checks to a project, its CI, or the agent stop gate, or when the security scan fails.
---

# Security Scan

Rule-based scanning that gives the same answer every time, for any language and any agent. It complements `@security-reviewer`, which can judge design and authorization flaws that these tools cannot see.

## Set up a project

1. Check both tools are installed: `gitleaks version` and `semgrep --version`. If not, ask the user before installing:
   - gitleaks: `brew install gitleaks`, `pacman -S gitleaks`, or a [release binary](https://github.com/gitleaks/gitleaks/releases)
   - Semgrep: `uv tool install semgrep` or `pipx install semgrep`
2. Copy [`scripts/security-scan.py`](scripts/security-scan.py) to the project's `scripts/` folder and commit it.
3. Audit what is already there: `python3 scripts/security-scan.py --all`. Report the findings to the user; do not mass-fix or silence them.
4. Put it in the project's check command, before slower checks, and point the stop gate at that command:
   ```bash
   export SPEC_VERIFY_CMD="python3 scripts/security-scan.py && node scripts/quality-gate.cjs"
   ```
5. In CI, run `python3 scripts/security-scan.py --all` with the full git history (`fetch-depth: 0` on GitHub Actions).

## What it checks

| Command | Files | Git history |
| :--- | :--- | :--- |
| `security-scan.py` | Changed since the remote's default branch, uncommitted and untracked included | Commits since then |
| `security-scan.py --all` | Everything | Everything |

Findings that predate the work therefore do not block every session, but `--all` still shows them. Git-ignored files are skipped. A missing tool, a crash, a timeout or no network **fails** the gate.

Code stays on the machine. Semgrep downloads its rules (`p/default`) with metrics off; set `SEMGREP_PACK` to another pack or a local path.

## When it fails

- **Secret:** remove it from the code and read it from the environment. If it is in a commit, removing it later is not enough: tell the user to revoke it, and let them decide about rewriting history.
- **Risky code:** fix the cause, e.g. use query parameters instead of building SQL text.
- **False positive:** explain why to the user and let them decide. Exceptions only count once committed, so they show up in review: a `gitleaks:allow` or `nosemgrep` comment, or an entry in `.gitleaksignore` / `.semgrepignore`.

## Limits

- Semgrep's free engine looks at one file at a time and misses some injections, so a pass is not proof of safety.
- Semgrep skips test folders by default; gitleaks does not.
- It does not check dependencies for known vulnerabilities. Use `npm audit`, `pip-audit`, `govulncheck` or similar.
