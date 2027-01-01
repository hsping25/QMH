"""Execute bounded source queries and allowlisted tests without a shell."""

import json
import subprocess
import tempfile
from pathlib import Path

from ..compiler.ast_indexer import Index
from ..safety import checked_dir
from ..safety import repo_context
from ..workspace import excluded_descendants, relative, source, source_paths
from .edit_selector import guidance
from .test_rewriter import test_argv


def _read(project, op, index):
    name = relative(project.root, op["path"])
    text = source(project.root, name)
    selector = op.get("symbol")
    if selector:
        symbols = index.parsers.symbols(name, text)
        matches = [symbol for symbol in symbols if selector in (symbol.name, symbol.id)]
        if len(matches) != 1:
            raise ValueError("Specify a unique qualified symbol")
        symbol = matches[0]
        text, line = symbol.body, symbol.start
    else:
        line = op.get("start", 1)
        end = op.get("end", line + 119)
        if type(line) is not int or type(end) is not int or not 1 <= line <= end <= line + 499:
            raise ValueError("Invalid read line range")
        text = "\n".join(text.splitlines()[line - 1:end])
    return {"path": name, "line": line, "text": text[:3600], "truncated": len(text) > 3600,
            "edit_format": guidance(text)}


def _search(project, op):
    value = op["query"]
    if not isinstance(value, str) or not 1 <= len(value) <= 250 or "\n" in value:
        raise ValueError("Expected a short, literal search query")
    paths = op["paths"] if "paths" in op else source_paths(project, passive=True)
    if not isinstance(paths, (list, tuple)) or len(paths) > 500:
        raise ValueError("Invalid search paths")
    matches = []
    excluded = excluded_descendants(project.root)
    for name in paths:
        try:
            text = source(project.root, name, excluded=excluded)
        except (ValueError, OSError):
            continue
        for line, text in enumerate(text.splitlines(), 1):
            if (offset := text.find(value)) >= 0:
                matches.append({"path": name, "line": line, "text": text[max(0, offset - 80):offset + 240]})
                if len(matches) == 12:
                    return {"matches": matches, "limit_reached": True}
    return {"matches": matches, "limit_reached": False}


def _test(project, op):
    if not project.explicit:
        raise PermissionError("Tests require qmh approve-execution for this project")
    words = test_argv(op.get("command"))
    if words is None:
        raise ValueError("Expected a standalone, allowlisted test command")
    timeout = op.get("timeout", 60)
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError("Test timeout must be from 1 to 120 seconds")
    directory = checked_dir(project.state(create=True) / "test-logs", create=True)
    with tempfile.NamedTemporaryFile(mode="w+b", prefix="batch-", suffix=".log", dir=directory, delete=False) as log:
        try:
            result = subprocess.run(words, cwd=project.root, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=timeout,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            code, expired = result.returncode, False
        except subprocess.TimeoutExpired:
            code, expired = None, True
        size = log.seek(0, 2)
        log.seek(max(0, size - 2300))
        output = log.read().decode("utf-8", "replace")
        return {"exit_code": code, "timed_out": expired, "log": log.name,
                "tail": output, "truncated": size > 2300}


def run_batch(project, operations, *, session=None, allow_tests=True):
    if not project.trusted:
        raise PermissionError("QMH is disabled for this project path")
    if not isinstance(operations, list) or not 1 <= len(operations) <= 8:
        raise ValueError("Submit between one and eight batch operations")
    if sum(isinstance(op, dict) and op.get("op") == "test" for op in operations) > 1:
        raise ValueError("Submit at most one test command per batch")
    index = Index(project)
    out = []
    used = []
    for op in operations:
        if not isinstance(op, dict):
            raise ValueError("Batch operations must be objects")
        name = op.get("op")
        try:
            if name == "read":
                result = _read(project, op, index)
                used.append(result["path"])
            elif name == "search":
                result = _search(project, op)
                used.extend(match["path"] for match in result["matches"])
            elif name == "test":
                if not allow_tests:
                    raise PermissionError("Use the host's native shell for tests; execution is disabled in this MCP server")
                result = _test(project, op)
            else:
                raise ValueError("Unsupported batch operation")
            out.append({"op": name, **result})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            out.append({"op": name, "error": str(exc)[:300]})
    if session and used and project.trusted:
        from ..compiler.compile import note_files

        note_files(project, session, used)
    return out


def render_results(results):
    parts = []
    allowance = 7000 // max(1, len(results))
    for raw in results:
        item = raw.copy()
        if "matches" in item:
            item["matches"] = item["matches"][:max(1, allowance // 450)]
            if len(item["matches"]) < len(raw["matches"]):
                item["limit_reached"] = True
        for key in ("text", "tail"):
            if len(item.get(key, "")) > allowance // 2:
                item[key] = item[key][:allowance // 2] if key == "text" else item[key][-allowance // 2:]
                item["truncated"] = True
        parts.append(json.dumps(item, ensure_ascii=False))
    return repo_context("\n".join(parts))
