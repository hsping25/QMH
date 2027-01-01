"""Canonical project identity, Global Auto-On policy, and private state."""

import hashlib
import os
import stat
import tempfile
from collections import namedtuple
from pathlib import Path

from .safety import atomic_json, checked_dir, file_lock, read_json, read_text


def config_dir(*, create=False):
    installed = os.environ.get("QMH_CONFIG_DIR")
    if installed:
        directory = Path(installed)
        if create:
            directory.parent.mkdir(parents=True, exist_ok=True)
        return checked_dir(directory, create=create)
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser()
    if create:
        base.mkdir(parents=True, exist_ok=True)
    return checked_dir(base.resolve() / "qmh", create=create)


def claude_settings():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser() / "settings.json"


def paused():
    try:
        return (config_dir() / "paused").exists()
    except FileNotFoundError:
        return False


def denied_trees():
    home = Path.home().resolve()
    paths = [home / name for name in ("Downloads", "다운로드", ".ssh", ".qmh", ".config")]
    config = Path(os.environ.get("QMH_CONFIG_DIR") or
                  (Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "qmh")).expanduser()
    paths.extend((config, Path(tempfile.gettempdir())))
    if os.name == "nt":
        paths.extend((Path(r"C:\Windows"), Path(os.environ.get("SystemRoot") or r"C:\Windows")))
    else:
        paths.extend(map(Path, ("/System", "/usr", "/etc", "/tmp", "/var/tmp", "/proc", "/sys", "/dev")))
    return tuple({item for path in paths for item in (path.absolute(), path.resolve())})


def _allowed(path, denied):
    return path != Path(path.anchor) and not any(path.is_relative_to(blocked) for blocked in denied)


def background_log_dir():
    return checked_dir(config_dir(create=True) / "logs", create=True)


def _execution_approvals(directory):
    entries = read_json(directory / "execution_approvals.json")
    if entries is None:
        # Old user grants still authorize explicit execution only. They never activate a project.
        entries = read_json(directory / "trusted_repos.json", default={"repos": []})
    if not isinstance(entries, dict) or not isinstance(entries.get("repos"), list):
        raise ValueError("Invalid QMH trust registry")
    for entry in entries["repos"]:
        if (not isinstance(entry, dict) or not isinstance(entry.get("root"), str)
                or not isinstance(entry.get("git_common_dir"), (str, type(None)))):
            raise ValueError("Invalid QMH trust entry")
    return entries


def _git_common(root):
    dotgit = root / ".git"
    if dotgit.is_symlink():
        return None
    if dotgit.is_dir():
        return dotgit
    if not dotgit.is_file() or dotgit.stat().st_size > 8192:
        return None
    try:
        prefix, _, value = read_text(dotgit, limit=8192).strip().partition(": ")
        if prefix != "gitdir" or not value:
            return None
        admin = (root / value).resolve()
        if admin.parent.name != "worktrees" or not _allowed(admin, denied_trees()):
            return None
        common = (admin / read_text(admin / "commondir", limit=8192).strip()).resolve()
        backlink = (admin / read_text(admin / "gitdir", limit=8192).strip()).resolve()
    except (OSError, ValueError, RuntimeError):
        # A separate Git dir or a submodule is not an inherited worktree.
        return None
    if admin.parent == common / "worktrees" and backlink == dotgit:
        return common
    return None


def _private_dir(path, create):
    checked_dir(path, create=create)
    info = path.lstat()
    if (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise PermissionError(f"QMH needs a private directory: {path}")
    return path


class Project(namedtuple("Project", "root common trusted")):
    __slots__ = ()

    @property
    def key(self):
        return hashlib.sha256(os.fsencode(os.path.normcase(self.root))).hexdigest()

    @property
    def state_path(self):
        return Path.home().resolve() / ".qmh" / "projects" / self.key

    @property
    def explicit(self):
        if not self.trusted:
            return False
        try:
            entries = _execution_approvals(config_dir())["repos"]
        except FileNotFoundError:
            return False
        common = str(self.common) if self.common else None
        return any(entry["git_common_dir"] == common and (
            Path(entry["root"]) == self.root or (common and _git_common(Path(entry["root"])) == self.common))
            for entry in entries)

    def state(self, *, create=False):
        if not self.trusted:
            if not create:
                raise FileNotFoundError("QMH is disabled for this project path")
            raise PermissionError("QMH is disabled for this project path")
        path = self.state_path
        _private_dir(path.parent.parent, create)
        _private_dir(path.parent, create)
        return _private_dir(path, create)

    def session_key(self, session_id):
        if not isinstance(session_id, str) or not session_id or len(session_id) > 1024:
            raise ValueError("Invalid session ID")
        return self.key + "_" + hashlib.sha256(session_id.encode()).hexdigest()[:24]

    def session_dir(self, session_id, *, create=False):
        key = self.session_key(session_id)
        sessions = checked_dir(self.state(create=create) / "sessions", create=create)
        return checked_dir(sessions / key, create=create)


_MARKERS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod")


def discover(path):
    supplied = Path(path).expanduser().absolute()
    start = supplied.resolve(strict=True)
    if not start.is_dir():
        raise ValueError("Project directory must be a directory")
    denied = denied_trees()
    home = Path.home().resolve()
    if not _allowed(supplied, denied) or not _allowed(start, denied) or start in (home, *home.parents):
        return Project(start, None, False)
    fallback = None
    for candidate in (start, *start.parents):
        if candidate in (home, *home.parents) or not _allowed(candidate, denied):
            break
        dotgit = candidate / ".git"
        if dotgit.exists() or dotgit.is_symlink():
            return Project(candidate, _git_common(candidate), True)
        if fallback is None and any((candidate / marker).is_file() for marker in _MARKERS):
            fallback = candidate
    return Project(fallback or start, None, True)


def trust(path):
    project = discover(path)
    if not project.trusted:
        raise PermissionError("QMH is disabled for this project path")
    directory = config_dir(create=True)
    with file_lock(directory / "execution_approvals.lock"):
        entries = _execution_approvals(directory)
        entries["repos"] = [item for item in entries["repos"] if item["root"] != str(project.root)]
        entries["repos"].append({"root": str(project.root),
                                 "git_common_dir": str(project.common) if project.common else None})
        atomic_json(directory / "execution_approvals.json", entries)
    return project.root


Settings = namedtuple("Settings", "rewrite_tests watch_files compiler lint antigravity_deny",
                       defaults=(True, (), True, False, ()))


def load_settings(project):
    if not project.trusted:
        return Settings(rewrite_tests=False)
    try:
        text = read_text(project.state() / "settings.toml", limit=65_536)
    except FileNotFoundError:
        return Settings()
    import tomllib

    settings = tomllib.loads(text)
    rewrite = settings.get("rewrite_tests", True)
    watch = settings.get("watch_files", [])
    compiler = settings.get("compiler", True)
    lint = settings.get("lint_fix", False)
    deny = settings.get("antigravity_deny_commands", [])
    if any(type(value) is not bool for value in (rewrite, compiler, lint)) or not isinstance(watch, list) or any(
        not isinstance(name, str) or not name or Path(name).is_absolute() for name in watch
    ):
        raise ValueError("Invalid rewrite_tests, compiler, lint_fix, or watch_files in settings.toml")
    if not isinstance(deny, list) or len(deny) > 50 or any(not isinstance(cmd, str) or not 1 <= len(cmd) <= 4096 for cmd in deny):
        raise ValueError("antigravity_deny_commands must contain exact command strings")
    return Settings(rewrite, tuple(watch), compiler, lint, tuple(deny))
