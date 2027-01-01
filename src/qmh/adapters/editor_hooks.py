"""Native Gemini CLI and Cursor lifecycle hooks."""

import os
from pathlib import Path

from ..safety import file_lock, read_json, repo_context
from .antigravity import shell_command
from .claude_code import _is_ours
from .runtime import hook_group, run_hook as guarded

EVENTS = {
    "gemini": {"session-start": "SessionStart", "prompt": "BeforeAgent", "stop": "SessionEnd"},
    "cursor": {"session-start": "sessionStart", "stop": "sessionEnd"},
}


def gemini_settings():
    return Path(os.environ.get("GEMINI_CLI_HOME") or Path.home()).expanduser() / ".gemini/settings.json"


def install(host, invocation, save_json):
    path = gemini_settings() if host == "gemini" else Path.home() / ".cursor/hooks.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(path.with_name(path.name + ".qmh.lock")):
        settings = read_json(path, default={})
        if host == "cursor":
            settings.setdefault("version", 1)
        hooks = settings.setdefault("hooks", {})
        for key, event in EVENTS[host].items():
            command = shell_command("hook", key, "--host", host, invocation=invocation)
            group = (hook_group(command, 5000) if host == "gemini" else {"command": command, "timeout": 5})
            current = hooks.get(event, [])
            updated = []
            for item in current:
                words = ("hook", key, "--host", host)
                if host == "cursor":
                    if not _is_ours({"type": "command", **item}, *words) and item != group:
                        updated.append(item)
                else:
                    nested = [hook for hook in item["hooks"] if not _is_ours(hook, *words)]
                    if nested or not item["hooks"]:
                        updated.append({**item, "hooks": nested})
            hooks[event] = [*updated, group] if group not in updated else updated
        save_json(path, settings)
    return path


def run_hook(host, key):
    event = EVENTS[host][key]

    def normalize(payload):
        if payload.get("hook_event_name", event) != event:
            return None
        if host == "gemini":
            return payload.get("cwd"), payload.get("session_id")
        roots = payload.get("workspace_roots")
        if isinstance(roots, list) and len(roots) == 1:
            return roots[0], payload.get("conversation_id")
        return None

    def handle(project, session, payload):
        from ..memory import handoff

        if key == "stop":
            handoff.refresh(project, session=session)
            return None
        if key == "prompt":
            from ..daemon import for_prompt

            context = for_prompt(project, session, payload.get("prompt"))
        else:
            context = repo_context(handoff.load(project), 1400)
        if not context:
            return None
        if host == "cursor":
            return {"additional_context": context}
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}

    return guarded(key, 5, normalize, handle, host=host)
