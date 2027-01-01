"""Warm worktree indexes served by a local daemon, with in-hook fallback."""

import json
import os
import socket
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from .config import config_dir, discover, paused
from .safety import checked_dir, file_lock, safe_log

MAX_REQUEST = 400_000
MEMORY_LIMIT = 50_000_000


def _directory(*, create=False):
    root = checked_dir(config_dir(create=create) / "sockets", create=create)
    if os.name == "posix" and (root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid()):
        raise PermissionError("QMH socket directory must be private (0700)")
    return root


def _exchange(project, request, timeout, *, global_service=False):
    try:
        root = _directory()
        if os.name == "nt":
            from .safety import read_json

            endpoint = read_json(root / "service.json", limit=4096)
            if not endpoint or type(endpoint["port"]) is not int or not 1 <= endpoint["port"] <= 65535:
                return None
            addresses = [(socket.AF_INET, ("127.0.0.1", endpoint["port"]))]
            request["token"] = endpoint["token"]
        else:
            names = ([project.key[:16]] if project and not global_service else []) + ["service"]
            addresses = []
            for name in names:
                path = root / (name + ".sock")
                try:
                    if stat.S_ISSOCK(path.lstat().st_mode):
                        addresses.append((socket.AF_UNIX, str(path)))
                except FileNotFoundError:
                    pass
        if project:
            request["root"] = str(project.root)
        data = json.dumps(request, ensure_ascii=False).encode() + b"\n"
        if len(data) > MAX_REQUEST:
            return None
        for family, address in addresses:
            with socket.socket(family) as conn:
                conn.settimeout(timeout)
                try:
                    conn.connect(address)
                except OSError:
                    continue
                conn.sendall(data)
                with conn.makefile("rb") as stream:
                    result = json.loads(stream.readline(50_000))
                if result.get("commit") is True:
                    conn.sendall(b"1")
                return result
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def available():
    return _exchange(None, {"ping": True}, 0.30) == {"ready": True}


def activate(project):
    if project.trusted:
        _exchange(project, {"activate": True}, 0.075, global_service=True)


def schedule_handoff(project, session, expires_at):
    if not project.trusted or type(expires_at) not in (float, int) or not 300 < expires_at - time.time() < 7200:
        return False
    return _exchange(project, {"idle_handoff": expires_at, "session": session}, 0.075) == {"scheduled": True}


def request(project, session, prompt, limit):
    if not project.trusted:
        return None
    result = _exchange(project, {"session": session, "prompt": prompt, "limit": limit}, 0.30)
    context = result.get("context") if result else None
    return context if isinstance(context, str) and len(context) <= limit else None


def _receive(conn, token):
    with conn.makefile("rb") as stream:
        raw = stream.readline(MAX_REQUEST + 1)
    if not raw or len(raw) > MAX_REQUEST:
        raise ValueError("Invalid daemon request length")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Invalid daemon request")
    if token is not None:
        from hmac import compare_digest

        supplied = payload.get("token")
        if not isinstance(supplied, str) or not supplied.isascii() or not compare_digest(supplied, token):
            raise PermissionError("Invalid local service credentials")
    return payload


def _serve(server, project, token, projects, memory_pressure):
    from .compiler.ast_indexer import Index
    from .compiler.compile import compile_context

    index = None
    pending = {}
    server.listen(16)
    server.settimeout(0.5)
    while not paused():
        if memory_pressure is not None and memory_pressure():
            raise MemoryError("QMH daemon reached its resident memory threshold")
        active = projects.active()
        if index is not None and index.project not in active:
            index = None
        _idle_handoffs(pending, active)
        try:
            conn, _ = server.accept()
        except TimeoutError:
            continue
        with conn:
            conn.settimeout(0.30)
            current = None
            try:
                payload = _receive(conn, token)
                if payload.get("ping") is True:
                    conn.sendall(b'{"ready":true}\n')
                    continue
                root = payload.get("root") or (str(project.root) if project else None)
                if not isinstance(root, str) or not Path(root).is_absolute():
                    continue
                current = discover(root)
                if not current.trusted or current.root != Path(root) or (project and current != project):
                    continue
                projects.touch(current)
                if payload.get("activate") is True:
                    conn.sendall(b'{"active":true}\n')
                    continue
                session = payload["session"]
                current.session_key(session)
                if "idle_handoff" in payload:
                    expiry = payload["idle_handoff"]
                    key = (current, session)
                    if type(expiry) in (int, float) and 0 < expiry - time.time() < 7200 and (key in pending or len(pending) < 256):
                        pending[key] = expiry
                        conn.sendall(b'{"scheduled":true}\n')
                    continue
                limit = payload.get("limit")
                if type(limit) is not int or not 1 <= limit <= 8000:
                    raise ValueError("Invalid context cap")
                if index is None or index.project != current:
                    index = None
                    index = Index(current, bounded=True).load()

                def deliver(context):
                    conn.sendall(json.dumps({"context": context, "commit": True}).encode() + b"\n")
                    if conn.recv(1) != b"1":
                        raise ConnectionResetError("Hook abandoned context")

                context = compile_context(current, session, payload["prompt"], index=index,
                                          limit=limit, max_age=1.0, deliver=deliver)
                if not context:
                    conn.sendall(b'{"context":""}\n')
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                _log(current, "daemon", exc)


def serve(project=None, *, workers=False, memory_pressure=None):
    """Serve one foreground worktree or eligible projects registered by requests."""
    if project and (not project.trusted or os.name != "posix"):
        raise ValueError("The foreground Unix daemon requires a trusted worktree on POSIX")
    root = _directory(create=True)
    name = project.key[:16] if project else "service"
    from contextlib import nullcontext

    from .watch import ActiveProjects

    projects = ActiveProjects()
    with file_lock(root / (name + ".lock"), timeout=0), (_workers(projects) if workers else nullcontext()):
        if os.name == "nt":
            import secrets

            from .safety import atomic_json

            token = secrets.token_hex(32)
            endpoint = root / "service.json"
            with socket.socket(socket.AF_INET) as server:
                server.bind(("127.0.0.1", 0))
                atomic_json(endpoint, {"port": server.getsockname()[1], "token": token})
                try:
                    _serve(server, project, token, projects, memory_pressure)
                finally:
                    endpoint.unlink(missing_ok=True)
        else:
            path = root / (name + ".sock")
            try:
                if not stat.S_ISSOCK(path.lstat().st_mode):
                    raise ValueError("Socket path is occupied")
                path.unlink()
            except FileNotFoundError:
                pass
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(path))
                try:
                    os.chmod(path, 0o600)
                    _serve(server, project, None, projects, memory_pressure)
                finally:
                    path.unlink(missing_ok=True)


def _log(project, event, error):
    from .config import background_log_dir

    try:
        directory = project.state(create=True) if project and project.trusted else background_log_dir()
        safe_log(directory, event, error)
    except Exception:
        pass


def background(project=None):
    try:
        if not paused():
            pressure = _limit_memory() if project is None else None
            serve(project, workers=project is None, memory_pressure=pressure)
    except MemoryError as exc:
        _log(project, "daemon-memory", exc)
        return 1
    except Exception as exc:
        _log(project, "daemon-service", exc)
    return 0


def _limit_memory():
    import sys
    import threading

    threading.stack_size(512 * 1024)
    if sys.platform.startswith("linux"):
        # The service's cgroup already limits physical memory. Avoid imposing
        # the same cap on harmless reserved or file-backed virtual mappings.
        if _linux_cgroup_is_limited():
            return None
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        budget = MEMORY_LIMIT if soft == resource.RLIM_INFINITY else min(soft, MEMORY_LIMIT)
        resource.setrlimit(resource.RLIMIT_AS, (budget, hard))
    elif sys.platform == "darwin":
        import resource

        return lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss >= MEMORY_LIMIT - 4_000_000
    elif os.name == "nt":
        from .windows_memory import limit_process

        return limit_process(MEMORY_LIMIT)


def _linux_cgroup_is_limited():
    try:
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if line.startswith("0::/"):
                path = Path("/sys/fs/cgroup") / line[4:] / "memory.max"
                return int(path.read_text().strip()) <= MEMORY_LIMIT
    except (OSError, ValueError):
        pass
    return False


@contextmanager
def _workers(projects):
    import threading
    from contextlib import ExitStack

    from .mcp_server import managed_http
    from .watch import watch

    stop = threading.Event()

    def observe():
        try:
            watch(stop, _log, projects)
        except Exception as exc:
            _log(None, "watch", exc)

    with ExitStack() as stack:
        try:
            stack.enter_context(managed_http())
        except Exception as exc:
            _log(None, "mcp-http-start", exc)
        watcher = threading.Thread(target=observe, name="qmh-watch", daemon=True)
        watcher.start()
        try:
            yield
        finally:
            stop.set()
            watcher.join(timeout=0.5)


def _idle_handoffs(pending, active):
    if not pending:
        return
    for key in tuple(pending):
        if key[0] not in active:
            del pending[key]
    from .memory.cache_watchdog import session_status
    from .memory.handoff import refresh

    now = time.time()
    for key in [key for key, expiry in pending.items() if now >= expiry - 300]:
        project, session = key
        expiry = pending.pop(key)
        try:
            if discover(project.root) == project and session_status(project, session).get("prompt_cache", {}).get("expires_at") == expiry:
                refresh(project, session=session)
        except Exception as exc:
            _log(project, "idle-handoff", exc)


def for_prompt(project, session, prompt, *, limit=8000):
    from .compiler.prompt import should_compile

    if not should_compile(prompt) or not project.trusted or not session:
        return ""
    context = request(project, session, prompt, limit)
    if context is not None:
        return context
    from .compiler.compile import compile_context

    return compile_context(project, session, prompt, limit=limit)
