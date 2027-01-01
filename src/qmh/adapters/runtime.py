"""Common fail-open execution and host-hook serialization."""

import json
import os
import sys

from ..safety import fail_open, safe_log

MAX_PAYLOAD = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 9900


def json_line(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"


def run_hook(key, timeout, normalize, handle, *, host=None):
    project = None

    def report(error):
        from ..config import background_log_dir

        try:
            directory = project.state(create=True) if project and project.trusted else background_log_dir()
        except OSError:
            directory = background_log_dir()
        safe_log(directory, key, error)

    def process():
        nonlocal project
        from ..config import discover, paused

        if paused():
            return None

        data = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
        if not data:
            return None
        if len(data) > MAX_PAYLOAD:
            raise ValueError("Hook input is too large")
        payload = json.loads(data)
        if not isinstance(payload, dict):
            raise ValueError("Unexpected hook payload")
        normalized = normalize(payload)
        if normalized is None:
            return None
        cwd, session = normalized
        if not isinstance(cwd, str) or not os.path.isabs(cwd):
            raise ValueError("Missing absolute hook working directory")
        project = discover(cwd)
        if not project.trusted:
            return None
        from ..daemon import activate

        activate(project)
        response = handle(project, session, payload)
        if host:
            from ..activity import record

            record(host)
        if response and os.environ.get("QMH_HEADLESS") == "1":
            response.pop("systemMessage", None)
        if not response:
            return None
        wire = json_line(response)
        if len(wire) > MAX_RESPONSE_BYTES:
            raise ValueError("Hook response exceeds host limit")
        return wire

    output = fail_open(process, timeout=timeout, report=report)
    if output:
        try:
            sys.stdout.buffer.write(output)
            sys.stdout.buffer.flush()
        except OSError as exc:
            try:
                report(exc)
            except Exception:
                pass
    return 0


def hook_group(command, timeout, matcher=None):
    group = {"hooks": [{"type": "command", "command": command, "timeout": timeout}]}
    if matcher is not None:
        group["matcher"] = matcher
    return group
