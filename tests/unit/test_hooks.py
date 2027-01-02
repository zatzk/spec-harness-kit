#!/usr/bin/env python3
"""Offline unit tests for deterministic harness hooks in hooks/."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = REPO_ROOT / "hooks"


def run_hook(script_name: str, payload: dict | None = None, cwd: str | None = None, env_extra: dict | None = None):
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["bash", str(HOOKS_DIR / script_name)],
        input=json.dumps(payload) if payload is not None else "",
        capture_output=True,
        text=True,
        cwd=cwd or str(REPO_ROOT),
        env=env,
    )


class TestHarnessHooks(unittest.TestCase):

    def test_pre_tool_blocks_env_file_access(self):
        res = run_hook("pre-tool-guard.sh", {"tool_input": {"file_path": "/app/.env.production"}})
        self.assertEqual(res.returncode, 2)
        self.assertIn("BLOCKED", res.stderr)

    def test_pre_tool_allows_env_example(self):
        res = run_hook("pre-tool-guard.sh", {"tool_input": {"file_path": "/app/.env.example"}})
        self.assertEqual(res.returncode, 0)

    def test_pre_tool_blocks_git_push_unless_devops_or_docs(self):
        res_blocked = run_hook("pre-tool-guard.sh", {"tool_input": {"command": "git push origin main"}})
        self.assertEqual(res_blocked.returncode, 2)

        res_docs = run_hook("pre-tool-guard.sh", {"tool_input": {"command": "git -C code-documentation push origin main"}})
        self.assertEqual(res_docs.returncode, 0)

        res_devops = run_hook(
            "pre-tool-guard.sh",
            {"tool_input": {"command": "git push origin main"}},
            env_extra={"SPEC_AGENT_ROLE": "devops"},
        )
        self.assertEqual(res_devops.returncode, 0)

    def test_pre_tool_blocks_git_hook_bypass_flags(self):
        blocked = (
            ("git commit --no-verify -m 'x'", {}),
            ("git commit -n -m 'x'", {}),
            ("git commit -an -m 'x'", {}),
            ("git push --no-verify origin main", {"SPEC_AGENT_ROLE": "devops"}),
            ("git merge --no-verify feat", {}),
            ("git -c core.hooksPath=/dev/null commit -m 'x'", {}),
            ("git -c core.HOOKSPATH=/tmp commit -m 'x'", {}),
            ("git -c include.path=/tmp/bad commit -m 'x'", {}),
            ("git -c includeIf.gitdir:/tmp/.path=/tmp/bad commit -m 'x'", {}),
            ("git --config-env=core.hooksPath=EV commit -m 'x'", {}),
            ("bash -c 'git commit --no-verify -m x'", {}),
            ("git am -n fix.patch", {}),
            ("git rebase -m --no-verify main", {}),
            ("timeout 9 git push --no-verify origin main", {"SPEC_AGENT_ROLE": "devops"}),
            ("git config --global include.path /tmp/bad", {}),
            ("git config --unset core.hooksPath", {}),
            ("HUSKY=0 git commit -m x", {}),
            ("export HUSKY=0; git commit -m x", {}),
        )
        for cmd, env_extra in blocked:
            res = run_hook("pre-tool-guard.sh", {"tool_input": {"command": cmd}}, env_extra=env_extra)
            self.assertEqual(res.returncode, 2, f"Expected block for: {cmd}\nstderr: {res.stderr}")
            self.assertIn("BLOCKED", res.stderr)

        allowed = (
            "git commit -m 'block --no-verify and -n'",
            "git commit -am 'fix bug'",
            "git log -n 5",
            "git clean -n",
            "git merge --no-ff feat",
            "git diff --name-only",
            "git log -S --no-verify",
            "git merge --no-verify-signatures feat",
            "git merge -n feat",
            "git commit -uno -m x",
            "git commit -m --no-verify",
            "git config core.hooksPath 2>/dev/null",
            "git config --get core.hooksPath || echo none",
            "git config user.name x",
            "HUSKY=0 npm ci",
            "timeout 9 git commit -m x",
            "if true; then git commit -m x; fi",
            "cat > guide.md <<'EOF'\ngit commit --no-verify\nEOF",
            "git commit -F - <<'EOF'\nfix: don't pass --no-verify\nEOF",
            "git commit -m \"$(cat <<'EOF'\nfix: say \"no\" to --no-verify\nEOF\n)\"",
            "# don't skip hooks\ngit commit -m 'never --no-verify'",
        )
        for cmd in allowed:
            res = run_hook("pre-tool-guard.sh", {"tool_input": {"command": cmd}})
            self.assertEqual(res.returncode, 0, f"Expected allow for: {cmd}\nstderr: {res.stderr}")

    def test_pre_tool_blocks_commands_that_really_skip_a_failing_hook(self):
        """Git itself decides what a bypass is: each command lands a commit that pre-commit rejects."""
        bypasses = (
            "git commit --no-verif -m x",
            "git commit -u --no-verify -m x",
            "git commit -S --no-verify --no-gpg-sign -m x",
            "git commit -o --no-verify -m x f",
            "env -u FOO git commit --no-verify -m x",
            "timeout 9 git commit --no-verify -m x",
            "timeout 9 bash -c 'git commit --no-verify -m x'",
            "if true; then git commit --no-verify -m x; fi",
            "{ git commit --no-verify -m x; }",
            "eval 'git commit --no-verify -m x'",
            "git commit 2>/dev/null --no-verify -m x",
            "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null git commit -m x",
            "export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null; git commit -m x",
            "git config core.hooksPath /dev/null && git commit -m x",
            "git commit --no-verify -F - <<'EOF'\nfix: don't\nEOF",
            "git commit --no-verify -m x # don't wait",
            "bash <<'EOF'\ngit commit --no-verify -m x\nEOF",
        )
        for cmd in bypasses:
            with self.subTest(cmd=cmd), tempfile.TemporaryDirectory() as tmp:
                env = {
                    "PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                }

                def shell(script):
                    return subprocess.run(["bash", "-c", script], cwd=tmp, env=env, capture_output=True, text=True)

                shell(
                    "git init -q . && git commit -q --allow-empty -m base && echo 1 > f && git add f && mkdir -p .git/hooks"
                    " && printf '#!/bin/sh\\nexit 1\\n' > .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit"
                )
                self.assertNotEqual(shell("git commit -m x").returncode, 0, "pre-commit should reject a normal commit")
                landed = shell(cmd)
                self.assertEqual(shell("git rev-list --count HEAD").stdout.strip(), "2", landed.stderr)

                res = run_hook("pre-tool-guard.sh", {"tool_input": {"command": cmd}})
                self.assertEqual(res.returncode, 2, f"Expected block for: {cmd}")
                self.assertIn("BLOCKED", res.stderr)

    def test_post_edit_flags_secret_fallback_any_and_debug(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_ts = Path(tmp) / "bad.ts"
            bad_ts.write_text(
                "const k = process.env.JWT_SECRET || 'dev-secret';\n"
                "const x: any = 1;\n"
                "console.log('[DEBUG-123] hit');\n",
                encoding="utf-8",
            )
            res = run_hook("post-edit-guard.sh", {"tool_input": {"file_path": str(bad_ts)}}, cwd=tmp)
            self.assertEqual(res.returncode, 2)
            self.assertIn("Hardcoded env fallback", res.stderr)
            self.assertIn("forbidden 'any'", res.stderr)
            self.assertIn("leftover debug tag", res.stderr)

            clean_ts = Path(tmp) / "clean.ts"
            clean_ts.write_text("export const add = (a: number, b: number): number => a + b;\n", encoding="utf-8")
            res_clean = run_hook("post-edit-guard.sh", {"tool_input": {"file_path": str(clean_ts)}}, cwd=tmp)
            self.assertEqual(res_clean.returncode, 0)

    def test_post_edit_flags_chained_casts_empty_catch_and_bare_suppressions(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_ts = Path(tmp) / "slop.ts"
            bad_ts.write_text(
                "const user = input as unknown as User;\n"
                "try { run(); } catch (e) {}\n"
                "// @ts-ignore\n"
                "// eslint-disable-next-line no-console\n",
                encoding="utf-8",
            )
            res = run_hook("post-edit-guard.sh", {"tool_input": {"file_path": str(bad_ts)}}, cwd=tmp)
            self.assertEqual(res.returncode, 2)
            self.assertIn("chained type assertion", res.stderr)
            self.assertIn("silent empty catch block", res.stderr)
            self.assertIn("unjustified @ts-ignore/@ts-nocheck/eslint-disable", res.stderr)

            justified_ts = Path(tmp) / "justified.ts"
            justified_ts.write_text(
                "// @ts-ignore: upstream type bug\n"
                "// eslint-disable-next-line no-console -- CLI output\n"
                "try { run(); } catch (e) { logger.error(e); }\n",
                encoding="utf-8",
            )
            res_ok = run_hook("post-edit-guard.sh", {"tool_input": {"file_path": str(justified_ts)}}, cwd=tmp)
            self.assertEqual(res_ok.returncode, 0)

    def test_stop_verify_gate_blocks_failing_check_and_clears_on_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            code_file = Path(tmp) / "app.ts"
            code_file.write_text("export const ok = true;\n", encoding="utf-8")
            # Mark dirty via post-edit-guard
            res_edit = run_hook("post-edit-guard.sh", {"tool_input": {"file_path": str(code_file)}}, cwd=tmp)
            self.assertEqual(res_edit.returncode, 0)

            res_fail = run_hook("stop-verify-gate.sh", cwd=tmp, env_extra={"SPEC_VERIFY_CMD": "exit 1"})
            self.assertEqual(res_fail.returncode, 2)
            self.assertIn("BLOCKED by stop-verify-gate", res_fail.stderr)

            res_pass = run_hook("stop-verify-gate.sh", cwd=tmp, env_extra={"SPEC_VERIFY_CMD": "true"})
            self.assertEqual(res_pass.returncode, 0)

            # Second stop call should pass immediately because dirty marker was cleared
            ws_hash = hashlib.sha256(tmp.encode("utf-8")).hexdigest()[:12]
            marker = Path(os.environ.get("TMPDIR", "/tmp")) / f"spec-harness-dirty-{ws_hash}"
            self.assertFalse(marker.exists())

    def test_pre_tool_spec_test_isolation_blocks_dev_writes_to_spec_tests(self):
        env_dev = {"SPEC_TEST_ISOLATION": "1", "SPEC_AGENT_ROLE": "dev"}

        # Dev cannot edit acceptance/contract/property test suites
        for path in (
            "/repo/tests/acceptance/checkout.spec.ts",
            "/repo/tests/contracts/orders.pact.ts",
            "/repo/tests/properties/cart.prop.ts",
        ):
            res = run_hook("pre-tool-guard.sh", {"tool_name": "edit_file", "tool_input": {"file_path": path}}, env_extra=env_dev)
            self.assertEqual(res.returncode, 2, f"Expected block for {path}")
            self.assertIn("SPEC_TEST_ISOLATION=1", res.stderr)

        # Dev CAN read spec-only tests and CAN edit src/ and tests/unit/
        res_read = run_hook(
            "pre-tool-guard.sh",
            {"tool_name": "read_file", "tool_input": {"file_path": "/repo/tests/acceptance/checkout.spec.ts"}},
            env_extra=env_dev,
        )
        self.assertEqual(res_read.returncode, 0)

        res_unit = run_hook(
            "pre-tool-guard.sh",
            {"tool_name": "edit_file", "tool_input": {"file_path": "/repo/tests/unit/cart.spec.ts"}},
            env_extra=env_dev,
        )
        self.assertEqual(res_unit.returncode, 0)

        res_shell_blocked = run_hook(
            "pre-tool-guard.sh",
            {"tool_input": {"command": "rm tests/acceptance/checkout.spec.ts"}},
            env_extra=env_dev,
        )
        self.assertEqual(res_shell_blocked.returncode, 2)

        res_shell_test = run_hook(
            "pre-tool-guard.sh",
            {"tool_input": {"command": "npx vitest run tests/acceptance/checkout.spec.ts"}},
            env_extra=env_dev,
        )
        self.assertEqual(res_shell_test.returncode, 0)

    def test_pre_tool_spec_test_isolation_blocks_test_author_impl_access(self):
        env_author = {"SPEC_TEST_ISOLATION": "1", "SPEC_AGENT_ROLE": "spec-test-author"}

        # spec-test-author cannot read or edit implementation files
        for impl_path in ("/repo/src/orders/order.service.ts", "/repo/app/domain/cart.py"):
            res = run_hook(
                "pre-tool-guard.sh",
                {"tool_name": "read_file", "tool_input": {"file_path": impl_path}},
                env_extra=env_author,
            )
            self.assertEqual(res.returncode, 2, f"Expected impl block for {impl_path}")

        # spec-test-author CAN access schemas, DTOs, types, contracts, and tests/
        for allowed_path in (
            "/repo/src/orders/order.dto.ts",
            "/repo/src/orders/order.schema.ts",
            "/repo/src/orders/tests/acceptance/order.spec.ts",
            "/repo/tests/properties/cart.prop.ts",
            "/repo/docs/spec.md",
        ):
            res = run_hook(
                "pre-tool-guard.sh",
                {"tool_name": "read_file", "tool_input": {"file_path": allowed_path}},
                env_extra=env_author,
            )
            self.assertEqual(res.returncode, 0, f"Expected allowed for {allowed_path}: {res.stderr}")

        # Shell cat on implementation source is also blocked
        res_cmd = run_hook(
            "pre-tool-guard.sh",
            {"tool_input": {"command": "cat src/orders/order.service.ts"}},
            env_extra=env_author,
        )
        self.assertEqual(res_cmd.returncode, 2)


if __name__ == "__main__":
    unittest.main()
