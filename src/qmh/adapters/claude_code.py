"""Claude Code settings merge and the Phase 1 lifecycle adapter."""

import json
import os
import sys

from ..safety import atomic_json, checked_dir, file_lock, read_json
from .runtime import MAX_RESPONSE_BYTES
from .runtime import json_line as _json_line

EVENTS = {
    "user-prompt-submit": ("UserPromptSubmit", None, 5),
    "post-tool-use": ("PostToolUse", "Edit|Write|Bash|Read", 15),
    "post-tool-use-failure": ("PostToolUseFailure", "Edit|Bash", 5),
    "file-changed": ("FileChanged", None, 10),
    "pre-compact": ("PreCompact", None, 30),
    "session-start": ("SessionStart", "startup|resume|compact|clear|fork", 5),
    "pre-model-switch": ("PreModelSwitch", None, 3),
    "stop": ("Stop", None, 10),
}
_PACKAGE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_ARCHIVE = os.path.dirname(_PACKAGE)
ENTRYPOINT = _ARCHIVE if os.path.isfile(_ARCHIVE) else os.path.join(_PACKAGE, "__main__.py")
_POSIX_FALLBACK = " 2>/dev/null || :"
_PS_PREFIX = "try { "
_PS_FALLBACK = " 2>$null } catch {}; exit 0"


def argv(*args, invocation=None):
    if invocation is None:
        invocation = (os.path.abspath(sys.executable).replace(os.sep, "/"), "-I", "-S", ENTRYPOINT.replace(os.sep, "/"))
    return [*invocation, *args]


def command(*args, powershell=False, invocation=None):
    import shlex

    # Don't resolve symlinks in sys.executable: that would sidestep a venv.
    words = argv(*args, invocation=invocation)
    if powershell:
        rendered = "& " + " ".join("'" + word.replace("'", "''") + "'" for word in words)
        return _PS_PREFIX + rendered + _PS_FALLBACK if invocation else rendered
    rendered = shlex.join(words)
    return rendered + _POSIX_FALLBACK if invocation else rendered


def _is_ours(definition, *args):
    words = _command_words(definition)
    return (len(words) == len(args) + 3 and words[1] == "-I" and
            words[2].endswith(("/qmh/__main__.py", "/qmh-runtime.pyz")) and words[3:] == list(args))


def _command_words(definition):
    import shlex

    if not isinstance(definition, dict) or definition.get("type") != "command":
        return []
    value = definition.get("command")
    if not isinstance(value, str):
        return []
    if value.startswith(_PS_PREFIX) and value.endswith(_PS_FALLBACK):
        value = value.removeprefix(_PS_PREFIX).removesuffix(_PS_FALLBACK)
    else:
        value = value.removesuffix(_POSIX_FALLBACK)
    try:
        words = shlex.split(value)
    except ValueError:
        return []
    if words[:1] == ["&"]:
        words = words[1:]
    if words[1:3] == ["-I", "-S"]:
        words.pop(2)
    return words


def _status_shell():
    if os.name != "nt":
        return "/bin/sh"
    import shutil
    from pathlib import Path

    git = shutil.which("git")
    candidates = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"),
                  str(Path(git).parent.parent / "bin/bash.exe") if git else None,
                  str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe")]
    return next((path for path in candidates if path and Path(path).is_file()), "powershell.exe")


def local_settings(root):
    return root / ".claude" / "settings.local.json"


def _settings(path):
    data = read_json(path, default={})
    if not isinstance(data, dict):
        raise ValueError(f"Expected a settings object: {path}")
    return data


def install(project, *, global_install=False, invocation=None, save_json=atomic_json):
    from ..config import claude_settings

    path = claude_settings() if global_install else local_settings(project.root)
    if global_install:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = path.parent.resolve() / path.name
    else:
        checked_dir(path.parent, create=True)
    powershell = os.name == "nt"
    with file_lock(path.with_name(path.name + ".qmh.lock")):
        settings = _settings(path)
        original = json.dumps(settings)
        if global_install:
            settings.setdefault("bashEditDiffEnabled", True)
        hooks = settings.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"Expected a hooks object: {path}")
        # Older installs wrapped Bash input before the host evaluated command rules.
        if "PreToolUse" in hooks:
            retained = []
            for group in hooks["PreToolUse"]:
                kept = [item for item in group["hooks"] if not _is_ours(item, "hook", "pre-tool-use")]
                if kept or not group["hooks"]:
                    retained.append({**group, "hooks": kept})
            if retained:
                hooks["PreToolUse"] = retained
            else:
                del hooks["PreToolUse"]
        for key, (event, matcher, timeout) in EVENTS.items():
            existing = hooks.setdefault(event, [])
            if not isinstance(existing, list):
                raise ValueError(f"Expected a list for {event} in {path}")
            updated = []
            for group in existing:
                if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                    raise ValueError(f"Invalid {event} hook in {path}")
                kept = [item for item in group["hooks"] if not _is_ours(item, "hook", key)]
                if kept or not group["hooks"]:
                    updated.append({**group, "hooks": kept})
            hook = {"type": "command", "command": command("hook", key, powershell=powershell, invocation=invocation),
                    "timeout": timeout}
            if powershell:
                hook["shell"] = "powershell"
            group = {} if matcher is None else {"matcher": matcher}
            hooks[event] = updated + [{**group, "hooks": [hook]}]
        status = settings.get("statusLine")
        if not global_install and status is None:
            for inherited in (project.root / ".claude" / "settings.json", claude_settings()):
                if inherited.parent.is_symlink() and inherited.is_relative_to(project.root):
                    raise OSError(f"Invalid settings directory: {inherited.parent}")
                status = _settings(inherited).get("statusLine")
                if status is not None:
                    break
        status_owned = _is_ours(status, "hook", "statusline")
        words = _command_words(status)
        wrapped = len(words) == 7 and _is_ours(status, "hook", "statusline", "--append", words[-1])
        can_wrap = isinstance(status, dict) and status.get("type") == "command" and isinstance(status.get("command"), str)
        if invocation and global_install and (status is None or can_wrap):
            import base64

            extra = []
            if wrapped:
                extra = words[-2:]
            elif status and not status_owned:
                original_command = status["command"].encode()
                extra = ["--append", base64.urlsafe_b64encode(original_command).decode("ascii")]
            settings["statusLine"] = {**(status or {}), "type": "command",
                                      "command": command("hook", "statusline", *extra,
                                                         powershell=_status_shell() == "powershell.exe",
                                                         invocation=invocation)}
        elif status is None or (status_owned and "statusLine" in settings):
            settings["statusLine"] = {**(status or {}), "type": "command",
                                      "command": command("hook", "statusline", powershell=powershell, invocation=invocation)}
        if json.dumps(settings) != original:
            save_json(path, settings)
    return path, status is None or status_owned or wrapped or bool(invocation and global_install and can_wrap)


def installed(path):
    hooks = _settings(path).get("hooks", {})
    return sum(any(_is_ours(item, "hook", key)
                   for group in hooks.get(event, []) for item in group.get("hooks", []))
               for key, (event, _, _) in EVENTS.items())


def _watch_paths(project, configured):
    from ..workspace import relative, source_paths

    paths = []
    size = 0
    for name in configured or source_paths(project, passive=True):
        try:
            full = project.root / relative(project.root, name)
        except (ValueError, OSError):
            continue
        if full.is_dir() or full in paths:
            continue
        size += len(json.dumps(str(full), ensure_ascii=True)) + 1
        if size > 3000:
            break
        paths.append(full)
    return [str(path) for path in paths]


def _specific(event, **fields):
    return {"hookSpecificOutput": {"hookEventName": event, **fields}}


def _add_context(result, text):
    from ..safety import CONTEXT_LIMIT, repo_context

    fields = result.setdefault("hookSpecificOutput", {"hookEventName": "SessionStart"})
    fields["additionalContext"] = repo_context(text)
    if len(_json_line(result)) <= 9900:
        return
    # Fit the context after accounting for JSON escapes and the watch list.
    low, high = 0, CONTEXT_LIMIT - 1
    while low < high:
        mid = (low + high + 1) // 2
        fields["additionalContext"] = repo_context(text, mid)
        if len(_json_line(result)) <= 9900:
            low = mid
        else:
            high = mid - 1
    fields["additionalContext"] = repo_context(text, low)


def _handle(key, event, project, session, payload):
    if key == "user-prompt-submit":
        from ..compiler.prompt import should_compile
        from ..daemon import for_prompt
        from ..healer.firewall import heal

        if not should_compile(payload.get("prompt")):
            return None
        context = ""
        if payload.get("permission_mode") != "plan":
            context = heal(project, session)
        context = context or for_prompt(project, session, payload.get("prompt"))
        return _specific(event, additionalContext=context) if context else None
    elif key in ("post-tool-use", "post-tool-use-failure", "file-changed"):
        tool = payload.get("tool_name")
        inputs = payload.get("tool_input") or {}
        response = payload.get("tool_response")
        fields = {}
        if tool == "Bash":
            from ..batch.test_rewriter import observe_test

            failed = key == "post-tool-use-failure"
            updated = observe_test(project, session, inputs, payload.get("error") if failed else response,
                                   cwd=payload["cwd"], failed=failed)
            if updated:
                fields["updatedToolOutput"] = updated
        if key == "post-tool-use-failure":
            error = str(payload.get("error", "")).lower()
            if tool == "Edit" and ("not found" in error or "not match" in error):
                from ..compiler.compile import note_files

                note_files(project, session, [inputs.get("file_path")], mismatch=True)
            return None
        if tool == "Read":
            from ..compiler.compile import note_files

            info = (response.get("file") or {}) if isinstance(response, dict) else {}
            note_files(project, session, [inputs.get("file_path")], read_content=info.get("content"))
            return None
        if key == "file-changed":
            paths = [payload.get("file_path")]
        elif tool in ("Edit", "Write"):
            paths = [inputs.get("file_path")]
        else:
            diff = response.get("bashEditDiff", {}) if isinstance(response, dict) else {}
            paths = (diff or {}).get("changedFiles", [])
        paths = paths[:200]
        if not paths:
            return _specific(event, **fields) if fields else None
        from ..memory.handoff import record_changes

        record_changes(project, paths)
        if key == "file-changed":
            from ..healer.firewall import queue_changes

            queue_changes(project, paths)
            return None
        from ..compiler.compile import note_files

        note_files(project, session, paths, edited=tool in ("Edit", "Write"))
        if payload.get("permission_mode") != "plan":
            from ..healer.firewall import heal

            def report_fits(text):
                return len(_json_line(_specific(event, **fields, additionalContext=text))) <= MAX_RESPONSE_BYTES

            context = heal(project, session, paths, report_fits=report_fits)
            if context:
                fields["additionalContext"] = context
        return _specific(event, **fields) if fields else None
    elif key in ("pre-compact", "stop", "session-start"):
        from ..memory import handoff

        if key in ("pre-compact", "stop"):
            handoff.refresh(project, session=session)
            if key == "stop" and session:
                from ..daemon import schedule_handoff
                from ..memory.cache_watchdog import session_status

                status = session_status(project, session)
                schedule_handoff(project, session, status.get("prompt_cache", {}).get("expires_at"))
            return None
        from ..config import load_settings

        watch = _watch_paths(project, load_settings(project).watch_files)
        result = _specific(event, watchPaths=watch) if watch else {}
        if payload.get("source") == "resume" and session:
            from ..memory import cache_watchdog

            status = cache_watchdog.session_status(project, session)
            advice = cache_watchdog.advisory(cache_watchdog.assess(status, payload.get("transcript_path")))
            if advice:
                result["systemMessage"] = advice
        context = handoff.load(project)
        if context:
            _add_context(result, context)
        return result or None
    elif key == "statusline":
        from ..memory.cache_watchdog import capture

        if session:
            capture(project, session, payload)
    elif key == "pre-model-switch":
        tokens = payload.get("context_tokens")
        if (payload.get("from_model") and payload.get("to_model")
                and payload["from_model"] != payload["to_model"]):
            count = f" (context: {tokens:,} tokens)" if type(tokens) is int and 0 < tokens < 10**9 else ""
            return {"systemMessage": "QMH: switching models may invalidate the prompt cache" + count + "."}
    return None


def run_hook(key):
    from .runtime import run_hook as guarded

    event, _, timeout = EVENTS.get(key, ("", None, 1.5))

    def normalize(payload):
        if event and payload.get("hook_event_name", event) != event:
            raise ValueError("Unexpected hook payload")
        if key == "user-prompt-submit" and payload.get("agent_id"):
            return None
        workspace = payload.get("workspace") or {}
        cwd = ((workspace.get("project_dir") if key == "statusline" else None) or payload.get("cwd")
               or workspace.get("current_dir"))
        return cwd, payload.get("session_id")

    if key == "statusline" and os.environ.get("QMH_HEADLESS") == "1":
        return run_statusline()
    return guarded(key, timeout, normalize, lambda project, session, payload: _handle(key, event, project, session, payload),
                   host="claude_code")


def run_statusline(original=None):
    import base64
    import subprocess

    from ..activity import record
    from ..config import background_log_dir, discover, paused
    from ..memory.cache_watchdog import capture, hit_percent
    from ..safety import fail_open, safe_log
    from .runtime import MAX_PAYLOAD

    def process():
        data = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
        if not data or len(data) > MAX_PAYLOAD:
            return b""
        prefix = b""
        if original:
            cmd = base64.urlsafe_b64decode(original).decode("utf-8")
            shell = _status_shell()
            words = [shell, "-NoProfile", "-NonInteractive", "-Command", cmd] if shell == "powershell.exe" else [shell, "-c", cmd]
            result = subprocess.run(words, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=0.8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode == 0:
                prefix = result.stdout
        if paused():
            return prefix
        payload = json.loads(data)
        workspace = payload.get("workspace") or {}
        cwd = workspace.get("project_dir") or payload.get("cwd") or workspace.get("current_dir")
        if not isinstance(cwd, str) or not os.path.isabs(cwd):
            return prefix
        project = discover(cwd)
        if not project.trusted:
            return prefix
        from ..daemon import activate

        activate(project)
        if session := payload.get("session_id"):
            capture(project, session, payload)
        cache = hit_percent(payload)
        record("claude_code")
        badge = f"QMH:ON | 캐시{cache if cache is not None else '—'}% | -?턴\n".encode()
        return (prefix.rstrip(b"\r\n") + b"  " if prefix.strip() else b"") + badge

    output = fail_open(process, timeout=2, report=lambda exc: safe_log(background_log_dir(), "statusline", exc))
    if output:
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
    return 0
