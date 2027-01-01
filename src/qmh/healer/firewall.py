"""Scope, stage, and notify automatic edits at synchronous hook boundaries."""

import os
from pathlib import Path

from ..config import load_settings
from ..safety import atomic_json, file_lock, read_json, repo_context, safe_log
from ..workspace import relative, source


def sync_diff(name, before, after):
    import difflib

    if before == after:
        return ""
    lines = list(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                     fromfile="a/" + name, tofile="b/" + name, n=1))
    if not lines:
        return ""
    formatted = []
    for line in lines:
        formatted.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    text = "".join(formatted).rstrip("\n")
    if len(text.splitlines()) > 15 or len(text.encode()) > 600:
        return ""
    return text


def queue_changes(project, paths):
    settings = load_settings(project)
    if not settings.lint:
        return
    names = _paths(project, paths)
    if names:
        state = project.state(create=True)
        with file_lock(state / "healing.lock", timeout=0.1):
            target = state / "heal-queue.json"
            atomic_json(target, list(dict.fromkeys([*names, *read_json(target, default=[])]))[:32])


def _paths(project, paths):
    names = []
    for path in paths:
        try:
            names.append(relative(project.root, path))
        except (ValueError, OSError):
            pass
    return list(dict.fromkeys(names))


def _replace(path, original, new):
    import stat
    import tempfile

    mode = stat.S_IMODE(path.stat().st_mode)
    fd, temp = tempfile.mkstemp(prefix=".qmh-fix-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.chmod(temp, mode)
            stream.write(new.encode())
            stream.flush()
            os.fsync(stream.fileno())
        from ..safety import read_text
        from ..workspace import SOURCE_BYTES

        if path.resolve() != path or read_text(path, limit=SOURCE_BYTES) != original:
            return False
        os.replace(temp, path)
        return True
    finally:
        Path(temp).unlink(missing_ok=True)


def heal(project, session, paths=(), *, generate=None, report_fits=None):
    if not project.trusted or not session:
        return ""
    settings = load_settings(project)
    if not (settings.lint or generate):
        return ""
    from ..compiler.session_ledger import digest, ledger
    from ..telemetry.db import rule_enabled

    state = project.state(create=True)
    queue_file = state / "heal-queue.json"
    journal = state / "heal-receipt.json"
    with file_lock(state / "healing.lock", timeout=0.15):
        receipt = read_json(journal)
        if receipt:
            # The post-commit receipt survives a hook crash; a normal repeat is quiet.
            if not receipt["reported"]:
                try:
                    committed = digest(source(project.root, receipt["path"])) == receipt["hash"]
                except (OSError, ValueError):
                    committed = False
                if committed:
                    if report_fits is not None and not report_fits(receipt["context"]):
                        return ""
                    atomic_json(journal, {**receipt, "reported": True})
                    return receipt["context"]
            journal.unlink(missing_ok=True)
        names = _paths(project, [*paths, *read_json(queue_file, default=[])])
        if not names:
            return ""
        name, *rest = names
        if queue_file.is_file() or rest:
            atomic_json(queue_file, rest)
        path = project.root / name
        try:
            original = source(project.root, name)
        except (OSError, ValueError):
            return ""
        candidate = None
        if settings.lint and generate is None:
            from .lint_fix import lint_candidate

            candidate = lint_candidate(project, path, original)
        if generate is not None and rule_enabled(project, "healer.stage3"):
            candidate = generate(name, original)
        if not isinstance(candidate, str):
            return ""
        diff = sync_diff(name, original, candidate)
        if not diff:
            return ""
        if path.suffix in (".py", ".pyi"):
            import ast

            try:
                ast.parse(candidate)
            except (SyntaxError, RecursionError):
                return ""
        context = repo_context("QMH changed this file on disk:\n" + diff)
        if report_fits is not None and not report_fits(context):
            return ""
        receipt = {"reported": False, "path": name, "hash": digest(candidate), "context": context}
        atomic_json(journal, receipt)
        if not _replace(path, original, candidate):
            journal.unlink(missing_ok=True)
            return ""
        try:
            with ledger(project, session) as values:
                values["heal_count"] += 1
                values["fixes"][name] = receipt["hash"]
            atomic_json(journal, {**receipt, "reported": True})
        except Exception as exc:
            safe_log(state, "healer", exc)
        return context
