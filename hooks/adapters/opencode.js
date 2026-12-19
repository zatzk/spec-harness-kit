// SPEC-HARNESS-KIT guards for OpenCode 1.x. Install as ~/.config/opencode/plugins/spec-harness.js (symlink).
// Policy lives in ../*.sh; this file only forwards OpenCode events to ../adapter.py.
import { spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ADAPTER = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "adapter.py");

function guard(event, payload) {
  return new Promise((resolve) => {
    const child = spawn("python3", [ADAPTER, "generic", event], { stdio: ["pipe", "ignore", "pipe"] });
    let message = "";
    child.stderr.on("data", (chunk) => (message += chunk));
    child.on("error", (error) => resolve({ code: 1, message: String(error) }));
    child.on("close", (code) => resolve({ code: code ?? 1, message: message.trim() }));
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify(payload));
  });
}

const server = async ({ client, directory }) => {
  const children = new Set(); // subagent sessions: their parent decides when work is done
  const agents = new Map(); // session -> agent name, as reported by OpenCode
  const interrupted = new Set(); // cancelled or failed turns must not be restarted

  return {
    "tool.execute.before": async ({ tool, sessionID }, { args }) => {
      const res = await guard("pre", {
        cwd: directory, session_id: sessionID, agent_type: agents.get(sessionID), tool_name: tool, tool_input: args,
      });
      if (res.code === 2) throw new Error(res.message);
    },
    "tool.execute.after": async ({ tool, sessionID, args }, output) => {
      const res = await guard("post", { cwd: directory, session_id: sessionID, tool_name: tool, tool_input: args });
      if (res.code === 2 && output) output.output = `${output.output ?? ""}\n\n${res.message}`;
    },
    "chat.message": async ({ sessionID, agent }) => {
      agents.set(sessionID, agent);
      interrupted.delete(sessionID);
    },
    event: async ({ event }) => {
      const { sessionID, info } = event?.properties ?? {};
      if (info?.id && info.parentID) children.add(info.id);
      if (event?.type === "session.error" && sessionID) interrupted.add(sessionID);
      if (event?.type !== "session.idle" || !sessionID) return;
      if (children.has(sessionID) || interrupted.has(sessionID)) return;

      const res = await guard("stop", { cwd: directory, session_id: sessionID });
      if (res.code === 2) {
        await client.session.promptAsync({
          path: { id: sessionID },
          body: { parts: [{ type: "text", text: res.message }] },
        });
      } else if (res.code === 3) {
        await client.tui
          .showToast({ body: { title: "spec-harness", message: res.message, variant: "error" } })
          .catch(() => {});
      }
    },
  };
};

export default { id: "spec-harness-kit", server };
