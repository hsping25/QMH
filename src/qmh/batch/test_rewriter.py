"""Compact the presentation of standalone tests, keeping the same full run on disk."""

import json
import os
import re
import shlex
import sys
import time

from ..safety import atomic_json, checked_dir, file_lock, read_json, safe_log

_SAFE = re.compile(r"[\w \t./,:=@%+\-\"']{1,4096}")
_OPT_OUT = re.compile(
    r"(?:-[vVsq]+(?:=.*)?|-json|--(?:verbose|verbosity|quiet|capture|tb|reporters?|json|outputFile|output-file|"
    r"junitxml|help|version|watch\w*|ui|silent|no-capture|nocapture|show-output|"
    r"collect-only|listTests|list-tests|list|debug|progress|color|log-cli-level|log-file|"
    r"message-format|setup-show|override-ini)(?:=.*)?)"
)
_SUMMARY = re.compile(
    rb"(?:^|\n)(?:=+ .*\b(?:passed|failed|skipped|deselected|errors?)\b.* =+|"
    rb"(?:Test Suites:|Tests:|Test Files|Snapshots:|Duration|Time:|test result:|ok\s+\S|\?\s+\S|"
    rb"FAIL\s|PASS\s|PASS\b|FAIL\b).*)(?=\n|$)", re.MULTILINE
)
_ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
_HEAD = 2_000
_TAIL = 10_000


def test_argv(command):
    if not isinstance(command, str) or not _SAFE.fullmatch(command):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if not words:
        return None
    name, *args = words
    if name in ("go", "cargo"):
        if not args or args[0] != "test":
            return None
    elif name not in ("pytest", "vitest", "jest"):
        return None
    for arg in args:
        if (_OPT_OUT.fullmatch(arg) or arg.startswith(("-test.", "-bench", "-coverprofile", "-junit"))
                or (name == "pytest" and arg.startswith(("-r", "-v", "-s", "-q", "-o")))):
            return None
    return words


def _command_key(cwd, words):
    import hashlib

    return hashlib.sha256(json.dumps([str(cwd), words], ensure_ascii=True).encode()).hexdigest()


def _state(directory):
    return read_json(directory / "tests.json", default={"commands": {}})


def _finish(directory, key, *, started, exit_code, log_path):
    with file_lock(directory / "tests.lock"):
        state = _state(directory)
        commands = state["commands"]
        previous = commands.get(key, {})
        result = {"started": started, "exit_code": exit_code, "log": str(log_path) if log_path else None}
        if previous.get("started", 0) <= started:
            commands[key] = result
        newest = sorted(commands, key=lambda item: commands[item]["started"], reverse=True)[:32]
        atomic_json(directory / "tests.json", {"commands": {item: commands[item] for item in newest},
                                               "latest": commands[newest[0]]})


def _summary(tail, size):
    summary = [match[0].strip() for match in _SUMMARY.finditer(_ANSI.sub(b"", tail))]
    compact = b"\n".join(summary[-12:]) + b"\n"
    return compact if summary and len(compact) + 200 < size else None


def observe_test(project, session, inputs, response, *, cwd, failed):
    """Capture native Bash results without changing the command the host authorizes."""
    import tempfile
    from pathlib import Path

    from ..config import load_settings

    words = test_argv(inputs.get("command"))
    if not words or not session or inputs.get("run_in_background") or not load_settings(project).rewrite_tests:
        return None
    if failed:
        if not isinstance(response, str):
            return None
        stdout, stderr = "", response
    else:
        if not isinstance(response, dict) or any(response.get(field) for field in (
            "interrupted", "isImage", "backgroundTaskId", "backgroundShellId", "persistedOutputPath", "truncated"
        )):
            return None
        stdout, stderr = response.get("stdout"), response.get("stderr", "")
        if not isinstance(stdout, str) or not isinstance(stderr, str):
            return None
    cwd = Path(cwd).resolve()
    if not cwd.is_relative_to(project.root):
        return None
    directory = project.session_dir(session, create=True)
    key = _command_key(cwd, words)
    observed = time.time_ns()
    retry = _state(directory)["commands"].get(key, {}).get("exit_code", 0) != 0
    logs = checked_dir(project.state() / "test-logs", create=True)
    with tempfile.NamedTemporaryFile(mode="wb", prefix=words[0] + "-", suffix=".log", dir=logs, delete=False) as log:
        output = stdout.encode("utf-8", "backslashreplace")
        log.write(output)
        if stderr:
            if output and not output.endswith(b"\n"):
                log.write(b"\n")
            log.write(stderr.encode("utf-8", "backslashreplace"))
        path = Path(log.name)
    _finish(directory, key, started=observed, exit_code=int(failed), log_path=path)
    if not failed and not retry and not stderr:
        summary = _summary(output[-_TAIL:], len(output))
        if summary:
            shown = summary.decode("utf-8", "replace") + f"[QMH full test log: {shlex.quote(str(path))}]\n"
            updated = {**response, "stdout": shown}
            if len(json.dumps(updated)) < 7_000:
                return updated
    return None


def _display(log, head, tail, exit_code, path, output):
    import shutil

    size = log.tell()
    if exit_code == 0:
        compact = _summary(tail, size)
        if compact is None:
            log.seek(0)
            shutil.copyfileobj(log, output)
            return
        output.write(compact)
    elif size <= _HEAD + _TAIL:
        log.seek(0)
        shutil.copyfileobj(log, output)
        return
    else:
        last_lines = tail.partition(b"\n")[2] or tail
        output.write(head + b"\n[QMH: showing excerpts of failed test output]\n" + last_lines)
    if tail and not tail.endswith(b"\n"):
        output.write(b"\n")
    output.write(f"[QMH full test log: {shlex.quote(str(path))}]\n".encode("utf-8", "backslashreplace"))


def _run_logged(words, log, path, *, expanded):
    import subprocess

    output = sys.stdout.buffer
    head = b""
    tail = b""
    log_ok = True
    with subprocess.Popen(words, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
        while chunk := process.stdout.read1(65_536):
            if log_ok:
                before = log.tell()
                try:
                    log.write(chunk)
                    log.flush()
                except OSError:
                    if not expanded:
                        log.seek(0)
                        remaining = before
                        while remaining and (previous := log.read(min(remaining, 65_536))):
                            output.write(previous)
                            remaining -= len(previous)
                    log_ok = False
            if expanded or not log_ok:
                output.write(chunk)
                output.flush()
            else:
                if len(head) < _HEAD:
                    head += chunk[:_HEAD - len(head)]
                tail = (tail + chunk)[-_TAIL:]
        code = process.wait()
    if log_ok and not expanded:
        _display(log, head, tail, code, path, output)
    return code, log_ok


def run_test(project, session, command):
    """Execute under the host's Bash permission check and return the child's exit code."""
    import subprocess
    import tempfile
    from pathlib import Path

    words = test_argv(command)
    if words is None:
        raise ValueError("Not an eligible standalone test command")
    if not project.explicit:
        raise PermissionError("Running tests requires qmh approve-execution for this project")
    started = time.time_ns()
    directory = None
    log = None
    cwd = Path.cwd().resolve()
    try:
        directory = project.session_dir(session, create=True)
        key = _command_key(cwd, words)
        previous = _state(directory)["commands"].get(key)
        expanded = previous is not None and previous["exit_code"] != 0
        logs = checked_dir(project.state() / "test-logs", create=True)
        log = tempfile.NamedTemporaryFile(mode="w+b", buffering=0, prefix=words[0] + "-", suffix=".log",
                                          dir=logs, delete=False)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if directory is not None:
            safe_log(project.state(), "run-test", exc)
    try:
        if log is None:
            code = subprocess.call(words)
        else:
            path = Path(log.name)
            with log:
                code, log_ok = _run_logged(words, log, path, expanded=expanded)
            try:
                _finish(directory, key, started=started, exit_code=code, log_path=path if log_ok else None)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                safe_log(project.state(), "run-test", exc)
    except FileNotFoundError as exc:
        print(f"{words[0]}: {exc.strerror}", file=sys.stderr)
        return 127
    except PermissionError as exc:
        print(f"{words[0]}: {exc.strerror}", file=sys.stderr)
        return 126
    return code if code >= 0 else 128 - code
