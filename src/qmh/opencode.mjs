import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { branches, call } from "./qmh.mjs";

/** @param {string[]} [invocation] @param {string} [pauseFile] */
export const definition = (invocation, pauseFile) => ({
  id: "qmh",
  /** @param {import('@opencode/plugin').PluginContext} ctx */
  async setup(ctx) {
    const root = ctx.location.directory;
    const active = () => !invocation || (existsSync(invocation[3]) && !existsSync(pauseFile || ""));
    /** @type {typeof call} */
    const bridge = (cwd, payload, signal) => call(cwd, payload, signal, invocation);
    const dag = branches(root, bridge);
    const compiled = new Set();
    if (invocation && active()) {
      void bridge(root, { action: "observe" }, AbortSignal.timeout(1200)).catch(() => {});
    }
    await ctx.session.hook("context", async (event) => {
      if (!active()) return;
      event.messages = dag.project(event.sessionID, event.messages);
      const last = event.messages.at(-1);
      if (last?.role !== "user" || !last.id || compiled.has(last.id)) return;
      const content = last.content;
      try {
        const prompt = typeof content === "string" ? content : content
          .filter((part) => part.type === "text").map((part) => part.text).join("\n");
        if (!prompt.trim()) return;
        compiled.add(last.id);
        const { context } = await bridge(root, { action: "compile", session: event.sessionID, prompt },
          AbortSignal.timeout(1500));
        if (typeof context !== "string" || !context || !active()) return;
        // Copy only the current user message; the DAG keeps the original messages.
        const augmented = typeof content === "string" ? `${content}\n\n${context}` :
          [...content, { type: /** @type {const} */ ("text"), text: context }];
        event.messages = [...event.messages.slice(0, -1), { ...last, content: augmented }];
      } catch {
        // Keep the host's outgoing turn usable when QMH is unavailable.
      }
    });
    await ctx.tool.transform((editor) => {
      editor.namespace({ name: "qmh", description: "Local source and context tools" });
      editor.add({
        name: "batch_exec",
        description: "Batch bounded source reads, literal searches and one allowlisted test",
        input: { type: "object", required: ["operations"], properties: { operations: {
          type: "array", minItems: 1, maxItems: 8, items: { type: "object" },
        } } },
        options: { namespace: "qmh", codemode: true },
        async execute(input, context) {
          if (!active()) return { content: "" };
          const { operations } = /** @type {{operations: {op: string, command?: string, path?: string, paths?: string[]}[]}} */ (input);
          const source = { type: /** @type {const} */ ("tool"), messageID: context.messageID, id: context.id };
          for (const op of operations) {
            if (op.op === "search" && !op.paths?.length) throw new Error("OpenCode searches require explicit paths");
            const action = op.op === "test" ? "bash" : op.op === "read" ? "read" : "grep";
            const targets = op.op === "test" ? [op.command] : op.op === "read" ? [op.path] : (op.paths || []);
            const supplied = targets.flatMap((value) => typeof value === "string" && value.length > 0 ? [value] : []);
            if (supplied.length !== targets.length) throw new Error("Missing command or path");
            const resources = op.op === "test" ? supplied : supplied.map((path) => resolve(root, path));
            await ctx.permission.assert({ sessionID: context.sessionID, agent: context.agent, action, resources, source });
            if (op.op === "search") {
              await ctx.permission.assert({ sessionID: context.sessionID, agent: context.agent, action: "read", resources, source });
            }
          }
          const output = await bridge(root, { action: "batch", session: context.sessionID, operations }, context.signal);
          return { content: output.context };
        },
      });
      editor.add({
        name: "context_branch",
        description: "Explicitly checkpoint, fork, merge, or select the outgoing native message array",
        input: { type: "object", required: ["op"], properties: { op: { enum: ["list", "save", "fork", "merge", "select", "native"] },
          branch: { type: "string" }, from: { type: "string" } } },
        options: { namespace: "qmh", codemode: true },
        async execute(input, context) {
          if (!active()) return { content: "" };
          const args = /** @type {{op: string, branch?: string, from?: string}} */ (input);
          await ctx.permission.assert({ sessionID: context.sessionID, agent: context.agent, action: "qmh_context_branch",
            resources: [args.branch || "main"], source: { type: "tool", messageID: context.messageID, id: context.id } });
          return { content: JSON.stringify(await dag.run(context.sessionID, args, context.signal)) };
        },
      });
    });
  },
});
