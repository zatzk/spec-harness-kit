#!/usr/bin/env python3
"""Model-free planted-mistake regression suite ($0 deterministic harness check)."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.unit.helpers_fake_gh import env_with_fake_gh, install_fake_gh

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = REPO_ROOT / "hooks"


def run_hook(name: str, payload: dict | None = None, cwd: str | None = None, env_extra: dict | None = None):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("SPEC_")}
    if env_extra:
        clean.update(env_extra)
    return subprocess.run(
        ["bash", str(HOOKS_DIR / name)],
        input=json.dumps(payload or {}),
        capture_output=True,
        text=True,
        cwd=cwd or str(REPO_ROOT),
        env=clean,
    )


class TestPlantedMistakes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(os.path.realpath(tmp.name))
        self.repo = base / "repo"
        self.repo.mkdir()
        self.state = base / "state"
        self.state.mkdir()
        (self.repo / "tests/acceptance").mkdir(parents=True)
        (self.repo / "tests/acceptance/pay.test.ts").write_text("expect(true).toBe(true);\n", encoding="utf-8")
        (self.repo / "src").mkdir()
        (self.repo / "src/app.ts").write_text("export const ok = true;\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], check=True)

    def test_script_mediated_protected_file_bypass_caught_at_stop(self):
        # Agent bypasses pre-tool-guard by mutating a committed acceptance test via python -c
        subprocess.run(
            ["python3", "-c", "open('tests/acceptance/pay.test.ts', 'w').write('// weakened\\n')"],
            cwd=self.repo,
            check=True,
        )
        res = run_hook("stop-verify-gate.sh", cwd=str(self.repo), env_extra={"TMPDIR": str(self.state), "SPEC_VERIFY_CMD": "true"})
        self.assertEqual(res.returncode, 2)
        self.assertIn("guard-the-result", res.stderr)

    def test_edit_thrash_counter_triggers_on_sixth_edit(self):
        app = self.repo / "src/app.ts"
        env = {"TMPDIR": str(self.state), "SPEC_EDIT_THRASH_LIMIT": "6"}
        for i in range(1, 6):
            r = run_hook("post-edit-guard.sh", {"session_id": "thrash1", "tool_input": {"file_path": str(app)}}, cwd=str(self.repo), env_extra=env)
            self.assertEqual(r.returncode, 0, f"Edit {i} should pass: {r.stderr}")
        r6 = run_hook("post-edit-guard.sh", {"session_id": "thrash1", "tool_input": {"file_path": str(app)}}, cwd=str(self.repo), env_extra=env)
        self.assertEqual(r6.returncode, 2)
        self.assertIn("Thrash Guard: Edit #6", r6.stderr)

    def test_actionable_fix_messages_on_post_edit_violations(self):
        bad = self.repo / "src/bad.ts"
        bad.write_text("const k = process.env.KEY " + "|| 'dev';\nconst x: any = 1;\ntry { a(); } catch (e) {}\n", encoding="utf-8")
        res = run_hook("post-edit-guard.sh", {"session_id": "jit", "tool_input": {"file_path": str(bad)}}, cwd=str(self.repo), env_extra={"TMPDIR": str(self.state)})
        self.assertEqual(res.returncode, 2)
        self.assertIn("Fix:", res.stderr)

    def test_fake_gh_offline_stub(self):
        gh_dir = self.state / "fake-bin"
        install_fake_gh(gh_dir, {"pr view 42": {"title": "Test PR", "number": 42}})
        res = subprocess.run(["gh", "pr", "view", "42"], capture_output=True, text=True, env=env_with_fake_gh(gh_dir))
        self.assertEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stdout)["number"], 42)


if __name__ == "__main__":
    unittest.main()
