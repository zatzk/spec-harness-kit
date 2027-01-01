#!/usr/bin/env node
// Local-first multi-CLI coordination board (Antigravity, Claude, Codex, OpenCode, Pi, OMP).
// Adapted from omaribrahim6/agent-comms (MIT).
import fs from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import {
  BoardError,
  DEFAULT_GROUPS,
  DEFAULT_INTEL_TYPES,
  DEFAULT_SECRET_PATTERNS,
  DEFAULT_TIMERS,
  UNTRUSTED_HEADER,
  boardDirFor,
  detectActor,
  detectCli,
  die,
  loadBoardConfig,
} from "./lib/config.mjs";
import { addIntel, allIntel, intelGraph, setIntelStatus } from "./lib/intel.mjs";
import { TASK_ID, buildState } from "./lib/state.mjs";
import {
  advanceCursor,
  appendEvent,
  createNoteTemplate,
  latestNoteFor,
  readEvents,
  refuseSecrets,
  unreadEvents,
  validateNote,
  writeAtomic,
} from "./lib/store.mjs";

function parseGlobal(argv) {
  const { values, positionals } = parseArgs({
    args: argv,
    allowPositionals: true,
    strict: false,
    options: {
      repo: { type: "string" },
      as: { type: "string" },
      cli: { type: "string" },
      worker: { type: "string" },
      session: { type: "string" },
      help: { type: "boolean", short: "h" },
    },
  });
  return {
    globals: {
      repo: values.repo || process.cwd(),
      actor: detectActor(values.as, values.worker),
      cli: detectCli(values.cli),
      sessionId: values.session || (process.env.SPEC_SESSION_ID ? process.env.SPEC_SESSION_ID : "default"),
      help: Boolean(values.help),
    },
    rest: positionals,
    rawArgs: argv,
  };
}

function requireBoard(cwd) {
  const { root, boardDir } = boardDirFor(cwd);
  const cfg = loadBoardConfig(boardDir);
  if (!cfg) die(`board not initialized for ${root}. Run: spec-board init`);
  return { root, boardDir, cfg };
}

function requireTaskId(id) {
  if (!TASK_ID.test(id || "")) die(`invalid task id "${id || ""}" (expected <group>/<id>, e.g. backend/rate-limits)`);
  return id;
}

function featuresPath(boardDir) {
  return path.join(boardDir, "features.json");
}

function loadFeatures(boardDir) {
  const f = featuresPath(boardDir);
  return fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, "utf8")) : [];
}

function helpText() {
  return `spec-board — local-first multi-CLI coordination board

Commands:
  init [--groups a,b] [--intel-types a,b]
  claim <group/id>
  continue <group/id> [--note <path>]
  release <group/id> [--note <path>]
  done <group/id> [--note <path>] [--built-on <actor,...>]
  stuck <group/id> "<reason>"
  reverse <group/id> "<reason>"
  status [--open | --mine | --json]
  read [-n N] [--unread]
  intel add <type> <name> --task <group/id> --summary "..." [--source s] [--scope repo|branch|global] [--status untested|verified|dead]
  intel find <words...> | show <type:name> | list [--type t] [--status s] | set-status <type:name> <status> | map
  features init <id...> | add <id> "<desc>" | pass <id> --proof "<cmd>" | status [--json]
  hook-summary [--event session-start|prompt]

Global flags: --repo <path> --as <actor> --cli <name> --worker <N> --session <id>`;
}

async function main() {
  const { globals, rawArgs } = parseGlobal(process.argv.slice(2));
  const cmdArgs = rawArgs.filter((a, i) => {
    const prev = rawArgs[i - 1];
    if (["--repo", "--as", "--cli", "--worker", "--session"].includes(a)) return false;
    if (["--repo", "--as", "--cli", "--worker", "--session"].includes(prev)) return false;
    return true;
  });

  const [cmd = "help", ...subArgs] = cmdArgs;
  if (globals.help || cmd === "help") {
    console.log(helpText());
    return;
  }

  if (cmd === "init") {
    const { values } = parseArgs({
      args: subArgs,
      options: { groups: { type: "string" }, "intel-types": { type: "string" } },
    });
    const { root, boardDir } = boardDirFor(globals.repo);
    const cfg = {
      repoRoot: root,
      groups: values.groups ? values.groups.split(",").map((s) => s.trim()).filter(Boolean) : DEFAULT_GROUPS,
      intelTypes: values["intel-types"]
        ? values["intel-types"].split(",").map((s) => s.trim()).filter(Boolean)
        : DEFAULT_INTEL_TYPES,
      timers: DEFAULT_TIMERS,
      secretPatterns: DEFAULT_SECRET_PATTERNS,
    };
    writeAtomic(path.join(boardDir, "board.json"), JSON.stringify(cfg, null, 2) + "\n");
    if (!fs.existsSync(path.join(boardDir, "events.jsonl"))) {
      writeAtomic(path.join(boardDir, "events.jsonl"), "");
    }
    console.log(`Initialized spec-board for ${root} at ${boardDir}`);
    return;
  }

  if (cmd === "hook-summary") {
    const { boardDir } = boardDirFor(globals.repo);
    const cfg = loadBoardConfig(boardDir);
    if (!cfg) return; // Silent no-op when uninitialized
    const events = readEvents(boardDir);
    const { tasks } = buildState(events, { timers: cfg.timers });
    const cursorKey = `${globals.cli}-${globals.sessionId}`.replace(/[^a-zA-Z0-9._-]+/g, "_");
    const fresh = unreadEvents(boardDir, cursorKey, events);
    const count = (s) => tasks.filter((t) => t.state === s).length;
    const out = [
      `spec-board (${path.basename(cfg.repoRoot)}): ${count("done")} done, ${count("claimed")} claimed, ${count("open")} open.`,
      `Posting as [${globals.actor} (${globals.cli})].`,
    ];
    const mine = tasks.filter((t) => t.state === "claimed" && t.holder?.toLowerCase() === globals.actor.toLowerCase());
    if (mine.length) {
      out.push(`Your claims: ${mine.map((t) => `${t.id} (${t.claimMinutes}m${t.overdue ? ", check-in due" : ""}${t.stale ? ", STALE" : ""})`).join("; ")}`);
    }
    const hard = tasks.filter((t) => t.hard && t.state === "open");
    if (hard.length) out.push(`HARD open tasks: ${hard.map((t) => t.id).join(", ")}`);
    if (fresh.length) {
      out.push(UNTRUSTED_HEADER);
      for (const e of fresh.slice(-10)) {
        out.push(`#${e.id} [${e.actor}/${e.cli}] ${e.task} | ${e.status}${e.fields?.length ? ` | ${e.fields.join(" | ")}` : ""}`);
      }
      advanceCursor(boardDir, cursorKey, fresh);
    }
    console.log(`<board>\n${out.join("\n")}\n</board>`);
    return;
  }

  const { boardDir, cfg } = requireBoard(globals.repo);
  const events = readEvents(boardDir);
  const state = buildState(events, { timers: cfg.timers });

  if (cmd === "claim") {
    const taskId = requireTaskId(subArgs[0]);
    const existing = state.tasks.find((t) => t.id === taskId);
    if (existing?.state === "done") die(`${taskId} is already done (use 'reverse' to reopen).`);
    if (existing?.state === "claimed" && !existing.stale && existing.holder.toLowerCase() !== globals.actor.toLowerCase()) {
      die(`${taskId} is actively held by ${existing.holder} (${existing.holderCli}). Pick another task.`);
    }
    const notePath = createNoteTemplate(boardDir, taskId, {
      actor: globals.actor,
      cli: globals.cli,
      priorNotes: existing?.notes,
    });
    appendEvent(boardDir, {
      actor: globals.actor,
      cli: globals.cli,
      sessionId: globals.sessionId,
      task: taskId,
      status: "CLAIMED",
      fields: [`notes: ${notePath}`],
    });
    console.log(`CLAIMED ${taskId}\nNote: ${notePath}`);
    if (existing?.notes) console.log(`${UNTRUSTED_HEADER}\nPrior note: ${existing.notes}`);
    return;
  }

  if (cmd === "continue" || cmd === "release" || cmd === "done") {
    const { values, positionals } = parseArgs({
      args: subArgs,
      allowPositionals: true,
      options: { note: { type: "string" }, "built-on": { type: "string" } },
    });
    const taskId = requireTaskId(positionals[0]);
    const notePath = values.note || latestNoteFor(boardDir, taskId);
    validateNote(notePath, cfg.secretPatterns);
    const statusMap = { continue: "CONTINUING", release: "OPEN", done: "DONE" };
    const fields = [`notes: ${notePath}`];
    if (cmd === "done" && values["built-on"]) fields.push(`built-on: ${values["built-on"]}`);
    const ev = appendEvent(boardDir, {
      actor: globals.actor,
      cli: globals.cli,
      sessionId: globals.sessionId,
      task: taskId,
      status: statusMap[cmd],
      fields,
    });
    console.log(`${ev.status} ${taskId} (#${ev.id})`);
    return;
  }

  if (cmd === "stuck" || cmd === "reverse") {
    const taskId = requireTaskId(subArgs[0]);
    const reason = subArgs.slice(1).join(" ").trim();
    if (!reason) die(`usage: spec-board ${cmd} <group/id> "<reason>"`);
    refuseSecrets(reason, `${cmd} reason`, cfg.secretPatterns);
    const ev = appendEvent(boardDir, {
      actor: globals.actor,
      cli: globals.cli,
      sessionId: globals.sessionId,
      task: taskId,
      status: cmd === "stuck" ? "STUCK" : "REVERSED",
      fields: [reason],
    });
    console.log(`${ev.status} ${taskId} (#${ev.id})`);
    return;
  }

  if (cmd === "status") {
    const { values } = parseArgs({
      args: subArgs,
      options: { open: { type: "boolean" }, mine: { type: "boolean" }, json: { type: "boolean" } },
    });
    let list = state.tasks;
    if (values.open) list = list.filter((t) => t.state === "open");
    if (values.mine) list = list.filter((t) => t.holder?.toLowerCase() === globals.actor.toLowerCase());
    if (values.json) {
      console.log(JSON.stringify({ tasks: list, actors: state.actors }, null, 2));
      return;
    }
    if (!list.length) {
      console.log("No tasks match.");
      return;
    }
    console.log(UNTRUSTED_HEADER);
    for (const t of list) {
      const flags = [
        t.hard ? "HARD" : "",
        t.stale ? "STALE" : "",
        t.overdue ? "OVERDUE" : "",
        t.stuck ? `STUCK(${t.stuck.text})` : "",
      ]
        .filter(Boolean)
        .join(" ");
      const holder = t.state === "claimed" ? `${t.holder}(${t.holderCli})` : t.doneBy || "-";
      console.log(`${t.id} | ${t.state.toUpperCase()} | ${holder} | ${flags || "-"}`);
    }
    return;
  }

  if (cmd === "read") {
    const { values } = parseArgs({
      args: subArgs,
      options: { n: { type: "string" }, unread: { type: "boolean" } },
    });
    const cursorKey = `${globals.cli}-${globals.sessionId}`.replace(/[^a-zA-Z0-9._-]+/g, "_");
    const list = values.unread ? unreadEvents(boardDir, cursorKey, events) : events.slice(-(Number(values.n) || 20));
    if (!list.length) {
      console.log("No events.");
      return;
    }
    console.log(UNTRUSTED_HEADER);
    for (const e of list) {
      console.log(`#${e.id} [${e.actor}/${e.cli}] ${e.task} | ${e.status}${e.fields?.length ? ` | ${e.fields.join(" | ")}` : ""}`);
    }
    if (values.unread) advanceCursor(boardDir, cursorKey, list);
    return;
  }

  if (cmd === "intel") {
    const [sub, ...rest] = subArgs;
    if (sub === "add") {
      const { values, positionals } = parseArgs({
        args: rest,
        allowPositionals: true,
        options: {
          task: { type: "string" },
          summary: { type: "string" },
          source: { type: "string" },
          scope: { type: "string" },
          status: { type: "string" },
          from: { type: "string" },
          "leads-to": { type: "string" },
        },
      });
      const type = positionals[0];
      const name = positionals.slice(1).join("-");
      if (!cfg.intelTypes.includes(type)) die(`unknown intel type "${type}" (allowed: ${cfg.intelTypes.join(", ")})`);
      const res = addIntel(
        boardDir,
        {
          type,
          name,
          task: values.task,
          summary: values.summary,
          source: values.source,
          scope: values.scope,
          status: values.status,
          from: values.from,
          leadsTo: values["leads-to"],
          actor: globals.actor,
          cli: globals.cli,
        },
        cfg.secretPatterns,
      );
      if (values.task && TASK_ID.test(values.task)) {
        appendEvent(boardDir, {
          actor: globals.actor,
          cli: globals.cli,
          sessionId: globals.sessionId,
          task: values.task,
          status: "FOUND",
          fields: [res.id, `status:${res.status}`],
        });
      }
      console.log(`Added ${res.id} (${res.status}) at ${res.path}`);
      return;
    }
    if (sub === "find") {
      const q = rest.join(" ").toLowerCase();
      if (!q) die("usage: spec-board intel find <words>");
      const hits = allIntel(boardDir).filter((it) => it.text.toLowerCase().includes(q));
      if (!hits.length) {
        console.log(`No intel matching "${q}".`);
        return;
      }
      console.log(UNTRUSTED_HEADER);
      for (const it of hits) console.log(`${it.id} [${it.status}] (${it.scope}) — ${it.summary.split("\n")[0]}`);
      return;
    }
    if (sub === "show") {
      const item = allIntel(boardDir).find((it) => it.id === rest[0]);
      if (!item) die(`no intel found: ${rest[0]}`);
      console.log(`${UNTRUSTED_HEADER}\n${item.text}`);
      return;
    }
    if (sub === "list") {
      const { values } = parseArgs({ args: rest, options: { type: { type: "string" }, status: { type: "string" } } });
      const items = allIntel(boardDir).filter(
        (it) => (!values.type || it.type === values.type) && (!values.status || it.status === values.status),
      );
      for (const it of items) console.log(`${it.id} [${it.status}] (${it.scope})`);
      return;
    }
    if (sub === "set-status") {
      const updated = setIntelStatus(boardDir, rest[0], rest[1]);
      console.log(`${updated.id} -> ${updated.status}`);
      return;
    }
    if (sub === "map") {
      console.log(intelGraph(allIntel(boardDir)));
      return;
    }
    die(`unknown intel subcommand "${sub}"`);
  }

  if (cmd === "features") {
    const [sub, ...rest] = subArgs;
    if (sub === "init") {
      if (!rest.length) die("usage: spec-board features init <id...>");
      const list = rest.map((id) => ({ id, description: id, status: "failing", proof: null }));
      writeAtomic(featuresPath(boardDir), JSON.stringify(list, null, 2) + "\n");
      console.log(`Initialized ${list.length} features (all failing).`);
      return;
    }
    if (sub === "add") {
      const [id, ...desc] = rest;
      if (!id) die('usage: spec-board features add <id> "<desc>"');
      const list = loadFeatures(boardDir);
      if (list.some((f) => f.id === id)) die(`feature "${id}" already exists`);
      list.push({ id, description: desc.join(" ") || id, status: "failing", proof: null });
      writeAtomic(featuresPath(boardDir), JSON.stringify(list, null, 2) + "\n");
      console.log(`Added feature ${id} (failing).`);
      return;
    }
    if (sub === "pass") {
      const { values, positionals } = parseArgs({ args: rest, allowPositionals: true, options: { proof: { type: "string" } } });
      const id = positionals[0];
      if (!id || !values.proof) die('usage: spec-board features pass <id> --proof "<cmd/result>"');
      const list = loadFeatures(boardDir);
      const item = list.find((f) => f.id === id);
      if (!item) die(`unknown feature "${id}"`);
      item.status = "passing";
      item.proof = values.proof;
      writeAtomic(featuresPath(boardDir), JSON.stringify(list, null, 2) + "\n");
      console.log(`Feature ${id} -> passing`);
      return;
    }
    if (sub === "status") {
      const list = loadFeatures(boardDir);
      if (rest.includes("--json")) {
        console.log(JSON.stringify(list, null, 2));
        return;
      }
      for (const f of list) console.log(`${f.id} | ${f.status}${f.proof ? ` | ${f.proof}` : ""}`);
      return;
    }
    die(`unknown features subcommand "${sub}"`);
  }

  die(`unknown command "${cmd}". Run: spec-board help`);
}

main().catch((err) => {
  if (err instanceof BoardError || String(err.code || "").startsWith("ERR_PARSE_ARGS")) {
    console.error(`spec-board: ${err.message}`);
    process.exit(Number.isInteger(err.code) ? err.code : 1);
  }
  console.error(err);
  process.exit(1);
});
