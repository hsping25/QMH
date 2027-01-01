> **Language:** **English** | [한국어](docs/QUOTA_HARNESS_SPEC.ko.md)

# Quota-Multiplier Harness (QMH) v3.0 Technical Specification

> **Purpose**: A local sidecar harness for Claude Code (CLI / VS Code), Google Antigravity, OpenAI Codex (CLI / VS Code / Desktop), OpenCode, Cursor, and Orca that extends effective usage quotas without compromising code quality or test pass rates.
> **Runtime**: Local Python 3.11+ standard-library core + official lifecycle hooks + native plugins + lightweight MCP (≤ 3 tools). No API keys, no OAuth proxies, no third-party runtime dependencies required.

## 1. Core Philosophy & Hard Guardrails

Agent quota consumption is driven by **Total Turns ($T$) × Repeated Context Re-transmission**, not single-turn output verbosity:
1. **Orientation Tax**: 5–15 turns spent listing files, grepping, and reading unrelated code before the first edit.
2. **Prompt Cache Invalidation**: Mid-session model switches, idle cache expiration, or redundant context injection forcing full-price re-processing.
3. **Trivial Error Retry Loops**: Formatting/lint/import mistakes causing frontier models to re-read tens of thousands of tokens.
4. **Context Rot**: Failed debug traces lingering across all subsequent turns.

### Non-Negotiable Anti-Patterns
- **No blind global shell compression**: Blindly truncating shell/diagnostic output increases turns and total cost; only intent-respecting allowlisted test output compaction is permitted, with automatic bypass on verbose flags or consecutive failures.
- **No unofficial OAuth reverse proxies or client binary patching**: Strictly uses official hooks, plugins, standard MCP, and local handoff files.
- **CLI-First (≤ 3 MCP tools)**: Prevents fixed system-prompt bloat (`qmh_batch_exec`, `qmh_handoff`, `qmh_context_branch`).
- **No silent Ghost Edits**: If the local healer mutates a file on disk, it always returns a compact unified diff (≤ 15 lines, ≤ 600 bytes) to keep the model's mental model synchronized; if unchanged, it outputs 0 bytes.

## 2. Four-Layer Architecture

| Layer | Components | Responsibility |
| :--- | :--- | :--- |
| **Layer 1: Host Adapters** | Claude Code, Antigravity, Codex, OpenCode (`opencode.mjs`), Pi (`qmh.ts`), Cursor, Orca (global inheritance) | Normalize host-specific hook/plugin schemas, blocking conventions, and output replacement contracts |
| **Layer 2: Five Core Engines** | Pre-Prompt Context Compiler, Diff-Synced Healer, Batch Runtime & Test Rewriter, Cache/Beads Handoff Manager, Direct-Waste Circuit Breaker | Eliminate exploration turns, fix trivial errors locally, deduplicate context, protect caches, auto-disable harmful rules |
| **Layer 3: State & Safety Store** | SQLite WAL (`graph.db`, `telemetry.db`), `beads.jsonl`, per-worktree session ledgers under `~/.qmh/projects/<hash>/` | Lock-safe concurrent storage across parallel worktrees (e.g., Orca) without polluting user repos |
| **Layer 4: Local Execution Runtime** | Built-in Python AST (optional Tree-sitter), on-demand Unix-socket daemon (`qmh-daemon`), optional local GPU sidecar | Zero-API-cost parsing, indexing, and bounded background watching (≤ 50 MB RAM target) |

## 3. Five Core Modules

1. **Module 1 — Zero-Turn Pre-Prompt Context Compiler (`compiler/`)**:
   - Deterministic anchor fast-path (explicit paths, symbols, stack frames, `git diff`) + Top-$k$ cluster sharpness gate ($z_k$) + bilingual alias support.
   - Session-scoped SHA-256 injection ledger (`session_ledger.py`): unchanged symbols cost 0 tokens; modified symbols inject delta diffs only.
   - 3-Layer Progressive Disclosure (L2 full body / L1 1-hop signatures / L0 file & test pointers) under an 8,000-char inline cap, wrapped in `<qmh_repo_data untrusted="true">` delimiters.
   - Abbreviation/version-safe log splitter (`_ABBR_PAT`, max 36 tokens).
2. **Module 2 — Diff-Synced Local Healer (`healer/`)**:
   - Safe opt-in formatting/linting without executing untrusted repo plugins; Python `ast.parse` validation + atomic `fsync`/`os.replace` + crash-surviving receipt journal.
   - Returns compact unified diff (≤ 15 lines, ≤ 600 bytes) whenever a file changes; discards fixes that exceed the diff budget.
3. **Module 3 — Intent-Respecting Test Rewriter & Batch Runtime (`batch/`)**:
   - Compacts successful output for standalone allowlisted test commands (`pytest`, `vitest`, `jest`, `cargo test`, `go test`) while keeping full logs in private `test-logs/`.
   - Bypasses commands with `-v`/`-s`/`--verbose`, pipes, redirects, chains, or retries immediately after a failure.
4. **Module 4 — Cache-Safe Beads Memory & Auto-Handoff (`memory/`)**:
   - Append-only `beads.jsonl` with OS file locking (`flock`/`msvcrt`) + SQLite WAL projection + automatic `HANDOFF.md` refresh on `Stop`/`PreCompact` and injection on `SessionStart`.
   - Dual context split warning: `min(20% of context window, 60,000 tokens)` + idle cache expiry detection + model-switch detection.
5. **Module 5 — Direct-Waste Circuit Breaker (`telemetry/`)**:
   - Size-bucketed (`S`/`M`/`L`) metrics + direct waste rate monitoring (disables healer stage if post-heal edit mismatch > 10%, adjusts compiler if unused injection rate is excessive).

## 4. Security, Concurrency & Fail-Open Invariants

- **Global Fail-Open (`safety.py`)**: Every hook runs under a `timeout * 0.8` watchdog timer and top-level exception handler, always exiting `0` with empty stdout on error so coding agents are never blocked.
- **Machine-Wide Auto-On + Denylist**: Active across eligible projects by default while excluding filesystem roots, home directory root, `/System`, `/usr`, `/etc`, `C:\Windows`, `~/Downloads`, `/tmp`, and `~/.ssh`.
- **On-Demand Bounded Watching**: `qmh-daemon` watches only recently active projects (max 24) and unloads idle projects after 30 minutes.
- **Privacy-Safe Logging**: `safe_log` records only timestamps, event names, and exception class names—never raw exception messages or conversation text.

For the full original Korean architectural specification, see [docs/QUOTA_HARNESS_SPEC.ko.md](docs/QUOTA_HARNESS_SPEC.ko.md).
