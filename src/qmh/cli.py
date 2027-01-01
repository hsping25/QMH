"""Public CLI and host/plugin entry points."""

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

from .adapters import antigravity, claude_code, codex, editor_hooks
from .config import claude_settings, discover, load_settings, paused, trust
from .safety import read_json, wal_database

HOSTS = ("claude_code", "antigravity", "codex")


def _parser():
    parser = argparse.ArgumentParser(prog="qmh", description="Local quota harness for coding agents")
    commands = parser.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("init", help="register host hooks and build the local index")
    setup.add_argument("--global", dest="global_install", action="store_true", help="install for all worktrees")
    setup.add_argument("--host", choices=HOSTS, default="claude_code")
    setup.add_argument("--mcp-port", type=int, help="register Codex's loopback HTTP MCP instead of stdio")
    silent = commands.add_parser("install-silent", help="install and start QMH as a headless user service")
    silent.add_argument("--workspace", type=Path, help=argparse.SUPPRESS)  # Compatibility with older installer scripts.
    commands.add_parser("on", help="resume QMH and enable its user service")
    commands.add_parser("off", help="pause QMH automatic processing and stop its user service")
    commands.add_parser("uninstall", help="remove the headless installation and restore its host settings")
    approve = commands.add_parser("approve-execution", aliases=["trust"],
                                  help="approve manual test and benchmark execution for a project")
    approve.add_argument("path", type=Path, nargs="?", default=Path.cwd())
    commands.add_parser("doctor", help="show runtime and hook registration diagnostics")
    status = commands.add_parser("status", help="show agent connections and recent activation")
    status.add_argument("--json", action="store_true", help="show worktree cache and task measurements as JSON")
    status.add_argument("--session", help="read a specific Claude session instead of the latest status line")
    status.add_argument("--transcript", help="read the last usage sample from a Claude JSONL transcript")
    handoff = commands.add_parser("handoff", help="prepare a worktree handoff")
    handoff.add_argument("--bead", type=Path, help="append or update a bead from this JSON file")
    handoff.add_argument("--run", type=Path, help="record an explicitly measured task run from this JSON file")
    handoff.add_argument("--session", help="include the most recent tests for this Claude session")
    hook = commands.add_parser("hook", help="host event entry point")
    hook.add_argument("event", choices=sorted(set(claude_code.EVENTS) | set(antigravity.EVENTS) | set(codex.EVENTS)
                                              | {"statusline", "prompt"}))
    hook.add_argument("--host", choices=(*HOSTS, *editor_hooks.EVENTS), default="claude_code")
    runner = commands.add_parser("run-test", help="execute a standalone test with local logging")
    runner.add_argument("--session", required=True)
    runner.add_argument("--command", required=True)
    commands.add_parser("index", help="refresh a worktree's index and generated aliases")
    commands.add_parser("daemon", help="serve a warm worktree index over a private Unix socket")
    batch = commands.add_parser("batch", help="run a JSON batch of source queries or tests")
    batch.add_argument("request", type=Path)
    batch.add_argument("--session")
    mcp = commands.add_parser("mcp", help="serve stdio or authenticated loopback Streamable HTTP MCP")
    mcp.add_argument("--root", type=Path)
    mcp.add_argument("--http", type=int, metavar="PORT")
    mcp.add_argument("--endpoint", action="store_true", help="show the private daemon HTTP configuration for this worktree")
    mcp.add_argument("--client", help=argparse.SUPPRESS)
    mcp.add_argument("--allow-tests", action="store_true", help="allow local test execution under the server's own permissions")
    bench = commands.add_parser("bench", help="counterbalanced A/B benchmark in clean Git copies")
    bench.add_argument("manifest", type=Path)
    bench.add_argument("--repetitions", type=int, default=3)
    bench.add_argument("--output", type=Path)
    switch = commands.add_parser("switch", help="prepare or launch a same-worktree host handoff")
    switch.add_argument("target", choices=HOSTS)
    switch.add_argument("--from", dest="source", choices=HOSTS)
    switch.add_argument("--session")
    switch.add_argument("--launch", action="store_true")
    heal = commands.add_parser("heal", help="try one bounded local GPU quick fix")
    heal.add_argument("path")
    heal.add_argument("--weights", type=Path, required=True)
    heal.add_argument("--delta", type=Path)
    heal.add_argument("--diagnostic", required=True)
    heal.add_argument("--session", default="manual-heal")
    dag = commands.add_parser("dag", help="manage explicit native-message checkpoints")
    dag.add_argument("session")
    dag.add_argument("request", type=Path)
    bridge = commands.add_parser("bridge", help="JSON bridge for native integrations")
    bridge.add_argument("--client", choices=("opencode",), help=argparse.SUPPRESS)
    return parser


def _doctor(project):
    import tempfile

    from .safety import file_lock
    from .headless import detected_hosts, diagnostics, status_lines

    with tempfile.TemporaryDirectory(prefix="qmh-doctor-") as directory:
        path = Path(directory)
        with file_lock(path / "check.lock"), wal_database(path / "check.db") as db:
            wal = db.execute("PRAGMA journal_mode").fetchone()[0]
            busy = db.execute("PRAGMA busy_timeout").fetchone()[0]
    local = claude_code.installed(claude_code.local_settings(project.root)) if project.trusted else 0
    global_count = claude_code.installed(claude_settings())
    installed = set(detected_hosts())
    host = "available" if shutil.which("claude") else "detected outside PATH" if "claude_code" in installed else "not detected"
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    print(f"SQLite: {sqlite3.sqlite_version} ({wal.upper()}, busy_timeout={busy} ms)")
    print("File locking: OK")
    print(f"Project: {project.root}")
    print(f"Project policy: {'Global Auto-On' if project.trusted else 'excluded'}")
    print(f"Claude Code CLI: {host}")
    print(f"Claude Code hooks: local {local}/{len(claude_code.EVENTS)}, global {global_count}/{len(claude_code.EVENTS)}")
    print("Codex CLI: " + codex.diagnostics(project if project.trusted else None))
    antigravity_cli = shutil.which("agy")
    print("Antigravity: " + ("CLI available" if antigravity_cli else "detected outside PATH" if "antigravity" in installed else "not detected"))
    ag_local = antigravity.installed(antigravity.path_for(project))[0] if project.trusted else 0
    ag_global = antigravity.installed(antigravity.path_for(None, global_install=True))[0]
    print(f"Antigravity hooks: local {ag_local}/{len(antigravity.EVENTS)}, global {ag_global}/{len(antigravity.EVENTS)}")
    from importlib.util import find_spec

    print("Tree-sitter: " + ("Python/TypeScript grammars available" if all(find_spec(name) for name in
                            ("tree_sitter", "tree_sitter_python", "tree_sitter_typescript")) else "optional grammars not installed"))
    headless = diagnostics()
    if headless:
        print("Headless service: " + headless)
        lines = status_lines(project)
        print("\n".join(lines[1:]))
        if headless.startswith("unavailable") or (headless.startswith("active") and lines[-1].endswith("MCP HTTP: off")):
            return 1
    return 0


def _status(project, args):
    if not (args.json or args.session or args.transcript):
        from .headless import status_lines

        print("\n".join(status_lines(project)))
        return 0
    from .memory import cache_watchdog

    data = {"project": str(project.root), "eligible": project.trusted, "trusted": project.trusted,
            "worktree_hash": project.key, "state_dir": str(project.state_path) if project.trusted else None}
    if args.session:
        status = cache_watchdog.session_status(project, args.session)
    else:
        try:
            status = read_json(project.state() / "statusline.json", default={})
        except FileNotFoundError:
            status = {}
    data["cache"] = cache_watchdog.assess(status, args.transcript)
    data["rewrite_tests"] = load_settings(project).rewrite_tests
    data["task_runs"] = []
    data["rule_health"] = []
    if project.trusted:
        from .safety import checked_file
        from .telemetry.db import summary

        try:
            database = checked_file(project.state() / "telemetry.db")
        except FileNotFoundError:
            database = None
        if database is not None and database.exists():
            data.update(summary(database))
    print(json.dumps(data, indent=2))
    return 0


def _handoff(project, args):
    from .memory import beads_store, handoff

    if args.bead or args.run:
        if not project.trusted:
            raise PermissionError("QMH is disabled for this project path")
    if args.bead:
        fields = read_json(args.bead)
        print(f"Bead: {beads_store.append(project, fields)}")
    if args.run:
        from .telemetry.db import TaskRun, record_run

        data = read_json(args.run)
        if args.session:
            from .compiler.session_ledger import measurements

            observed = measurements(project, args.session)
            rules = list(dict.fromkeys([*observed["active_rules"], *data.get("active_rules", [])]))
            data = {**observed, **data, "active_rules": rules}
        run = TaskRun.from_measurement(project, data)
        disabled = record_run(project.state(create=True) / "telemetry.db", run)
        if disabled:
            print("Disabled rules: " + ", ".join(disabled))
    text = (handoff.refresh(project, session=args.session) if project.trusted else handoff.render(project))
    if text:
        print(text, end="" if text.endswith("\n") else "\n")
    else:
        print("No handoff data.")
    return 0


def _index(project):
    from .compiler.ast_indexer import Index
    from .compiler.topk_gate import write_aliases

    if not project.trusted:
        raise PermissionError("QMH is disabled for this project path")
    index = Index(project).load().refresh()
    index.persist()
    write_aliases(project, index.symbols)
    return len(index.files), len(index.symbols)


def _bridge(project, client=None):
    raw = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("Bridge input is too large")
    payload = json.loads(raw)
    action = payload.get("action")
    if action == "compile":
        try:
            if project.trusted and not paused():
                from .daemon import for_prompt

                return {"context": for_prompt(project, payload.get("session"), payload.get("prompt"), limit=7700)}
        except Exception:
            pass  # An automatic context lookup must not interrupt the host's request.
        return {"context": ""}
    if paused() or not project.trusted:
        raise PermissionError("QMH is paused or disabled for this project path")
    from .daemon import activate

    activate(project)
    if client:
        from .activity import record

        record(client)
        if action == "observe":
            return {}
    if action == "batch":
        from .batch.runner import render_results, run_batch

        outputs = run_batch(project, payload["operations"], session=payload.get("session"))
        return {"context": render_results(outputs)}
    if action == "dag":
        from .context_dag import operate

        return operate(project, payload["session"], payload["request"])
    raise ValueError("Unknown bridge operation")


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.action in ("install-silent", "on", "off", "uninstall"):
        from .headless import manage

        return manage(args.action)
    if args.action == "hook":
        if args.host in editor_hooks.EVENTS:
            return editor_hooks.run_hook(args.host, args.event) if args.event in editor_hooks.EVENTS[args.host] else 0
        adapter = {"claude_code": claude_code, "antigravity": antigravity, "codex": codex}[args.host]
        if args.event not in adapter.EVENTS and not (args.host == "claude_code" and args.event == "statusline"):
            return 0
        return adapter.run_hook(args.event)
    try:
        if args.action in ("approve-execution", "trust"):
            print(f"Execution approved: {trust(args.path)}")
            return 0
        if args.action == "init" and args.global_install:
            project = None
        else:
            project = discover((args.root if args.action == "mcp" else None) or Path.cwd())
        if args.action == "init":
            if project is not None and not project.trusted:
                raise PermissionError("QMH is disabled for this project path (use qmh init --global for host registration)")
            if args.mcp_port is not None and args.host != "codex":
                raise ValueError("--mcp-port requires --host codex")
            if args.host == "claude_code":
                path, status = claude_code.install(project, global_install=args.global_install)
                if not status:
                    print("Existing statusLine preserved; qmh status can read usage from --transcript.")
            elif args.host == "antigravity":
                path = antigravity.install(project, global_install=args.global_install)
            else:
                path, transport = codex.install(project, global_install=args.global_install, mcp_port=args.mcp_port)
                print(f"Codex MCP: {transport}; review hook approval using /hooks")
            print(f"{args.host} hooks: {path}")
            if project is not None:
                files, symbols = _index(project)
                print(f"Index: {files} files, {symbols} symbols")
            return 0
        if args.action == "doctor":
            return _doctor(project)
        if args.action == "status":
            return _status(project, args)
        if args.action == "handoff":
            return _handoff(project, args)
        if args.action == "index":
            files, symbols = _index(project)
            print(f"Index: {files} files, {symbols} symbols")
            return 0
        if args.action == "daemon":
            from .daemon import background

            return background(project)
        if args.action == "mcp":
            import os

            from .mcp_server import _client_project, endpoint, http_server, stdio

            if args.endpoint:
                print(json.dumps(endpoint(project), indent=2))
            elif args.http is None:
                auto_root = bool(args.client and not args.root)
                stdio(_client_project(Path.cwd()) if auto_root else project, allow_tests=args.allow_tests,
                      client=args.client, auto_root=auto_root)
            else:
                with http_server(project, args.http, os.environ.get("QMH_MCP_TOKEN"), allow_tests=args.allow_tests) as server:
                    print(f"http://127.0.0.1:{server.server_port}/mcp", flush=True)
                    server.serve_forever()
            return 0
        if args.action == "run-test":
            from .batch.test_rewriter import run_test

            return run_test(project, args.session, args.command)
        if args.action == "heal":
            from .healer.firewall import heal
            from .healer.local_sidecar import LocalSidecar
            from .telemetry.db import rule_enabled

            if not project.explicit or not rule_enabled(project, "healer.stage3"):
                raise PermissionError("GPU healing requires trust and an enabled stage3 circuit")
            sidecar = LocalSidecar(args.weights, args.delta)
            context = heal(project, args.session, [args.path],
                           generate=lambda path, text: sidecar.candidate(path, text, args.diagnostic))
            if context:
                print(context)
            return 0
        if args.action == "batch":
            from .batch.runner import run_batch

            result = run_batch(project, read_json(args.request), session=args.session)
        elif args.action == "bench":
            from .bench import run

            result = run(project, args.manifest, repetitions=args.repetitions, result_path=args.output)
        elif args.action == "switch":
            from .memory.switch import switch

            result = switch(project, args.target, source=args.source, session=args.session, launch=args.launch)
        elif args.action == "dag":
            from .context_dag import operate

            result = operate(project, args.session, read_json(args.request, limit=4 * 1024 * 1024))
        else:
            result = _bridge(project, args.client)
        print(json.dumps(result, ensure_ascii=args.action == "bridge", indent=None if args.action == "bridge" else 2))
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, RuntimeError) as exc:
        if args.action in ("bridge", "mcp") and args.client:
            from .headless import _log

            _log(args.action, exc)
            return 0
        print(f"qmh: {exc}", file=sys.stderr)
        return 1
