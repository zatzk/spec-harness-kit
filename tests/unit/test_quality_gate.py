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
[ "$2" = "$FAIL" ] && exit 1
if [ "$2" = "jscpd" ]; then
  [ -f jscpd.next ] && mkdir -p reports/jscpd && cp jscpd.next reports/jscpd/jscpd-report.json
  exit 0
fi
[ -f mutation.next ] && mkdir -p reports/mutation && cp mutation.next reports/mutation/mutation.json
exit 0
"""


def scores(line, branch, kill, duplicated):
    return {"duplicatedLines": duplicated, "lineCoverage": line, "branchCoverage": branch, "mutationKillRatio": kill}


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

    def reports(self, lines=(9, 10), branches=(3, 4), mutants=("Killed", "Killed", "Timeout", "Survived"),
                duplicated=10, sources=2):
        # Split over two files, to check that totals are summed
        (self.root / "lcov.next").write_text(
            f"SF:a.ts\nLF:{lines[1]}\nLH:{lines[0]}\nBRF:{branches[1]}\nBRH:{branches[0]}\nend_of_record\n"
            "SF:b.ts\nLF:0\nLH:0\nBRF:0\nBRH:0\nend_of_record\n")
        (self.root / "jscpd.next").write_text(
            json.dumps({"statistics": {"total": {"duplicatedLines": duplicated, "sources": sources}}}))
        files = {"a.ts": {"mutants": [{"status": m} for m in mutants[:2]]},
                 "b.ts": {"mutants": [{"status": m} for m in mutants[2:]]}}
        (self.root / "mutation.next").write_text(json.dumps({"files": files}))

    def gate(self, fail=""):
        return subprocess.run(["node", "scripts/quality-gate.cjs"], cwd=self.root, capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAIL": fail})

    def saved(self):
        return json.loads(self.thresholds.read_text())

    def save(self, line, branch, kill, duplicated=10):
        self.thresholds.write_text(json.dumps(scores(line, branch, kill, duplicated)))

    def test_first_run_records_baseline(self):
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.saved(), scores(90, 75, 75, 10))

    def test_ratchets_up_but_never_down(self):
        self.save(80, 75, 75)
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.saved()["lineCoverage"], 90)
        self.reports(lines=(8, 10), branches=(4, 4))
        res = self.gate()
        self.assertEqual(res.returncode, 1)
        self.assertIn("[FAIL]", res.stdout)
        self.assertEqual(self.saved(), scores(90, 75, 75, 10))

    def test_each_metric_can_fail_the_gate(self):
        for thresholds in ((91, 0, 0), (0, 76, 0), (0, 0, 76)):
            self.save(*thresholds)
            self.assertEqual(self.gate().returncode, 1, thresholds)

    def test_duplicated_lines_may_only_go_down(self):
        self.save(90, 75, 75, duplicated=9)
        res = self.gate()
        self.assertEqual(res.returncode, 1)
        self.assertRegex(res.stdout, r"Duplicated lines: +10 +\(threshold 9\) +\[FAIL\]")
        self.reports(duplicated=0)
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.saved()["duplicatedLines"], 0)
        self.reports(duplicated=1)  # a saved 0 is a limit, not a missing one
        self.assertEqual(self.gate().returncode, 1)

    def test_new_metric_gets_a_baseline_in_an_existing_project(self):
        self.thresholds.write_text(json.dumps({"lineCoverage": 90, "branchCoverage": 75, "mutationKillRatio": 75}))
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.saved(), scores(90, 75, 75, 10))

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
        for step in ("lint", "jscpd", "test:coverage", "stryker"):
            self.assertEqual(self.gate(fail=step).returncode, 1, step)
        for report in ("jscpd.next", "lcov.next", "mutation.next"):
            (self.root / report).unlink()
            res = self.gate()
            self.assertEqual(res.returncode, 1, report)
            self.assertIn("did not write", res.stderr)
            self.reports()
        self.assertEqual(self.thresholds.read_text(), before)

    def test_empty_reports_and_bad_thresholds_fail(self):
        self.reports(lines=(0, 0))
        self.assertIn("no measured lines", self.gate().stderr)
        self.reports(sources=0, duplicated=0)
        self.assertIn("contains no files", self.gate().stderr)
        self.reports(mutants=("Ignored", "Ignored"))
        self.assertIn("no testable mutants", self.gate().stderr)
        self.reports()
        self.thresholds.write_text('{"lineCoverage": "90"}')
        self.assertIn("needs a number", self.gate().stderr)
        self.thresholds.write_text("{oops")
        self.assertEqual(self.gate().returncode, 1)


if __name__ == "__main__":
    unittest.main()
