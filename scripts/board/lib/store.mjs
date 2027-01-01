// Atomic local file store, secret scanner, note validation, and event log for spec-board.
import fs from "node:fs";
import path from "node:path";
import { BoardError, DEFAULT_SECRET_PATTERNS, die } from "./config.mjs";

export const PLACEHOLDER = "TODO_FILL_IN";

export const REQUIRED_NOTE_SECTIONS = [
  "## What was tried and what failed",
  "## What to try next",
  "## Where the work is",
];

export function writeAtomic(filePath, content) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.${process.pid}.${Date.now()}.tmp`;
  fs.writeFileSync(tmp, content, "utf8");
  fs.renameSync(tmp, filePath);
}

export function stamp(date = new Date()) {
  return date.toISOString().slice(0, 19).replace(/[-:]/g, "").replace("T", "T");
}

export function refuseSecrets(text, label = "input", patterns = DEFAULT_SECRET_PATTERNS) {
  for (const raw of patterns) {
    const re = new RegExp(raw, "i");
    if (re.test(text)) {
      die(`refusing ${label}: matches secret pattern (${raw}). Redact secrets before writing.`);
    }
  }
}

export function readEvents(boardDir) {
  const file = path.join(boardDir, "events.jsonl");
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, "utf8")
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

function acquireLock(lockPath, timeoutMs = 5000) {
  const start = Date.now();
  while (true) {
    try {
      const fd = fs.openSync(lockPath, fs.constants.O_CREAT | fs.constants.O_EXCL | fs.constants.O_WRONLY);
      fs.writeSync(fd, `${process.pid}\n`);
      fs.closeSync(fd);
      return;
    } catch (err) {
      if (err.code !== "EEXIST") throw err;
      try {
        const st = fs.statSync(lockPath);
        if (Date.now() - st.mtimeMs > 10000) {
          fs.unlinkSync(lockPath);
          continue;
        }
      } catch {
        continue;
      }
      if (Date.now() - start > timeoutMs) {
        throw new BoardError("timed out waiting for board lock");
      }
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 25);
    }
  }
}

export function appendEvent(boardDir, event) {
  fs.mkdirSync(boardDir, { recursive: true });
  const lockPath = path.join(boardDir, "events.lock");
  const eventsPath = path.join(boardDir, "events.jsonl");
  acquireLock(lockPath);
  try {
    const existing = readEvents(boardDir);
    const nextId = existing.length ? Number(existing[existing.length - 1].id) + 1 : 1;
    const record = { id: nextId, ts: Date.now(), ...event };
    fs.appendFileSync(eventsPath, `${JSON.stringify(record)}\n`, "utf8");
    return record;
  } finally {
    fs.unlinkSync(lockPath);
  }
}

export function taskNotesDir(boardDir, taskId) {
  const [group, id] = taskId.split("/");
  return path.join(boardDir, "tasks", group, id);
}

export function latestNoteFor(boardDir, taskId) {
  const dir = taskNotesDir(boardDir, taskId);
  if (!fs.existsSync(dir)) return null;
  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".md")).sort();
  return files.length ? path.join(dir, files[files.length - 1]) : null;
}

export function createNoteTemplate(boardDir, taskId, { actor, cli, priorNotes }) {
  const dir = taskNotesDir(boardDir, taskId);
  fs.mkdirSync(dir, { recursive: true });
  const safeActor = actor.replace(/[^a-zA-Z0-9._-]+/g, "_");
  const notePath = path.join(dir, `${stamp()}-${safeActor}-${cli}.md`);
  const prior = priorNotes ? `- Prior attempt: ${priorNotes}\n` : "";
  const body = [
    `# Task: ${taskId}`,
    `Actor: ${actor} (${cli})`,
    prior ? `## Prior Context\n${prior}` : "",
    "## Goal",
    PLACEHOLDER,
    "",
    "## What was tried and what failed",
    PLACEHOLDER,
    "",
    "## What to try next",
    PLACEHOLDER,
    "",
    "## Where the work is",
    PLACEHOLDER,
    "",
  ]
    .filter(Boolean)
    .join("\n");
  writeAtomic(notePath, body);
  return notePath;
}

export function validateNote(notePath, secretPatterns) {
  if (!notePath || !fs.existsSync(notePath)) {
    die("missing attempt note. Run claim first or pass --note <path>.");
  }
  const text = fs.readFileSync(notePath, "utf8");
  refuseSecrets(text, `note ${path.basename(notePath)}`, secretPatterns);
  if (text.includes(PLACEHOLDER)) {
    die(`note still contains ${PLACEHOLDER}: ${notePath}. Fill in all sections (use "none" if empty).`);
  }
  for (const sec of REQUIRED_NOTE_SECTIONS) {
    if (!text.includes(sec)) {
      die(`note missing required section "${sec}": ${notePath}`);
    }
  }
  return text;
}

export function unreadEvents(boardDir, cursorKey, events) {
  const cursorFile = path.join(boardDir, "cursors", `${cursorKey}.txt`);
  const lastId = fs.existsSync(cursorFile) ? Number(fs.readFileSync(cursorFile, "utf8").trim()) || 0 : 0;
  return events.filter((e) => Number(e.id) > lastId);
}

export function advanceCursor(boardDir, cursorKey, events) {
  if (!events.length) return;
  const maxId = Math.max(...events.map((e) => Number(e.id)));
  const cursorFile = path.join(boardDir, "cursors", `${cursorKey}.txt`);
  writeAtomic(cursorFile, `${maxId}\n`);
}
