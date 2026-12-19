---
name: quality-gate
description: Playbook for setting up and running quantitative quality gates, including line/branch coverage, duplicate code, cyclomatic complexity, class/method size metrics, and mutation testing with ratcheting across multiple tech stacks.
allowed-tools:
  - "Read"
  - "Write"
  - "Run"
---

# Quality Gates and Mutation Testing Playbook

This skill provides step-by-step guidance on setting up and running automated **Quality Gates** and **Mutation Testing** in a project using SPEC-HARNESS-KIT. 

AI code generation is fast but prone to logical blind spots, code bloating, and superficial testing (tests that execute code but assert nothing). Quality gates act as a quantitative "fence" that code must clear before it can be committed or pushed.

---

## 📐 Core Quality Gate Pillars

A standard quality gate validates the codebase along five metrics:

| Metric | Target | Focus | Tools by Language |
| :--- | :--- | :--- | :--- |
| **Test Coverage** | Line $\ge 95\%$, Branch $\ge 90\%$ | Execution path verification | `SimpleCov` (Ruby), `Vitest/Jest/c8` (JS/TS), `pytest-cov` (Python), `JaCoCo` (Java/Kotlin), `go test -cover` (Go) |
| **Complexity** | Cyclomatic $\le 6$, ABC/Flog $\le 20$ | Logic readability & density | `RuboCop/Flog` (Ruby), `ESLint` (JS/TS), `ruff`/`radon` (Python), `Checkstyle` (JVM), `gocognit/gocyclo` (Go) |
| **Module Size** | Class length $\le 100$ lines, Method length $\le 15$ | Single Responsibility Principle | `RuboCop` (Ruby), `ESLint` (JS/TS), `ruff` (Python), `golangci-lint` (Go) |
| **Duplication** | **Duplicated lines $\le$ Ratchet Baseline** | Reusing code instead of copying it | [`jscpd`](https://github.com/kucherenko/jscpd) (150+ languages) |
| **Mutation Testing** | **Kill Ratio $\ge$ Ratchet Baseline** | Assertion check quality | `Mutant` (Ruby), `Stryker Mutator` (JS/TS), `mutmut` (Python), `PIT` / `pitest` (Java/Kotlin), `go-mutesting` (Go) |

---

## 🔄 The Ratchet Philosophy

Forcing a legacy or active codebase to hit $90\%$ mutation kill ratios or perfect coverage immediately is often unrealistic. Instead, implement a **ratchet mechanism**:
1. Run the quality gate metrics for the first time.
2. Save the resulting scores into a local config file (e.g., `config/quality_thresholds.json` or `.yaml`).
3. For all future runs, the command checks the current metrics against the config.
4. **Pass condition:** The current score must be $\ge$ the threshold ($\le$ for duplicated lines, where lower is better).
5. **Ratchet condition:** If the current score improves, write the new score to the config file (the ratchet only tightens).
6. **Fail condition:** If the score gets worse, exit with a non-zero code.

---

## 🛠 Tech Stack Setup Guides

### 1. JavaScript & TypeScript (Active Preset: `nextjs-react`)

TypeScript projects should use **Stryker Mutator** for mutation testing, **Vitest/Jest** for branch coverage, and **ESLint** for complexity metrics.

#### A. Install Dependencies
```bash
npm install --save-dev typescript vitest @vitest/coverage-v8 \
  @stryker-mutator/core @stryker-mutator/typescript-checker @stryker-mutator/vitest-runner \
  eslint typescript-eslint eslint-plugin-sonarjs jscpd
```

Add the two npm scripts the gate calls:
```json
{
  "scripts": {
    "lint": "eslint src",
    "test:coverage": "vitest run --coverage"
  }
}
```

#### B. Configure ESLint (`eslint.config.mjs`) and Coverage (`vitest.config.ts`)
```javascript
import sonarjs from "eslint-plugin-sonarjs";
import tseslint from "typescript-eslint";

export default tseslint.config(
  ...tseslint.configs.recommended,
  sonarjs.configs.recommended,
  {
    rules: {
      complexity: ["error", 6],
      "max-lines-per-function": ["warn", { max: 15, skipBlankLines: true, skipComments: true }],
      "max-lines": ["error", { max: 100, skipBlankLines: true, skipComments: true }],
    },
  },
  { files: ["**/*.test.*"], rules: { "max-lines-per-function": "off", "max-lines": "off" } },
);
```
The gate reads `coverage/lcov.info`, so the `lcovonly` (or `lcov`) reporter is required:
```typescript
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: { coverage: { provider: "v8", include: ["src/**"], reporter: ["text", "lcovonly"] } },
});
```

#### C. Configure Stryker (`stryker.config.json`)
The `json` reporter is required. Keep `break` at `null`: the gate does the comparison, and treats any non-zero exit as a crash.
```json
{
  "packageManager": "npm",
  "reporters": ["clear-text", "json"],
  "testRunner": "vitest",
  "checkers": ["typescript"],
  "coverageAnalysis": "perTest",
  "tsconfigFile": "tsconfig.json",
  "mutate": ["src/**/*.ts", "src/**/*.tsx", "!src/**/*.test.ts", "!src/**/*.test.tsx", "!src/**/__mocks__/**"],
  "thresholds": { "high": 80, "low": 60, "break": null }
}
```

#### D. Configure Duplicate Detection (`.jscpd.json`)
List every folder with source code in `path`. Tests are left out, because they repeat themselves on purpose.
```json
{
  "path": ["src"],
  "ignore": ["**/*.test.*", "**/*.spec.*", "**/__mocks__/**", "**/generated/**"],
  "minLines": 5,
  "minTokens": 50
}
```
jscpd finds copied text, not the same logic written differently. It also skips git-ignored files and files over 1 MB.

#### E. Oxlint Anti-Slop Rules (Recommended for Vite / Oxlint Repos)
For TypeScript/JavaScript projects using Oxlint, prefer [`cloudflare/oxlint-config`](https://github.com/cloudflare/oxlint-config) (or selective vendored rules from [`dmmulroy/anti-slop`](https://github.com/dmmulroy/anti-slop) such as `no-chained-type-assertions`, `no-reduce-accumulator-copy`, `no-module-mocking`, `require-safety-comment-for-type-assertion`).

---

### 2. Go (Golang)

Go uses standard test coverage features, `gocognit`/`gocyclo` for complexity, and `go-mutesting` for mutation testing.

#### A. Install Quality Checkers
```bash
go install github.com/uudashr/gocognit/cmd/gocognit@latest
go install github.com/zimmski/go-mutesting/...@latest
```

#### B. Run Coverage & Complexity Checks
```bash
# Branch/Line Coverage (Go defaults to block coverage)
go test -coverprofile=coverage.out ./...
go tool cover -func=coverage.out

# Complexity Check
gocognit -over 6 .
```

#### C. Run Mutation Testing
```bash
go-mutesting ./...
```

---

### 3. Ruby

Ruby uses `SimpleCov` for branch coverage, `RuboCop` + `Flog` for complexity, and `Mutant` for mutation testing.

#### A. Install Gems
Add to `Gemfile`:
```ruby
gem "simplecov", require: false, group: :test
gem "flog", require: false, group: :test
gem "mutant-rspec", require: false, group: :test
```

#### B. Setup SimpleCov (`spec/spec_helper.rb`)
```ruby
require "simplecov"
SimpleCov.start "rails" do
  enable_coverage :branch
  add_filter "/spec/"
end
```

#### C. Run Mutant Command
```bash
bundle exec mutant run --integration rspec --use-opt-in-features --use-opensource -- MyNamespace::MyClass
```

---

### 4. Python

Python uses `pytest-cov` for branch coverage, `ruff` (`C901`) for McCabe complexity, and **`mutmut`** for mutation testing (pair with `hypothesis` for property-based fuzzing).

#### A. Install & Configure (`pyproject.toml`)
```bash
pip install pytest pytest-cov mutmut ruff hypothesis
```
```toml
[tool.ruff.lint]
select = ["C901"]
[tool.ruff.lint.mccabe]
max-complexity = 6

[tool.mutmut]
paths_to_mutate = ["src/"]
tests_dir = ["tests/"]
```

#### B. Run Coverage, Complexity & Mutation Gate
```bash
ruff check .
pytest --cov=src --cov-branch --cov-report=term-missing
mutmut run
mutmut results
```

---

### 5. Java / Kotlin (JVM)

JVM projects use **JaCoCo** for branch coverage and **PIT (`pitest`)** for bytecode mutation testing (pair with `jqwik` for property-based tests).

#### A. Maven (`pom.xml`) / Gradle (`build.gradle.kts`)
```xml
<plugin>
  <groupId>org.pitest</groupId>
  <artifactId>pitest-maven</artifactId>
  <version>1.17.1</version>
  <configuration>
    <targetClasses><param>com.example.domain.*</param></targetClasses>
    <targetTests><param>com.example.*</param></targetTests>
    <mutationThreshold>70</mutationThreshold>
  </configuration>
</plugin>
```

#### B. Run Coverage & Mutation Gate
```bash
mvn test jacoco:report org.pitest:pitest-maven:mutationCoverage
# or Gradle: ./gradlew test pitest
```

---

## 📝 Running the Quality Gate

For JS/TS, copy the ready-made script [`scripts/quality-gate.cjs`](scripts/quality-gate.cjs) to the project's `scripts/` folder. Do not rewrite it from memory:

```bash
node scripts/quality-gate.cjs
```

It runs lint, duplicate detection, coverage and mutation testing, then compares the scores with `config/quality_thresholds.json`:
- **First run:** records the current scores as the baseline. To demand more from the start, create the file yourself with `duplicatedLines`, `lineCoverage`, `branchCoverage` and `mutationKillRatio`. A metric missing from the file gets its baseline on the next run.
- **Later runs:** fail if any score gets worse, and tighten the saved score when it improves.
- **Crashes and missing reports** fail the gate. Old reports are deleted first, so they can never count as a pass.

Commit the script, `.jscpd.json` and the thresholds file. Once committed, the harness guards stop agents from editing them; the script itself can still tighten the thresholds.

> **Hook Integration:** Set `SPEC_VERIFY_CMD="node scripts/quality-gate.cjs"` so `hooks/stop-verify-gate.sh` enforces the ratchet before any agent session can finish. Mutation testing is slow on large codebases: check the run fits inside your CLI's hook timeout, because a hook that times out does not block. If it doesn't fit, use a faster command there and run the full gate in CI.

To also block on secrets and risky code patterns, put the [`security-scan`](../security-scan/SKILL.md) gate in front of it (it works for any language).

For other stacks, write an equivalent script (e.g. `bin/rake quality`) from the commands above, following the same rules. Duplicate detection works for most languages without a script; set the limit just above today's percentage:

```bash
npx jscpd --config .jscpd.json --threshold 3 --fail-on-empty
```

---

## 🤖 Agent Instructions for Quality Gates

When this skill is active, agents must:
1. **Never ship untested code.**
2. **Execute the local quality script** (`npm run quality`, `go test`, or equivalent) before marking any ticket, story, or PR as complete.
3. **Include the quality results table** directly in their final response. Example:
   ```
   Quality Gates
   =============
   Duplicated lines:    12      (Threshold: 12)     [PASS]
   Line coverage:       96.5%   (Threshold: 95.0%)  [PASS]
   Branch coverage:     92.1%   (Threshold: 90.0%)  [PASS]
   Mutation Kill Ratio: 71.4%   (Threshold: 70.0%)  [PASS]
   ESLint Complexity:   Passed                      [PASS]
   ```
4. If a gate fails, the agent must fix the code or write additional tests to cover the surviving mutations or branch cases. For duplicated lines, reuse or extract the shared code; never hide it with `jscpd:ignore` comments.
