"""Bounded source discovery shared by the compiler and batch tools."""

import os
import subprocess
from collections import deque
from itertools import islice
from pathlib import Path

from .config import denied_trees
from .safety import read_text

SOURCE_BYTES = 96 * 1024
SOURCE_LIMIT = 500
SOURCE_TYPES = frozenset({".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs"})
_SKIP = {"node_modules", "vendor", "venv", "__pycache__", "dist", "build", "target", "secrets", "credentials"}


def excluded_descendants(root):
    return tuple(path for path in denied_trees() if path.is_relative_to(root))


def relative(root, name, *, excluded=None):
    if not isinstance(name, str) or not name or len(name) > 1024 or any(ord(c) < 32 for c in name):
        raise ValueError("Invalid project path")
    candidate = root / name
    path = candidate.relative_to(root)
    if not path.parts or any(part.startswith(".") or part.lower() in _SKIP or (os.name == "nt" and ":" in part)
                             for part in path.parts):
        raise ValueError("Path is not available to QMH")
    if candidate.resolve() != candidate:
        raise ValueError("Path is not a direct project file")
    for parent in candidate.parents:
        if parent == root:
            break
        if (parent / ".git").exists():
            raise ValueError("Path belongs to a nested worktree")
    if excluded is None:
        excluded = excluded_descendants(root)
    if any(candidate.is_relative_to(blocked) for blocked in excluded):
        raise ValueError("Path is excluded by the QMH denylist")
    return path.as_posix()


def source(root, name, *, excluded=None):
    name = relative(root, name, excluded=excluded)
    if Path(name).suffix not in SOURCE_TYPES:
        raise ValueError("File type is not available to QMH")
    return read_text(root / name, limit=SOURCE_BYTES)


def git(project, *args, timeout=0.5):
    if not project.common or not project.explicit:
        return b""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
                          cwd=project.root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, timeout=timeout, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout


def changed_paths(project):
    try:
        base = ("diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z")
        paths = git(project, *base) + git(project, *base, "--cached")
        return tuple(dict.fromkeys(filter(None, os.fsdecode(paths).split("\0"))))
    except (OSError, subprocess.SubprocessError):
        return ()


def source_paths(project, *, passive=False):
    if not project.trusted:
        return ()
    if project.common and project.explicit and not passive:
        try:
            paths = os.fsdecode(git(project, "ls-files", "-z", "--cached", "--others", "--exclude-standard")).split("\0")
        except (OSError, subprocess.SubprocessError):
            return ()
        return tuple(dict.fromkeys(name for name in paths if Path(name).suffix in SOURCE_TYPES))[:SOURCE_LIMIT]
    paths = []
    budget = 10_000
    root = project.root
    denied = excluded_descendants(root)
    folders = deque([root])
    while folders and budget and len(paths) < SOURCE_LIMIT:
        folder = folders.popleft()
        try:
            if folder.resolve() != folder or any(folder.is_relative_to(path) for path in denied):
                continue
            with os.scandir(folder) as entries:
                for entry in islice(entries, budget):
                    budget -= 1
                    if entry.name.startswith(".") or entry.name.lower() in _SKIP:
                        continue
                    path = Path(entry.path)
                    name = path.relative_to(root).as_posix()
                    if len(name) > 1024 or path in denied:
                        continue
                    if entry.is_dir(follow_symlinks=False) and not (path / ".git").exists():
                        folders.append(path)
                    elif path.suffix in SOURCE_TYPES and entry.is_file(follow_symlinks=False):
                        paths.append(name)
                        if len(paths) == SOURCE_LIMIT:
                            break
        except OSError:
            continue
    return tuple(sorted(paths))
