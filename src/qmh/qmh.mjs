import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const entrypoint = fileURLToPath(new URL("./__main__.py", import.meta.url));

/** @param {string} cwd @param {object} payload @param {AbortSignal} [signal] @param {string[]} [invocation] @returns {Promise<any>} */
export function call(cwd, payload, signal, invocation) {
  const executable = process.env.QMH_PYTHON || "python3";
  const entry = process.env.QMH_ENTRYPOINT || entrypoint;
  return new Promise((resolve, reject) => {
    const [program, ...args] = invocation || [executable, "-I", "-S", entry, "bridge"];
    const child = spawn(program, args, { cwd, signal, windowsHide: true });
    /** @type {Buffer[]} */
    const chunks = [];
    let size = 0;
    let status = "";
    child.stderr.setEncoding("utf8").on("data", (data) => { status = (status + data).slice(0, 500); });
    child.stdout.on("data", (data) => {
      size += data.length;
      if (size > 5 * 1024 * 1024) child.kill();
      else chunks.push(data);
    });
    child.stdin.on("error", reject);
    child.on("error", reject);
    child.on("close", (code) => {
      if (code !== 0) return reject(new Error(status || `QMH exited with ${code}`));
      try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8"))); }
      catch (err) { reject(err); }
    });
    child.stdin.end(JSON.stringify(payload));
  });
}

/** @param {object[]} messages */
function activeTurn(messages) {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (/** @type {{role?: string}} */ (messages[i]).role === "user") return i;
  }
  return -1;
}

// Only explicit branch selection changes the outgoing prefix. If the host
// compacts, reorders, or resets its native history, fall back to that history.
/** @param {string} cwd @param {typeof call} [bridge] */
export function branches(cwd, bridge = call) {
  /** @type {Map<string, {native?: object[], visible?: object[], selected?: {anchor: string[], replace: number, messages: object[]}}>} */
  const sessions = new Map();
  /** @param {string} id */
  const get = (id) => {
    if (!sessions.has(id)) {
      const oldest = sessions.keys().next().value;
      if (sessions.size >= 32 && oldest !== undefined) sessions.delete(oldest);
      sessions.set(id, {});
    }
    return sessions.get(id) || {};
  };
  return {
    /** @template {object} M @param {string} id @param {M[]} native @returns {M[]} */
    project(id, native) {
      const state = get(id);
      state.native = native;
      const saved = state.selected;
      if (saved && native.length >= saved.anchor.length && saved.anchor.every((anchor, index) =>
        anchor === JSON.stringify(native[index]))) {
        const projected = [.../** @type {M[]} */ (saved.messages), ...native.slice(saved.replace)];
        state.visible = projected;
        return projected;
      } else {
        delete state.selected;
        state.visible = native;
      }
      return native;
    },
    /** @param {string} id @param {{op: string, branch?: string, from?: string}} args @param {AbortSignal} [signal] */
    async run(id, args, signal) {
      const state = get(id);
      /** @type {{op: string, branch?: string, from?: string, messages?: object[]}} */
      const operation = { ...args };
      const native = state.native;
      if (args.op === "save" || args.op === "merge") {
        const visible = state.visible || [];
        const replace = activeTurn(visible);
        if (replace < 1) throw new Error("No completed turn to checkpoint yet");
        operation.messages = visible.slice(0, replace);
      }
      if (args.op === "native") {
        delete state.selected;
        return { context: "native" };
      }
      if (args.op === "select") {
        const replace = activeTurn(native || []);
        if (!native || replace < 0) throw new Error("No active user turn observed yet");
        const anchor = native.map((message) => JSON.stringify(message));
        const value = await bridge(cwd, { action: "dag", session: id, request: { ...operation, op: "read" } }, signal);
        // Keep the live user prompt and its entire tool exchange, including
        // the call that selected this checkpoint and its forthcoming result.
        state.selected = { anchor, replace, messages: value.messages };
        return { id: value.id, message_count: value.messages.length, parents: value.parents };
      }
      return bridge(cwd, { action: "dag", session: id, request: operation }, signal);
    },
  };
}
