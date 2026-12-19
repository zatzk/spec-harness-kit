#!/usr/bin/env node
// Quality gate for JS/TS projects: lint, coverage and mutation score against a ratchet.
// Copy to <project>/scripts/quality-gate.cjs. Needs npm scripts "lint" and "test:coverage"
// (lcov reporter) and a Stryker config with the "json" reporter.
//
// Scores may never drop below config/quality_thresholds.json. The first run records the
// baseline; later improvements raise it. Commit that file.
// Exit codes: 0 = passed, 1 = failed. Any crash or missing report counts as failed.
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const THRESHOLDS = path.join(ROOT, 'config/quality_thresholds.json');
const LCOV = path.join(ROOT, 'coverage/lcov.info');
const MUTATION = path.join(ROOT, 'reports/mutation/mutation.json');

const METRICS = {
  lineCoverage: 'Line coverage',
  branchCoverage: 'Branch coverage',
  mutationKillRatio: 'Mutation kill ratio',
};

function parseLcov(text) {
  const total = { LF: 0, LH: 0, BRF: 0, BRH: 0 };
  for (const [, key, value] of text.matchAll(/^(LF|LH|BRF|BRH):(\d+)\s*$/gm)) total[key] += Number(value);
  if (total.LF === 0) throw new Error('coverage report contains no measured lines');
  return {
    lineCoverage: percent(total.LH, total.LF),
    branchCoverage: total.BRF === 0 ? 100 : percent(total.BRH, total.BRF), // code without branches
  };
}

// Same formula as Stryker's own "mutation score": ignored and non-compiling mutants do not count.
function calculateStrykerKillRatio(report) {
  const counts = {};
  for (const file of Object.values(report.files)) {
    for (const { status } of file.mutants) counts[status] = (counts[status] || 0) + 1;
  }
  const detected = (counts.Killed || 0) + (counts.Timeout || 0);
  const valid = detected + (counts.Survived || 0) + (counts.NoCoverage || 0);
  if (valid === 0) throw new Error('mutation report contains no testable mutants; check "mutate" in the Stryker config');
  return percent(detected, valid);
}

// Rounded down, so a saved score is always reachable again
function percent(part, whole) {
  return Math.floor((part * 10000) / whole) / 100;
}

function run(command, args) {
  console.log(`\n> ${command} ${args.join(' ')}`);
  const res = spawnSync(command, args, { cwd: ROOT, stdio: 'inherit', shell: process.platform === 'win32' });
  if (res.status !== 0) throw new Error(`"${command} ${args.join(' ')}" failed (${res.error?.message || `exit ${res.status}`})`);
}

// Runs a tool and returns the report it wrote. The old report is removed first, so a tool
// that writes nothing can never be judged on a previous run.
function freshReport(file, command, args) {
  fs.rmSync(file, { force: true });
  run(command, args);
  if (!fs.existsSync(file)) throw new Error(`"${command} ${args.join(' ')}" did not write ${path.relative(ROOT, file)}`);
  return fs.readFileSync(file, 'utf8');
}

function readThresholds() {
  if (!fs.existsSync(THRESHOLDS)) return {};
  const saved = JSON.parse(fs.readFileSync(THRESHOLDS, 'utf8'));
  for (const key of Object.keys(METRICS)) {
    if (typeof saved[key] !== 'number') throw new Error(`${path.relative(ROOT, THRESHOLDS)} needs a number for "${key}"`);
  }
  return saved;
}

function main() {
  const thresholds = readThresholds();
  run('npm', ['run', 'lint']);
  const scores = parseLcov(freshReport(LCOV, 'npm', ['run', 'test:coverage']));
  scores.mutationKillRatio = calculateStrykerKillRatio(
    JSON.parse(freshReport(MUTATION, 'npx', ['--no-install', 'stryker', 'run'])),
  );

  console.log('\nQuality Gates\n=============');
  let failed = false;
  const next = { ...thresholds };
  for (const [key, label] of Object.entries(METRICS)) {
    const min = thresholds[key];
    const ok = min === undefined || scores[key] >= min;
    failed ||= !ok;
    next[key] = Math.max(scores[key], min ?? 0);
    const target = min === undefined ? 'baseline' : `threshold ${min}%`;
    console.log(`${`${label}:`.padEnd(22)}${`${scores[key]}%`.padEnd(9)}(${target})  [${ok ? 'PASS' : 'FAIL'}]`);
  }
  if (failed) throw new Error('a score dropped below its threshold; add tests or fix the code, do not lower the threshold');

  if (JSON.stringify(next) !== JSON.stringify(thresholds)) {
    fs.mkdirSync(path.dirname(THRESHOLDS), { recursive: true });
    fs.writeFileSync(THRESHOLDS, `${JSON.stringify(next, null, 2)}\n`);
    console.log(`Saved new thresholds to ${path.relative(ROOT, THRESHOLDS)}; commit this file.`);
  }
  console.log('All quality gates passed.');
}

try {
  main();
} catch (error) {
  console.error(`\nQuality gate FAILED: ${error.message}`);
  process.exit(1);
}
