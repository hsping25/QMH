"""Codex hooks and stdio/Streamable HTTP MCP registration."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from ..safety import atomic_json, atomic_text, checked_dir, file_lock, read_json, read_text, repo_context
from .claude_code import _is_ours, argv, command
from .runtime import hook_group, run_hook as guarded

EVENTS = {
    "session-start": ("SessionStart", None, 5),
    "user-prompt-submit": ("UserPromptSubmit", None, 5),
    "post-tool-use": ("PostToolUse", r"^apply_patch$", 15),
    "post-model-request": ("PostModelRequest", None, 5),
    "pre-compact": ("PreCompact", None, 10),
    "stop": ("Stop", None, 10),
}
_PATCH_PATH = re.compile(r"^\*\*\* (?:Update|Add|Delete|Move to)(?: File)?: (.+)$", re.M)
_BEGIN = "# BEGIN QMH MANAGED MCP\n"
_END = "# END QMH MANAGED MCP\n"


def path_for(project, global_install=False):
    if global_install:
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    return project.root / ".codex"


def install(project, *, global_install=False, mcp_port=None, invocation=None, save_json=atomic_json, save_text=atomic_text):
    import tomllib

    directory = path_for(project, global_install)
    if global_install:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    else:
        checked_dir(directory, create=True)
    path = directory / "hooks.json"
    config = directory / "config.toml"
    with file_lock(directory / "qmh.lock"):
        settings = read_json(path, default={})
        updated = {}
        hooks = settings.get("hooks", {})
        for key, (event, matcher, timeout) in EVENTS.items():
            groups = []
            for group in hooks.get(event, []):
                kept = [item for item in group["hooks"] if not _is_ours(item, "hook", key, "--host", "codex")]
                if kept:
                    groups.append({**group, "hooks": kept})
            words = ("hook", key, "--host", "codex")
            hook = hook_group(command(*words, invocation=invocation), timeout, matcher)
            if os.name == "nt":
                windows = subprocess.list2cmdline(argv(*words, invocation=invocation))
                if any(char in windows for char in "%!\n\r&|<>^"):
                    raise ValueError("QMH command cannot be safely represented in cmd.exe")
                hook["hooks"][0]["commandWindows"] = windows + (" 2>nul & exit /b 0" if invocation else "")
            groups.append(hook)
            updated[event] = groups
        try:
            current = read_text(config, limit=1024 * 1024)
        except FileNotFoundError:
            current = ""
        start, marker, tail = current.partition(_BEGIN)
        if marker:
            _, end, suffix = tail.partition(_END)
            if not end:
                raise ValueError("Incomplete QMH managed TOML section")
            other = start + suffix
        else:
            other = current
        config_data = tomllib.loads(other)
        transport = "external configuration preserved"
        new_config = current
        if "qmh" not in config_data.get("mcp_servers", {}):
            if mcp_port is None:
                executable, *arguments = argv("mcp", invocation=invocation)
                if invocation and global_install:
                    arguments.extend(("--client", "codex"))
                if project is not None:
                    arguments.extend(("--root", str(project.root)))
                body = (f"command = {json.dumps(executable, ensure_ascii=False)}\n"
                        f"args = {json.dumps(arguments, ensure_ascii=False)}\n"
                        'env_vars = ["XDG_CONFIG_HOME"]\n')
                transport = "stdio"
            else:
                if not 1 <= mcp_port <= 65535:
                    raise ValueError("Invalid MCP HTTP port")
                body = (f'url = "http://127.0.0.1:{mcp_port}/mcp"\n'
                        'bearer_token_env_var = "QMH_MCP_TOKEN"\n')
                transport = "Streamable HTTP"
            new_config = (other.rstrip() + "\n\n" if other.strip() else "") + _BEGIN + "[mcp_servers.qmh]\n" + body + _END
            tomllib.loads(new_config)
        merged = {**settings, "hooks": {**hooks, **updated}}
        if merged != settings:
            save_json(path, merged)
        if new_config != current:
            save_text(config, new_config)
    return path, transport


def _context(event, context):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}} if context else None


def _handle(key, event, project, session, payload):
    if key == "session-start":
        from ..memory.handoff import load

        return _context(event, repo_context(load(project), 1400))
    if key == "user-prompt-submit":
        from ..daemon import for_prompt

        return _context(event, for_prompt(project, session, payload.get("prompt")))
    if key in ("stop", "pre-compact"):
        from ..memory.handoff import refresh

        refresh(project, session=session)
    elif key == "post-model-request" and session:
        from ..memory.cache_watchdog import capture, codex_usage, tail_usage

        usage = payload.get("token_usage") or {}
        tail = tail_usage(payload.get("transcript_path"))
        if usage or tail:
            capture(project, session, {"context_window": {"total_input_tokens": usage.get("input_tokens"),
                    "current_usage": codex_usage(usage) if usage else tail["current_usage"],
                    "context_window_size": tail.get("context_window_size")}, "rate_limits": tail.get("rate_limits")})
    elif key == "post-tool-use" and payload.get("tool_name") == "apply_patch":
        from ..compiler.compile import note_files
        from ..healer.firewall import heal
        from ..memory.handoff import record_changes

        paths = _PATCH_PATH.findall((payload.get("tool_input") or {}).get("command", ""))[:200]
        response = payload.get("tool_response")
        description = str(response).lower()
        failed = any(phrase in description for phrase in ("failed to find expected lines", "verification failed", "apply_patch failed"))
        note_files(project, session, paths, mismatch=failed, edited=not failed)
        if paths and not failed:
            record_changes(project, paths)
            if payload.get("permission_mode") != "plan":
                return _context(event, heal(project, session, paths))
    return None


def run_hook(key):
    event, _, timeout = EVENTS[key]

    def normalize(payload):
        if payload.get("hook_event_name", event) != event:
            raise ValueError("Unexpected Codex event")
        if payload.get("agent_id"):
            return None
        return payload.get("cwd"), payload.get("session_id")

    return guarded(key, timeout, normalize, lambda project, session, payload: _handle(key, event, project, session, payload),
                   host="codex")


def diagnostics(project):
    executable = shutil.which("codex")
    candidates = [path_for(project, True) / "hooks.json"]
    if project:
        candidates.append(path_for(project) / "hooks.json")
    configured = any(any(_is_ours(item, "hook", key, "--host", "codex")
                         for group in (read_json(path, default={}).get("hooks", {}).get(event, []))
                         for item in group.get("hooks", ())) for path in candidates for key, (event, _, _) in EVENTS.items())
    suffix = "QMH hooks installed; review or confirm approval in /hooks" if configured else "QMH hooks not registered"
    return f"{'available' if executable else 'not on PATH'}; {suffix}"
