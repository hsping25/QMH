"""Bounded MCP tools over stdio and local Streamable HTTP."""

import hmac
import json
import os
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from .batch.runner import render_results, run_batch
from .config import config_dir, discover, paused
from .safety import atomic_json, checked_file, read_json, repo_context

_VERSION = "2025-06-18"
_VERSIONS = {_VERSION, "2025-03-26", "2025-11-25"}
_LIMIT = 256 * 1024
_PROJECT_HEADER = "QMH-Project-Root"
_TOOLS = [
    {"name": "qmh_batch_exec", "description": "Batch bounded worktree source reads, literal searches and one allowlisted test.",
     "inputSchema": {"type": "object", "required": ["operations"], "additionalProperties": False,
                     "properties": {"session": {"type": "string"}, "operations": {"type": "array", "minItems": 1,
                                    "maxItems": 8, "items": {"type": "object", "required": ["op"], "properties": {
                                        "op": {"enum": ["read", "search", "test"]}, "path": {"type": "string"},
                                        "symbol": {"type": "string"}, "query": {"type": "string"},
                                        "command": {"type": "string"}, "start": {"type": "integer"},
                                        "end": {"type": "integer"}, "timeout": {"type": "integer"},
                                        "paths": {"type": "array", "items": {"type": "string"}}}}}}}},
    {"name": "qmh_handoff", "description": "Read the trusted worktree's latest handoff without starting an agent.",
     "inputSchema": {"type": "object", "additionalProperties": False}},
    {"name": "qmh_context_branch", "description": "Explicitly checkpoint, read, fork or merge a supplied message array.",
     "inputSchema": {"type": "object", "required": ["session", "op"], "properties": {
         "session": {"type": "string"}, "op": {"enum": ["list", "save", "fork", "merge", "read"]},
         "branch": {"type": "string"}, "from": {"type": "string"}, "id": {"type": "string"},
         "messages": {"type": "array", "items": {"type": "object"}}}}},
]


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def dispatch(project, message, *, allow_tests=False, client=None):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(None, -32600, "Invalid JSON-RPC request")
    if "id" not in message:
        return None  # Client notifications never get a response.
    request_id = message["id"]
    method = message["method"]
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _error(request_id, -32602, "Invalid params")
    if project and (paused() or _client_project(project.root) != project):
        project = None
    if project and method in ("initialize", "tools/list", "tools/call"):
        from .daemon import activate

        activate(project)
    if method == "initialize":
        incoming = params.get("protocolVersion")
        result = {"protocolVersion": incoming if isinstance(incoming, str) and incoming in _VERSIONS else _VERSION,
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "qmh", "version": "0.5.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": _TOOLS}
    elif method == "tools/call":
        arguments = params.get("arguments", {})
        try:
            if project is None:
                raise PermissionError("QMH needs one eligible local project from the host, --root, or the managed endpoint headers")
            current = project
            if not isinstance(arguments, dict):
                raise ValueError("Arguments must be an object")
            if params.get("name") == "qmh_batch_exec":
                entries = run_batch(current, arguments.get("operations"), session=arguments.get("session"), allow_tests=allow_tests)
                text = render_results(entries)
            elif params.get("name") == "qmh_handoff":
                from .memory.handoff import load

                text = repo_context(load(current) or "No handoff data.")
            elif params.get("name") == "qmh_context_branch":
                from .context_dag import operate

                text = repo_context(json.dumps(operate(current, arguments["session"], arguments), ensure_ascii=False))
            else:
                return _error(request_id, -32602, "Unknown QMH tool")
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        except (ValueError, OSError, TypeError, KeyError) as exc:
            result = {"content": [{"type": "text", "text": repo_context(str(exc)[:400])}], "isError": True}
    else:
        return _error(request_id, -32601, "Method not found")
    if client and project and method in ("initialize", "tools/list", "tools/call"):
        from .activity import record

        record(client)
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _message(project, raw, *, allow_tests):
    try:
        return dispatch(project, json.loads(raw), allow_tests=allow_tests)
    except (ValueError, TypeError):
        return _error(None, -32700, "Invalid JSON")


def _client_project(path):
    try:
        project = discover(path)
        if project.trusted:
            return project
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _root_response(message):
    try:
        roots = message["result"]["roots"]
        if not isinstance(roots, list) or len(roots) != 1:
            return None
        return _uri_project(roots[0]["uri"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _uri_project(value):
    if not isinstance(value, str) or len(value) > 8192:
        return None
    try:
        uri = urlsplit(value)
        if uri.scheme == "file" and uri.netloc in ("", "localhost") and not uri.query and not uri.fragment:
            path = Path(url2pathname(uri.path) if os.name == "nt" else unquote(uri.path))
            if path.is_absolute():
                return _client_project(path)
    except ValueError:
        pass
    return None


def stdio(project, *, allow_tests=False, client=None, auto_root=False):
    def emit(result):
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()

    use_roots = False
    roots_id = None
    sequence = 0
    for raw in iter(lambda: sys.stdin.buffer.readline(_LIMIT + 1), b""):
        if len(raw) > _LIMIT:
            break
        try:
            message = json.loads(raw)
        except ValueError:
            emit(_error(None, -32700, "Invalid JSON"))
            continue
        if auto_root and isinstance(message, dict) and message.get("jsonrpc") == "2.0":
            method = message.get("method")
            if method == "initialize":
                params = message.get("params")
                capabilities = params.get("capabilities") if isinstance(params, dict) else None
                use_roots = isinstance(capabilities, dict) and "roots" in capabilities
                project = None if use_roots else project
            elif use_roots and method in ("notifications/initialized", "notifications/roots/list_changed"):
                project = None
                sequence += 1
                roots_id = f"qmh-roots-{sequence}"
                emit({"jsonrpc": "2.0", "id": roots_id, "method": "roots/list"})
            elif method is None and roots_id is not None and message.get("id") == roots_id:
                project = _root_response(message)
                if project is not None and not paused():
                    from .daemon import activate

                    activate(project)
                roots_id = None
                continue
        result = dispatch(project, message, allow_tests=allow_tests, client=client)
        if result is not None:
            emit(result)


def http_server(project, port, token, *, allow_tests=False):
    if (project is not None and not project.trusted) or not token or len(token) < 24 or not token.isascii():
        raise ValueError("Streamable HTTP needs an eligible project and an ASCII QMH_MCP_TOKEN of at least 24 characters")
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Invalid MCP port")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format, *args):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(2.0)

        def _respond(self, status, body=None, *, allow=None):
            data = json.dumps(body).encode() if body is not None else b""
            self.send_response(status)
            if allow:
                self.send_header("Allow", allow)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _allowed(self):
            actual = self.server.server_port
            if self.path != "/mcp":
                self._respond(404)
            elif self.headers.get("Origin") or self.headers.get("Host") not in (f"127.0.0.1:{actual}", f"localhost:{actual}"):
                self._respond(403)
            elif not hmac.compare_digest(self.headers.get("Authorization", "").encode(), b"Bearer " + token.encode()):
                self._respond(401)
            elif paused() or (project is not None and _client_project(project.root) != project):
                self._respond(503)
            elif self.headers.get("MCP-Protocol-Version", _VERSION) not in _VERSIONS:
                self._respond(400)
            else:
                return True
            return False

        def do_GET(self):
            if self._allowed():
                self._respond(405, allow="POST")  # No unsolicited SSE stream.

        do_DELETE = do_GET

        def do_POST(self):
            if not self._allowed():
                return
            if self.headers.get_content_type() != "application/json":
                self._respond(415)
                return
            try:
                count = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                count = 0
            if not 1 <= count <= _LIMIT:
                self._respond(413)
                return
            values = self.headers.get_all(_PROJECT_HEADER, [])
            current = project
            if values:
                selected = _uri_project(values[0]) if len(values) == 1 else None
                if selected is None or (project is not None and selected != project):
                    self._respond(403)
                    return
                current = selected
            result = _message(current, self.rfile.read(count), allow_tests=allow_tests and project is not None)
            self._respond(200 if result is not None else 202, result)

    class QuietHTTPServer(HTTPServer):
        def handle_error(self, request, address):
            from .daemon import _log

            _log(project, "mcp-http", sys.exc_info()[1])

    return QuietHTTPServer(("127.0.0.1", port), Handler)


@contextmanager
def managed_http():
    """Serve project-scoped requests on one authenticated loopback endpoint."""
    import secrets
    import threading

    directory = config_dir()
    token = secrets.token_urlsafe(32)
    path = checked_file(directory / "mcp-endpoint.json")
    with http_server(None, 0, token) as server:
        thread = threading.Thread(target=server.serve_forever, name="qmh-mcp-http", daemon=True)
        atomic_json(path, {"url": f"http://127.0.0.1:{server.server_port}/mcp",
                           "headers": {"Authorization": "Bearer " + token}})
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            path.unlink(missing_ok=True)


def endpoint(project=None):
    if paused():
        raise ValueError("QMH is paused")
    data = read_json(config_dir() / "mcp-endpoint.json", limit=4096)
    if not data or (project and not project.trusted):
        raise ValueError("No managed MCP HTTP endpoint for this project")
    headers = data["headers"]
    if project:
        headers[_PROJECT_HEADER] = project.root.as_uri()
    return {"url": data["url"], "headers": headers}


def endpoint_available():
    from http.client import HTTPConnection

    try:
        data = endpoint()
        url = urlsplit(data["url"])
        if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port or url.path != "/mcp":
            return False
        conn = HTTPConnection("127.0.0.1", url.port, timeout=0.3)
        try:
            conn.request("POST", "/mcp", b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                         {**data["headers"], "Content-Type": "application/json"})
            res = conn.getresponse()
            return res.status == 200 and json.loads(res.read(4096)).get("result") == {}
        finally:
            conn.close()
    except (OSError, ValueError, KeyError, TypeError):
        return False
