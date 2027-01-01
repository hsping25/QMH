import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { branches, call } from "../shared/qmh.mjs";

export default function qmh(pi: ExtensionAPI) {
  const byDirectory = new Map<string, ReturnType<typeof branches>>();
  const forRoot = (cwd: string) => {
    if (!byDirectory.has(cwd)) byDirectory.set(cwd, branches(cwd));
    return byDirectory.get(cwd)!;
  };
  pi.on("context", (event, ctx) => ({
    messages: forRoot(ctx.cwd).project(ctx.sessionManager.getSessionId(), event.messages),
  }));
  pi.registerTool({
    name: "qmh_batch_exec", label: "QMH batch", description: "Batch local reads, searches and one allowlisted test",
    exposure: "codemode", namespace: { name: "qmh" },
    parameters: Type.Object({ operations: Type.Array(Type.Record(Type.String(), Type.Unknown()), { minItems: 1, maxItems: 8 }) }),
    async execute(_id, params, signal, _update, ctx) {
      const output = await call(ctx.cwd, { action: "batch", session: ctx.sessionManager.getSessionId(), ...params }, signal);
      return { content: [{ type: "text", text: output.context }], details: {} };
    },
  });
  pi.registerTool({
    name: "qmh_context_branch", label: "QMH context branch", description: "Checkpoint, fork, merge or select native context",
    exposure: "codemode", namespace: { name: "qmh" },
    parameters: Type.Object({ op: Type.Union([Type.Literal("list"), Type.Literal("save"), Type.Literal("fork"),
      Type.Literal("merge"), Type.Literal("select"), Type.Literal("native")]), branch: Type.Optional(Type.String()),
      from: Type.Optional(Type.String()) }),
    async execute(_id, params, signal, _update, ctx) {
      const output = await forRoot(ctx.cwd).run(ctx.sessionManager.getSessionId(), params, signal);
      return { content: [{ type: "text", text: JSON.stringify(output) }], details: {} };
    },
  });
}
