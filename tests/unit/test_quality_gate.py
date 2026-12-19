#!/usr/bin/env python3
"""Offline tests for skills/quality-gate/scripts/quality-gate.cjs, with fake npm/npx commands."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "skills/quality-gate/scripts/quality-gate.cjs"

# Each fake copies a prepared report into place, or fails when told to
FAKE_NPM = """#!/bin/sh
[ "$2" = "$FAIL" ] && exit 1
[ "$2" = "test:coverage" ] && [ -f lcov.next ] && mkdir -p coverage && cp lcov.next coverage/lcov.info
exit 0
"""
FAKE_NPX = """#!/bin/sh
[ "$FAIL" = "stryker" ] && exit 1
[ -f mutation.next ] && mkdir -p reports/mutation && cp mutation.next reports/mutation/mutation.json
exit 0
"""


@unittest.skipUnless(shutil.which("node"), "node not available")
class TestQualityGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("scripts", "config", "bin"):
            (self.root / name).mkdir()
        shutil.copy(SCRIPT, self.root / "scripts")
        for name, text in (("npm", FAKE_NPM), ("npx", FAKE_NPX)):
            path = self.root / "bin" / name
            path.write_text(text)
            path.chmod(0o755)
        self.thresholds = self.root / "config/quality_thresholds.json"
        self.reports()

    def reports(self, lines=(9, 10), branches=(3, 4), mutants=("Killed", "Killed", "Timeout", "Survived")):
        # Split over two files, to check that totals are summed
        (self.root / "lcov.next").write_text(
            f"SF:a.ts\nLF:{lines[1]}\nLH:{lines[0]}\nBRF:{branches[1]}\nBRH:{branches[0]}\nend_of_record\n"
            "SF:b.ts\nLF:0\nLH:0\nBRF:0\nBRH:0\nend_of_record\n")
        files = {"a.ts": {"mutants": [{"status": m} for m in mutants[:2]]},
                 "b.ts": {"mutants": [{"status": m} for m in mutants[2:]]}}
        (self.root / "mutation.next").write_text(json.dumps({"files": files}))

    def gate(self, fail=""):
        return subprocess.run(["node", "scripts/quality-gate.cjs"], cwd=self.root, capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAIL": fail})

    def saved(self):
        return json.loads(self.thresholds.read_text())

    def save(self, line, branch, kill):
        self.thresholds.write_text(
            json.dumps({"lineCoverage": line, "branchCoverage": branch, "mutationKillRatio": kill}))

    def test_first_run_records_baseline(self):
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.saved(), {"lineCoverage": 90, "branchCoverage": 75, "mutationKillRatio": 75})

    def test_ratchets_up_but_never_down(self):
        self.save(80, 75, 75)
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.saved()["lineCoverage"], 90)
        self.reports(lines=(8, 10), branches=(4, 4))
        res = self.gate()
        self.assertEqual(res.returncode, 1)
        self.assertIn("[FAIL]", res.stdout)
        self.assertEqual(self.saved(), {"lineCoverage": 90, "branchCoverage": 75, "mutationKillRatio": 75})

    def test_each_metric_can_fail_the_gate(self):
        for thresholds in ((91, 0, 0), (0, 76, 0), (0, 0, 76)):
            self.save(*thresholds)
            self.assertEqual(self.gate().returncode, 1, thresholds)

    def test_untestable_mutants_do_not_count_and_uncovered_ones_do(self):
        self.reports(mutants=("Killed", "CompileError", "Ignored", "RuntimeError", "NoCoverage"))
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.saved()["mutationKillRatio"], 50)

    def test_repeating_fractions_stay_reachable(self):
        self.reports(mutants=("Killed", "Killed", "Survived"))
        for _ in range(2):
            self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.saved()["mutationKillRatio"], 66.66)

    def test_code_without_branches_passes(self):
        self.reports(branches=(0, 0))
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.saved()["branchCoverage"], 100)

    def test_tool_failures_and_stale_reports_fail_the_gate(self):
        self.assertEqual(self.gate().returncode, 0)  # leaves good reports behind
        before = self.thresholds.read_text()
        for step in ("lint", "test:coverage", "stryker"):
            self.assertEqual(self.gate(fail=step).returncode, 1, step)
        for report in ("lcov.next", "mutation.next"):
            (self.root / report).unlink()
            res = self.gate()
            self.assertEqual(res.returncode, 1, report)
            self.assertIn("did not write", res.stderr)
            self.reports()
        self.assertEqual(self.thresholds.read_text(), before)

    def test_empty_reports_and_bad_thresholds_fail(self):
        self.reports(lines=(0, 0))
        self.assertIn("no measured lines", self.gate().stderr)
        self.reports(mutants=("Ignored", "Ignored"))
        self.assertIn("no testable mutants", self.gate().stderr)
        self.reports()
        self.thresholds.write_text('{"lineCoverage": "90"}')
        self.assertIn("needs a number", self.gate().stderr)
        self.thresholds.write_text("{oops")
        self.assertEqual(self.gate().returncode, 1)


if __name__ == "__main__":
    unittest.main()
