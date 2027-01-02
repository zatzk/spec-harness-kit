---
name: grilling
description: Grill the user relentlessly about a plan, decision, or idea. Use when the user wants to stress-test their thinking, or uses any 'grill' trigger phrases.
---

Interview the user relentlessly until you reach a shared understanding. Map this as a **design tree**: every decision branches into the decisions that hang off it.

Work the tree in **rounds**. The **frontier** is every decision whose prerequisites are already settled: the questions you can ask _now_ without guessing at answers you haven't heard yet. Ask the whole frontier in one round: number each question and give your recommended answer. Then wait for the user's answers before the next round.

Format a round like so:

```
❓ **Q1** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>

---

❓ **Q2** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>
```

Word each question so "yes" accepts your recommended answer.

Each round the user answers reshapes the tree: settled decisions push the frontier outward and unblock questions that depended on them. A **consequential** answer settles only after it survives a [counterexample](#counterexamples). Recompute the frontier and ask the next round. A question whose answer depends on another question still open in this round belongs to a _later_ round, not this one.

Finding _facts_ is your job, never the user's. When a frontier question needs a fact from the environment (filesystem, tools, etc.), dispatch a sub-agent to find it; don't ask the user for anything you could look up yourself. Don't block on it: a running exploration is an unsettled prerequisite, so only the questions downstream of it wait for the sub-agent to report; ask the rest of the frontier now. The _decisions_ are the user's: put each to them and wait.

## Counterexamples

An answer is **consequential** when getting it wrong would lose or corrupt data, break a guarantee, or be expensive to reverse. Try to break every one of these before the next round, including the ones that accepted your own recommendation. Preferences and cheap-to-reverse choices settle as answered.

1. Read the answer in its strongest form and name the property it has to preserve.
2. Build one ordinary case, then a **counterexample**: change a single assumption the answer relies on, using inputs or events that can really occur here. Look for whatever already rules it out, and keep only a reachable one.
3. Run both where you can, against the real code or a throwaway model, in a temporary directory. Take the expected result from the property, not from the code. Tag the evidence `[run]` (the real code), `[model]`, `[read]` (traced through source) or `[reasoned]`.

Open the next round with the results:

```
💥 **Q1** - **<question title>** must preserve: <property>
- Ordinary: <case> → <result>
- Counterexample: <case> → expected <x>, got <y> [run]
```

- **It breaks:** the decision returns to the frontier. Ask it again with the counterexample in the question, and replay the earlier counterexamples on that branch against the revised answer.
- **It only costs something:** that is a trade-off, and the user's to accept. Ask.
- **It survives:** say in one line which cases it survived, and settle it. Surviving is a good result; hold the answer to requirements the user actually has.

## Done

The session is done when the frontier is empty: every branch of the design tree visited, every consequential answer tested, nothing left silently assumed. Close with the properties that must hold and the counterexample that tested each, so a spec can carry them as invariants. Do not act on any of it until the user confirms you have reached a shared understanding.
