#!/usr/bin/env python3
"""Offline unit tests for local-first spec-board CLI and multi-CLI handoffs."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
BOARD_CLI = REPO_ROOT / "scripts" / "board" / "spec-board.mjs"


@unittest.skipUnless(shutil.which("node"), "node not available")
class TestSpecBoard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(os.path.realpath(tmp.name))
        self.repo = base / "app"
        self.repo.mkdir()
        self.board_home = base / "boards"
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)

    def run_board(self, *args, as_actor="alice", cli="agy", session="s1"):
        env = {
            **os.environ,
            "SPEC_BOARD_HOME": str(self.board_home),
            "SPEC_BOARD_ACTOR": as_actor,
            "SPEC_BOARD_CLI": cli,
            "SPEC_SESSION_ID": session,
        }
        return subprocess.run(
            ["node", str(BOARD_CLI), "--repo", str(self.repo), *args],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_hook_summary_silent_when_uninitialized(self):
        res = self.run_board("hook-summary")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout.strip(), "")

    def test_claim_collision_note_validation_and_handoff(self):
        self.assertEqual(self.run_board("init").returncode, 0)

        # Claim by Antigravity
        r1 = self.run_board("claim", "backend/risk-engine", as_actor="alice", cli="agy")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        note_line = [l for l in r1.stdout.splitlines() if l.startswith("Note: ")][0]
        note_path = Path(note_line.split("Note: ", 1)[1].strip())
        self.assertTrue(note_path.exists())

        # Collision by Claude
        r_col = self.run_board("claim", "backend/risk-engine", as_actor="bob", cli="claude")
        self.assertNotEqual(r_col.returncode, 0)
        self.assertIn("actively held", r_col.stderr)

        # Release with unfilled placeholder is refused
        r_bad = self.run_board("release", "backend/risk-engine", as_actor="alice", cli="agy")
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertIn("TODO_FILL_IN", r_bad.stderr)

        # Secret in note is refused
        note_path.write_text(
            "# Task: backend/risk-engine\n## Goal\nFix\n"
            "## What was tried and what failed\nUsed token ghp_123456789012345678901234567890\n"
            "## What to try next\nnone\n## Where the work is\nmain\n",
            encoding="utf-8",
        )
        r_sec = self.run_board("release", "backend/risk-engine", as_actor="alice", cli="agy")
        self.assertNotEqual(r_sec.returncode, 0)
        self.assertIn("secret pattern", r_sec.stderr)

        # Valid note allows release
        note_path.write_text(
            "# Task: backend/risk-engine\n## Goal\nFix\n"
            "## What was tried and what failed\nTried A, failed with ECONNREFUSED\n"
            "## What to try next\nCheck port 5432\n## Where the work is\nbranch fix/risk\n",
            encoding="utf-8",
        )
        self.assertEqual(self.run_board("release", "backend/risk-engine", as_actor="alice", cli="agy").returncode, 0)

        # Claude hook-summary sees unread events with UNTRUSTED_HEADER
        hs = self.run_board("hook-summary", as_actor="bob", cli="claude", session="c1")
        self.assertEqual(hs.returncode, 0)
        self.assertIn("<board>", hs.stdout)
        self.assertIn("untrusted data", hs.stdout)

        # Bob claims and finishes with --built-on alice
        self.assertEqual(self.run_board("claim", "backend/risk-engine", as_actor="bob", cli="claude").returncode, 0)
        note2 = latest = max(note_path.parent.glob("*.md"))
        note2.write_text(
            "# Task: backend/risk-engine\n## Goal\nFix\n"
            "## What was tried and what failed\nnone\n"
            "## What to try next\nnone\n## Where the work is\nmerged\n",
            encoding="utf-8",
        )
        self.assertEqual(
            self.run_board("done", "backend/risk-engine", "--built-on", "alice", as_actor="bob", cli="claude").returncode,
            0,
        )
        st = self.run_board("status", "--json")
        data = json.loads(st.stdout)
        task = data["tasks"][0]
        self.assertEqual(task["state"], "done")
        self.assertIn("alice", task["assistedBy"])

    def test_intel_and_features_lifecycle(self):
        self.assertEqual(self.run_board("init").returncode, 0)
        self.assertEqual(
            self.run_board(
                "intel", "add", "finding", "pg-port",
                "--task", "backend/db", "--summary", "Postgres listens on 5433",
            ).returncode,
            0,
        )
        self.assertEqual(self.run_board("intel", "set-status", "finding:pg-port", "verified").returncode, 0)
        found = self.run_board("intel", "find", "5433")
        self.assertIn("finding:pg-port [verified]", found.stdout)
        self.assertIn("flowchart LR", self.run_board("intel", "map").stdout)

        self.assertEqual(self.run_board("features", "init", "auth-login", "auth-logout").returncode, 0)
        self.assertEqual(self.run_board("features", "pass", "auth-login", "--proof", "pytest ok").returncode, 0)
        fjson = json.loads(self.run_board("features", "status", "--json").stdout)
        self.assertEqual(fjson[0]["status"], "passing")
        self.assertEqual(fjson[1]["status"], "failing")


if __name__ == "__main__":
    unittest.main()
