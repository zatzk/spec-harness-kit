#!/usr/bin/env node
// Quality gate for JS/TS projects: lint, duplicate code, coverage and mutation score against a ratchet.
// Copy to <project>/scripts/quality-gate.cjs. Needs npm scripts "lint" and "test:coverage"
// (lcov reporter), a Stryker config with the "json" reporter and a .jscpd.json.
//
// Scores may never get worse than config/quality_thresholds.json. The first run records the
// baseline; later improvements tighten it. Commit that file.
// Exit codes: 0 = passed, 1 = failed. Any crash or missing report counts as failed.
const fs = require('fs');
const path = require('path');
const { execSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const THRESHOLDS = path.join(ROOT, 'config/quality_thresholds.json');
const LCOV = path.join(ROOT, 'coverage/lcov.info');
const MUTATION = path.join(ROOT, 'reports/mutation/mutation.json');

const DUPLICATION = path.join(ROOT, 'reports/jscpd/jscpd-report.json');

const METRICS = {
  // Lines, not a percentage: deleting unique code would raise a percentage
  duplicatedLines: { label: 'Duplicated lines', unit: '', lowerIsBetter: true },
  lineCoverage: { label: 'Line coverage', unit: '%' },
  branchCoverage: { label: 'Branch coverage', unit: '%' },
  mutationKillRatio: { label: 'Mutation kill ratio', unit: '%' },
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

function countDuplicatedLines(report) {
  const { sources, duplicatedLines } = report.statistics.total;
  if (!sources) {
    throw new Error('duplication report contains no files: check "path" and "ignore" in .jscpd.json, ' +
      'or lower "minTokens" if every file is still shorter than that');
  }
  return duplicatedLines;
}

// Rounded down, so a saved score is always reachable again
function percent(part, whole) {
  return Math.floor((part * 10000) / whole) / 100;
}

const OPTIONS = { cwd: ROOT, stdio: 'inherit' };
const STEPS = {
  lint: () => execSync('npm run lint', OPTIONS),
  duplication: () => execSync(
    'npx --no-install jscpd --config .jscpd.json --reporters console,json --output reports/jscpd', OPTIONS),
  coverage: () => execSync('npm run test:coverage', OPTIONS),
  mutation: () => execSync('npx --no-install stryker run', OPTIONS),
};

function run(step) {
  console.log(`\n> ${step}`);
  try {
    STEPS[step]();
  } catch (error) {
    throw new Error(`${step} step failed: ${error.message}`);
  }
}

// Runs a step and returns the report it wrote. The old report is removed first, so a tool
// that writes nothing can never be judged on a previous run.
function freshReport(step, file) {
  fs.rmSync(file, { force: true });
  run(step);
  if (!fs.existsSync(file)) throw new Error(`${step} step did not write ${path.relative(ROOT, file)}`);
  return fs.readFileSync(file, 'utf8');
}

function readThresholds() {
  if (!fs.existsSync(THRESHOLDS)) return {};
  const saved = JSON.parse(fs.readFileSync(THRESHOLDS, 'utf8'));
  for (const key of Object.keys(METRICS)) {
    // A metric without a saved score gets its baseline on this run
    if (key in saved && typeof saved[key] !== 'number') throw new Error(`${path.relative(ROOT, THRESHOLDS)} needs a number for "${key}"`);
  }
  return saved;
}

function main() {
  const thresholds = readThresholds();
  run('lint');
  const duplicatedLines = countDuplicatedLines(JSON.parse(freshReport('duplication', DUPLICATION)));
  const scores = { duplicatedLines, ...parseLcov(freshReport('coverage', LCOV)) };
  scores.mutationKillRatio = calculateStrykerKillRatio(JSON.parse(freshReport('mutation', MUTATION)));

  console.log('\nQuality Gates\n=============');
  let failed = false;
  const next = { ...thresholds };
  for (const [key, { label, unit, lowerIsBetter }] of Object.entries(METRICS)) {
    const score = scores[key];
    const limit = thresholds[key] ?? score;
    const best = lowerIsBetter ? Math.min(score, limit) : Math.max(score, limit);
    const ok = score === best;
    failed ||= !ok;
    next[key] = best;
    const target = key in thresholds ? `threshold ${limit}${unit}` : 'baseline';
    console.log(`${`${label}:`.padEnd(22)}${`${score}${unit}`.padEnd(9)}(${target})  [${ok ? 'PASS' : 'FAIL'}]`);
  }
  if (failed) throw new Error('a score got worse than its threshold; fix the code or add tests, do not loosen the threshold');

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
