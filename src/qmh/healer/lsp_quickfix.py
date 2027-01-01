"""Small stdio LSP client for same-document import/type quick fixes."""

import json
import queue
import re
import subprocess
import threading
import time

_TITLE = re.compile(r"^import\b|(?:add|insert|update|change|fix|correct).*\b(?:import|type|annotation)\b", re.I)
_CODES = {"2304", "2307", "2322", "2552", "reportUndefinedVariable", "reportMissingImports",
          "reportAssignmentType", "reportReturnType", "undefinedVariable", "typeMismatch"}


def _offset(text, position):
    line, column = position["line"], position["character"]
    if type(line) is not int or type(column) is not int or min(line, column) < 0:
        raise ValueError("Invalid LSP position")
    lines = text.splitlines(keepends=True) + ([""] if not text or text.endswith("\n") else [])
    target = lines[line].rstrip("\r\n")
    raw = target.encode("utf-16-le")
    if column * 2 > len(raw):
        raise ValueError("LSP column outside line")
    return sum(len(part) for part in lines[:line]) + len(raw[:column * 2].decode("utf-16-le"))


def edit_candidate(text, uri, actions):
    for action in actions or ():
        if not isinstance(action, dict) or not action.get("kind", "").startswith("quickfix") or action.get("disabled"):
            continue
        if "command" in action or not _TITLE.search(action.get("title", "")):
            continue
        edit = action.get("edit", {})
        docs = edit.get("documentChanges")
        changes = edit.get("changes", {})
        if docs:
            if len(docs) != 1 or docs[0].get("textDocument", {}).get("uri") != uri or changes:
                continue
            version = docs[0]["textDocument"].get("version")
            if version not in (None, 1):
                continue
            edits = docs[0].get("edits")
        else:
            edits = changes.get(uri) if set(changes) == {uri} else None
        if not edits or len(edits) > 8:
            continue
        try:
            substitutions = sorted((_offset(text, item["range"]["start"]),
                                    _offset(text, item["range"]["end"]), item["newText"]) for item in edits)
            if any(start > end or not isinstance(new, str) for start, end, new in substitutions):
                continue
            if any(left[1] > right[0] or left[0] == right[0] for left, right in zip(substitutions, substitutions[1:])):
                continue
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        result = text
        for start, end, new in reversed(substitutions):
            result = result[:start] + new + result[end:]
        if result != text:
            return result
    return None


def _read(stream, inbox):
    try:
        while True:
            headers = {}
            while line := stream.readline(4096):
                if line in (b"\r\n", b"\n"):
                    break
                key, value = line.split(b":", 1)
                headers[key.lower()] = value.strip()
            if not line:
                return
            size = int(headers[b"content-length"])
            if not 0 < size <= 1024 * 1024:
                return
            inbox.put_nowait(json.loads(stream.read(size)))
    except (OSError, ValueError, KeyError, queue.Full):
        pass


def quickfix_candidate(project, path, text, command, *, timeout=1.15):
    if not command or path.suffix not in (".py", ".pyi", ".ts", ".tsx", ".js", ".jsx"):
        return None
    uri = path.as_uri()
    inbox = queue.Queue(80)
    halt = time.monotonic() + timeout
    with subprocess.Popen(command, cwd=project.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        watchdog = threading.Timer(timeout, proc.kill)
        watchdog.daemon = True
        watchdog.start()
        def send(method, params, request_id=None):
            msg = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                msg["id"] = request_id
            raw = json.dumps(msg).encode()
            proc.stdin.write(f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw)
            proc.stdin.flush()

        def receive(predicate):
            while True:
                message = inbox.get(timeout=max(0, halt - time.monotonic()))
                if predicate(message):
                    return message

        reader = threading.Thread(target=_read, args=(proc.stdout, inbox), daemon=True)
        reader.start()
        try:
            send("initialize", {"rootUri": project.root.as_uri(), "capabilities": {
                "general": {"positionEncodings": ["utf-16"]}, "textDocument": {"codeAction": {
                    "codeActionLiteralSupport": {"codeActionKind": {"valueSet": ["quickfix"]}}}}}}, 1)
            response = receive(lambda item: item.get("id") == 1)
            if response.get("error") or (response.get("result") or {}).get("capabilities", {}).get("positionEncoding", "utf-16") != "utf-16":
                return None
            send("initialized", {})
            lang = {".py": "python", ".pyi": "python", ".ts": "typescript", ".tsx": "typescriptreact",
                    ".js": "javascript", ".jsx": "javascriptreact"}[path.suffix]
            send("textDocument/didOpen", {"textDocument": {"uri": uri, "version": 1, "languageId": lang, "text": text}})
            notice = receive(lambda item: item.get("method") == "textDocument/publishDiagnostics" and
                             item.get("params", {}).get("uri") == uri and item["params"].get("version") in (None, 1))
            for index, item in enumerate(notice["params"].get("diagnostics", ())[:8], 2):
                if str(item.get("code")) not in _CODES:
                    continue
                send("textDocument/codeAction", {"textDocument": {"uri": uri}, "range": item["range"],
                     "context": {"diagnostics": [item], "only": ["quickfix"]}}, index)
                response = receive(lambda value: value.get("id") == index)
                candidate = edit_candidate(text, uri, response.get("result"))
                if candidate is not None:
                    return candidate
        except (OSError, queue.Empty, KeyError, ValueError):
            return None
        finally:
            watchdog.cancel()
            proc.kill()
            proc.wait()
            reader.join(timeout=0.2)
    return None
