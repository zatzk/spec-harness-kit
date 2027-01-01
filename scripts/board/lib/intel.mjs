// Typed, epistemic intel store for spec-board (untested | verified | dead).
import fs from "node:fs";
import path from "node:path";
import { die } from "./config.mjs";
import { refuseSecrets, writeAtomic } from "./store.mjs";

export const INTEL_STATUSES = ["untested", "verified", "dead"];
export const INTEL_SCOPES = ["repo", "branch", "global"];

function safeSlug(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

function parseFrontmatter(text) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/.exec(text);
  if (!m) return { meta: {}, body: text.trim() };
  const meta = {};
  for (const line of m[1].split(/\r?\n/)) {
    const idx = line.indexOf(":");
    if (idx > 0) meta[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  }
  return { meta, body: m[2].trim() };
}

export function allIntel(boardDir) {
  const root = path.join(boardDir, "intel");
  if (!fs.existsSync(root)) return [];
  const items = [];
  for (const type of fs.readdirSync(root)) {
    const dir = path.join(root, type);
    if (!fs.statSync(dir).isDirectory()) continue;
    for (const file of fs.readdirSync(dir)) {
      if (!file.endsWith(".md")) continue;
      const full = path.join(dir, file);
      const text = fs.readFileSync(full, "utf8");
      const { meta, body } = parseFrontmatter(text);
      items.push({
        id: meta.id || `${type}:${file.replace(/\.md$/, "")}`,
        type,
        status: meta.status || "untested",
        source: meta.source || "unknown",
        date: meta.date || "",
        scope: meta.scope || "repo",
        from: (meta.from || "none").split(",").map((s) => s.trim()).filter((s) => s && s !== "none"),
        leads_to: (meta.leads_to || "none").split(",").map((s) => s.trim()).filter((s) => s && s !== "none"),
        found_in: meta.found_in || "",
        by: meta.by || "",
        summary: body,
        path: full,
        text,
      });
    }
  }
  return items.sort((a, b) => a.id.localeCompare(b.id));
}

export function addIntel(boardDir, opts, secretPatterns) {
  const slug = safeSlug(opts.name);
  if (!slug) die("intel name is required");
  const status = opts.status || "untested";
  if (!INTEL_STATUSES.includes(status)) die(`invalid intel status "${status}"`);
  const scope = opts.scope || "repo";
  if (!INTEL_SCOPES.includes(scope)) die(`invalid intel scope "${scope}"`);
  if (!opts.summary || !opts.summary.trim()) die("--summary is required");

  const id = `${opts.type}:${slug}`;
  const file = path.join(boardDir, "intel", opts.type, `${slug}.md`);
  const content = [
    "---",
    `id: ${id}`,
    `status: ${status}`,
    `source: ${opts.source || opts.task || "session"}`,
    `date: ${new Date().toISOString().slice(0, 10)}`,
    `scope: ${scope}`,
    `from: ${opts.from || "none"}`,
    `leads_to: ${opts.leadsTo || "none"}`,
    `found_in: ${opts.task || "none"}`,
    `by: ${opts.actor} (${opts.cli})`,
    "---",
    opts.summary.trim(),
    "",
  ].join("\n");

  refuseSecrets(content, `intel ${id}`, secretPatterns);
  writeAtomic(file, content);
  return { id, path: file, status };
}

export function setIntelStatus(boardDir, id, newStatus) {
  if (!INTEL_STATUSES.includes(newStatus)) die(`invalid status "${newStatus}" (use: ${INTEL_STATUSES.join(", ")})`);
  const item = allIntel(boardDir).find((it) => it.id === id);
  if (!item) die(`no intel found with id "${id}"`);
  const updated = item.text.replace(/^status:\s*.*$/m, `status: ${newStatus}`);
  writeAtomic(item.path, updated);
  return { ...item, status: newStatus };
}

export function intelGraph(items) {
  const lines = ["flowchart LR"];
  for (const it of items) {
    const safeId = it.id.replace(/[^a-zA-Z0-9_]/g, "_");
    lines.push(`  ${safeId}["${it.id} (${it.status})"]`);
    for (const target of it.leads_to) {
      const safeTarget = target.replace(/[^a-zA-Z0-9_]/g, "_");
      lines.push(`  ${safeId} --> ${safeTarget}`);
    }
  }
  return lines.join("\n");
}
