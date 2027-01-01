import os
import sys

if __package__ in (None, ""):
    # Generated hooks run this absolute entry point with Python's -I -S flags.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))


def _invoke():
    # Registered hooks never load the CLI parser, including after a stale or invalid invocation.
    if sys.argv[1:2] == ["hook"]:
        if sys.argv[2:4] == ["statusline", "--append"] and len(sys.argv) == 5:
            from qmh.adapters.claude_code import run_statusline

            return run_statusline(sys.argv[4])
        if len(sys.argv) == 3 or (len(sys.argv) == 5 and sys.argv[3:] == ["--host", "claude_code"]):
            from qmh.adapters import claude_code as adapter

            return adapter.run_hook(sys.argv[2]) if sys.argv[2] in (*adapter.EVENTS, "statusline") else 0
        if len(sys.argv) == 5 and sys.argv[3] == "--host":
            if sys.argv[4] == "codex":
                from qmh.adapters import codex as adapter
            elif sys.argv[4] == "antigravity":
                from qmh.adapters import antigravity as adapter
            elif sys.argv[4] in ("cursor", "gemini"):
                from qmh.adapters import editor_hooks

                host = sys.argv[4]
                return editor_hooks.run_hook(host, sys.argv[2]) if sys.argv[2] in editor_hooks.EVENTS[host] else 0
            else:
                return 0
            return adapter.run_hook(sys.argv[2]) if sys.argv[2] in adapter.EVENTS else 0
        return 0
    if sys.argv[1:] == ["daemon-service"]:
        from qmh.daemon import background

        return background()
    if sys.argv[1:] == ["tray-service"]:
        from qmh.tray import run

        return run()
    from qmh.cli import main

    return main()


def _main():
    action = sys.argv[1] if len(sys.argv) > 1 else None
    background = action in ("hook", "daemon-service", "tray-service") or (action in ("bridge", "mcp") and "--client" in sys.argv[2:])
    if not background:
        return _invoke()
    try:
        return _invoke()
    except Exception as exc:
        try:
            from qmh.config import background_log_dir
            from qmh.safety import safe_log

            safe_log(background_log_dir(), sys.argv[1], exc)
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(_main())
