> **Language:** **English** | [한국어](docs/README.ko.md) | [日本語](docs/README.ja.md) | [简体中文](docs/README.zh-CN.md)

# Quota-Multiplier Harness (QMH)

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/runtime-stdlib%20only-brightgreen.svg)](pyproject.toml)

**Local, zero-API-key quota optimization sidecar for coding agents** — reduces wasted exploration turns, protects prompt caches, syncs scoped auto-fixes, and preserves cross-session handoffs across **Claude Code, Google Antigravity, OpenAI Codex, OpenCode, Cursor, Orca, Cline, Roo Code, and Zed**.

### Highlights
- **Measured savings (`GPT-6.2 Sol xhigh`, 2-task initial paired check, 100% pass rate)**: **-32.4% turns** (37 → 25), **-54.9% cache-read tokens** (832,478 → 375,594), and **-37.6% output tokens** (4,446 → 2,774). See the full table at the bottom.
- **Zero-dependency core**: Runs on Python 3.11+ standard library with SQLite WAL, OS file locks, and strict Fail-Open safety (`exit 0` on any internal error).
- **Machine-wide & clean**: Activates automatically across eligible projects (with system/temp/Downloads/SSH denylist protection) and stores state privately under `~/.qmh/projects/<hash>/` without cluttering project repos.
- **No extra subscription or keys**: Works locally over official lifecycle hooks, native plugins, and lightweight MCP using your existing agent sessions.

### Quick Start

```sh
# Linux / macOS
sh install.sh

# Windows (or double-click install.cmd)
install.cmd
```

Verify installation and active host hooks:

```sh
qmh status
qmh doctor
```

---

QMH is a local Python 3.11+ sidecar for coding agents. The base runtime uses the standard library. Run `python3 -m qmh` from this checkout, or install the optional `qmh` launcher with `pip install .`.

[Design specification](QUOTA_HARNESS_SPEC.md) · [Claude Code hooks](https://code.claude.com/docs/en/hooks) · [Antigravity hooks](https://antigravity.google/docs/hooks) · [Codex hooks](https://developers.openai.com/codex/hooks)

For an extracted release ZIP, use [INSTALL.md](INSTALL.md). Build the distributable ZIP with `python3 scripts/build_zip.py`.

## Headless installation

```sh
python3 -m qmh install-silent
qmh status
qmh doctor
```

The silent installer registers native hooks for detected Claude Code, Antigravity, Gemini CLI, Codex, and Cursor, and the local OpenCode V2 plugin. It registers stdio MCP for detected Cline, Roo Code, Zed, and GitHub Copilot clients. Orca inherits the configuration of its underlying agent. Native workspace, hook, and tool approvals still apply. `qmh status` distinguishes a saved registration from an observed connection and reports each agent's last observed activation. Claude's badge appends to the existing status line; cache hit percentage comes from host counters, and `-?턴` means avoided turns have not been measured.

Linux uses `systemd --user` and requests boot startup through user lingering when permitted; macOS LaunchAgents and Windows Task Scheduler start at user sign-in. Installation is per user, and QMH is **on by default in every eligible project**. There is no workspace setup step. The installer puts its shared skill at `~/.agents/skills/qmh/SKILL.md`.

Drive/filesystem roots and the entire home directory are excluded as project roots. The denylist also excludes `/System`, `/usr`, `/etc`, `C:\Windows`, `~/Downloads`, `/tmp`, `~/.ssh`, and other system, temporary and QMH state paths, including their descendants and symlink targets. QMH uses the canonical Git worktree root when present, otherwise a recognized project directory or the host's working directory.

An eligible hook or MCP request starts watching its project. The daemon polls at most 24 recently requested projects; after 30 minutes without a request it discards a project's active state. Background polling never starts with a list of folders to discover. It updates the index and built-in Python syntax diagnostics, and only synchronous hooks can apply optional lint fixes. The Linux service enforces a 50 MB hard limit; the watcher and warm index have bounded in-memory state. Daemon-wide errors go to `~/.config/qmh/logs/qmh.log` by default, with one rotated copy and a 5 MB limit per file.

On Linux desktops with Cinnamon's XApp tray support, QMH adds one icon at graphical sign-in. Green means running; gray means paused; amber means starting, switching, or unavailable. Left-click to toggle, or right-click to use the menu. QMH starts enabled on install and remembers an explicit pause until you turn it back on. The tray can also be used after `qmh off`, which pauses processing and disables daemon startup; `qmh on` resumes and re-enables it.

`qmh uninstall` removes the tray, service, and installed hook changes while keeping user settings, execution approvals, and worktree data. If `qmh` is not on `PATH`, use `python3 -m qmh` from this checkout.

## Manual setup

```sh
python3 -m qmh doctor
python3 -m qmh init --global
```

| Host | Optional project-specific registration | Global setting |
| --- | --- | --- |
| Claude Code | `qmh init` → `.claude/settings.local.json` | `qmh init --global` → `~/.claude/settings.json` |
| Antigravity | `qmh init --host antigravity` → `.agents/hooks.json` | `qmh init --global --host antigravity` → `~/.gemini/config/hooks.json` |
| Codex | `qmh init --host codex` → `.codex/hooks.json` and `.codex/config.toml` | `qmh init --global --host codex` → `$CODEX_HOME` (default `~/.codex`) |

Global registration applies to host processes launched by Orca when they use the same user settings. Reopen affected sessions after installing hooks. Existing Claude status lines are preserved, and Codex requires hook approval using `/hooks` or the desktop hook settings. Keep the registered absolute Python and QMH entry point in place, or run `init` again after moving them. In Codex Code Mode, pair `qmh_batch_exec` reads with the native shell tool for tests so Codex applies its usual approvals and sandbox.

Project state lives in `~/.qmh/projects/<project_root_hash>/`. Each canonical root, including a linked worktree, has its own directory. `qmh status --json` reports the path as `state_dir`. Upgrade leaves old `.agent-state/` and `.qmh.toml` in place. Review old settings before adding their supported keys to the private `settings.toml`; to carry over reviewed bead entries, pass each JSON record to `qmh handoff --bead`. Indexes rebuild from source; old ledgers and test logs stay at their original paths.

`qmh approve-execution /path/to/project` authorizes explicit local test and benchmark execution. Existing approvals and the `qmh trust` alias still work for that purpose; they do not control automatic activation. Hooks preserve host permission checks and fail open.

## Test output and file watching

Claude Code authorizes and runs the original Bash command. For standalone `pytest`, `vitest`, `jest`, `cargo test` and `go test`, QMH saves the output received from the host in the project's private `test-logs/` before compacting a successful result. Failed calls, their next retry in the same session and directory, and output the host marks as truncated stay visible. Explicit reporting or interactive switches, background execution, redirects, chains, and shell expansions pass through unchanged. Rerun `qmh init` in the scope where you installed older QMH hooks to remove the pre-execution wrapper. For byte-for-byte capture independently of host output limits, approve execution and run `qmh run-test --session SESSION --command 'pytest tests'` from the worktree; it also keeps full logs for unsuccessful runs.

`FileChanged` watches a bounded list of source paths by default; Claude Code does not provide a recursive wildcard for this event. Edits and writes also register changes via `PostToolUse`, which can use Bash edit metadata on Claude versions that supply it. To override defaults, create `settings.toml` in the private `state_dir` shown by `qmh status --json`:

```toml
rewrite_tests = true
watch_files = ["src/example.py", "tests/test_example.py"]
compiler = true
lint_fix = false
antigravity_deny_commands = [] # optional exact commands; exit 0 with native deny JSON
```

## Context and scoped fixes

`qmh index` builds the worktree's SQLite graph and Korean alias list. Override or add aliases in `.qmh-aliases.json` as `{"src/cache.py::read_cache":["캐시 조회"]}`. Explicit source paths and symbols bypass the fuzzy gate. The compiler checks up to three ranked candidates for a clean separation, emits file pointers, related signatures and up to two full bodies, and only sends a diff when an already-seen body changes. Short follow-ups and autonomous events stay quiet.

Python AST is built in. `pip install '.[tree-sitter]'` adds Python/TypeScript/TSX symbol parsing. Run `qmh index` or the optional worktree `qmh daemon` from that environment; the registered hooks start in isolated Python and reuse the saved/warm index. Hooks fall back to in-process compilation if the daemon is down. With the daemon running, Claude `Stop` can schedule a local handoff refresh before a reported cache expiry, as long as the project remains active. This does not wake the model or close the host.

Automatic edits are opt-in via `lint_fix = true` in private `settings.toml`. The built-in rule trims trailing whitespace in Python comments without changing strings; automatic lint never launches a repository linter, plugin, or language server. A staged fix that does not fit the 15-line and 600-byte diff budget is discarded. Asynchronous file events queue candidates until a synchronous hook can return the disk diff.

`qmh heal src/example.py --weights /path/to/local-model --diagnostic 'missing import'` enables the optional GPU stage using the `gpu` extra. A local safetensors vector passed through `--delta` is injected once at the output-head input. Generation is offline, uses a strict one-file unified-diff prefix and validator, and tries at most two formulations. CUDA weights and model quality are provider/environment dependent.

## Batch, MCP and message branches

`qmh batch ops.json` reads a JSON array of up to eight operations. For example:

```json
[{"op":"read","path":"src/cache.py","symbol":"read_cache"},{"op":"search","query":"invalidate_cache"},{"op":"test","command":"pytest tests/test_cache.py"}]
```

`qmh_batch_exec` exposes batch reads and searches over `qmh mcp` (stdio). Global stdio connections use a single eligible root from the host, or an eligible working directory when the host does not negotiate roots. Clients that supply neither can use the worktree's `qmh batch` command or a per-worktree `qmh mcp --root /path/to/worktree` registration. Test execution is disabled in installed MCP servers; a standalone server can explicitly enable it with `qmh mcp --allow-tests` for an execution-approved project. The only other MCP tools are `qmh_handoff` and `qmh_context_branch`.

The daemon also starts authenticated Streamable HTTP on loopback. From the intended project, run `qmh mcp --endpoint` to get the URL and both headers (`Authorization` and `QMH-Project-Root`). The URL and credential refresh when the daemon restarts. A separately managed, fixed-port MCP server can be started in an eligible worktree with `QMH_MCP_TOKEN` set to an ASCII secret of at least 24 characters and `qmh mcp --http 8765`. Both HTTP modes validate Host, Origin, authorization, and the requested project.

`qmh dag SESSION request.json` stores immutable native message arrays per worktree/session. Requests support `list`, `save` with `messages`, `fork` with `from` and `branch`, `merge` with `from`, `branch` and an explicitly resolved `messages` array, and `read` by branch or node ID. Writes can supply `expected` to require an unchanged branch head. Merge records both parents and does not silently splice independent tool-call histories.

- [OpenCode V2](https://opencode.ai/docs/build/plugins/server): load the local `integrations/opencode` directory through `plugins` in `opencode.json(c)`. The compiler appends up to 7,700 characters to a new final user message in the outgoing request, once per message ID. OpenCode does not carry that append into later tool continuations. Its two Code Mode tools evaluate native permissions. `context_branch` saves the completed history and can select a checkpoint for the outgoing message array, while preserving the active user turn and its tool exchange. Use `native` to clear the selection. If the host no longer has the expected prefix, it keeps the host history.
- [Pi](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/extensions.md): load `integrations/pi/qmh.ts` as a local extension. It registers the same two Code Mode tools and projects branches via Pi's `context` event. Keep `integrations/shared` beside these extensions. Use `QMH_PYTHON` and `QMH_ENTRYPOINT` to override the interpreter and entry-point path.
- [Codex](https://developers.openai.com/codex/plugins/build): `integrations/codex` is a portable local plugin using the installed `qmh` command. Alternatively, use `qmh init --host codex` for absolute MCP and hook registration. Codex Code Mode can use QMH's MCP tools. The [official app server](https://developers.openai.com/codex/app-server) can fork at a turn boundary into a new thread; `thread/inject_items` appends items, and `thread/revert` removes a turn and its suffix. These APIs do not replace a live message array with an arbitrary QMH checkpoint. Use Codex's native fork for turns and QMH DAG storage for explicitly supplied message arrays. Use one MCP registration per worktree to avoid duplicate tool names.

## Handoffs and measurements

`qmh handoff --bead bead.json` appends to the project's private `beads.jsonl`, updates the SQLite projection, and renders `HANDOFF.md` in the same state directory. Provide an existing `id` to update a bead while keeping prior fields. Example:

```json
{"title":"Fix session resume","files":["src/session.py"],"decisions":["Keep the existing on-disk format"],"rejected":["Reset all sessions"]}
```

`Stop` and `PreCompact` refresh the handoff from stored observations. `SessionStart` can inject it as escaped, untrusted data within the 8,000-character cap. `qmh switch codex --from claude_code --session ID` writes the handoff ticket in the same worktree; `--launch` explicitly starts the destination CLI if installed. `qmh status --json [--session ID] [--transcript PATH]` reports available cache and context counters. On Claude resume, QMH warns about idle/expiring cache or the `min(20% of context, 60,000 tokens)` split threshold. Claude and Antigravity model switches can warn without changing the user's model decision.

`qmh handoff --run run.json` records measured results and updates rule health without inferring a test pass or task completion from a partial transcript. Use a stable `run_id` to make retries idempotent. For example:

```json
{"run_id":"resume-01","host_tool":"claude_code","model_name":"example","changed_files":1,"changed_lines":24,"total_turns":4,"input_tokens":900,"cache_read_tokens":1200,"output_tokens":700,"tests_passed":true,"active_rules":[]}
```

Optional counters: `healer_fixes`, `healer_edit_mismatches`, `injected_symbols`, `used_symbols`. With `--session ID`, QMH fills them from the observed ledger unless supplied directly. `qmh status --json` shows run totals by size and disabled rules.

`qmh bench manifest.json --output results.json` alternates baseline/QMH order across three fresh Git checkouts per arm and task. A manifest has a `driver` argv array (use an absolute driver path), and task objects with `id`, `prompt`, an exact Git `revision`, and optionally `host`. The isolated driver gets `QMH_BENCH_ARM`, `QMH_BENCH_TASK`, `QMH_BENCH_REP`, and `QMH_BENCH_PROMPT`. It must print one JSON measurement with `total_turns`, `input_tokens`, `cache_read_tokens`, `output_tokens`, and `tests_passed`, plus optional `orientation_turns` and actual `quota_tokens`. The optional counter pairs `healer_fixes`/`healer_edit_mismatches` and `injected_symbols`/`used_symbols` produce per-arm rates when observed for every run in that arm. Account setup for a live benchmark belongs in the driver; it does not inherit the user's host settings or home directory. Pass rates cover all attempts; reductions compare paired passing attempts. QMH leaves quota reduction unknown without measured quota data for both arms.

```sh
python3 -m unittest discover -s tests
```

## Paired A/B Benchmark

OpenCode ran GPT-6.2 Sol (`baze-openai/gpt-6.2-sol#xhigh`) in fresh Git worktrees. OFF and prior ON retain their original measurements; only updated ON was rerun, with the same prompts. The Task 1 OFF measurement came from a rerun after an initial collection error. Turns count completed model steps, and passes were independently verified with the requested tests. Compiler characters count Unicode characters appended to the outgoing user message by the updated plugin. A dash means automatic injection was unavailable in that arm; zero means the hook was observed but appended no context.

| Task | QMH | Test result | Total turns | Input tokens | Cache-read tokens | Output tokens | Compiler characters |
|---|---|---|---:|---:|---:|---:|---:|
| Task 1 | OFF | Pass | 19 | 57 | 436,954 | 1,987 | — |
| Task 1 | Prior ON | Pass | 20 | 60 | 472,256 | 2,554 | — |
| Task 1 | Updated ON | Pass | 14 | 42 | 259,995 | 1,754 | 2,318 |
| Task 2 | OFF | Pass | 18 | 54 | 395,524 | 2,459 | — |
| Task 2 | Prior ON | Pass | 14 | 42 | 172,231 | 1,394 | — |
| Task 2 | Updated ON | Pass | 11 | 33 | 115,599 | 1,020 | 0 |

## License

Released under the [MIT License](LICENSE).
