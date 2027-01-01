// SPEC-HARNESS-KIT guards for Pi and OMP (oh-my-pi).
// Install as ~/.pi/agent/extensions/spec-harness.ts and ~/.omp/agent/extensions/spec-harness.ts (symlink).
// Policy lives in ../*.sh; this file only forwards Pi/OMP events to ../adapter.py.
import { execFile, spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ADAPTER = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "adapter.py");
const BOARD_CLI = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "..", "scripts", "board", "spec-board.mjs");

function guard(event: "pre" | "post" | "stop", payload: object): Promise<{ code: number; message: string }> {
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

function boardSummary(cwd: string, sessionId: string): void {
  execFile(
    "node",
    [BOARD_CLI, "hook-summary", "--event", "session-start", "--repo", cwd, "--session", sessionId],
    { timeout: 5000 },
    (err, stdout) => {
      if (!err && stdout && stdout.trim()) {
        process.stderr.write(`${stdout.trim()}\n`);
      }
    },
  );
}

interface PiContext {
  cwd?: string;
  hasUI?: boolean;
  ui?: { notify: (msg: string, level: string) => void };
  sessionManager?: { getSessionId?: () => string };
}

interface PiEvent {
  toolName?: string;
  input?: unknown;
  isError?: boolean;
  content?: Array<{ type: string; text?: string }>;
  messages?: Array<{ role?: string; stopReason?: string }>;
}

interface PiApi {
  on: (event: string, handler: (event: PiEvent, ctx: PiContext) => unknown) => void;
  sendUserMessage: (msg: string, opts?: { deliverAs?: string }) => void;
}

export default function (pi: PiApi): void {
  const common = (ctx: PiContext) => ({ cwd: ctx.cwd, session_id: ctx.sessionManager?.getSessionId?.() ?? "" });

  pi.on("session_start", (_event: PiEvent, ctx: PiContext) => {
    const c = common(ctx);
    if (c.cwd) boardSummary(c.cwd, c.session_id || "default");
  });

  pi.on("tool_call", async (event: PiEvent, ctx: PiContext) => {
    const res = await guard("pre", { ...common(ctx), tool_name: event.toolName, tool_input: event.input });
    if (res.code === 2) return { block: true, reason: res.message };
  });

  pi.on("tool_result", async (event: PiEvent, ctx: PiContext) => {
    if (event.isError) return;
    const res = await guard("post", { ...common(ctx), tool_name: event.toolName, tool_input: event.input });
    if (res.code === 2) return { content: [...(event.content ?? []), { type: "text", text: res.message }], isError: true };
  });

  pi.on("agent_end", async (event: PiEvent, ctx: PiContext) => {
    const last = [...(event.messages ?? [])].reverse().find((m) => m.role === "assistant");
    if (last?.stopReason === "aborted" || last?.stopReason === "error") return;
    const res = await guard("stop", common(ctx));
    if (res.code === 2) pi.sendUserMessage(res.message, { deliverAs: "followUp" });
    if (res.code === 3) ctx.hasUI ? ctx.ui?.notify(res.message, "error") : console.error(res.message);
  });
}
