"""Antigravity's named hooks and native invocation/tool payloads."""

import os
import subprocess
from pathlib import Path

from ..config import load_settings
from ..safety import atomic_json, checked_dir, file_lock, read_json, repo_context
from .claude_code import _is_ours, argv, command
from .runtime import MAX_RESPONSE_BYTES, hook_group, json_line, run_hook as guarded

EVENTS = {
    "session-start": ("SessionStart", None, 5),
    "pre-invocation": ("PreInvocation", None, 5),
    "pre-tool-use": ("PreToolUse", "run_command", 5),
    "post-tool-use": ("PostToolUse", "read_file|edit_file|write_file", 15),
    "stop": ("Stop", None, 10),
}
_NAME = "qmh"
_CMD_FALLBACK = " 2>nul & exit /b 0"


def path_for(project, global_install=False):
    return Path.home() / ".gemini/config/hooks.json" if global_install else project.root / ".agents/hooks.json"


def lock_path(path):
    return path.with_suffix(".qmh.lock")


def shell_command(*args, invocation=None):
    if os.name == "nt":
        words = argv(*args, invocation=invocation)
        if any(set(word).intersection('%!\n\r&|<>^()') for word in words):
            raise ValueError("Path or arguments cannot be safely represented in cmd.exe")
        rendered = subprocess.list2cmdline(words)
        return rendered + _CMD_FALLBACK if invocation else rendered
    return command(*args, invocation=invocation)


def _qmh_handler(handler, key):
    if not isinstance(handler, dict) or not isinstance(handler.get("command"), str):
        return False
    definition = {"type": "command", **handler, "command": handler["command"].removesuffix(_CMD_FALLBACK)}
    return _is_ours(definition, "hook", key, "--host", "antigravity")


def _filter_event(entries, key, *, grouped, owned):
    selected = []
    for entry in entries:
        if grouped and isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
            hooks = [hook for hook in entry["hooks"] if _qmh_handler(hook, key) == owned]
            if hooks or (not owned and not entry["hooks"]):
                selected.append({**entry, "hooks": hooks})
        elif (grouped and not owned) or (not grouped and _qmh_handler(entry, key) == owned):
            selected.append(entry)
    return selected


def owned_definitions(settings):
    """Project native named definitions onto their QMH handlers for diagnosis and rollback."""
    definitions = {}
    for name, definition in settings.items():
        if not isinstance(definition, dict):
            continue
        events = {}
        for key, (event, matcher, _) in EVENTS.items():
            entries = definition.get(event)
            if isinstance(entries, list) and (hooks := _filter_event(entries, key, grouped=matcher is not None, owned=True)):
                events[event] = hooks
        if events:
            if "enabled" in definition:
                events["enabled"] = definition["enabled"]
            definitions[name] = events
    return definitions


def _settings(path):
    settings = read_json(path, default={})
    if not isinstance(settings, dict):
        raise ValueError(f"Expected named Antigravity hook definitions: {path}")
    return settings


def installed(path):
    definitions = owned_definitions(_settings(path))
    events = {event for event, _, _ in EVENTS.values()}
    active = {event for definition in definitions.values() if definition.get("enabled", True) is True
              for event in definition.keys() & events}
    registered = {event for definition in definitions.values() for event in definition.keys() & events}
    return len(active), len(registered)


def install(project, *, global_install=False, invocation=None, save_json=atomic_json):
    path = path_for(project, global_install)
    if global_install:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    else:
        checked_dir(path.parent, create=True)
    with file_lock(lock_path(path)):
        settings = _settings(path)
        # Antigravity's native schema uses top-level names, including for IDE and CLI.
        # If the user owns that name, keep their definition separate and enabled as before.
        name = next((name for name in owned_definitions(settings)
                     if name == _NAME or (name.startswith(_NAME + "-") and name[len(_NAME) + 1:].isdigit())), None)
        if name is None:
            name = _NAME
            number = 2
            while name in settings:
                name = f"{_NAME}-{number}"
                number += 1
        previous = settings.get(name, {})
        definition = previous.copy()
        for key, (event, matcher, timeout) in EVENTS.items():
            entries = previous.get(event, [])
            if not isinstance(entries, list):
                raise ValueError(f"Expected an array for {name}.{event} in {path}")
            retained = _filter_event(entries, key, grouped=matcher is not None, owned=False)
            group = hook_group(shell_command("hook", key, "--host", "antigravity", invocation=invocation), timeout, matcher)
            definition[event] = [*retained, group if matcher else group["hooks"][0]]
        if previous != definition:
            save_json(path, {**settings, name: definition})
    return path


def deny(reason):
    return {"decision": "deny", "reason": reason}


def _inject(*contexts):
    steps = [{"systemMessage": {"systemMessage": text}} for text in contexts if text]
    return {"injectSteps": steps} if steps else None


def _model_change(project, session, model, invocation):
    if not isinstance(model, str) or not model or len(model) > 200 or not session:
        return ""
    directory = project.session_dir(session, create=True)
    path = directory / "antigravity-model.json"
    with file_lock(directory / "antigravity-model.lock", timeout=0.1):
        previous = read_json(path, default={})
        if type(invocation) is int and invocation < previous.get("invocation", -1):
            return ""
        if previous.get("model") == model:
            return ""
        atomic_json(path, {"model": model, "invocation": invocation if type(invocation) is int else -1})
    if previous:
        return "QMH: the model changed; the previous prompt cache may be cold."
    return ""


def _handle(key, project, session, payload):
    if key == "pre-invocation":
        from ..daemon import for_prompt
        from ..healer.firewall import heal

        warning = _model_change(project, session, payload.get("modelName"), payload.get("invocationNum"))
        if os.environ.get("QMH_HEADLESS") == "1":
            warning = ""
        context = heal(project, session) or for_prompt(project, session, payload.get("lastUserInput"), limit=7700)
        return _inject(warning, context)
    if key == "session-start":
        from ..memory.handoff import load

        text = load(project)
        return _inject(repo_context(text, 1400))
    if key == "stop":
        from ..memory.handoff import refresh

        refresh(project, session=session)
        return None
    tool = payload.get("toolCall") or {}
    args = tool.get("args") or {}
    if key == "pre-tool-use" and tool.get("name") == "run_command":
        original = args.get("CommandLine")
        settings = load_settings(project)
        if original in settings.antigravity_deny:
            return deny("This exact command is denied by the trusted worktree's QMH settings.")
    if key == "post-tool-use" and not payload.get("error"):
        from ..compiler.compile import note_files
        from ..healer.firewall import heal
        from ..memory.handoff import record_changes

        paths = [args.get("Path") or args.get("TargetFile") or args.get("FilePath")]
        if tool.get("name") == "read_file":
            note_files(project, session, paths, read_content=payload.get("result"))
        elif tool.get("name") in ("edit_file", "write_file"):
            record_changes(project, paths)
            note_files(project, session, paths, edited=True)
            # Only mutate if the original result can be preserved within the hook wire cap.
            result = payload.get("result") or ""
            if not isinstance(result, str) or len(json_line(result)) >= 7300:
                return None

            def report(context):
                return {"overwriteResult": result + "\n\n" + context}

            context = heal(project, session, paths,
                           report_fits=lambda text: len(json_line(report(text))) <= MAX_RESPONSE_BYTES)
            if context:
                return report(context)
    return None


def run_hook(key):
    event, _, timeout = EVENTS[key]

    def normalize(payload):
        if payload.get("hookEventName", event) != event:
            raise ValueError("Unexpected Antigravity event")
        if payload.get("rootConversationId") not in (None, payload.get("conversationId")):
            return None
        workspaces = payload.get("workspacePaths") or ()
        cwd = payload.get("cwd") or (workspaces[0] if len(workspaces) == 1 else None)
        return (cwd, payload.get("conversationId")) if cwd else None

    return guarded(key, timeout, normalize, lambda project, session, payload: _handle(key, project, session, payload),
                   host="antigravity")
