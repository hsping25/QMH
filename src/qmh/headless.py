"""Install, pause, and undo the user-owned headless deployment."""

import hashlib
import io
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

from . import agent_setup, jsonc, service
from .adapters import antigravity, codex
from .agent_setup import detected_hosts
from .config import background_log_dir, config_dir, paused
from .safety import atomic_bytes, atomic_text, checked_file, file_lock, read_json, safe_log

_STATE = "headless.json"
_RUNTIME = "qmh-runtime.pyz"
_MISSING = object()
_TEXT_LIMIT = 1024 * 1024


def _json(value):
    return json.dumps(value, ensure_ascii=True, indent=2, allow_nan=False) + "\n"


def _snapshot(path):
    try:
        checked_file(path)
        with path.open("rb") as stream:
            data = stream.read(_TEXT_LIMIT + 1)
            mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
        if len(data) > _TEXT_LIMIT:
            raise ValueError("Settings file is too large")
        return data.decode("utf-8"), mode
    except FileNotFoundError:
        return None, None


def _restore_value(before, written, current):
    if current == written:
        return before
    if current is _MISSING or written is _MISSING or before == written:
        return current
    if isinstance(current, dict) and isinstance(written, dict) and (before is _MISSING or isinstance(before, dict)):
        baseline = {} if before is _MISSING else before
        result = current.copy()
        for key in baseline.keys() | written.keys():
            original, installed, latest = (item.get(key, _MISSING) for item in (baseline, written, current))
            value = _restore_value(original, installed, latest)
            if value is _MISSING:
                result.pop(key, None)
            else:
                result[key] = value
        return result if result or before is not _MISSING else _MISSING
    if isinstance(current, list) and isinstance(written, list) and (before is _MISSING or isinstance(before, list)):
        baseline = [] if before is _MISSING else before
        added = [item for item in written if item not in baseline]
        direct = {item["command"] for item in added if isinstance(item, dict) and isinstance(item.get("command"), str)
                  and not any(isinstance(old, dict) and old.get("command") == item["command"] for old in baseline)}
        result = [item for item in current if item not in added
                  and not (isinstance(item, dict) and isinstance(item.get("command"), str) and item["command"] in direct)]
        commands = {hook.get("command") for group in added if isinstance(group, dict)
                    for hook in group.get("hooks", []) if isinstance(hook, dict) and hook.get("command")}
        if commands:
            for i in range(len(result) - 1, -1, -1):
                group = result[i]
                if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                    kept = [hook for hook in group["hooks"] if not isinstance(hook, dict) or hook.get("command") not in commands]
                    if kept or not group["hooks"]:
                        result[i] = {**group, "hooks": kept}
                    else:
                        result.pop(i)
        result.extend(item for item in baseline if item not in written and item not in result)
        return result if result or before is not _MISSING else _MISSING
    return current


def _undo(path, before, written, current, kind=None):
    if current == written:
        return before
    if current is None or current == before:
        return current
    if kind == "pointer":
        separator = "\n\n" if before else ""
        block = separator + agent_setup._POINTER + "\n"
        if current.count(block) == 1:
            restored = current.replace(block, "", 1)
            return restored if restored.strip() or before is not None else None
        if "<!-- QMH:BEGIN -->" in current:
            raise ValueError("The managed AGENTS.md pointer was edited")
        return current
    if kind and kind != "antigravity":
        previous = jsonc.loads(before or "{}")
        latest = jsonc.loads(current).get(kind, {})
        if latest.get("qmh") == jsonc.loads(written).get(kind, {}).get("qmh"):
            return jsonc.remove_member(current, kind, "qmh", remove_group=kind not in previous)
        return current
    if path.suffix == ".json":
        previous = _MISSING if before is None else json.loads(before)
        installed = json.loads(written)
        latest = json.loads(current)
        if kind == "antigravity":
            # A matcher group can also contain user handlers. Only compare QMH's
            # part of that group when removing installed commands.
            if previous is not _MISSING:
                previous = antigravity.owned_definitions(previous)
            installed = antigravity.owned_definitions(installed)
        restored = _restore_value(previous, installed, latest)
        if restored is _MISSING:
            return None
        return current if restored == latest else _json(restored)
    if path.name == "config.toml":
        start, marker, tail = written.partition(codex._BEGIN)
        body, end, _ = tail.partition(codex._END)
        installed = marker + body + end
        if marker and end and current.count(installed) == 1:
            _, prev_marker, prev_tail = (before or "").partition(codex._BEGIN)
            prev_body, prev_end, _ = prev_tail.partition(codex._END)
            restored = current.replace(installed, prev_marker + prev_body + prev_end, 1)
            return restored if restored.strip() or before is not None else None
        if codex._BEGIN in current:
            raise ValueError("The managed Codex MCP block was edited")
        return current
    raise ValueError("A QMH-owned file was edited")


class Installation:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / _STATE
        self.state = read_json(self.path, default={"files": {}, "hosts": []}, limit=24 * _TEXT_LIMIT)

    def save(self):
        atomic_text(self.path, json.dumps(self.state, ensure_ascii=False, indent=2) + "\n")

    def owns(self, path):
        return self.entry(path) is not None

    def entry(self, path):
        return self.state["files"].get(str(path.parent.resolve() / path.name))

    def text(self, path, value, *, mode=None, kind=None):
        path = path.parent.resolve() / path.name
        current, current_mode = _snapshot(path)
        if current == value:
            return
        previous = self.state["files"].get(str(path))
        if previous:
            original = _undo(path, previous["before"], previous["written"], current, previous.get("kind") or kind)
            original_mode = previous["mode"]
        else:
            original, original_mode = current, current_mode
        self.state["files"][str(path)] = {"before": original, "written": value, "mode": original_mode}
        if kind:
            self.state["files"][str(path)]["kind"] = kind
        self.save()  # The rollback record precedes the filesystem change.
        atomic_text(path, value, mode=current_mode if mode is None else mode)

    def save_json(self, path, value, *, kind=None):
        self.text(path, _json(value), kind=kind)

    def restore(self, name):
        entry = self.state["files"][name]
        path = Path(name)
        kind = entry.get("kind")
        if kind is None and name in self.state.get("registrations", {}).get("antigravity", ()):
            kind = "antigravity"  # Older installation journals did not record the hook kind.
        lock = self.directory / "restore.lock"
        if kind == "antigravity" and path.parent.is_dir():
            lock = antigravity.lock_path(path)
        with file_lock(lock, timeout=0.5):
            current, current_mode = _snapshot(path)
            restored = _undo(path, entry["before"], entry["written"], current, kind)
            if restored is None and current is not None:
                path.unlink()
            elif restored != current:
                mode = entry["mode"] if current == entry["written"] else current_mode
                atomic_text(path, restored, mode=mode)
        del self.state["files"][name]
        self.save()


def _archive():
    package = Path(__file__).parent
    if package.parent.is_file():
        return package.parent.read_bytes()  # Re-enabling from the installed launcher.
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("__main__.py", "import os, sys\n"
                        "os.environ.setdefault('QMH_CONFIG_DIR', os.path.dirname(os.path.realpath(sys.argv[0])))\n"
                        "os.environ['QMH_HEADLESS'] = '1'\n"
                        "from qmh.__main__ import _main\nraise SystemExit(_main())\n")
        for path in sorted([*package.rglob("*.py"), *package.glob("*.mjs")]):
            entry = zipfile.ZipInfo(path.relative_to(package.parent).as_posix())
            bundle.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return data.getvalue()


def _install_runtime(install):
    path = install.directory / _RUNTIME
    checked_file(path)
    original = path.read_bytes() if path.is_file() else None
    previous = install.state.get("runtime_hash")
    if original is not None and hashlib.sha256(original).hexdigest() not in (previous, install.state.get("pending_runtime_hash")):
        raise ValueError("The runtime archive is not owned by this installation")
    archive = _archive()
    digest = hashlib.sha256(archive).hexdigest()
    if original != archive:
        install.state["pending_runtime_hash"] = digest
        install.save()
        atomic_bytes(path, archive)
    if "pending_runtime_hash" in install.state:
        install.state["runtime_hash"] = digest
        del install.state["pending_runtime_hash"]
        install.save()
    python = Path(sys.executable).absolute()
    background = python
    if os.name == "nt":
        background = python.with_name("pythonw.exe")
        if not background.is_file():
            raise FileNotFoundError("pythonw.exe is required for background operation")
    return (background.as_posix(), "-I", "-S", path.as_posix()), python


def _launcher(install, invocation, python):
    if os.name == "nt":
        import sysconfig

        path = Path(sysconfig.get_path("scripts", "nt_user")) / "qmh.cmd"
        args = [python.as_posix(), *invocation[1:]]
        if any(set(word).intersection('%!\n\r&|<>^') for word in args):
            raise ValueError("QMH launcher path cannot be safely represented in cmd.exe")
        text = "@echo off\r\n" + subprocess.list2cmdline(args) + " %*\r\n"
    else:
        path = Path.home() / ".local/bin/qmh"
        text = "#!/bin/sh\nexec " + shlex.join([str(python), *invocation[1:]]) + ' "$@"\n'
    if shutil.which("qmh") and str(path.resolve()) not in install.state["files"]:
        return
    if path.exists() and str(path.resolve()) not in install.state["files"]:
        raise FileExistsError("An unmanaged QMH launcher already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    install.text(path, text, mode=0o700)


def _install_tray(install, python):
    from .tray import ICONS, icon_svg, python_for_tray

    program = python_for_tray(python)
    if program is None:
        return
    path = service.tray_path()
    if checked_file(path).exists() and not install.owns(path):
        raise FileExistsError("An unmanaged QMH tray service already exists")
    for state, color in ICONS.items():
        install.text(install.directory / f"tray-{state}.svg", icon_svg(color))
    path.parent.mkdir(parents=True, exist_ok=True)
    install.text(path, service.tray_definition(program, install.directory / _RUNTIME))
    install.state["tray_service"] = str(path.parent.resolve() / path.name)
    install.save()
    service.start_tray()


def _apply(install):
    service_path = service.definition_path(install.directory).absolute()
    if not install.state.get("service") and (service_path.exists() or service.exists()):
        raise FileExistsError("An unmanaged QMH service already exists")
    was_paused = bool(install.state.get("service")) and paused()
    registry = str(install.directory / "trusted_workspaces.json")
    if registry in install.state["files"]:
        install.restore(registry)
    invocation, python = _install_runtime(install)
    _launcher(install, invocation, python)
    try:
        agent_setup.install_rules(install)
    except (OSError, ValueError) as exc:
        _log("install-rules", exc)
        rules_failed = True
    else:
        rules_failed = False
    failures = rules_failed
    registrations = {}
    detected = tuple(name for name in detected_hosts() if name != "orca")
    for host, paths in install.state.get("registrations", {}).items():
        if host not in detected:
            for path in paths:
                if path in install.state["files"]:
                    install.restore(path)
    for host in detected:
        try:
            paths = agent_setup.register(host, invocation, install)
            registrations[host] = [str(path.parent.resolve() / path.name) for path in paths]
        except Exception as exc:
            _log("install-" + host, exc)
            failures = True
    install.state["hosts"] = list(registrations)
    install.state["registrations"] = registrations
    service_path.parent.mkdir(parents=True, exist_ok=True)
    install.state["service"] = str(service_path.parent.resolve() / service_path.name)
    install.save()
    install.text(service_path, service.definition(invocation))
    if not was_paused:
        checked_file(install.directory / "paused").unlink(missing_ok=True)
        service.start(service_path)
        if service.linger() is False and not install.state.get("linger_owned"):
            install.state["linger_owned"] = True
            install.save()
            if not service.set_linger(True):
                install.state["linger_owned"] = False
                install.save()
    try:
        _install_tray(install, python)
    except Exception as exc:
        _log("install-tray", exc)
        failures = True
    return int(failures)


def _resume(install):
    from .daemon import available

    recorded = install.state.get("service")
    if not recorded or not checked_file(Path(recorded)).is_file() or not checked_file(install.directory / _RUNTIME).is_file():
        raise FileNotFoundError("Install QMH with qmh install-silent before turning it on")
    marker = checked_file(install.directory / "paused")
    was_paused = marker.exists()
    if not was_paused and available():
        return 0
    marker.unlink(missing_ok=True)
    try:
        service.start(Path(recorded))
    except Exception:
        if was_paused:
            atomic_text(marker, "paused\n")
        raise
    return 0


def _disable(install, uninstall):
    if uninstall and not install.path.exists():
        checked_file(install.directory / "paused").unlink(missing_ok=True)
        return 0
    atomic_text(install.directory / "paused", "paused\n")
    recorded = install.state.get("service")
    if recorded and (Path(recorded).exists() or service.exists()):
        service.stop(remove=uninstall)
    checked_file(install.directory / "mcp-endpoint.json").unlink(missing_ok=True)
    if not uninstall:
        return 0
    tray = install.state.get("tray_service")
    if tray and Path(tray).exists():
        service.stop_tray()
    for name in reversed(list(install.state["files"])):
        install.restore(name)
    if recorded:
        service.reload_after_removal()
    if install.state.get("linger_owned") and service.linger() and not service.set_linger(False):
        raise PermissionError("The previous user linger setting could not be restored")
    path = checked_file(install.directory / _RUNTIME)
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() in (
            install.state.get("runtime_hash"), install.state.get("pending_runtime_hash")):
        path.unlink()
    install.path.unlink(missing_ok=True)
    (install.directory / "paused").unlink(missing_ok=True)
    return 0


def _log(event, error):
    try:
        safe_log(background_log_dir(), event, error)
    except Exception:
        pass


def manage(action):
    directory = None
    try:
        directory = config_dir(create=action != "uninstall")
        if os.name == "posix" and (directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077):
            raise PermissionError("Headless deployment needs a private QMH config directory (0700)")
        with file_lock(directory / "headless.lock", timeout=1.0):
            install = Installation(directory)
            if action == "install-silent":
                return _apply(install)
            if action == "on":
                return _resume(install)
            return _disable(install, action == "uninstall")
    except FileNotFoundError as exc:
        if action == "uninstall" and directory is None:
            return 0
        _log(action, exc)
    except Exception as exc:
        _log(action, exc)
    return 1


def diagnostics():
    try:
        current = Installation(config_dir())
    except FileNotFoundError:
        return None
    if not current.path.exists():
        return "paused" if paused() else None
    if paused():
        return "paused"
    from .daemon import available

    state = "active" if available() else "unavailable (hooks fall back locally)"
    launch = "boot" if service.linger() else "user sign-in"
    return f"{state}; automatic start: {launch}"


def _host_status(install, host):
    from .activity import last_seen

    registrations = install.state.get("registrations", {}).get(host, ())
    if host == "opencode":
        registrations = registrations[:1]
    status = "detected"
    for name in registrations:
        path = Path(name)
        try:
            entry = install.state["files"].get(name)
            if host == "antigravity":
                active, registered = antigravity.installed(path)
                if registered:
                    status = ("registered" if active else "disabled") if entry else "external config"
                    break
                continue
            current, _ = _snapshot(path)
            if current is None:
                continue
            if not entry:
                status = "external config"
            elif _undo(path, entry["before"], entry["written"], current, entry.get("kind")) != current:
                status = "registered"
                break
        except (OSError, ValueError, TypeError):
            continue
    last = last_seen(install.directory, host)
    if paused() and status == "registered":
        status = "paused"
    elif last and status == "registered":
        status = "seen"
    return status, last


def status_lines(project):
    from .activity import LABELS
    from .daemon import available
    from .mcp_server import endpoint_available

    hosts = set(detected_hosts())
    try:
        install = Installation(config_dir())
    except FileNotFoundError:
        install = None
    disabled = paused()
    running = not disabled and available()
    states = {host: _host_status(install, host) if install else ("detected", None) for host in hosts}

    def group(keys):
        return "; ".join(f"{LABELS[host]} [{states[host][0]}, {states[host][1] or '—'}]"
                         for host in keys if host in states) or "none detected"

    inherited = [host for host in ("claude_code", "antigravity", "gemini", "codex", "opencode", "copilot")
                 if host in states and states[host][0] in ("registered", "seen", "paused")]
    orca = "not detected"
    if "orca" in hosts:
        stamps = [states[host][1] for host in inherited if states[host][1]]
        orca = ("inherits " + (", ".join(LABELS[host] for host in inherited) or "no QMH host")
                + "; host last: " + max(stamps, default="—"))
    return [f"QMH: {'paused' if disabled else 'on' if running else 'off'} | {'Global Auto-On' if project.trusted else 'excluded'}",
            "Native: " + group(agent_setup.NATIVE), "MCP stdio: " + group(agent_setup.MCP),
            "Orca: " + orca,
            f"Watcher: {'on' if running else 'off'} | MCP HTTP: {'ready' if running and endpoint_available() else 'off'}"]
