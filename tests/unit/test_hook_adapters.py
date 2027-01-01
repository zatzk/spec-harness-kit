#!/usr/bin/env python3
"""Offline tests for committed-file protection, the stop-gate retry cap, and the per-CLI adapters."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = REPO_ROOT / "hooks"


class HookCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(os.path.realpath(tmp.name))
        self.repo = base / "repo"
        self.state = base / "state"
        self.state.mkdir()
        for rel in ("tests/acceptance/pay.test.ts", "config/quality_thresholds.json", "src/pay.ts"):
            self.write(rel, "x\n")
        self.git("init", "-q")
        self.commit()

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def run_cmd(self, argv, payload, **env):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("SPEC_")}
        return subprocess.run(argv, input=json.dumps(payload), capture_output=True, text=True, cwd=self.repo,
                              env={**clean, "TMPDIR": str(self.state), **env})

    def adapter(self, cli, event, payload, **env):
        return self.run_cmd([sys.executable, str(HOOKS_DIR / "adapter.py"), cli, event],
                            {"cwd": str(self.repo), **payload}, **env)

    def pre(self, tool, tool_input, **env):
        return self.run_cmd(["bash", str(HOOKS_DIR / "pre-tool-guard.sh")],
                            {"cwd": str(self.repo), "tool_name": tool, "tool_input": tool_input}, **env).returncode


class TestProtectedPaths(HookCase):
    def test_committed_tests_and_gates_are_readonly_without_any_env(self):
        for rel in ("tests/acceptance/pay.test.ts", "config/quality_thresholds.json"):
            self.assertEqual(self.pre("Edit", {"file_path": str(self.repo / rel)}), 2, rel)
            self.assertEqual(self.pre("Edit", {"file_path": rel}), 2, rel)
            self.assertEqual(self.pre("Read", {"file_path": str(self.repo / rel)}), 0, rel)
        self.assertEqual(self.pre("Edit", {"file_path": str(self.repo / "src/pay.ts")}), 0)

    def test_committed_linter_and_formatter_configs_are_readonly(self):
        protected = (
            "eslint.config.js",
            ".eslintignore",
            ".prettierrc",
            "biome.json",
            "ruff.toml",
            ".stylelintrc.json",
        )
        editable = ("package.json", "pyproject.toml")
        for rel in protected + editable:
            self.write(rel, "{}\n")
        self.commit()
        for rel in protected:
            self.assertEqual(self.pre("Edit", {"file_path": rel}), 2, rel)
            self.assertEqual(self.pre("Read", {"file_path": rel}), 0, rel)
        for rel in editable:
            self.assertEqual(self.pre("Edit", {"file_path": rel}), 0, rel)

    def test_new_files_stay_editable_until_committed(self):
        new = self.write("tests/acceptance/new.test.ts", "x")
        self.assertEqual(self.pre("Write", {"file_path": new}), 0)
        self.git("add", "-A")
        self.assertEqual(self.pre("Write", {"file_path": new}), 0)
        self.commit()
        self.assertEqual(self.pre("Write", {"file_path": new}), 2)

    def test_human_override_and_test_author_role(self):
        test, gate = "tests/acceptance/pay.test.ts", "config/quality_thresholds.json"
        self.assertEqual(self.pre("Edit", {"file_path": gate}, SPEC_ALLOW_PROTECTED_EDITS="1"), 0)
        self.assertEqual(self.pre("Edit", {"file_path": test}, SPEC_AGENT_ROLE="spec-test-author"), 0)
        self.assertEqual(self.pre("Edit", {"file_path": gate}, SPEC_AGENT_ROLE="spec-test-author"), 2)
        # An inline assignment by the agent is not a human override
        self.assertEqual(self.pre("Bash", {"command": f"SPEC_ALLOW_PROTECTED_EDITS=1 rm {gate}"}), 2)

    def test_project_overrides_use_the_committed_copy(self):
        self.write(".spec-harness/protected-paths", "# ours\nsrc/pay.ts\n!tests/acceptance/*\n")
        self.assertEqual(self.pre("Edit", {"file_path": "tests/acceptance/pay.test.ts"}), 2)
        self.commit()
        self.assertEqual(self.pre("Edit", {"file_path": "tests/acceptance/pay.test.ts"}), 0)
        self.assertEqual(self.pre("Edit", {"file_path": "src/pay.ts"}), 2)
        self.assertEqual(self.pre("Edit", {"file_path": ".spec-harness/protected-paths"}), 2)

    def test_shell_mutations_are_blocked(self):
        for command in (
            "rm tests/acceptance/pay.test.ts",
            "rm -rf tests/acceptance",
            "rm -rf tests",
            "rm tests/acceptance/*.ts",
            "cd tests && rm acceptance/pay.test.ts",
            "cd config && echo '{}' > quality_thresholds.json",
            "npm test; echo '{}' >>config/quality_thresholds.json",
            "sed -i 's/95/10/' config/quality_thresholds.json",
            "cat x | sudo tee config/quality_thresholds.json",
            "cp src/pay.ts tests/acceptance/pay.test.ts",
            "cp /tmp/quality_thresholds.json config/",
            "git rm -q tests/acceptance/pay.test.ts",
            "bash -c 'rm tests/acceptance/pay.test.ts'",
        ):
            self.assertEqual(self.pre("Bash", {"command": command}), 2, command)

    def test_ordinary_shell_use_is_allowed(self):
        for command in (
            "cat config/quality_thresholds.json > /tmp/copy.json",
            "cp tests/acceptance/pay.test.ts /tmp/",
            "npx vitest run tests/acceptance 2>&1 | tail -5",
            "sed -n 1,5p config/quality_thresholds.json",
            "git commit -m 'rm tests/acceptance/pay.test.ts'",
            "node scripts/quality-gate.js",
            "rm src/pay.ts",
            "echo \"it's\" && cat <<EOF\ndon't\nEOF",
        ):
            self.assertEqual(self.pre("Bash", {"command": command}), 0, command)


class TestStopRetryCap(HookCase):
    def dirty(self):
        self.adapter("generic", "post", {"tool_name": "Edit", "tool_input": {"file_path": "src/pay.ts"}})

    def stop(self, session="a", cmd="echo boom; exit 1", cli="generic", **extra):
        env = {k: extra.pop(k) for k in list(extra) if k.startswith("SPEC_")}
        return self.adapter(cli, "stop", {"session_id": session, **extra}, SPEC_VERIFY_CMD=cmd, **env)

    def test_hands_over_after_three_failures_then_gets_fresh_budget(self):
        self.dirty()
        results = [self.stop() for _ in range(4)]
        self.assertEqual([r.returncode for r in results], [2, 2, 3, 2])
        self.assertIn("attempt 1 of 3", results[0].stderr)
        self.assertIn("last attempt", results[1].stderr)
        self.assertIn("HANDOFF", results[2].stderr)
        self.assertIn("boom", results[2].stderr)

    def test_success_resets_budget_and_sessions_do_not_share_it(self):
        self.dirty()
        self.stop()
        self.stop()
        self.assertEqual(self.stop(session="b").returncode, 2)
        self.assertEqual(self.stop(cmd="true").returncode, 0)
        self.dirty()
        self.assertEqual(self.stop().returncode, 2)

    def test_budget_is_configurable_and_invalid_values_fall_back(self):
        self.dirty()
        self.assertEqual(self.stop(SPEC_STOP_MAX_FAILURES="1").returncode, 3)
        for bad in ("0", "-1", "lots"):
            codes = [self.stop(session=bad, SPEC_STOP_MAX_FAILURES=bad).returncode for _ in range(3)]
            self.assertEqual(codes, [2, 2, 3], bad)

    def test_unwritable_state_hands_over_instead_of_looping(self):
        self.dirty()
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)
        if os.access(self.state, os.W_OK):
            self.skipTest("running as root")
        self.assertEqual(self.stop().returncode, 3)

    def test_handover_reply_per_cli(self):
        self.dirty()
        for cli in ("claude", "codex"):
            res = self.stop(cli=cli, SPEC_STOP_MAX_FAILURES="1")
            self.assertEqual(res.returncode, 0)
            self.assertIn("HANDOFF", json.loads(res.stdout)["systemMessage"])
        res = self.stop(cli="agy", SPEC_STOP_MAX_FAILURES="1")
        self.assertEqual(json.loads(res.stdout), {})

    def test_agy_continues_on_failure_but_not_after_cancel(self):
        self.dirty()
        res = self.stop(cli="agy", terminationReason="NO_TOOL_CALL")
        self.assertEqual(json.loads(res.stdout)["decision"], "continue")
        res = self.stop(cli="agy", terminationReason="USER_CANCELED")
        self.assertEqual(json.loads(res.stdout), {})


class TestAdapterPayloads(HookCase):
    TEST = "tests/acceptance/pay.test.ts"

    def test_codex_apply_patch_checks_every_file(self):
        def patch(*files):
            body = "".join(f"*** Update File: {f}\n@@\n-x\n+git push\n" for f in files)
            return {"tool_name": "apply_patch", "tool_input": {"command": f"*** Begin Patch\n{body}*** End Patch"}}

        self.assertEqual(self.adapter("codex", "pre", patch("src/pay.ts", self.TEST)).returncode, 2)
        # Patch text is content, not a command: "git push" inside it must not trip the git guard
        self.assertEqual(self.adapter("codex", "pre", patch("src/pay.ts")).returncode, 0)

    def test_agy_denies_with_json_and_stays_neutral_when_allowed(self):
        def call(name, **args):
            return self.adapter("agy", "pre", {"toolCall": {"name": name, "args": args}})

        for res in (
            call("replace_file_content", TargetFile=str(self.repo / self.TEST)),
            call("edit_file", Path=str(self.repo / self.TEST)),  # agy 1.6
            call("run_command", CommandLine="rm pay.test.ts", Cwd=str(self.repo / "tests/acceptance")),
            call("run_command", CommandLine="git push origin main"),
        ):
            self.assertEqual(res.returncode, 0)
            self.assertEqual(json.loads(res.stdout)["decision"], "deny")
        for res in (call("view_file", AbsolutePath=str(self.repo / self.TEST)), call("run_command", CommandLine="ls")):
            self.assertEqual(json.loads(res.stdout), {})

    def test_opencode_and_pi_argument_shapes(self):
        for tool, args in (
            ("edit", {"filePath": self.TEST}),
            ("edit", {"path": self.TEST}),
            ("bash", {"command": "rm pay.test.ts", "workdir": "tests/acceptance"}),
            ("apply_patch", {"patchText": f"*** Begin Patch\n*** Delete File: {self.TEST}\n*** End Patch"}),
        ):
            res = self.adapter("generic", "pre", {"tool_name": tool, "tool_input": args})
            self.assertEqual(res.returncode, 2, (tool, args))
        res = self.adapter("generic", "pre", {"tool_name": "read", "tool_input": {"filePath": self.TEST}})
        self.assertEqual(res.returncode, 0)

    def test_post_edit_violations_reach_agy(self):
        self.write("src/bad.ts", "const x: any = 1;\n")
        res = self.adapter("agy", "post", {"toolCall": {"name": "write_to_file", "args": {"TargetFile": "src/bad.ts"}}})
        self.assertIn("forbidden 'any'", json.loads(res.stdout)["overwriteResult"])

    def test_malformed_payloads_do_not_crash(self):
        for payload in ({}, {"tool_input": None}, {"tool_input": "ls"}, {"toolCall": None}):
            self.assertEqual(self.adapter("codex", "pre", payload).returncode, 0, payload)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_opencode_plugin_end_to_end(self):
        script = """
        const { default: plugin } = await import(process.argv[1]);
        const prompts = [], toasts = [];
        const client = { session: { promptAsync: async (p) => prompts.push(p) },
                         tui: { showToast: async (t) => toasts.push(t) } };
        const h = await plugin.server({ client, directory: process.cwd() });
        const edit = (filePath) => h["tool.execute.before"]({ tool: "edit", sessionID: "s" }, { args: { filePath } })
          .then(() => "ok", () => "blocked");
        const idle = (sessionID) => h.event({ event: { type: "session.idle", properties: { sessionID } } });
        const push = (sessionID) => h["tool.execute.before"](
          { tool: "bash", sessionID }, { args: { command: "git push" } }).then(() => "ok", () => "blocked");
        await h["chat.message"]({ sessionID: "ops", agent: "devops" });
        await h["chat.message"]({ sessionID: "b", agent: "build" });
        const pushes = [await push("ops"), await push("b"), await push("unknown")];
        const first = [await edit("tests/acceptance/pay.test.ts"), await edit("src/pay.ts")];
        await h["tool.execute.after"]({ tool: "edit", sessionID: "s", args: { filePath: "src/pay.ts" } }, {});
        await h.event({ event: { type: "session.created", properties: { info: { id: "kid", parentID: "s" } } } });
        await idle("kid");
        for (let i = 0; i < 3; i++) await idle("s");
        console.log(JSON.stringify([pushes, first, prompts.length, toasts.length]));
        """
        # Symlinked, as the installer does it
        link = self.state / "spec-harness.mjs"
        link.symlink_to(HOOKS_DIR / "adapters/opencode.js")
        res = self.run_cmd(["node", "--input-type=module", "-e", script, str(link)], {}, SPEC_VERIFY_CMD="false")
        self.assertEqual(res.stdout.strip(), '[["ok","blocked","blocked"],["blocked","ok"],2,1]', res.stderr)


class TestPushAuthority(HookCase):
    def push(self, command="git push origin main", agent=None, cli="claude", **env):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        if agent:
            payload["agent_type"] = agent
        return self.adapter(cli, "pre", payload, **env).returncode

    def test_only_the_devops_agent_or_role_may_push(self):
        for cli in ("claude", "codex", "generic"):
            self.assertEqual(self.push(cli=cli, agent="devops"), 0, cli)
        self.assertEqual(self.push(), 2)
        for agent in ("dev", "my-devops", "devops2"):
            self.assertEqual(self.push(agent=agent), 2, agent)
        self.assertEqual(self.push(SPEC_AGENT_ROLE="devops"), 0)
        self.assertEqual(self.push(agent="devops", SPEC_AGENT_ROLE="dev"), 2)
        self.assertEqual(self.push("agent_type=devops SPEC_AGENT_ROLE=devops git push"), 2)

    def test_force_push_is_blocked_even_for_devops(self):
        for command in ("git push --force", "git push -f origin main", "git push origin main --force",
                        "git push --force-with-lease", "git push -uf origin x", "git push origin +main",
                        "git -C /repo push -f"):
            self.assertEqual(self.push(command, agent="devops"), 2, command)
        for command in ("git push -u origin feat-f", "git push --follow-tags", "git push origin main && rm -f x"):
            self.assertEqual(self.push(command, agent="devops"), 0, command)


class TestInstallHooks(unittest.TestCase):
    def install(self, home):
        return subprocess.run([sys.executable, str(REPO_ROOT / "scripts/install-hooks.py"), "--home", str(home)],
                              capture_output=True, text=True)

    def test_merges_is_idempotent_and_skips_missing_clis(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".codex").mkdir()
            (home / ".claude").mkdir()
            mine = {"matcher": "x", "hooks": [{"type": "command", "command": "mine"}]}
            (home / ".claude/settings.json").write_text(json.dumps({"model": "m", "hooks": {"Stop": [mine]}}))
            self.assertEqual(self.install(home).returncode, 0)
            first = (home / ".claude/settings.json").read_text()
            config = json.loads(first)
            self.assertEqual(config["model"], "m")
            self.assertEqual(config["hooks"]["Stop"][0], mine)
            self.assertEqual(len(config["hooks"]["Stop"]), 2)
            self.assertTrue((home / ".codex/hooks.json").exists())
            self.assertFalse((home / ".pi").exists())
            self.install(home)
            self.assertEqual((home / ".claude/settings.json").read_text(), first)

    def test_installs_omp_extension_when_omp_agent_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".omp/agent").mkdir(parents=True)
            res = self.install(home)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            ext = home / ".omp/agent/extensions/spec-harness.ts"
            self.assertTrue(ext.is_symlink())
            self.assertEqual(ext.resolve(), (REPO_ROOT / "hooks/adapters/pi.ts").resolve())

    def test_invalid_config_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            (home / ".claude/settings.json").write_text("{ // comment\n}")
            res = self.install(home)
            self.assertEqual(res.returncode, 1)
            self.assertEqual((home / ".claude/settings.json").read_text(), "{ // comment\n}")


if __name__ == "__main__":
    unittest.main()
