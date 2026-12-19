// SPEC-HARNESS-KIT guards for Pi. Install as ~/.pi/agent/extensions/spec-harness.ts (symlink).
// Policy lives in ../*.sh; this file only forwards Pi events to ../adapter.py.
import { spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ADAPTER = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "adapter.py");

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

export default function (pi: any): void {
  const common = (ctx: any) => ({ cwd: ctx.cwd, session_id: ctx.sessionManager?.getSessionId?.() ?? "" });

  pi.on("tool_call", async (event: any, ctx: any) => {
    const res = await guard("pre", { ...common(ctx), tool_name: event.toolName, tool_input: event.input });
    if (res.code === 2) return { block: true, reason: res.message };
  });

  pi.on("tool_result", async (event: any, ctx: any) => {
    if (event.isError) return;
    const res = await guard("post", { ...common(ctx), tool_name: event.toolName, tool_input: event.input });
    if (res.code === 2) return { content: [...event.content, { type: "text", text: res.message }], isError: true };
  });

  pi.on("agent_end", async (event: any, ctx: any) => {
    const last = [...(event.messages ?? [])].reverse().find((m: any) => m.role === "assistant");
    if (last?.stopReason === "aborted" || last?.stopReason === "error") return;
    const res = await guard("stop", common(ctx));
    if (res.code === 2) pi.sendUserMessage(res.message, { deliverAs: "followUp" });
    if (res.code === 3) ctx.hasUI ? ctx.ui.notify(res.message, "error") : console.error(res.message);
  });
}
