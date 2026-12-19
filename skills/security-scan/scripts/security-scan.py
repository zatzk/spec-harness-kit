#!/usr/bin/env python3
"""Deterministic security gate: gitleaks (secrets) + Semgrep (risky code patterns).

Copy to <project>/scripts/security-scan.py.

  security-scan.py         what is not on the remote's default branch yet: unpushed or branch
                           commits, plus uncommitted and untracked files (git-ignored ones excluded)
  security-scan.py --all   every file and the full git history; for CI and first-time audits

Exit codes: 0 = clean, 1 = findings, missing tool, or a scanner that failed to run.

Exceptions only count once committed, so they show up in review: `gitleaks:allow` and
`nosemgrep` comments, .gitleaksignore, .gitleaks.toml and .semgrepignore are all read from HEAD.
Project rules in .semgrep/ or .semgrep.yml are added to the registry pack.

Each scanner gets 50 seconds (no limit with --all), so a stalled download fails the gate instead of
outliving the CLI's hook timeout. Change it with SECURITY_SCAN_TIMEOUT=<seconds>.

Source code stays on this machine. Semgrep downloads its rules, so it needs network access;
set SEMGREP_PACK to a local rules path to run offline (default: p/default).
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

LEAKS_FOUND = 77  # gitleaks exits 1 both for leaks and for its own errors, so ask for another code
CONFIG_FILES = (".gitleaks.toml", ".gitleaksignore", ".semgrepignore")
INSTALL = {
    "gitleaks": "https://github.com/gitleaks/gitleaks#installing (brew, pacman, docker, mise)",
    "semgrep": "`uv tool install semgrep` or `pipx install semgrep`",
}


time_limit = None


class ScanError(Exception):
    pass


def git(*args, check=True):
    res = subprocess.run(["git", *args], capture_output=True)
    if res.returncode != 0:
        if check:
            raise ScanError(f"git {args[0]} failed: {res.stderr.decode(errors='replace').strip()}")
        return None
    return res.stdout


def git_text(*args):
    out = git(*args, check=False)
    return out.decode(errors="replace").strip() if out is not None else None


def find_base():
    """Commit where this work left the remote's default branch, or None to scan everything."""
    for ref in ("origin/HEAD", "origin/main", "origin/master", "@{upstream}"):
        base = git_text("merge-base", "HEAD", ref)
        if base:
            return base
    return None


def files_in_scope(base):
    names = git("ls-files", "-z", "--others", "--exclude-standard")
    names += git("diff", "-z", "--name-only", "--diff-filter=d", "--no-renames", base) if base else git("ls-files", "-z")
    files = {os.fsdecode(name) for name in names.split(b"\0") if name}
    return sorted(f for f in files if os.path.isfile(f) and not os.path.islink(f))


def committed(path):
    return git("show", f"HEAD:{path}", check=False)


def snapshot(files, code, config):
    """Copy the files to scan into `code`, and the committed scanner configs into `config`."""
    for name in files:
        if name in CONFIG_FILES:
            continue
        target = code / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(name, target)
    for name in CONFIG_FILES:
        content = committed(name)
        if content is None and name == ".gitleaks.toml":
            content = b"[extend]\nuseDefault = true\n"  # explicit, or an uncommitted one would be picked up
        if content is not None:
            (config / name).write_bytes(content)
    if (config / ".semgrepignore").exists():
        shutil.copyfile(config / ".semgrepignore", code / ".semgrepignore")  # Semgrep reads it from the scan root

    rules = []
    listed = git("ls-tree", "-r", "-z", "--name-only", "HEAD", "--", ".semgrep", ".semgrep.yml", ".semgrep.yaml",
                 check=False) or b""
    for raw in listed.split(b"\0"):
        name = os.fsdecode(raw)
        if name.endswith((".yml", ".yaml")):
            target = config / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(committed(name))
            rules.append(str(target))
    return rules


def waived(path, line, marker):
    """True if the line, or the one above it, has the marker and is committed exactly like that."""
    before = committed(path)
    if before is None:
        return False
    old = before.decode(errors="replace").splitlines()
    now = Path(path).read_text(errors="replace").splitlines()
    here = now[line - 1] if 0 < line <= len(now) else ""
    above = now[line - 2] if 1 < line <= len(now) + 1 else ""
    if marker in here:
        return here in old
    return marker in above and any(pair == (above, here) for pair in zip(old, old[1:]))


def run(argv, cwd, clean, found):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITLEAKS_")}
    env.update(SEMGREP_SEND_METRICS="off", SEMGREP_ENABLE_VERSION_CHECK="0")
    try:
        res = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, errors="replace",
                             timeout=time_limit)
    except subprocess.TimeoutExpired:
        raise ScanError(f"{argv[0]} did not finish within {time_limit:g}s (no network for the rules, or too many "
                        "files); see SECURITY_SCAN_TIMEOUT")
    if res.returncode not in (clean, found):
        detail = "\n".join((res.stderr or res.stdout).strip().splitlines()[-15:])
        raise ScanError(f"{argv[0]} could not complete (exit {res.returncode}):\n{detail}")


def load_report(path, tool):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ScanError(f"{tool} did not write a valid report: {error}")


def gitleaks(mode, cwd, extra, config, report):
    run(["gitleaks", mode, ".", "--no-banner", "--redact", "--exit-code", str(LEAKS_FOUND),
         "--config", str(config / ".gitleaks.toml"), "--gitleaks-ignore-path", str(config),
         "--report-format", "json", "--report-path", str(report), *extra],
        cwd, 0, LEAKS_FOUND)
    return load_report(report, "gitleaks") or []


def scan_secrets(code, config, history, tmp):
    findings = []
    for leak in gitleaks("dir", code, ["--ignore-gitleaks-allow"], config, tmp / "dir.json"):
        path, line = os.path.normpath(leak["File"]), leak["StartLine"]
        if not waived(path, line, "gitleaks:allow"):
            findings.append(f"{path}:{line}  secret ({leak['RuleID']})")
    if history is not None:
        extra = [f"--log-opts={history}"] if history else []
        for leak in gitleaks("git", Path.cwd(), extra, config, tmp / "git.json"):
            findings.append(f"{leak['File']}:{leak['StartLine']}  secret ({leak['RuleID']}) "
                            f"in commit {leak['Commit'][:10]}")
    return findings


def scan_code(code, rules, tmp):
    report = tmp / "semgrep.json"
    packs = [os.environ.get("SEMGREP_PACK") or "p/default", *rules]
    packs = [os.path.abspath(p) if os.path.exists(p) else p for p in packs]
    run(["semgrep", "scan", *[arg for p in packs for arg in ("--config", p)], "--metrics", "off", "--error",
         "--disable-nosem", "--quiet", "--json", "--output", str(report), "."], code, 0, 1)
    findings = []
    for hit in load_report(report, "semgrep")["results"]:
        path, line = os.path.normpath(hit["path"]), hit["start"]["line"]
        if not waived(path, line, "nosemgrep"):
            message = " ".join(hit["extra"]["message"].split())
            findings.append(f"{path}:{line}  {hit['check_id'].split('.')[-1]}: {message[:300]}")
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="scan every file and the full git history")
    args = parser.parse_args()
    global time_limit
    try:
        time_limit = float(os.environ.get("SECURITY_SCAN_TIMEOUT") or (0 if args.all else 50)) or None
    except ValueError:
        raise ScanError("SECURITY_SCAN_TIMEOUT must be a number of seconds")

    missing = [tool for tool in INSTALL if not shutil.which(tool)]
    if missing:
        raise ScanError("required tools are not installed:\n" + "\n".join(f"  {t}: {INSTALL[t]}" for t in missing))
    os.chdir(git("rev-parse", "--show-toplevel").decode().rstrip("\n"))

    head = git_text("rev-parse", "--verify", "HEAD")
    base = None if args.all or not head else find_base()
    files = files_in_scope(base)
    history = None
    if head and base != head:
        history = f"{base}..HEAD" if base else ""

    with tempfile.TemporaryDirectory(prefix="security-scan-") as tmp:
        tmp = Path(os.path.realpath(tmp))
        code, config = tmp / "code", tmp / "config"
        code.mkdir()
        config.mkdir()
        rules = snapshot(files, code, config)
        findings = scan_secrets(code, config, history, tmp)
        if files:
            findings += scan_code(code, rules, tmp)

    scope = f"{len(files)} changed file(s) since {base[:10]}" if base else f"all {len(files)} file(s)"
    if findings:
        print(f"Security scan FAILED: {len(findings)} finding(s) in {scope}\n", file=sys.stderr)
        for finding in dict.fromkeys(findings):
            print(f"  {finding}", file=sys.stderr)
        print("\nFix the code. Treat a committed secret as leaked: ask the user to revoke it, and to decide how to "
              "clean up the history. For a false positive, explain it to the user; do not silence it yourself.",
              file=sys.stderr)
        return 1
    print(f"Security scan passed: {scope}.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ScanError as error:
        print(f"Security scan FAILED: {error}", file=sys.stderr)
        sys.exit(1)
