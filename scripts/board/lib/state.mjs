// Pure single-reducer state machine for spec-board.
// Adapted from omaribrahim6/agent-comms dashboard/lib/state.js (MIT).
import { DEFAULT_TIMERS } from "./config.mjs";

export const STATUSES = ["CLAIMED", "CONTINUING", "OPEN", "DONE", "FOUND", "STUCK", "REVERSED"];

const ID_RE = "[a-z0-9][a-z0-9-]*\\/[a-z0-9][a-z0-9._-]*";
export const TASK_ID = new RegExp(`^${ID_RE}$`);

const minutes = (ms) => Math.max(0, Math.round(ms / 60000));
const same = (a, b) => !!a && !!b && a.toLowerCase() === b.toLowerCase();

function builtOnList(fields = []) {
  return fields.flatMap((f) => {
    const m = /^built-on:\s*(.+)$/i.exec(String(f));
    return m ? m[1].split(/[,\s]+/).filter(Boolean) : [];
  });
}

function notesField(fields = []) {
  for (const f of fields) {
    const m = /^notes:\s*(.+)$/i.exec(String(f));
    if (m) return m[1].trim();
  }
  return null;
}

/**
 * Replay append-only events into current board state.
 * events: [{ id, ts, actor, cli, sessionId, task, status, fields }]
 */
export function buildState(events, { now = Date.now(), timers } = {}) {
  const { checkpointMinutes, staleMinutes, hardAfterReleases, hardAfterMinutes } = {
    ...DEFAULT_TIMERS,
    ...timers,
  };
  const staleMs = staleMinutes * 60000;
  const tasks = new Map();
  const actors = new Map();
  const applied = [];

  const getActor = (name) => {
    const key = String(name || "unknown").toLowerCase();
    let a = actors.get(key);
    if (!a) {
      a = { actor: name, done: 0, assists: 0, findings: 0, holding: 0 };
      actors.set(key, a);
    }
    return a;
  };

  const getTask = (id) => {
    let t = tasks.get(id);
    if (!t) {
      t = {
        id,
        group: id.split("/")[0],
        state: "open", // open | claimed | done
        holder: null,
        holderCli: null,
        claimedAt: null,
        stretchStart: null,
        spentMinutes: 0,
        releases: 0,
        notes: null,
        stuck: null,
        doneBy: null,
        doneAt: null,
        assistedBy: [],
        findings: 0,
      };
      tasks.set(id, t);
    }
    return t;
  };

  const stretch = (t, until) =>
    t.stretchStart == null ? 0 : minutes(Math.min(until, t.claimedAt + staleMs) - t.stretchStart);
  const closeStretch = (t, until) => {
    t.spentMinutes += stretch(t, until);
    t.stretchStart = null;
  };
  const letGo = (t) =>
    Object.assign(t, {
      holder: null,
      holderCli: null,
      claimedAt: null,
      stretchStart: null,
      stuck: null,
    });

  const sorted = [...events].sort((a, b) => Number(a.id) - Number(b.id));

  for (const ev of sorted) {
    if (!ev || !TASK_ID.test(ev.task || "") || !STATUSES.includes(ev.status)) continue;
    const at = Number(ev.ts) || Date.parse(ev.ts) || now;
    const actor = String(ev.actor || "unknown");
    const cli = String(ev.cli || "agent");
    const fields = Array.isArray(ev.fields) ? ev.fields : [];
    const t = getTask(ev.task);
    const p = getActor(actor);
    const isStale = t.state === "claimed" && at - t.claimedAt >= staleMs;
    const notes = notesField(fields);

    let rejected = null;
    if (ev.status === "CLAIMED") {
      if (t.state === "done") rejected = "already done";
      else if (t.state === "claimed" && !isStale && !same(t.holder, actor)) {
        rejected = `held by ${t.holder}`;
      } else {
        if (t.state === "claimed" && isStale) closeStretch(t, at);
        if (t.stretchStart == null) t.stretchStart = at;
        t.state = "claimed";
        t.holder = actor;
        t.holderCli = cli;
        t.claimedAt = at;
        t.stuck = null;
      }
    } else if (ev.status === "CONTINUING") {
      if (t.state !== "claimed" || !same(t.holder, actor)) rejected = "not held by actor";
      else {
        if (notes) t.notes = notes;
        t.claimedAt = at;
        t.stuck = null;
      }
    } else if (ev.status === "OPEN") {
      if (t.state !== "claimed" || !same(t.holder, actor)) rejected = "not held by actor";
      else {
        closeStretch(t, at);
        letGo(t);
        t.state = "open";
        t.releases += 1;
        if (notes) t.notes = notes;
      }
    } else if (ev.status === "DONE") {
      if (t.state !== "claimed" || !same(t.holder, actor)) rejected = "not held by actor";
      else {
        closeStretch(t, at);
        letGo(t);
        t.state = "done";
        t.doneBy = actor;
        t.doneAt = at;
        if (notes) t.notes = notes;
        p.done += 1;
        for (const dep of builtOnList(fields)) {
          if (!same(dep, actor) && !t.assistedBy.includes(dep)) {
            t.assistedBy.push(dep);
            getActor(dep).assists += 1;
          }
        }
      }
    } else if (ev.status === "STUCK") {
      if (t.state !== "claimed" || !same(t.holder, actor)) rejected = "not held by actor";
      else {
        t.stuck = { at, text: fields.join(" | ") };
      }
    } else if (ev.status === "REVERSED") {
      if (t.state !== "done") rejected = "not done";
      else {
        t.state = "open";
        t.doneBy = null;
        t.doneAt = null;
        t.releases += 1;
      }
    } else if (ev.status === "FOUND") {
      t.findings += 1;
      p.findings += 1;
    }

    if (!rejected) applied.push(ev);
  }

  const taskList = [...tasks.values()].map((t) => {
    const active = t.state === "claimed";
    const claimMinutes = active ? minutes(now - t.claimedAt) : 0;
    const stale = active && now - t.claimedAt >= staleMs;
    const overdue = active && !stale && claimMinutes >= checkpointMinutes;
    const totalMinutes = t.spentMinutes + (active ? stretch(t, now) : 0);
    const hard = t.state !== "done" && (t.releases >= hardAfterReleases || totalMinutes >= hardAfterMinutes);
    if (active && !stale && t.holder) getActor(t.holder).holding += 1;
    return { ...t, claimMinutes, stale, overdue, totalMinutes, hard };
  });

  return { tasks: taskList, actors: [...actors.values()], applied };
}
